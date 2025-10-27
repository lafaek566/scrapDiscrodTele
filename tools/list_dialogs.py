#!/usr/bin/env python3
"""List Telegram dialogs using Telethon and explicit .env loading.

Run:
  source .venv/bin/activate    # if you use the repo virtualenv
  python3 tools/list_dialogs.py

This prints ID, title, username, and type for dialogs accessible by your session.
"""
import os
from dotenv import load_dotenv

# Load .env from project root explicitly to avoid find_dotenv issues
load_dotenv(dotenv_path=os.path.join(os.getcwd(), '.env'))

API_ID = os.getenv('TELEGRAM_API_ID')
API_HASH = os.getenv('TELEGRAM_API_HASH')
SESSION = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')

if not API_ID or not API_HASH:
    print('ERROR: TELEGRAM_API_ID or TELEGRAM_API_HASH not found in .env')
    raise SystemExit(1)

try:
    from telethon import TelegramClient
    from telethon.errors import SessionPasswordNeededError
except Exception as e:
    print('ERROR: telethon not installed in this environment. Install with: pip install telethon')
    raise

async def main():
    client = TelegramClient(SESSION, int(API_ID), API_HASH)
    try:
        await client.start()
        print('Connected. Listing dialogs...')
        async for d in client.iter_dialogs(limit=500):
            ent = d.entity
            did = getattr(d, 'id', None)
            title = getattr(d, 'title', None) or getattr(ent, 'title', None) or getattr(ent, 'first_name', None) or getattr(ent, 'username', None) or 'N/A'
            uname = getattr(ent, 'username', None)
            # determine type
            t = 'Private'
            try:
                # supergroups and channels have attributes
                clsname = ent.__class__.__name__.lower()
                if 'channel' in clsname or 'supergroup' in clsname:
                    t = 'Supergroup/Channel'
                elif 'chat' in clsname or 'group' in clsname:
                    t = 'Group'
            except Exception:
                pass
            print(f'{did}\t{title}\t{t}\tusername={uname or "-"}')
    except SessionPasswordNeededError:
        print('Two-step verification required for this account. Re-run tools/create_session.py interactively to complete 2FA.')
    except Exception as e:
        print('Error while listing dialogs:', e)
    finally:
        await client.disconnect()

if __name__ == '__main__':
    import asyncio
    asyncio.run(main())
