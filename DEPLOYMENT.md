# TeleCast Deployment Checklist (Docker Compose)

This is a pragmatic checklist to deploy and operate TeleCast using Docker Compose.

## 1) Prereqs
- Docker + Docker Compose installed on the server.
- A Telegram bot token (`BOT_TOKEN`).
- OpenAI key (`OPENAI_API_KEY`).
- Telethon credentials: `TELETHON_API_ID`, `TELETHON_API_HASH`.

## 2) Files You Must Persist
TeleCast is stateful. Persist `./data/`:
- `./data/telecast.db` (SQLite database)
- `./data/telethon.session` (Telethon auth session)
- `./data/audio/` (audio cache, optional but recommended)
- `./data/logs/` (logs)

If you lose `telethon.session`, you will need to re-auth.

## 3) First-Time Setup
1. Copy env template:
   - Use `.env.example` as a base and create `.env` with real values.
2. Start services:
   - `make up`
3. Authorize Telethon session (required once):
   - `make auth`
   - Follow prompts (phone, code, password if you have 2FA).

## 4) Verify It Works
1. Tail logs:
   - `make logs`
2. In Telegram (your bot chat):
   - `/add` and send a public channel link (or `/channels` to import from your subscriptions)
   - `/sync`
   - `/digest`
3. Health snapshot:
   - `/status` (shows last pipeline run, pending/failed queue, per-source last_seen)

## 5) Routine Ops
- Restart:
  - `make restart`
- View logs:
  - `make logs`
  - Or files: `./data/logs/*.log`
- Force a quick run:
  - `/sync`
- Pull older posts (backfill):
  - `/backfill 7d` or `/backfill 30d`
  - Then `/digest 7d` or `/digest 30d`

## 6) Backups
Back up `./data/` (at least the DB + Telethon session).

Minimal example:
1. `make down`
2. Copy:
   - `./data/telecast.db`
   - `./data/telethon.session`
3. `make up`

## 7) Upgrades / Rollback
Upgrade:
1. Backup `./data/`.
2. Pull code changes (git).
3. `make up` (rebuilds and restarts).
4. Check `make logs` and `/status`.

Rollback:
1. Redeploy previous commit/tag.
2. Keep the same `./data/` directory.

## 8) Common Gotchas
- No inbound ports are required (bot uses long-polling), but outbound access to Telegram + OpenAI must work.
- If you see Telethon authorization errors:
  - Run `make auth` again and verify `./data/telethon.session` is present and writable.
- If digest shows 0 posts:
  - Run `/sync` and then wait for LLM processing (or check `/status` for pending/failed).

