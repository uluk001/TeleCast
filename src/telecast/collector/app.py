import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient

from telecast.config import load_settings
from telecast.collector.session import ensure_authorized
from telecast.db import get_db, init_db
from telecast.locks import TELETHON_LOCK
from telecast.logging_utils import get_logger, setup_logging
from telecast.storage.repository import (
    get_last_seen_message_id,
    list_all_sources,
    set_last_seen_message_id,
    upsert_post,
)


PROMPT_VERSION = "v1"


def _since_24h() -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=24)


def _since_hours(hours: int) -> datetime:
    hours = max(int(hours), 1)
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _is_text_post(message) -> bool:
    if not getattr(message, "message", None):
        return False
    if getattr(message, "poll", None):
        return False
    if getattr(message, "grouped_id", None) and not message.message:
        return False
    return True


async def collect() -> int:
    settings = load_settings()
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("Telethon API credentials are required")
    if not settings.telethon_session:
        raise RuntimeError("Telethon session is required")

    await init_db()

    since = _since_24h()
    client = TelegramClient(settings.telethon_session, settings.telethon_api_id, settings.telethon_api_hash)
    posts_collected = 0
    async with TELETHON_LOCK:
        await client.connect()
        try:
            if not await client.is_user_authorized():
                logging.warning("telethon_not_authorized: attempting auth")
                await ensure_authorized(client, settings)
            async with get_db() as db:
                sources = await list_all_sources(db)
            for source in sources:
                logger = get_logger("collector", channel_id=source.channel_id, channel_username=source.channel_username)
                try:
                    async with get_db() as db:
                        last_seen_id = await get_last_seen_message_id(db, int(source.channel_id))

                    entity = await client.get_entity(source.channel_username)
                    max_id_seen = int(last_seen_id or 0)
                    channel_collected = 0

                    # First run: backfill last 24h. Next runs: only fetch new messages.
                    if max_id_seen > 0:
                        async for msg in client.iter_messages(entity, min_id=max_id_seen):
                            max_id_seen = max(max_id_seen, int(msg.id))
                            if not _is_text_post(msg):
                                continue
                            async with get_db() as db:
                                inserted = await upsert_post(
                                    db,
                                    channel_id=int(source.channel_id),
                                    channel_username=source.channel_username,
                                    message_id=int(msg.id),
                                    date_iso=msg.date.astimezone(timezone.utc).isoformat(),
                                    raw_text=msg.message,
                                    llm_model=settings.llm_model,
                                    prompt_version=PROMPT_VERSION,
                                )
                            if inserted is not None:
                                posts_collected += 1
                                channel_collected += 1
                    else:
                        async for msg in client.iter_messages(entity):
                            max_id_seen = max(max_id_seen, int(msg.id))
                            if msg.date < since:
                                break
                            if not _is_text_post(msg):
                                continue
                            async with get_db() as db:
                                inserted = await upsert_post(
                                    db,
                                    channel_id=int(source.channel_id),
                                    channel_username=source.channel_username,
                                    message_id=int(msg.id),
                                    date_iso=msg.date.astimezone(timezone.utc).isoformat(),
                                    raw_text=msg.message,
                                    llm_model=settings.llm_model,
                                    prompt_version=PROMPT_VERSION,
                                )
                            if inserted is not None:
                                posts_collected += 1
                                channel_collected += 1

                    if max_id_seen > 0 and max_id_seen != int(last_seen_id or 0):
                        async with get_db() as db:
                            await set_last_seen_message_id(db, int(source.channel_id), max_id_seen)

                    logger.info(
                        "channel_posts_collected=%s last_seen_id=%s",
                        channel_collected,
                        max_id_seen,
                    )
                except Exception as exc:
                    logger.error("collect_failed: %s", exc)
            logging.info("posts_collected=%s", posts_collected)
        finally:
            await client.disconnect()
    return posts_collected


async def collect_backfill(*, hours: int, per_channel_limit: int) -> int:
    """Backfill posts within the last `hours` hours for all enabled sources.

    This scan ignores collector_state (it can insert duplicates; upsert handles it).
    It still updates collector_state to the latest seen message id.
    """
    settings = load_settings()
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("Telethon API credentials are required")
    if not settings.telethon_session:
        raise RuntimeError("Telethon session is required")

    await init_db()

    since = _since_hours(hours)
    limit = max(int(per_channel_limit), 1)
    client = TelegramClient(settings.telethon_session, settings.telethon_api_id, settings.telethon_api_hash)
    posts_collected = 0
    async with TELETHON_LOCK:
        await client.connect()
        try:
            if not await client.is_user_authorized():
                logging.warning("telethon_not_authorized: attempting auth")
                await ensure_authorized(client, settings)
            async with get_db() as db:
                sources = await list_all_sources(db)
            for source in sources:
                logger = get_logger(
                    "collector",
                    channel_id=source.channel_id,
                    channel_username=source.channel_username,
                    mode="backfill",
                    hours=hours,
                )
                try:
                    async with get_db() as db:
                        last_seen_id = await get_last_seen_message_id(db, int(source.channel_id))
                    entity = await client.get_entity(source.channel_username)
                    max_id_seen = int(last_seen_id or 0)
                    channel_collected = 0
                    scanned = 0
                    last_msg_date = None
                    async for msg in client.iter_messages(entity, limit=limit):
                        scanned += 1
                        max_id_seen = max(max_id_seen, int(msg.id))
                        last_msg_date = getattr(msg, "date", None)
                        if msg.date < since:
                            break
                        if not _is_text_post(msg):
                            continue
                        async with get_db() as db:
                            inserted = await upsert_post(
                                db,
                                channel_id=int(source.channel_id),
                                channel_username=source.channel_username,
                                message_id=int(msg.id),
                                date_iso=msg.date.astimezone(timezone.utc).isoformat(),
                                raw_text=msg.message,
                                llm_model=settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                            )
                        if inserted is not None:
                            posts_collected += 1
                            channel_collected += 1

                    if scanned >= limit and last_msg_date and last_msg_date >= since:
                        logger.warning(
                            "backfill_limit_reached scanned=%s limit=%s since=%s",
                            scanned,
                            limit,
                            since.isoformat(),
                        )

                    if max_id_seen > 0 and max_id_seen != int(last_seen_id or 0):
                        async with get_db() as db:
                            await set_last_seen_message_id(db, int(source.channel_id), max_id_seen)

                    logger.info("channel_posts_collected=%s scanned=%s last_seen_id=%s", channel_collected, scanned, max_id_seen)
                except Exception as exc:
                    logger.error("collect_backfill_failed: %s", exc)
            logging.info("posts_collected=%s", posts_collected)
        finally:
            await client.disconnect()
    return posts_collected


async def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_dir, "collector", settings.log_level)
    await collect()


if __name__ == "__main__":
    asyncio.run(main())
