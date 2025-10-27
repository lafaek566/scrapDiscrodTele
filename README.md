# Export Chat Tool (scaffold)

Minimal scaffold for Export Chat Tool (Flask + static HTML UI) with mock adapters for Telegram and Discord.

Quickstart

1. Create a virtualenv and install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Run the app:

```bash
# from project root (recommended)
python app.py

# or run the backend wrapper
python backend/app.py
```

Open http://localhost:5000 in your browser.

What is included

- `app.py` — Flask app with endpoints `/api/spaces` and `/api/export` (mock).
- `static/index.html` — simple UI to trigger exports.
- `frontend/` — alternative frontend folder (index.html + script.js) that follows deliverables structure.
- `adapters/*_mock.py` — mock adapters returning fixtures.
- `exporters/` — CSV and HTML exporters.
- `exported/` — output folder created at runtime.

Next steps

- Replace mock adapters with real platform adapters.
- Implement attachment downloads, pagination, and rate-limit handling.
- Add unit & integration tests.

## Discord configuration and guild list

Bots cannot always enumerate every guild (server) they are in using the `/users/@me/guilds`
endpoint depending on token type and OAuth scopes. To make the Discord adapter reliable,
set `DISCORD_GUILD_IDS` in your `.env` with either a JSON array or a CSV list of guild IDs
you want the tool to inspect. Examples:

JSON array form (recommended):

```env
DISCORD_GUILD_IDS='["123456789012345678","987654321098765432"]'
```

CSV form (also accepted):

```env
DISCORD_GUILD_IDS=123456789012345678,987654321098765432
```

Why this is needed

- Some bot tokens and OAuth flows cannot return all guild metadata via `/users/@me/guilds`.
- Providing explicit `DISCORD_GUILD_IDS` avoids permission surprises and speeds up the
  discovery step.

Permissions required for the bot

- `View Channels` and `Read Message History` on channels you want to export.
- `Read Message History` is required to fetch older messages and thread contents.

The Discord adapter will also attempt to discover active threads and archived threads (best-effort)
and include them as sub-groups under each guild so thread conversations are exportable.

## MTProto (full-history) — creating a Telethon session

This project supports full-history exports for Telegram using an MTProto client (Telethon).
The Bot API cannot retrieve arbitrary historical messages; use the MTProto path for complete exports.

1. Create a session file (run once on a machine where you can receive Telegram codes):

```bash
# optional: create/activate virtualenv first
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# then run the helper (it will prompt for API ID/HASH and phone/code if not set in .env)
python tools/create_session.py
```

By default the helper creates a session named `telegram_mtproto_session`, which saves a file
named `telegram_mtproto_session.session` in the repository root. The adapter also reads the
`TELETHON_SESSION` environment variable if you prefer a different name.

Security notes

- The session file contains authentication state that allows the script to access your account.
- Keep the session file private and don't commit it to source control. Add it to `.gitignore`.
- If a session is compromised, revoke it by logging out from Telegram sessions on your account.

When you have created the session file and set `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` in `.env`,
you can use the UI checkbox "Use full-history (MTProto)" to force MTProto exports for deep history.
