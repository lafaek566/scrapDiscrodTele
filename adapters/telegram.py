"""Telegram adapter using the Bot API (HTTP) as a stable, non-interactive option.

This adapter prioritizes using a Bot Token (TELEGRAM_BOT_TOKEN) read from
environment (.env). It exposes sync signatures used by the scaffold:
 - get_spaces()
 - get_messages(subgroup_id, start, end)
        try:
            # Run the async fetch in a fresh event loop to avoid thread event-loop issues
            res = _run_coro_sync(_fetch_async())
            return res or []
        except Exception as e:
            print(f"TelegramAdapter: unexpected error running async fetch: {e}")
            return []
    finally:
        try:
            asyncio.set_event_loop(None)
        except Exception:
            pass

TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TELEGRAM_CHAT_IDS = os.getenv('TELEGRAM_CHAT_IDS')  # optional: JSON or CSV list of chat ids/names

API_BASE = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


def _call(method: str, params: dict = None):
    url = f"{API_BASE}/{method}"
    resp = requests.get(url, params=params or {}, timeout=15)
    resp.raise_for_status()
    j = resp.json()
    if not j.get('ok'):
        raise RuntimeError(f"Telegram API error: {j}")
    return j.get('result')


class TelegramAdapter:
    """Adapter that uses Bot API (HTTP) to provide limited read capability."""

    def __init__(self):
        # bot token availability and MTProto credentials
        self.bot_token = TELEGRAM_BOT_TOKEN
        # MTProto credentials (optional) for full-history fallback
        self.api_id = os.getenv('TELEGRAM_API_ID')
        self.api_hash = os.getenv('TELEGRAM_API_HASH')
        # enable adapter if either bot token or MTProto creds are present
        self.enabled = bool(self.bot_token) or bool(self.api_id and self.api_hash)
        # use a shared, explicit session name for the MTProto helper
        # the actual file saved by Telethon will be `${session_name}.session`
        self.mtproto_session = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')

    def _parse_chat_ids(self):
        if not TELEGRAM_CHAT_IDS:
            return []
        try:
            v = json.loads(TELEGRAM_CHAT_IDS)
            items = []
            if isinstance(v, dict):
                for k, name in v.items():
                    items.append({'space_id': str(k), 'space_name': name, 'subgroups': [{'id': str(k), 'name': name}]})
            elif isinstance(v, list):
                for it in v:
                    if isinstance(it, dict) and 'id' in it:
                        items.append({'space_id': str(it['id']), 'space_name': it.get('name', str(it['id'])), 'subgroups': [{'id': str(it['id']), 'name': it.get('name', str(it['id']))}]})
                    else:
                        items.append({'space_id': str(it), 'space_name': str(it), 'subgroups': [{'id': str(it), 'name': str(it)}]})
            return items
        except Exception:
            parts = [p.strip() for p in TELEGRAM_CHAT_IDS.split(',') if p.strip()]
            return [{'space_id': p, 'space_name': p, 'subgroups': [{'id': p, 'name': p}]} for p in parts]

    def _list_via_mtproto(self, limit: Optional[int] = None):
        """Return a list of chats (spaces) using Telethon MTProto when available.

        Each returned item follows the same shape as _parse_chat_ids output:
        { space_id, space_name, subgroups: [{id, name}, ...] }
        """
        if not (self.api_id and self.api_hash):
            print("TelegramAdapter._list_via_mtproto: missing api_id/api_hash")
            return []
        try:
            from telethon.sync import TelegramClient as SyncTelegramClient
            sync_ok = True
        except Exception:
            SyncTelegramClient = None
            sync_ok = False

        # limit the number of dialogs fetched to avoid huge UI loads
        try:
            lim = int(os.getenv('TELEGRAM_LIST_LIMIT')) if os.getenv('TELEGRAM_LIST_LIMIT') else limit
        except Exception:
            lim = limit

        if sync_ok and SyncTelegramClient is not None:
            try:
                out = []
                with SyncTelegramClient(self.mtproto_session, int(self.api_id), str(self.api_hash)) as client:
                    # Telethon provides iter_dialogs; iterate and build result
                    cnt = 0
                    for d in client.iter_dialogs(limit=lim):
                        ent = getattr(d, 'entity', None)
                        if ent is None:
                            continue
                        cid = getattr(ent, 'id', None)
                        if cid is None:
                            continue
                        title = getattr(ent, 'title', None) or getattr(ent, 'username', None) or str(cid)
                        sid = str(cid)
                        out.append({'space_id': sid, 'space_name': title, 'subgroups': [{'id': sid, 'name': title}]})
                        cnt += 1
                        if lim and cnt >= lim:
                            break
                print(f"TelegramAdapter._list_via_mtproto: sync path found {len(out)} dialogs")
                if out:
                    return out
                else:
                    print("TelegramAdapter._list_via_mtproto: sync path returned 0 dialogs, falling back to async path")
            except Exception as e:
                print(f"TelegramAdapter: sync list dialogs failed: {e}")

        # async fallback
        try:
            import asyncio

            async def _alist():
                out = []
                from telethon import TelegramClient as AsyncTelegramClient
                client = AsyncTelegramClient(self.mtproto_session, int(self.api_id), str(self.api_hash))
                await client.start()
                try:
                    cnt = 0
                    async for d in client.iter_dialogs(limit=lim):
                        ent = getattr(d, 'entity', None)
                        if ent is None:
                            continue
                        cid = getattr(ent, 'id', None)
                        if cid is None:
                            continue
                        title = getattr(ent, 'title', None) or getattr(ent, 'username', None) or str(cid)
                        sid = str(cid)
                        out.append({'space_id': sid, 'space_name': title, 'subgroups': [{'id': sid, 'name': title}]})
                        cnt += 1
                        if lim and cnt >= lim:
                            break
                finally:
                    await client.disconnect()
                return out

            try:
                res = _run_coro_sync(_alist())
                print(f"TelegramAdapter._list_via_mtproto: async run path found {len(res or [])} dialogs")
                return res or []
            except Exception as e:
                print(f"TelegramAdapter: async list failed: {e}")
                return []
        except Exception:
            return []

    def get_spaces(self) -> List[Dict]:
        if not self.enabled:
            return []
        # Prefer explicit parsed chat ids from TELEGRAM_CHAT_IDS if provided
        parsed = self._parse_chat_ids()
        if parsed:
            out = []
            for item in parsed:
                sid = item['space_id']
                try:
                    info = _call('getChat', {'chat_id': sid})
                    title = info.get('title') or info.get('username') or item.get('space_name')
                    out.append({'space_id': sid, 'space_name': title, 'subgroups': item['subgroups']})
                except Exception:
                    out.append(item)
            return out

        # If no explicit list, try to enumerate chats via MTProto if available
        try:
            mt_out = self._list_via_mtproto(limit=None)
            if mt_out:
                return mt_out
        except Exception:
            pass

        # Fallback: return empty list if nothing available
        return []

    def get_messages(self, subgroup_id: str, start: Optional[datetime], end: Optional[datetime], force_mtproto: bool = False) -> List[Dict]:
        """Best-effort fetch via getUpdates; only returns messages bot has received."""
        # if neither Bot API nor MTProto available, cannot fetch messages
        if not self.enabled:
            return []
        # If a date range is requested (start/end) or force_mtproto is True,
        # prefer MTProto fallback because Bot API cannot fetch arbitrary historical
        # messages.
        # Prefer MTProto when requested or when Bot API not available
        if force_mtproto or (not self.bot_token) or start or end:
            mt = self._fetch_via_mtproto(subgroup_id, start, end)
            if mt is not None:
                return mt

        updates = []
        # Only call Bot API getUpdates if we have a bot token
        if self.bot_token:
            try:
                updates = _call('getUpdates', {'timeout': 0, 'limit': 100})
            except Exception:
                updates = []

        out = []
        for u in updates:
            msg = u.get('message') or u.get('channel_post') or u.get('edited_message')
            if not msg:
                continue
            chat = msg.get('chat') or {}
            chat_id = str(chat.get('id'))
            thread_id = msg.get('message_thread_id')
            match = False
            if ':' in subgroup_id:
                c, t = subgroup_id.split(':', 1)
                if str(c) == chat_id and str(thread_id) == str(t):
                    match = True
            else:
                if str(subgroup_id) == chat_id:
                    match = True
            if not match:
                continue

            # Telegram 'date' is seconds since epoch
            dt = datetime.utcfromtimestamp(msg.get('date'))
            if end and dt > end:
                continue
            if start and dt < start:
                continue

            author = msg.get('from') or {}
            raw = {
                'message_id': msg.get('message_id') or msg.get('message_id'),
                'timestamp': dt.isoformat() + 'Z',
                'author': {'id': author.get('id'), 'username': author.get('username'), 'display_name': author.get('first_name') or author.get('username')},
                'content': msg.get('text') or msg.get('caption') or '',
                'reply_to_message_id': (msg.get('reply_to_message') or {}).get('message_id') if msg.get('reply_to_message') else None,
                'attachments': [],
                'message_link': '',
            }

            if 'photo' in msg or 'document' in msg or 'video' in msg:
                aids = []
                idx = 0
                for k in ('photo', 'document', 'video'):
                    if k in msg:
                        aids.append(f"tg_{msg.get('message_id')}_{k}_{idx}")
                        idx += 1
                raw['attachments'] = [{'id': a} for a in aids]

            try:
                username = chat.get('username')
                if username:
                    raw['message_link'] = f"https://t.me/{username}/{raw['message_id']}"
                else:
                    # for private supergroups/channels the chat id is like -1001234567890
                    # t.me/c/{chat_id_without_-100}/{message_id} is the permalink format
                    cid = str(chat.get('id') or '')
                    if cid.startswith('-100'):
                        raw_cid = cid[4:]
                        if raw_cid:
                            raw['message_link'] = f"https://t.me/c/{raw_cid}/{raw['message_id']}"
                    else:
                        raw['message_link'] = ''
            except Exception:
                raw['message_link'] = ''

            out.append(raw)

        return out

    def _fetch_via_mtproto(self, subgroup_id: str, start: Optional[datetime], end: Optional[datetime]) -> Optional[List[Dict]]:
        """Attempt to fetch messages using MTProto (Telethon) when available.

        Returns list of raw message dicts, or None if Telethon not available or
        config missing.
        """
        # require api_id and api_hash
        if not (self.api_id and self.api_hash):
            # return empty list rather than None so callers always receive a list
            return []
        try:
            from telethon import TelegramClient
            from telethon.tl.types import PeerChannel, PeerChat
        except Exception:
            # Telethon not installed
            return []
        # Try to use Telethon's synchronous helper (telethon.sync) first because
        # it avoids issues with nested event loops in synchronous callers.
        try:
            # telethon.sync exposes a synchronous TelegramClient wrapper
            from telethon.sync import TelegramClient as SyncTelegramClient
            sync_ok = True
        except Exception:
            SyncTelegramClient = None
            sync_ok = False

        # normalize start/end to timezone-aware UTC datetimes to avoid
        # "can't compare offset-naive and offset-aware datetimes" errors
        try:
            if start and getattr(start, 'tzinfo', None) is None:
                start = start.replace(tzinfo=timezone.utc)
            elif start:
                start = start.astimezone(timezone.utc)
        except Exception:
            pass
        try:
            if end and getattr(end, 'tzinfo', None) is None:
                end = end.replace(tzinfo=timezone.utc)
            elif end:
                end = end.astimezone(timezone.utc)
        except Exception:
            pass

        if sync_ok and SyncTelegramClient is not None:
            try:
                out = []
                chat_part = subgroup_id
                topic_id = None
                if ':' in subgroup_id:
                    chat_part, topic_id = subgroup_id.split(':', 1)
                chat_id = int(chat_part)

                # Use the synchronous client context manager
                with SyncTelegramClient(self.mtproto_session, int(self.api_id), str(self.api_hash)) as client:
                    kwargs = {}
                    if topic_id is not None:
                        try:
                            kwargs['message_thread_id'] = int(topic_id)
                        except Exception:
                            pass

                    # allow a test-only limit via env to avoid iterating entire history
                    limit_val = None
                    try:
                        limit_val = int(os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT')) if os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT') else None
                    except Exception:
                        limit_val = None
                    # iter_messages provided by telethon.sync is synchronous iterator
                    for m in client.iter_messages(chat_id, limit=limit_val, **kwargs):
                        if m is None:
                            continue
                        msg_date = getattr(m, 'date', None)
                        if msg_date is None:
                            continue
                        if end and msg_date > end:
                            continue
                        if start and msg_date < start:
                            continue

                        author_id = None
                        username = None
                        display = None
                        try:
                            if getattr(m, 'sender', None):
                                s = m.sender
                                author_id = getattr(s, 'id', None)
                                username = getattr(s, 'username', None)
                                display = getattr(s, 'first_name', None) or getattr(s, 'title', None) or getattr(s, 'last_name', None)
                        except Exception:
                            pass

                        raw = {
                            'message_id': getattr(m, 'id', None),
                            'timestamp': getattr(m, 'date').isoformat() + 'Z' if getattr(m, 'date', None) else None,
                            'author': {'id': author_id, 'username': username, 'display_name': display},
                            'content': getattr(m, 'message', '') or getattr(m, 'text', ''),
                            'reply_to_message_id': getattr(m, 'reply_to_msg_id', None) or getattr(m, 'reply_to_message', None),
                            'attachments': [],
                            'message_link': ''
                        }

                        try:
                            if getattr(m, 'media', None):
                                raw['attachments'] = []
                                parts = m.media if isinstance(m.media, (list, tuple)) else [m.media]
                                for idx, part in enumerate(parts):
                                    raw['attachments'].append({'id': f"tg_{m.id}_{idx}"})
                        except Exception:
                            pass

                        try:
                            chat_entity = client.get_entity(chat_id)
                            chat_username = getattr(chat_entity, 'username', None)
                            if chat_username:
                                raw['message_link'] = f"https://t.me/{chat_username}/{m.id}"
                            else:
                                if str(chat_part).startswith('-100'):
                                    raw_cid = str(chat_part)[4:]
                                    raw['message_link'] = f"https://t.me/c/{raw_cid}/{m.id}"
                        except Exception:
                            raw['message_link'] = ''

                        out.append(raw)

                return out
            except Exception as e:
                # fall back to async approach below if sync approach fails
                print(f"TelegramAdapter: sync MTProto fetch failed: {e}")

        async def _fetch_async():
            out = []
            chat_part = subgroup_id
            topic_id = None
            if ':' in subgroup_id:
                chat_part, topic_id = subgroup_id.split(':', 1)
            chat_id = int(chat_part)

            client = TelegramClient(self.mtproto_session, int(self.api_id), str(self.api_hash))
            # prefer start() which handles auth and session file creation
            await client.start()
            try:
                # iterate messages in the chat; Telethon yields newest->oldest
                kwargs = {}
                if topic_id is not None:
                    try:
                        kwargs['message_thread_id'] = int(topic_id)
                    except Exception:
                        pass

                # support optional env-based test limit to speed up test runs
                limit_val = None
                try:
                    limit_val = int(os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT')) if os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT') else None
                except Exception:
                    limit_val = None

                async for m in client.iter_messages(chat_id, limit=limit_val, **kwargs):
                    if m is None:
                        continue
                    msg_date = getattr(m, 'date', None)
                    if msg_date is None:
                        continue
                    # filter by start/end if provided
                    if end and msg_date > end:
                        continue
                    if start and msg_date < start:
                        # since iter_messages yields newest->oldest, we continue
                        # to collect older messages until all are checked
                        continue

                    author_id = None
                    username = None
                    display = None
                    try:
                        if getattr(m, 'sender', None):
                            s = m.sender
                            author_id = getattr(s, 'id', None)
                            username = getattr(s, 'username', None)
                            display = getattr(s, 'first_name', None) or getattr(s, 'title', None) or getattr(s, 'last_name', None)
                    except Exception:
                        pass

                    raw = {
                        'message_id': getattr(m, 'id', None),
                        'timestamp': getattr(m, 'date').isoformat() + 'Z' if getattr(m, 'date', None) else None,
                        'author': {'id': author_id, 'username': username, 'display_name': display},
                        'content': getattr(m, 'message', '') or getattr(m, 'text', ''),
                        'reply_to_message_id': getattr(m, 'reply_to_msg_id', None) or getattr(m, 'reply_to_message', None),
                        'attachments': [],
                        'message_link': ''
                    }

                    # attachments basic
                    try:
                        if getattr(m, 'media', None):
                            raw['attachments'] = []
                            parts = m.media if isinstance(m.media, (list, tuple)) else [m.media]
                            for idx, part in enumerate(parts):
                                raw['attachments'].append({'id': f"tg_{m.id}_{idx}"})
                    except Exception:
                        pass

                    # try to build a t.me link
                    try:
                        chat_entity = await client.get_entity(chat_id)
                        chat_username = getattr(chat_entity, 'username', None)
                        if chat_username:
                            raw['message_link'] = f"https://t.me/{chat_username}/{m.id}"
                        else:
                            # use subgroup_id (chat_part) to construct /c/ link for private groups
                            try:
                                # chat_part was set outside as the original subgroup_id string
                                if str(chat_part).startswith('-100'):
                                    raw_cid = str(chat_part)[4:]
                                    raw['message_link'] = f"https://t.me/c/{raw_cid}/{m.id}"
                            except Exception:
                                raw['message_link'] = ''
                    except Exception:
                        raw['message_link'] = ''

                    out.append(raw)

            finally:
                await client.disconnect()
            return out

        try:
            # Run the async fetch in a fresh event loop to avoid thread event-loop issues
            res = _run_coro_sync(_fetch_async())
            return res or []
        except Exception as e:
            print(f"TelegramAdapter: unexpected error running async fetch: {e}")
            return []

    def get_subgroup_name(self, subgroup_id: str) -> Optional[str]:
        chat_id = subgroup_id.split(':', 1)[0]
        # Try Bot API first
        try:
            info = _call('getChat', {'chat_id': chat_id})
            title = info.get('title') or info.get('username')
            if title:
                return title
        except Exception:
            pass

        # Fallback to MTProto lookup
        try:
            tid = int(chat_id)
        except Exception:
            return None
        try:
            title = self._get_title_via_mtproto(tid)
            return title
        except Exception:
            return None

    def get_space_name(self, subgroup_id: str) -> Optional[str]:
        # space name is the same as subgroup chat title for Telegram supergroups/channels
        # attempt Bot API then MTProto
        try:
            return self.get_subgroup_name(subgroup_id)
        except Exception:
            return None

    def _get_title_via_mtproto(self, chat_id: int) -> Optional[str]:
        """Return the chat title/username via Telethon if possible."""
        if not (self.api_id and self.api_hash):
            return None
        try:
            from telethon.sync import TelegramClient as SyncTelegramClient
            sync_ok = True
        except Exception:
            SyncTelegramClient = None
            sync_ok = False

        session = self.mtproto_session
        if sync_ok and SyncTelegramClient is not None:
            try:
                with SyncTelegramClient(session, int(self.api_id), str(self.api_hash)) as client:
                    ent = client.get_entity(chat_id)
                    title = getattr(ent, 'title', None) or getattr(ent, 'username', None)
                    return title
            except Exception:
                pass

        # async fallback
        try:
            import asyncio

            async def _runner():
                from telethon import TelegramClient as AsyncTelegramClient
                client = AsyncTelegramClient(session, int(self.api_id), str(self.api_hash))
                await client.start()
                try:
                    ent = await client.get_entity(chat_id)
                    title = getattr(ent, 'title', None) or getattr(ent, 'username', None)
                    return title
                finally:
                    await client.disconnect()

            try:
                res = _run_coro_sync(_runner())
                return res
            except Exception:
                return None
        except Exception:
            return None

    def get_space_id(self, subgroup_id: str) -> Optional[str]:
        if ':' in subgroup_id:
            return subgroup_id.split(':', 1)[0]
        return subgroup_id


def create_adapter():
    return TelegramAdapter()
