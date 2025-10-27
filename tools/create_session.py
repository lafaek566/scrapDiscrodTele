#!/usr/bin/env python3
"""Interactive helper to create a Telethon MTProto session file.

This script will create a session named `telegram_mtproto_session` by default
or use the name set in the TELETHON_SESSION env var. The resulting file will
be `<session_name>.session` in the current working directory.

Run once on a machine where you can complete the Telethon sign-in flow.
"""
import os
import asyncio
from dotenv import load_dotenv

load_dotenv()

DEFAULT_SESSION = os.getenv('TELETHON_SESSION', 'telegram_mtproto_session')


async def main():
    try:
        from telethon import TelegramClient
        from telethon.errors import SessionPasswordNeededError
    except Exception as e:
        print('Telethon is not installed. Install dependencies: pip install telethon')
        raise

    api_id = os.getenv('TELEGRAM_API_ID')
    api_hash = os.getenv('TELEGRAM_API_HASH')
    session_name = DEFAULT_SESSION

    if not api_id:
        api_id = input('Enter TELEGRAM_API_ID (numeric): ').strip()
    if not api_hash:
        api_hash = input('Enter TELEGRAM_API_HASH: ').strip()

    if not api_id or not api_hash:
        print('API ID and API HASH are required to create an MTProto session.')
        return

    client = TelegramClient(session_name, int(api_id), api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input('Phone (international format, e.g. +6281...): ').strip()
            try:
                await client.send_code_request(phone)
            except Exception:
                # Telethon may also accept start() which wraps this; try fallback
                pass
            code = input('Enter the code you received: ').strip()
            try:
                await client.sign_in(phone=phone, code=code)
            except SessionPasswordNeededError:
                pwd = input('Two-step password requested. Enter your Telegram password: ')
                await client.sign_in(password=pwd)

        print(f"Session saved to: {session_name}.session")
    finally:
        await client.disconnect()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as e:
        print('Failed to create session:', e)
        raise
