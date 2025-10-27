"""Discord adapter using Bot REST API.

This adapter reads DISCORD_BOT_TOKEN from env and uses the Bot REST API
to list guilds and channels (as spaces/subgroups) and to fetch messages from
channels using pagination. It returns raw message dicts compatible with the
normalizer in app.py.

Notes:
- Bots cannot list all guilds via the user OAuth endpoint in all setups. You
  may provide DISCORD_GUILD_IDS as a JSON array or CSV in .env to limit which
  guilds are inspected. If not provided, this adapter will attempt GET /users/@me/guilds
  but may be restricted depending on token type.
"""
from __future__ import annotations

import os
import json
import time
from datetime import datetime
from typing import List, Dict, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

DISCORD_BOT_TOKEN = os.getenv('DISCORD_BOT_TOKEN')
DISCORD_GUILD_IDS = os.getenv('DISCORD_GUILD_IDS')  # optional JSON or CSV
API_BASE = 'https://discord.com/api/v10'


def _headers():
    if not DISCORD_BOT_TOKEN:
        return {}
    return {'Authorization': f'Bot {DISCORD_BOT_TOKEN}'}


def _call(path: str, params: dict = None, method: str = 'get'):
    url = f"{API_BASE}{path}"
    headers = _headers()
    for attempt in range(5):
        resp = requests.request(method, url, headers=headers, params=params, timeout=20)
        if resp.status_code == 429:
            # rate limited
            retry = resp.headers.get('Retry-After')
            try:
                wait = float(retry) if retry else 1.0
            except Exception:
                wait = 1.0
            time.sleep(wait + 0.2)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError('Discord API failed after retries')


class DiscordAdapter:
    def __init__(self):
        self.enabled = bool(DISCORD_BOT_TOKEN)

    def _parse_guild_ids(self) -> List[str]:
        if not DISCORD_GUILD_IDS:
            return []
        try:
            v = json.loads(DISCORD_GUILD_IDS)
            if isinstance(v, list):
                return [str(x) for x in v]
        except Exception:
            pass
        # CSV fallback
        parts = [p.strip() for p in DISCORD_GUILD_IDS.split(',') if p.strip()]
        return parts

    def get_spaces(self) -> List[Dict]:
        """Return list of spaces (guilds) with subgroups (channels).

        Returned format matches existing mock: list of {space_id, space_name, subgroups:[{id,name}]}
        For subgroup id we use the compound id 'guild:channel' to retain guild context.
        """
        if not self.enabled:
            return []

        guild_ids = self._parse_guild_ids()
        guilds = []

        # if no guild list provided, try a best-effort fetch (may be limited)
        if not guild_ids:
            try:
                res = _call('/users/@me/guilds')
                guild_ids = [str(g.get('id')) for g in res]
            except Exception:
                guild_ids = []

        for gid in guild_ids:
            try:
                ginfo = _call(f'/guilds/{gid}')
                name = ginfo.get('name')
            except Exception:
                name = gid

            subgroups = []
            try:
                channels = _call(f'/guilds/{gid}/channels') or []
                for c in channels:
                    # only include text-like channels (type 0 = text)
                    if c.get('type') in (0, 5, 15):
                        cid = c.get('id')
                        cname = c.get('name') or str(cid)
                        subgroups.append({'id': f"{gid}:{cid}", 'name': cname})
                        # attempt to list active threads for this channel and include them as subgroups
                        try:
                            t_resp = _call(f'/channels/{cid}/threads/active') or {}
                            threads = t_resp.get('threads') or []
                            for th in threads:
                                tid = th.get('id')
                                tname = th.get('name') or f"thread_{tid}"
                                # use a distinct id marker for threads
                                subgroups.append({'id': f"{gid}:thread:{tid}", 'name': f"[thread] {tname}"})
                        except Exception:
                            pass
                # also attempt to list archived threads at the guild level (best-effort)
                try:
                    archived_pub = _call(f'/guilds/{gid}/threads/archived/public') or {}
                    for th in archived_pub.get('threads', []) or []:
                        tid = th.get('id')
                        tname = th.get('name') or f"thread_{tid}"
                        subgroups.append({'id': f"{gid}:thread:{tid}", 'name': f"[archived] {tname}"})
                except Exception:
                    pass
            except Exception:
                # in case of permission errors, skip channels
                subgroups = []

            guilds.append({'space_id': gid, 'space_name': name, 'subgroups': subgroups})

        return guilds

    def get_messages(self, subgroup_id: str, start: Optional[datetime], end: Optional[datetime], force_mtproto: bool = False) -> List[Dict]:
        """Fetch messages from a Discord channel (subgroup_id is 'guild:channel').

        Pagination uses `before` parameter (message id) to page backwards until
        start date reached. We filter messages by `start` and `end`.
        Returns list of raw dicts compatible with normalize_message.
        """
        if not self.enabled:
            return []

        if ':' in subgroup_id:
            guild_part, channel_part = subgroup_id.split(':', 1)
        else:
            # if only channel provided, assume no guild context
            guild_part, channel_part = None, subgroup_id

        # support subgroup ids that reference thread ids in the format 'guild:thread:<thread_id>'
        channel_id = channel_part
        if channel_part and channel_part.startswith('thread:'):
            # thread entry, extract real channel id (thread id is itself a channel identifier)
            channel_id = channel_part.split(':', 1)[1]

        out = []
        params = {'limit': 100}
        last_id = None

        while True:
            if last_id:
                params['before'] = last_id
            try:
                msgs = _call(f'/channels/{channel_id}/messages', params=params) or []
            except Exception:
                break

            if not msgs:
                break

            for m in msgs:
                # parse timestamp
                ts = m.get('timestamp')
                try:
                    msg_dt = datetime.fromisoformat(ts.replace('Z', '+00:00')) if ts else None
                except Exception:
                    msg_dt = None

                if end and msg_dt and msg_dt > end:
                    # skip messages after end
                    continue

                # construct raw message
                author = m.get('author', {})
                reply_to = None
                # Discord may include referenced_message for replies
                ref = m.get('referenced_message') or {}
                if ref:
                    reply_to = ref.get('id')
                # attachments
                attachments = []
                try:
                    for a in m.get('attachments', []):
                        attachments.append({'id': f"dc_{m.get('id')}_{a.get('id') or a.get('filename')}"})
                except Exception:
                    attachments = []

                raw = {
                    'message_id': m.get('id'),
                    'timestamp': ts,
                    'author': {
                        'id': author.get('id'),
                        'username': author.get('username'),
                        'display_name': author.get('nickname') or author.get('username')
                    },
                    'content': m.get('content') or '',
                    'reply_to_message_id': reply_to,
                    'attachments': attachments,
                    'message_link': f"https://discord.com/channels/{guild_part or '@me'}/{channel_id}/{m.get('id')}"
                }

                # filter by start date
                if start and msg_dt and msg_dt < start:
                    # we've reached older messages than start; stop pagination
                    return out

                out.append(raw)

            # prepare next page: messages are returned newest->oldest, pick last id
            last_id = msgs[-1].get('id')
            # defensive: if we didn't page forward, break
            if not last_id:
                break

            # continue loop until break conditions

        return out

    def get_subgroup_name(self, subgroup_id: str) -> Optional[str]:
        if ':' in subgroup_id:
            gid, cid = subgroup_id.split(':', 1)
        else:
            gid, cid = None, subgroup_id
        try:
            ch = _call(f'/channels/{cid}')
            return ch.get('name')
        except Exception:
            return None

    def get_space_name(self, subgroup_id: str) -> Optional[str]:
        if ':' in subgroup_id:
            gid, cid = subgroup_id.split(':', 1)
        else:
            return None
        try:
            g = _call(f'/guilds/{gid}')
            return g.get('name')
        except Exception:
            return None

    def get_space_id(self, subgroup_id: str) -> Optional[str]:
        if ':' in subgroup_id:
            return subgroup_id.split(':', 1)[0]
        return None


def create_adapter():
    return DiscordAdapter()
