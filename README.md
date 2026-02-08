# TeleCast (MVP scaffold)

Telegram bot that turns channel posts into daily audio digest.

## Defaults (MVP)
- Python 3.11
- SQLite (file-based)
- pip + requirements.txt

## Project layout
- `src/telecast/config.py` - environment config
- `src/telecast/db.py` - SQLite helpers and schema init
- `src/telecast/bot/app.py` - aiogram bot entry
- `src/telecast/collector/app.py` - Telethon collector entry
- `src/telecast/llm/processor.py` - LLM pipeline
- `src/telecast/tts/engine.py` - TTS pipeline
- `src/telecast/scheduler.py` - daily job scheduler

## Setup
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Run (dev)
```bash
PYTHONPATH=src python3.11 -m telecast.app
```

## Docker (recommended)
```bash
make up
make logs
```
Logs are persisted to `./data/logs/*.log` with rotation (2MB x5), one file per service.
If Telethon session is not authorized, run:
```bash
make auth
```

## Backfill (pull older posts)
Collector normally pulls only new messages (and 24h on first run per channel).
To pull older posts, use the bot command:
- `/backfill 7d` or `/backfill 30d`
Then view:
- `/digest 7d` or `/digest 30d`

See `DEPLOYMENT.md` for an ops checklist.

## Run collector (last 24h fetch)
```bash
PYTHONPATH=src python3.11 -m telecast.collector.app
```

## Telethon auth (required once)
```bash
PYTHONPATH=src python3.11 -m telecast.collector.auth
```
If you use Docker, run this once on your host with `TELETHON_SESSION` pointing to `./data/telethon.session`.
For non-interactive auth you can set `TELETHON_PHONE`, `TELETHON_CODE` (or `TELETHON_CODE_FILE`), and optionally `TELETHON_PASSWORD`.

## Run LLM processor (pending posts)
```bash
PYTHONPATH=src python3.11 -m telecast.llm.processor
```

## Run scheduler (daily pipeline)
```bash
PYTHONPATH=src python3.11 -m telecast.scheduler
```
Scheduler runs collector + LLM and broadcasts the daily digest to active users.
It also runs a periodic pipeline (collector + LLM) every `COLLECT_INTERVAL_MIN` minutes (or `COLLECT_INTERVAL_SEC` seconds).

## TTS prefetch (optional)
If you want audio to be prepared ahead of time (cached on disk), set:
- `PREFETCH_TTS=1`
- `AUDIO_CACHE_DIR` (e.g. `/data/audio` in Docker)
Prefetch is capped by `TTS_PREFETCH_PER_CHANNEL` and `TTS_PREFETCH_TOTAL_LIMIT`.

## MVP smoke test
1. Start the app (`make up` or `python -m telecast.app`) and add a public channel via `/add` or by sending a channel link.
2. For faster iteration in dev, set `COLLECT_INTERVAL_SEC=20` (or run `make collector` + `make llm` once).
3. Run `/digest` in bot and switch between `24ч` and `Сегодня` if needed.
4. Click a highlight to play audio (on-demand or prefetch if enabled).

## Acceptance checklist (MVP)
- Add public channel by link works; `/sources` lists sources with delete buttons.
- 08:00 digest shows counts and channel buttons.
- Menu 3 levels works with back navigation.
- Audio returns via Telegram player on highlight click.
- TTS generates on-demand and caches `file_id`.
- Errors in one channel/post do not break others.

## Notes
- All secrets are pulled from environment variables.
- SQLite file path is controlled via `DB_DSN`.
