from flask import Flask, request, jsonify, send_from_directory
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
from typing import List, Dict, Set, Optional

try:
    from adapters.discord import create_adapter as create_discord_adapter
    from adapters.discord import DiscordAdapter
except Exception:
    create_discord_adapter = None
    DiscordAdapter = None
from adapters.discord_mock import DiscordMockAdapter
try:
    # prefer Bot-API adapter if available
    from adapters.telegram import create_adapter as create_telegram_adapter
    from adapters.telegram import TELEGRAM_BOT_TOKEN
except Exception:
    create_telegram_adapter = None
    TELEGRAM_BOT_TOKEN = None
from adapters.telegram_mock import TelegramMockAdapter
from exporters.csv_exporter import write_csv_export
from exporters.html_exporter import write_html_export
from dotenv import load_dotenv
import os
import threading
import asyncio

load_dotenv()
app = Flask(__name__, static_folder='static')

EXPORT_DIR = Path('exported')
EXPORT_DIR.mkdir(exist_ok=True)

def _log_to_file(out_dir: Path, *lines):
    try:
        lf = out_dir / 'export.log'
        with lf.open('a', encoding='utf-8') as f:
            for l in lines:
                f.write(f"{l}\n")
    except Exception:
        pass


def _run_direct_telethon_probe(limit: int = 20):
    """Run a quick Telethon dialog probe in a fresh asyncio event loop.
    Returns a dict with keys: ok(bool), count(int), sample(list of (id,title)), error(str|None)
    """
    try:
        from telethon import TelegramClient
        import asyncio
    except Exception as e:
        return {'ok': False, 'count': 0, 'sample': [], 'error': f'telethon_import_failed: {e}'}

    session = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')
    api_id = os.getenv('TELEGRAM_API_ID')
    api_hash = os.getenv('TELEGRAM_API_HASH')
    if not api_id or not api_hash:
        return {'ok': False, 'count': 0, 'sample': [], 'error': 'missing TELEGRAM_API_ID or TELEGRAM_API_HASH env'}

    async def _probe():
        c = TelegramClient(session, int(api_id), api_hash)
        await c.start()
        out = []
        try:
            async for d in c.iter_dialogs(limit=limit):
                ent = getattr(d, 'entity', None)
                if ent is None:
                    continue
                cid = getattr(ent, 'id', None)
                title = getattr(ent, 'title', None) or getattr(ent, 'username', None) or str(cid)
                out.append((str(cid), title))
                if len(out) >= limit:
                    break
        finally:
            try:
                await c.disconnect()
            except Exception:
                pass
        return out

    # Run the coroutine in a fresh event loop to avoid thread-related "no current event loop" errors
    try:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
        except Exception:
            pass
        res = loop.run_until_complete(_probe())
        try:
            loop.stop()
        except Exception:
            pass
        try:
            asyncio.set_event_loop(None)
        except Exception:
            pass
        return {'ok': True, 'count': len(res), 'sample': res[:5], 'error': None}
    except Exception as e:
        return {'ok': False, 'count': 0, 'sample': [], 'error': str(e)}

def _download_attachment_with_retries(adapter, aid: str, dest_path: Path, out_dir: Path, max_retries: int = 3, backoff: float = 1.0) -> bool:
    """Attempt to download an attachment using adapter.download_attachment (if present).

    Returns True if file exists at dest_path, False otherwise.
    Writes progress to out_dir/export.log when possible.
    """
    # If adapter exposes a download method, prefer it
    for attempt in range(1, max_retries + 1):
        try:
            _log_to_file(out_dir, f"download attempt {attempt} for {aid} -> {dest_path}")
            if hasattr(adapter, 'download_attachment'):
                # adapter.download_attachment should accept (attachment_id, destination_path)
                try:
                    adapter.download_attachment(aid, str(dest_path))
                except TypeError:
                    # some adapters might expect different signature
                    adapter.download_attachment(aid, dest_path)
            else:
                # fallback: adapter may provide a fetch_media method
                if hasattr(adapter, 'fetch_media'):
                    adapter.fetch_media(aid, str(dest_path))

            # Verify file
            if dest_path.exists() and dest_path.stat().st_size > 0:
                _log_to_file(out_dir, f"downloaded {aid} -> {dest_path} (size={dest_path.stat().st_size})")
                return True
        except Exception as e:
            _log_to_file(out_dir, f"download error for {aid} attempt {attempt}: {e}")
        # backoff
        try:
            import time
            time.sleep(backoff * attempt)
        except Exception:
            pass

    # final fallback: write placeholder to avoid missing files
    try:
        dest_path.write_bytes(b'MEDIA MISSING')
        _log_to_file(out_dir, f"wrote placeholder for {aid}")
        return True
    except Exception as e:
        _log_to_file(out_dir, f"failed to write placeholder for {aid}: {e}")
        return False

ADAPTERS = {}
# Server-side adapter that proxies Telegram calls to the running TelethonWorker.
class ServerTelethonAdapter:
    """Adapter that proxies get_spaces/get_messages to the TELETHON_WORKER.

    This makes the server the single source of truth: listing and fetching
    always originate from the server's long-lived Telethon client.
    """
    def __init__(self):
        self.enabled = True

    def get_spaces(self):
        out = []
        try:
            if TELETHON_WORKER is None or not TELETHON_WORKER.is_ready():
                return []
            dlg = TELETHON_WORKER.list_dialogs(limit=500)
            for cid, title in (dlg or []):
                sid = str(cid)
                out.append({'space_id': sid, 'space_name': title, 'subgroups': [{'id': sid, 'name': title}]})
        except Exception:
            return []
        return out

    def get_messages(self, subgroup_id, start=None, end=None, force_mtproto=False):
        try:
            if TELETHON_WORKER is None or not TELETHON_WORKER.is_ready():
                return []
            # convert naive start/end to UTC-aware datetimes expected by worker
            from datetime import timezone
            start_dt = None
            end_dt = None
            try:
                if start is not None:
                    start_dt = start
                if end is not None:
                    end_dt = end
            except Exception:
                start_dt = start
                end_dt = end
            res = TELETHON_WORKER.fetch_messages(subgroup_id, start_dt=start_dt, end_dt=end_dt, limit=None)
            return res or []
        except Exception:
            return []

    def get_subgroup_name(self, subgroup_id):
        try:
            # try cached spaces first
            cache_path = EXPORT_DIR / 'spaces_cache_telegram.json'
            if cache_path.exists():
                try:
                    cached = json.loads(cache_path.read_text())
                    for s in (cached or []):
                        for sg in s.get('subgroups', []):
                            if str(sg.get('id')) == str(subgroup_id):
                                return sg.get('name')
                except Exception:
                    pass
            # fallback to listing
            spaces = self.get_spaces()
            for s in (spaces or []):
                for sg in s.get('subgroups', []):
                    if str(sg.get('id')) == str(subgroup_id):
                        return sg.get('name')
        except Exception:
            pass
        return ''

    def get_space_name(self, subgroup_id):
        # same as subgroup name here
        return self.get_subgroup_name(subgroup_id)

    def get_space_id(self, subgroup_id):
        try:
            return str(subgroup_id).split(':',1)[0]
        except Exception:
            return str(subgroup_id)

# Ensure server uses a dedicated Telethon session copy to avoid sqlite locking
def _ensure_server_telethon_session_copy():
    """If a Telethon session file exists, make a server-specific copy and
    set TELETHON_SESSION env to the copy name. This reduces 'database is locked'
    errors when other CLI tools also access the same session file.
    """
    try:
        orig = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')
        orig_file = Path(f"{orig}.session")
        # If there's already an explicit server session env, respect it
        server_session = os.getenv('TELETHON_SERVER_SESSION')
        if server_session:
            # set TELETHON_SESSION to server_session if present
            os.environ['TELETHON_SESSION'] = server_session
            return

        if orig_file.exists():
            # create a server-specific copy using pid/timestamp to avoid
            # accidental reuse of an existing server copy name. This prevents
            # repeated '_server_server' copies when the function runs multiple
            # times in the same process.
            try:
                pid = os.getpid()
            except Exception:
                pid = 0
            ts = int(datetime.utcnow().timestamp())
            server_name = f"{orig}_server_{pid}_{ts}"
            server_file = Path(f"{server_name}.session")
            # only copy if destination not present to avoid noisy writes
            if not server_file.exists():
                try:
                    shutil.copy2(str(orig_file), str(server_file))
                except Exception:
                    # best-effort; ignore failures
                    pass
            # set TELETHON_SESSION env var to point to the server copy (name without .session)
            os.environ['TELETHON_SESSION'] = server_name
    except Exception:
        pass

# make the server session copy early so adapters created below will pick it up
_ensure_server_telethon_session_copy()

# Lightweight Telethon worker: runs a single TelegramClient in a dedicated thread
# and exposes a fetch_messages method using run_coroutine_threadsafe. This
# avoids creating multiple concurrent Telethon clients against the same
# sqlite session file which triggers 'database is locked'.
TELETHON_WORKER = None

class TelethonWorker:
    def __init__(self, session_name=None, api_id=None, api_hash=None):
        # store the original desired session name; the worker will make its
        # own exclusive copy to avoid sqlite locking with other processes.
        self._base_session = session_name or os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')
        self.session = None
        self.api_id = int(api_id) if api_id else (int(os.getenv('TELEGRAM_API_ID')) if os.getenv('TELEGRAM_API_ID') else None)
        self.api_hash = api_hash or os.getenv('TELEGRAM_API_HASH')
        self.thread = None
        self.loop = None
        self.client = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._startup_lock = threading.Lock()

    def start(self):
        # prevent concurrent starts
        with self._startup_lock:
            if self.thread and self.thread.is_alive() and self.is_ready():
                return
            # clear previous stop flag
            self._stop.clear()
            # create a unique session copy for this worker invocation
            try:
                orig = self._base_session
                orig_file = Path(f"{orig}.session")
                if orig_file.exists():
                    pid = os.getpid()
                    ts = int(datetime.utcnow().timestamp())
                    worker_name = f"{orig}_worker_{pid}_{ts}"
                    worker_file = Path(f"{worker_name}.session")
                    try:
                        shutil.copy2(str(orig_file), str(worker_file))
                        self.session = worker_name
                    except Exception:
                        # fallback to base session name
                        self.session = orig
                else:
                    self.session = orig
            except Exception:
                self.session = self._base_session

            self.thread = threading.Thread(target=self._run_loop, daemon=True)
            self.thread.start()
            # wait for readiness (longer timeout helps with slow networks)
            self._ready.wait(timeout=20)

    def _run_loop(self):
        try:
            import telethon
            from telethon import TelegramClient
        except Exception:
            return
        try:
            # keep attempting to (re)start the client until stop requested
            while not self._stop.is_set():
                try:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    self.loop = loop

                    async def _startup():
                        try:
                            # use self.session which should be set by start()
                            sess = self.session or self._base_session
                            c = TelegramClient(sess, int(self.api_id), self.api_hash)
                            await c.start()
                            self.client = c
                            self._ready.set()
                            # remain alive until stop requested
                            while not self._stop.is_set():
                                await asyncio.sleep(1)
                            try:
                                await c.disconnect()
                            except Exception:
                                pass
                        except Exception as e:
                            # log and allow outer loop to attempt restart
                            try:
                                _log_to_file(EXPORT_DIR, f"telethon_worker_startup_error: {e}")
                            except Exception:
                                pass
                            # ensure client not left in half-state
                            try:
                                if self.client:
                                    await self.client.disconnect()
                            except Exception:
                                pass

                    loop.run_until_complete(_startup())
                except Exception as e:
                    try:
                        _log_to_file(EXPORT_DIR, f"telethon_worker_loop_error: {e}")
                    except Exception:
                        pass
                finally:
                    try:
                        asyncio.set_event_loop(None)
                    except Exception:
                        pass
                # if we get here and stop not requested, attempt a brief backoff then retry
                if not self._stop.is_set():
                    try:
                        import time
                        time.sleep(2)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            try:
                asyncio.set_event_loop(None)
            except Exception:
                pass

    def is_ready(self):
        return self._ready.is_set() and self.client is not None

    def stop(self):
        try:
            self._stop.set()
            if self.loop:
                try:
                    # wake up loop to let it exit
                    asyncio.run_coroutine_threadsafe(asyncio.sleep(0), self.loop)
                except Exception:
                    pass
        except Exception:
            pass
        # clear ready flag and release client/session if possible
        try:
            self._ready.clear()
        except Exception:
            pass
        try:
            if self.client:
                try:
                    # schedule disconnect
                    if self.loop:
                        asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop)
                except Exception:
                    pass
        except Exception:
            pass

    def fetch_messages(self, subgroup_id, start_dt=None, end_dt=None, limit=None, topic_id=None, timeout=30):
        """Fetch messages using the running client's loop. Returns a list of raw dicts or [] on failure."""
        # If worker isn't ready, attempt to start and wait briefly for readiness
        if not self.is_ready():
            try:
                self.start()
                # wait a little for readiness
                self._ready.wait(timeout=10)
            except Exception:
                pass
            if not self.is_ready():
                try:
                    _log_to_file(EXPORT_DIR, f"telethon_worker_not_ready_for_fetch subgroup={subgroup_id}")
                except Exception:
                    pass
                return []
        try:
            fut = asyncio.run_coroutine_threadsafe(self._async_fetch(subgroup_id, start_dt, end_dt, limit, topic_id), self.loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            try:
                _log_to_file(EXPORT_DIR, f"telethon_worker_fetch_exception: {e}")
            except Exception:
                pass
            return []

    def list_dialogs(self, limit=200, timeout=30):
        """Return a list of (id, title) tuples by listing dialogs via the running client."""
        # ensure worker running
        if not self.is_ready():
            try:
                self.start()
                self._ready.wait(timeout=10)
            except Exception:
                pass
            if not self.is_ready():
                return []
        try:
            fut = asyncio.run_coroutine_threadsafe(self._async_list(limit), self.loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            try:
                _log_to_file(EXPORT_DIR, f"telethon_worker_list_exception: {e}")
            except Exception:
                pass
            return []

    async def _async_list(self, limit=200):
        out = []
        try:
            client = self.client
            if client is None:
                return out
            async for d in client.iter_dialogs(limit=limit):
                ent = getattr(d, 'entity', None)
                if ent is None:
                    continue
                cid = getattr(ent, 'id', None)
                title = getattr(ent, 'title', None) or getattr(ent, 'username', None) or str(cid)
                out.append((str(cid), title))
        except Exception as e:
            try:
                _log_to_file(EXPORT_DIR, f"telethon_worker_async_list_err: {e}")
            except Exception:
                pass
        return out

    async def _async_fetch(self, subgroup_id, start_dt, end_dt, limit, topic_id):
        out = []
        try:
            client = self.client
            if client is None:
                return out
            chat_part = subgroup_id
            t_id = topic_id
            if ':' in subgroup_id:
                chat_part, t_id = subgroup_id.split(':', 1)
            try:
                chat_id = int(chat_part)
            except Exception:
                chat_id = chat_part
            kwargs = {}
            if t_id is not None:
                try:
                    kwargs['message_thread_id'] = int(t_id)
                except Exception:
                    pass
            lim = limit
            try:
                if os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT'):
                    lim = int(os.getenv('TELEGRAM_MTPROTO_TEST_LIMIT'))
            except Exception:
                pass
            async for m in client.iter_messages(chat_id, limit=lim, **kwargs):
                if m is None:
                    continue
                msg_date = getattr(m, 'date', None)
                if msg_date is None:
                    continue
                try:
                    if end_dt and msg_date > end_dt:
                        continue
                    if start_dt and msg_date < start_dt:
                        continue
                except Exception:
                    pass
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
                    chat_entity = await client.get_entity(chat_part)
                    chat_username = getattr(chat_entity, 'username', None)
                    if chat_username:
                        raw['message_link'] = f"https://t.me/{chat_username}/{m.id}"
                    else:
                        try:
                            if str(chat_part).startswith('-100'):
                                raw_cid = str(chat_part)[4:]
                                raw['message_link'] = f"https://t.me/c/{raw_cid}/{m.id}"
                        except Exception:
                            raw['message_link'] = ''
                except Exception:
                    raw['message_link'] = ''
                out.append(raw)
        except Exception as e:
            try:
                _log_to_file(EXPORT_DIR, f"telethon_worker_async_fetch_err: {e}")
            except Exception:
                pass
        return out

# Try to start the global worker if Telethon and API creds are present
try:
    import telethon  # noqa: F401
    if os.getenv('TELEGRAM_API_ID') and os.getenv('TELEGRAM_API_HASH'):
        TELETHON_WORKER = TelethonWorker()
        TELETHON_WORKER.start()
        if TELETHON_WORKER.is_ready():
            _log_to_file(EXPORT_DIR, f"telethon_worker_started session={os.getenv('TELETHON_SESSION')}")
        else:
            _log_to_file(EXPORT_DIR, f"telethon_worker_start_failed session={os.getenv('TELETHON_SESSION')}")
except Exception:
    TELETHON_WORKER = None
# Initialize Telegram adapter. If a running TelethonWorker exists use a
# server-side proxy adapter so all listing/fetching come from the server.
if TELETHON_WORKER is not None and TELETHON_WORKER.is_ready():
    ADAPTERS['telegram'] = ServerTelethonAdapter()
else:
    if create_telegram_adapter:
        try:
            inst = create_telegram_adapter()
            # if the real adapter exists but is not enabled (missing creds), fall back to mock
            try:
                if getattr(inst, 'enabled', False) is False:
                    ADAPTERS['telegram'] = TelegramMockAdapter()
                else:
                    ADAPTERS['telegram'] = inst
            except Exception:
                ADAPTERS['telegram'] = inst
        except Exception:
            ADAPTERS['telegram'] = TelegramMockAdapter()
    else:
        ADAPTERS['telegram'] = TelegramMockAdapter()
if create_discord_adapter:
    try:
        inst = create_discord_adapter()
        # some adapters may have an `enabled` flag; if disabled, fall back to mock
        try:
            if getattr(inst, 'enabled', False) is False:
                ADAPTERS['discord'] = DiscordMockAdapter()
            else:
                ADAPTERS['discord'] = inst
        except Exception:
            ADAPTERS['discord'] = inst
    except Exception:
        ADAPTERS['discord'] = DiscordMockAdapter()
else:
    ADAPTERS['discord'] = DiscordMockAdapter()


def parse_datetime_local(dt_str):
    # Accept ISO-like input, fallback to naive parse
    from dateutil.parser import parse
    from zoneinfo import ZoneInfo

    dt = parse(dt_str)
    # convert to Asia/Jakarta
    tz = ZoneInfo('Asia/Jakarta')
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo('UTC'))
    return dt.astimezone(tz).replace(tzinfo=None)


def normalize_message(raw):
    # Minimal normalization rules per spec
    # raw expected to contain fields from mock adapter
    msg = {}
    msg['message_id'] = str(raw.get('message_id'))
    # timestamps to Asia/Jakarta YYYY-MM-DD HH:MM:SS
    ts = raw.get('timestamp')
    if isinstance(ts, (int, float)):
        dt = datetime.utcfromtimestamp(ts)
    else:
        try:
            from dateutil.parser import parse
            dt = parse(ts)
        except Exception:
            dt = datetime.utcnow()
    # convert to Asia/Jakarta
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo('Asia/Jakarta'))
    except Exception:
        # fallback: no tz conversion
        pass
    msg['message_timestamp'] = dt.strftime('%Y-%m-%d %H:%M:%S')
    # received_at alias for client spec
    msg['received_at'] = msg['message_timestamp']

    author = raw.get('author', {})
    msg['author_id'] = str(author.get('id', ''))
    username = author.get('username')
    msg['author_username'] = username if username else ''
    display = author.get('display_name') or author.get('name') or f"Unknown ({msg['author_id']})"
    msg['author_display'] = display

    text = raw.get('content', '') or ''
    # normalize newlines and strip
    text = '\n'.join(line.rstrip() for line in text.splitlines())
    msg['content_text'] = text
    msg['content_html'] = ''
    msg['is_deleted'] = raw.get('is_deleted', False)
    reply = raw.get('reply_to_message_id')
    msg['reply_to_message_id'] = str(reply) if reply else ''
    # Normalize attachments: adapters may provide attachments as list of dicts or list of ids/strings
    attachments = raw.get('attachments', []) or []
    attachment_ids = []
    for a in attachments:
        if a is None:
            continue
        if isinstance(a, dict):
            aid = a.get('id') or a.get('file_id') or a.get('attachment_id') or a.get('name')
            if aid is None:
                # try filename as fallback
                aid = a.get('filename') or a.get('file_name')
            if aid is None:
                continue
            attachment_ids.append(str(aid))
        else:
            # assume it's a raw id or filename
            attachment_ids.append(str(a))
    # dedupe while preserving order
    seen = set()
    deduped = []
    for x in attachment_ids:
        if x not in seen:
            seen.add(x)
            deduped.append(x)
    msg['attachment_ids'] = deduped
    msg['attachment_count'] = len(deduped)
    # placeholder message_link (platform-specific adapters should populate real links)
    msg['message_link'] = raw.get('message_link', '')
    msg['_raw'] = raw
    return msg


def map_threads(messages):
    # build index and children arrays
    by_id = {m['message_id']: dict(m, children=[]) for m in messages}
    for m in messages:
        pid = m.get('reply_to_message_id')
        if pid and pid in by_id:
            by_id[pid]['children'].append(m['message_id'])
    return list(by_id.values())


def validate_export_consistency(export_meta: dict, messages: List[dict], media_index: dict) -> dict:
    """Run sanity checks on the export data and return a validation_status dict.

    Checks performed:
    - All attachment IDs referenced by messages exist in media_index.
    - All media_index keys are referenced by at least one message (detect orphans).
    - topic_or_subgroup_name is present and non-empty in export_meta.

    Returns:
        { 'ok': bool, 'errors': [str, ...] }
    """
    errors: List[str] = []

    # Collect referenced attachment ids from messages
    referenced_ids: Set[str] = set()
    for m in messages:
        a_ids = m.get("attachment_ids") or []
        for aid in a_ids:
            if isinstance(aid, (int, float)):
                aid = str(int(aid))
            if aid is None:
                continue
            referenced_ids.add(str(aid))

    # Check that each referenced id exists in media_index
    for rid in sorted(referenced_ids):
        if rid not in media_index:
            errors.append(f"attachment referenced in messages but missing from media_index: {rid}")

    # Check for orphaned media_index entries (not referenced by any message)
    orphaned = [mid for mid in sorted(media_index.keys()) if mid not in referenced_ids]
    if orphaned:
        # not fatal but warn
        errors.append(f"orphaned media_index entries not referenced by messages: {', '.join(orphaned)}")

    # Check topic_or_subgroup_name presence when a subgroup_id was provided
    sub_id = export_meta.get("sub_group_id")
    name = export_meta.get("topic_or_subgroup_name")
    if sub_id and (not name or str(name).strip() == ""):
        errors.append("missing or empty topic_or_subgroup_name in export_meta while sub_group_id was provided")

    ok = len(errors) == 0
    return {"ok": ok, "errors": errors}


@app.route('/')
def index():
    return app.send_static_file('index.html')


@app.route('/api/spaces')
def get_spaces():
    # return combined adapter spaces
    force_mtproto = False
    try:
        force_mtproto = str(request.args.get('force_mtproto', '')).lower() in ('1', 'true', 'yes', 'on')
    except Exception:
        force_mtproto = False

    result = {}
    for name, adapter in ADAPTERS.items():
        try:
            # Prefer a previously-cached MTProto dialog list for Telegram so
            # the UI doesn't flip back to the built-in demo/mock on reloads.
            # If the caller explicitly requested a forced MTProto scan
            # (force_mtproto=True) we'll still attempt a live probe below.
            spaces = []
            if name == 'telegram' and not force_mtproto:
                # If we have a running server-side TelethonWorker, prefer its
                # authoritative dialog list so the UI always shows live
                # server-side data. This prevents the UI flipping back to mock
                # when local probes fail.
                try:
                    if TELETHON_WORKER is not None and TELETHON_WORKER.is_ready():
                        dlg = TELETHON_WORKER.list_dialogs(limit=500)
                        if dlg:
                            # map to adapter expected structure
                            spaces = []
                            for cid, title in dlg:
                                sid = str(cid)
                                spaces.append({'space_id': sid, 'space_name': title, 'subgroups': [{'id': sid, 'name': title}]})
                            # persist cache so UI reloads stay consistent
                            try:
                                cache_path = EXPORT_DIR / 'spaces_cache_telegram.json'
                                cache_path.write_text(json.dumps(spaces, ensure_ascii=False))
                            except Exception:
                                pass
                            result[name] = spaces
                            continue
                except Exception:
                    # fall back to existing cache/adapter behavior on error
                    pass
                cache_path = EXPORT_DIR / 'spaces_cache_telegram.json'
                if cache_path.exists():
                    try:
                        cached = json.loads(cache_path.read_text())
                        if cached:
                            spaces = cached
                    except Exception:
                        # fall through to adapter.get_spaces() below
                        spaces = []
            # if we didn't take the cache (or it was empty), ask the adapter
            if not spaces:
                spaces = adapter.get_spaces()
            # if adapter returned nothing, optionally force MTProto probe then
            # fall back to mock adapter for UI friendliness
            if not spaces:
                if name == 'telegram':
                    # If caller requested a forced MTProto probe, try direct Telethon
                    # enumeration now (ignoring adapter.get_spaces result). This
                    # lets the UI trigger a live scan of all dialogs.
                    if force_mtproto:
                        try:
                            from telethon import TelegramClient as _ProbeClient
                            import asyncio

                            session = getattr(adapter, 'mtproto_session', os.getenv('TELETHON_SESSION', 'telegram_mtproto_session'))
                            api_id = int(os.getenv('TELEGRAM_API_ID'))
                            api_hash = os.getenv('TELEGRAM_API_HASH')

                            async def _probe_list(limit=500):
                                c = _ProbeClient(session, api_id, api_hash)
                                await c.start()
                                out = []
                                try:
                                    async for d in c.iter_dialogs(limit=limit):
                                        ent = getattr(d, 'entity', None)
                                        if ent is None:
                                            continue
                                        cid = getattr(ent, 'id', None)
                                        if cid is None:
                                            continue
                                        title = getattr(ent, 'title', None) or getattr(ent, 'username', None) or str(cid)
                                        sid = str(cid)
                                        out.append({'space_id': sid, 'space_name': title, 'subgroups': [{'id': sid, 'name': title}]})
                                finally:
                                    await c.disconnect()
                                return out

                            try:
                                probe_res = asyncio.run(_probe_list(500))
                                if probe_res:
                                    spaces = probe_res
                            except Exception:
                                spaces = []
                        except Exception:
                            spaces = []
                    # If we got live spaces, persist a cache so transient
                    # failures or locks won't make the UI fall back to the
                    # built-in mock. Cache path is 'exported/spaces_cache_telegram.json'.
                    try:
                        cache_path = EXPORT_DIR / 'spaces_cache_telegram.json'
                        if spaces:
                            try:
                                cache_path.write_text(json.dumps(spaces, ensure_ascii=False))
                            except Exception:
                                pass
                        else:
                            # read cache if present
                            if cache_path.exists():
                                try:
                                    cached = json.loads(cache_path.read_text())
                                    if cached:
                                        spaces = cached
                                except Exception:
                                    spaces = spaces
                    except Exception:
                        pass
                    if not spaces:
                        spaces = TelegramMockAdapter().get_spaces()
                if name == 'discord':
                    try:
                        spaces = DiscordMockAdapter().get_spaces()
                    except Exception:
                        spaces = []
            result[name] = spaces
        except Exception:
            result[name] = []
    return jsonify(result)


def _adapter_status(adapter):
    # return a serializable status for debugging
    try:
        enabled = getattr(adapter, 'enabled', True)
    except Exception:
        enabled = True
    try:
        spaces = adapter.get_spaces() if hasattr(adapter, 'get_spaces') else []
        spaces_count = len(spaces or [])
    except Exception:
        spaces_count = 0
        spaces = []
    info = {
        'class': adapter.__class__.__name__,
        'enabled': enabled,
        'spaces_count': spaces_count,
        'spaces_sample': spaces[:3] if isinstance(spaces, list) else [],
    }

    # Add platform-specific diagnostic hints (presence of env vars, session files, etc.)
    try:
        cls = adapter.__class__.__name__.lower()
        # Telegram-related diagnostics
        if 'telegram' in cls:
            t_api_id = bool(os.getenv('TELEGRAM_API_ID'))
            t_api_hash = bool(os.getenv('TELEGRAM_API_HASH'))
            t_bot = bool(os.getenv('TELEGRAM_BOT_TOKEN'))
            t_chat_ids = bool(os.getenv('TELEGRAM_CHAT_IDS'))
            session = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')
            session_path = Path(f"{session}.session")
            session_exists = session_path.exists()
            # Check Telethon importability in the running process to help
            # diagnose cases where the server is running in a different
            # environment than the one used to create the Telethon session.
            try:
                import telethon
                telethon_available = True
                try:
                    telethon_version = getattr(telethon, '__version__', None) or str(telethon.__version__)
                except Exception:
                    telethon_version = None
                telethon_import_error = None
            except Exception as ti_err:
                telethon_available = False
                telethon_version = None
                telethon_import_error = str(ti_err)
            info['diagnostic'] = {
                'has_api_id': t_api_id,
                'has_api_hash': t_api_hash,
                'has_bot_token': t_bot,
                'has_chat_ids_env': t_chat_ids,
                'telethon_session_name': session,
                'telethon_session_exists': session_exists,
                'telethon_available': telethon_available,
                'telethon_version': telethon_version,
                'telethon_import_error': telethon_import_error,
            }
            # Try a small MTProto probe in-process to see if listing dialogs works
            try:
                probe = []
                try:
                    probe = adapter._list_via_mtproto(limit=20)
                except Exception as probe_err:
                    probe = []
                    info['diagnostic']['mtproto_probe_error'] = str(probe_err)
                info['diagnostic']['mtproto_probe_count'] = len(probe or [])
            except Exception:
                # swallow to avoid breaking diagnostics endpoint
                pass
            # Also try a direct Telethon async probe in-process to rule out
            # adapter-level issues. This uses the same session name and API
            # credentials and will attempt to iterate a few dialogs.
            try:
                try:
                    from telethon import TelegramClient as _ProbeClient
                    import asyncio

                    async def _probe():
                        c = _ProbeClient(session, int(os.getenv('TELEGRAM_API_ID')), os.getenv('TELEGRAM_API_HASH'))
                        await c.start()
                        cnt = 0
                        try:
                            async for d in c.iter_dialogs(limit=20):
                                cnt += 1
                        finally:
                            await c.disconnect()
                        return cnt

                    # run probe
                    try:
                        probe_cnt = asyncio.run(_probe())
                        info['diagnostic']['telethon_direct_probe_count'] = int(probe_cnt)
                    except Exception as direct_err:
                        info['diagnostic']['telethon_direct_probe_error'] = str(direct_err)
                except Exception as imp_err:
                    info['diagnostic']['telethon_direct_probe_error'] = str(imp_err)
                # surface TelethonWorker status if present
                try:
                    info['diagnostic']['telethon_worker_present'] = TELETHON_WORKER is not None
                    info['diagnostic']['telethon_worker_ready'] = getattr(TELETHON_WORKER, 'is_ready', lambda: False)() if TELETHON_WORKER is not None else False
                    info['diagnostic']['telethon_worker_session'] = os.getenv('TELETHON_SESSION')
                except Exception:
                    pass
            except Exception:
                pass
        # Discord-related diagnostics
        elif 'discord' in cls:
            d_token = bool(os.getenv('DISCORD_BOT_TOKEN'))
            d_guilds = bool(os.getenv('DISCORD_GUILD_IDS'))
            info['diagnostic'] = {
                'has_bot_token': d_token,
                'has_guilds_env': d_guilds,
            }
    except Exception:
        # don't let diagnostic gathering break the endpoint
        pass

    # If adapter exposes an init_error attribute, surface it
    try:
        init_err = getattr(adapter, 'init_error', None)
        if init_err:
            info['init_error'] = str(init_err)
    except Exception:
        pass

    return info


@app.route('/api/telethon_worker')
def api_telethon_worker_status():
    try:
        if TELETHON_WORKER is None:
            return jsonify({'ok': True, 'present': False, 'ready': False})
        thread_alive = False
        try:
            thread_alive = TELETHON_WORKER.thread.is_alive() if getattr(TELETHON_WORKER, 'thread', None) is not None else False
        except Exception:
            thread_alive = False
        return jsonify({'ok': True, 'present': True, 'ready': TELETHON_WORKER.is_ready(), 'thread_alive': thread_alive, 'session': os.getenv('TELETHON_SESSION')})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/telethon_worker/restart', methods=['POST'])
def api_telethon_worker_restart():
    try:
        if TELETHON_WORKER is None:
            return jsonify({'ok': False, 'error': 'no_worker'}), 400
        try:
            TELETHON_WORKER.stop()
        except Exception:
            pass
        try:
            TELETHON_WORKER.start()
        except Exception as e:
            return jsonify({'ok': False, 'error': f'start_failed: {e}'}), 500
        return jsonify({'ok': True, 'ready': TELETHON_WORKER.is_ready(), 'session': os.getenv('TELETHON_SESSION')})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/telethon_worker/fetch')
def api_telethon_worker_fetch():
    """Fetch messages for a subgroup using the running TelethonWorker.
    Query params: subgroup (required), limit (optional)
    Returns JSON: { ok, count, sample, raw_messages, error }
    """
    subgroup = request.args.get('subgroup')
    try:
        limit = int(request.args.get('limit')) if request.args.get('limit') else None
    except Exception:
        limit = None
    if not subgroup:
        return jsonify({'ok': False, 'error': 'missing subgroup param'}), 400
    try:
        if TELETHON_WORKER is None:
            return jsonify({'ok': False, 'error': 'no_telethon_worker'}), 500
        if not TELETHON_WORKER.is_ready():
            return jsonify({'ok': False, 'error': 'telethon_worker_not_ready'}), 500
        # Use the worker to fetch messages (this blocks until result or timeout)
        raw = TELETHON_WORKER.fetch_messages(subgroup, limit=limit)
        try:
            cnt = len(raw or [])
        except Exception:
            cnt = 0
        sample = (raw or [])[:10]
        return jsonify({'ok': True, 'count': cnt, 'sample': sample, 'raw_messages': sample})
    except Exception as e:
        try:
            _log_to_file(EXPORT_DIR, f"telethon_worker_fetch_exception: {e}")
        except Exception:
            pass
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/debug_adapters')
def debug_adapters():
    out = {}
    for name, adapter in ADAPTERS.items():
        try:
            out[name] = _adapter_status(adapter)
        except Exception as e:
            out[name] = {'error': str(e)}
    return jsonify(out)


@app.route('/api/probe_telethon')
def api_probe_telethon():
    """Run a direct Telethon dialog probe (fresh event loop) and return the result.
    Useful for the UI 'Force MTProto' action to get live dialogs without depending
    on adapter internals. Result includes ok/count/sample/error.
    """
    try:
        limit = int(request.args.get('limit', '50'))
    except Exception:
        limit = 50
    res = _run_direct_telethon_probe(limit=limit)
    try:
        _log_to_file(EXPORT_DIR, f"probe_telethon: ok={res.get('ok')} count={res.get('count')} err={res.get('error')}")
    except Exception:
        pass
    return jsonify(res)


@app.route('/api/export', methods=['POST'])
def api_export():
    payload = request.get_json(force=True)
    platform = payload.get('platform')
    subgroup_id = payload.get('subgroup_id')
    start_date = payload.get('start_date')
    end_date = payload.get('end_date')
    formats = payload.get('formats', ['csv'])
    force_mtproto = bool(payload.get('force_mtproto', False))

    # Log echo for verification: explicitly print the force_mtproto flag and request details
    try:
        print(f"[{datetime.utcnow().isoformat()}] EXPORT REQUEST: platform={platform} subgroup={subgroup_id} FullHistory={force_mtproto}")
    except Exception:
        # avoid logging failure breaking API
        pass

    if platform not in ADAPTERS:
        return jsonify({'ok': False, 'error': 'unsupported platform'}), 400

    adapter = ADAPTERS[platform]
    # parse dates (best effort)
    try:
        start = parse_datetime_local(start_date) if start_date else None
        end = parse_datetime_local(end_date) if end_date else None
    except Exception as e:
        return jsonify({'ok': False, 'error': f'date parse error: {e}'}), 400

    # pass force_mtproto flag to adapter; adapter may ignore if not supported
    raw_messages = []
    direct_fetched = False
    try:
        # If we have a running TelethonWorker, prefer using it as the
        # authoritative source for message fetches so the server is the
        # single source of truth for exports. This bypasses local mock
        # adapters and cached session probes.
        if platform == 'telegram' and TELETHON_WORKER is not None and TELETHON_WORKER.is_ready():
            # Normalize start/end to UTC-aware datetimes
            from datetime import timezone
            try:
                from zoneinfo import ZoneInfo
                tz_local = ZoneInfo('Asia/Jakarta')
            except Exception:
                tz_local = None

            start_dt = None
            end_dt = None
            try:
                if start is not None:
                    if getattr(start, 'tzinfo', None) is None and tz_local is not None:
                        start_dt = start.replace(tzinfo=tz_local).astimezone(timezone.utc)
                    elif getattr(start, 'tzinfo', None) is not None:
                        start_dt = start.astimezone(timezone.utc)
                    else:
                        start_dt = start.replace(tzinfo=timezone.utc)
                if end is not None:
                    if getattr(end, 'tzinfo', None) is None and tz_local is not None:
                        end_dt = end.replace(tzinfo=tz_local).astimezone(timezone.utc)
                    elif getattr(end, 'tzinfo', None) is not None:
                        end_dt = end.astimezone(timezone.utc)
                    else:
                        end_dt = end.replace(tzinfo=timezone.utc)
            except Exception:
                start_dt = start
                end_dt = end

            try:
                worker_res = TELETHON_WORKER.fetch_messages(subgroup_id, start_dt=start_dt, end_dt=end_dt, limit=None)
                # Use worker's result (even if empty) as the server's authoritative source
                raw_messages = worker_res or []
                direct_fetched = True
            except Exception:
                raw_messages = []
    except Exception:
        pass

        if not raw_messages:
            try:
                raw_messages = adapter.get_messages(subgroup_id, start, end, force_mtproto)
            except TypeError:
                # adapter does not support force flag; fallback to old signature
                raw_messages = adapter.get_messages(subgroup_id, start, end)
    except Exception as e:
        # record adapter errors to the global export log for easier debugging
        try:
            _log_to_file(EXPORT_DIR, f"adapter.get_messages error for subgroup={subgroup_id}: {e}")
        except Exception:
            pass
        raw_messages = []

    # normalize and map threads
    try:
        messages = [normalize_message(r) for r in raw_messages]
        messages = map_threads(messages)
    except Exception as e:
        try:
            _log_to_file(EXPORT_DIR, f"message normalization error: {e}")
        except Exception:
            pass
        messages = []

    # If adapter returned no raw messages, run a direct Telethon probe (in a fresh event loop)
    # and log the result to help diagnose empty exports (session locks, permission, wrong id, etc.)
    try:
        if not raw_messages:
            probe = _run_direct_telethon_probe(limit=20)
            _log_to_file(EXPORT_DIR, f"auto_telethon_probe_result: ok={probe.get('ok')} count={probe.get('count')} error={probe.get('error')}")
            if probe.get('sample'):
                try:
                    _log_to_file(EXPORT_DIR, f"auto_telethon_probe_sample: {probe.get('sample')}")
                except Exception:
                    pass
    except Exception as e:
        try:
            _log_to_file(EXPORT_DIR, f"auto_telethon_probe_exception: {e}")
        except Exception:
            pass

    export_id = f"export_{int(datetime.utcnow().timestamp())}"
    # prefer subgroup name, fallback to space_name or export_{id}
    subgroup_title = adapter.get_subgroup_name(subgroup_id) or ''
    space_name = adapter.get_space_name(subgroup_id) or ''
    fallback = f"export_{subgroup_id}"
    chosen = subgroup_title or space_name or fallback
    start_s = start.strftime('%Y%m%d_%H%M%S') if start else 'start'
    end_s = end.strftime('%Y%m%d_%H%M%S') if end else 'end'
    base_name = f"{chosen}_{start_s}_{end_s}"
    # sanitize filename: replace problematic chars with underscore
    import re
    safe_base = re.sub(r'[^A-Za-z0-9._\-]', '_', base_name).strip('_')
    out_dir = EXPORT_DIR / safe_base
    out_dir.mkdir(parents=True, exist_ok=True)

    sub_name = subgroup_title or space_name or fallback
    export_meta = {
        'export_id': export_id,
        'platform': platform,
        'space_id': adapter.get_space_id(subgroup_id),
        'space_name': space_name,
        'sub_group_id': subgroup_id,
        'sub_group_name': sub_name,
        'topic_or_subgroup_name': sub_name,
        'start_date': start_date,
        'end_date': end_date,
        'generated_at': datetime.utcnow().isoformat() + 'Z',
        'total_messages': len(messages),
    }

    # If we fetched messages directly via Telethon (while adapter instance is mock),
    # ensure export_meta contains sensible space_id/space_name by using the
    # subgroup_id and cached spaces as fallback.
    try:
        if platform == 'telegram' and direct_fetched:
            # set space_id to the numeric chat id if possible
            try:
                export_meta['space_id'] = str(int(subgroup_id.split(':', 1)[0]))
            except Exception:
                export_meta['space_id'] = str(subgroup_id)
            # try adapter lookup first
            try:
                name = adapter.get_subgroup_name(subgroup_id)
            except Exception:
                name = None
            if not name:
                # try cached spaces
                try:
                    cache_path = EXPORT_DIR / 'spaces_cache_telegram.json'
                    if cache_path.exists():
                        cached = json.loads(cache_path.read_text())
                        for s in (cached or []):
                            if str(s.get('space_id')) == str(export_meta['space_id']):
                                export_meta['space_name'] = s.get('space_name') or export_meta.get('space_name')
                                break
                            for sg in s.get('subgroups', []):
                                if str(sg.get('id')) == str(subgroup_id):
                                    export_meta['space_name'] = sg.get('name') or export_meta.get('space_name')
                                    break
                except Exception:
                    pass
            else:
                export_meta['space_name'] = name
            # ensure topic/subgroup name is at least the space_name
            if not export_meta.get('topic_or_subgroup_name') or export_meta.get('topic_or_subgroup_name').startswith('export_'):
                export_meta['topic_or_subgroup_name'] = export_meta.get('space_name') or export_meta.get('sub_group_name')
                export_meta['sub_group_name'] = export_meta['topic_or_subgroup_name']
    except Exception:
        pass

    # Indicate whether the export used live MTProto messages (not mock)
    try:
        used_live = False
        # If we explicitly fetched via the server worker, treat as live
        if direct_fetched:
            used_live = True
        else:
            # If adapter is our server-side Telethon adapter, mark as live
            try:
                if adapter.__class__.__name__ == 'ServerTelethonAdapter':
                    used_live = True
                else:
                    # if adapter is not the mock and returned messages, treat as live
                    if adapter.__class__.__name__ != 'TelegramMockAdapter' and len(raw_messages or []) > 0:
                        used_live = True
            except Exception:
                used_live = False
        export_meta['live_mtproto'] = bool(used_live)
    except Exception:
        export_meta['live_mtproto'] = False

    # Log export summary to exported/export.log for post-mortem debugging
    try:
        _log_to_file(EXPORT_DIR, f"EXPORT: id={export_id} platform={platform} subgroup={subgroup_id} start={start} end={end} force_mtproto={force_mtproto}")
        _log_to_file(EXPORT_DIR, f"adapter={adapter.__class__.__name__} raw_messages={len(raw_messages)} normalized_messages={len(messages)}")
        # if no messages, dump a short sample of raw_messages for diagnosis
        if len(messages) == 0 and raw_messages:
            try:
                sample = repr(raw_messages[:3])
                _log_to_file(EXPORT_DIR, f"raw_messages_sample: {sample}")
            except Exception:
                pass
    except Exception:
        pass
    # Build media index only for attachment IDs actually referenced by messages
    media_index = {}
    media_dir = out_dir / 'media'
    media_dir.mkdir(exist_ok=True)
    referenced_ids = []
    for m in messages:
        for aid in m.get('attachment_ids', []):
            if aid not in referenced_ids:
                referenced_ids.append(aid)

    for aid in referenced_ids:
        mid = str(aid)
        path = media_dir / f"{mid}.bin"
        if not path.exists():
            # attempt to download via adapter with retries; if adapter does not
            # implement download, _download_attachment_with_retries will write a placeholder
            try:
                _download_attachment_with_retries(adapter, mid, path, out_dir)
            except Exception:
                try:
                    path.write_bytes(b'MOCK MEDIA')
                except Exception:
                    pass
        media_index[mid] = {
            'original_name': f'{mid}.bin',
            'downloaded_name': str(path.name),
            'mime_type': 'application/octet-stream',
            'size_bytes': path.stat().st_size,
            'local_path': str(path.relative_to(out_dir)),
        }

    # Sanity-check: ensure every media_index entry is referenced by at least one message
    # (this is defensive; referenced_ids drives media_index so it should hold)
    orphan_keys = [k for k in list(media_index.keys()) if not any(k in (m.get('attachment_ids') or []) for m in messages)]
    for k in orphan_keys:
        # remove orphaned file and index entry
        try:
            p = media_dir / f"{k}.bin"
            if p.exists():
                p.unlink()
        except Exception:
            pass
        media_index.pop(k, None)

    generated_files = []
    if 'csv' in formats:
        csv_path = out_dir / f"{safe_base}.csv"
        write_csv_export(export_meta, messages, csv_path)
        generated_files.append(str(csv_path))
    if 'html' in formats:
        html_path = out_dir / f"{safe_base}.html"
        write_html_export(export_meta, messages, media_index, html_path)
        generated_files.append(str(html_path))

    # create a ZIP archive of the export folder for easy download
    try:
        zip_base = EXPORT_DIR / safe_base
        zip_file = str(zip_base) + '.zip'
        # make_archive will create zip at zip_base.zip
        shutil.make_archive(str(zip_base), 'zip', root_dir=out_dir)
        generated_files.append(str(zip_file))
        download_url = f"/exports/{safe_base}.zip"
    except Exception:
        download_url = None

    manifest = {
        'export_meta': export_meta,
        'files': generated_files,
        'media_index': media_index,
    }
    # Run validation and include validation_status in manifest and response
    try:
        validation_status = validate_export_consistency(export_meta, messages, media_index)
    except Exception as e:
        validation_status = {"ok": False, "errors": [f"validation_failed: {e}"]}

    manifest['validation_status'] = validation_status
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2))

    # return export_meta so UI can echo what the server used (start/end, space names, totals)
    resp = {'ok': True, 'export_id': export_id, 'files': generated_files, 'export_meta': export_meta, 'validation_status': validation_status}
    if download_url:
        resp['download_url'] = download_url
    return jsonify(resp)


@app.route('/exports/<path:fname>')
def serve_export(fname):
    # serve zip files (or any exports) from the EXPORT_DIR
    try:
        # prevent path traversal by resolving the basename only
        safe_name = os.path.basename(fname)
        target = (EXPORT_DIR / safe_name)
        if not target.exists():
            print(f"serve_export: file not found: {target}")
            return jsonify({'ok': False, 'error': 'file not found'}), 404
        # ensure the MIME type is zip when serving .zip
        mimetype = 'application/zip' if safe_name.lower().endswith('.zip') else None
        # send as attachment so browser will save to user's default downloads
        return send_from_directory(str(EXPORT_DIR), safe_name, as_attachment=True, mimetype=mimetype)
    except Exception:
        return jsonify({'ok': False, 'error': 'file not found'}), 404


if __name__ == '__main__':
    # Allow overriding the port and host via environment variables for easier testing
    p = int(os.environ.get('PORT', '5000'))
    h = os.environ.get('HOST', '127.0.0.1')
    app.run(host=h, port=p, debug=True)
