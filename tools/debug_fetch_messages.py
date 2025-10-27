# tools/debug_fetch_messages.py
import argparse, asyncio, os, sys
from telethon import TelegramClient, errors

async def run(session, chat_id, limit):
    api_id = int(os.environ.get('TELEGRAM_API_ID') or 0)
    api_hash = os.environ.get('TELEGRAM_API_HASH')
    if not api_id or not api_hash:
        print('Missing TELEGRAM_API_ID or TELEGRAM_API_HASH in environment')
        return False
    client = TelegramClient(session, api_id, api_hash)
    await client.start()
    tried = []
    cand = []
    # try direct as int
    try:
        cid = int(chat_id)
        cand.append(cid)
        # also try -100 prefixed id if not present
        if not str(chat_id).startswith('-'):
            try:
                cand.append(int(f"-100{abs(cid)}"))
            except Exception:
                pass
    except Exception:
        pass
    # add raw string
    cand.append(chat_id)

    seen = set()
    for c in cand:
        if c in seen:
            continue
        seen.add(c)
        try:
            print('Mencoba entity:', c)
            entity = await client.get_entity(c)
            title = getattr(entity, 'title', getattr(entity, 'username', str(entity)))
            print('Ditemukan entity:', title)
            msgs = []
            async for m in client.iter_messages(entity, limit=limit):
                msgs.append(m)
            print('Ditemukan pesan:', len(msgs))
            for i, m in enumerate(msgs[:5]):
                print(i, m.id, getattr(m, 'sender_id', None), (getattr(m, 'text', '') or '')[:120])
            await client.disconnect()
            return True
        except errors.RPCError as e:
            print('RPCError untuk', c, type(e).__name__, e)
        except Exception as e:
            print('Error untuk', c, type(e).__name__, e)
    await client.disconnect()
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--chat', required=True, help='id atau username chat (contoh: 1283100993 or -1001283100993)')
    ap.add_argument('--limit', type=int, default=50)
    ap.add_argument('--session', default=os.environ.get('TELETHON_SESSION','telegram_mtproto_session.session'))
    args = ap.parse_args()
    if not os.environ.get('TELEGRAM_API_ID') or not os.environ.get('TELEGRAM_API_HASH'):
        print('Set TELEGRAM_API_ID and TELEGRAM_API_HASH in env (sama seperti server).')
        sys.exit(2)
    loop = asyncio.get_event_loop()
    ok = loop.run_until_complete(run(args.session, args.chat, args.limit))
    if not ok:
        print('Tidak berhasil membaca pesan dari chat', args.chat)
        sys.exit(3)
    print('Selesai')

if __name__ == '__main__':
    main()
