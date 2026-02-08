import asyncio
import logging

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from zoneinfo import ZoneInfo

from telecast.collector.app import collect, collect_backfill
from telecast.config import load_settings
from telecast.db import get_db, init_db
from telecast.digest import build_digest_keyboard, build_digest_text, get_since_iso
from telecast.locks import PIPELINE_LOCK
from telecast.llm.processor import process_pending
from telecast.logging_utils import get_logger, setup_logging
from telecast.storage.repository import (
    create_pipeline_run,
    finish_pipeline_run,
    get_channel_counts_since,
    list_active_users,
)
from telecast.tts.prefetch import prefetch_top_posts_tts


async def send_daily_digests(bot: Bot) -> None:
    mode = "24h"
    since = get_since_iso(mode)
    async with get_db() as db:
        users = await list_active_users(db)
    for user in users:
        logger = get_logger("digest", user_id=user.id, tg_user_id=user.tg_user_id)
        try:
            async with get_db() as db:
                channel_counts = await get_channel_counts_since(db, user.id, since)
            total_posts = sum(item.posts_count for item in channel_counts)
            channels_count = len([item for item in channel_counts if item.posts_count > 0])
            if total_posts == 0:
                await bot.send_message(user.tg_user_id, "Сегодня новых текстовых постов нет.")
                logger.info("digest_empty")
                continue
            text = build_digest_text(total_posts, channels_count, mode)
            await bot.send_message(
                user.tg_user_id,
                text,
                reply_markup=build_digest_keyboard(channel_counts, mode),
            )
            logger.info("digest_sent total_posts=%s", total_posts)
        except Exception as exc:
            logger.error("digest_failed: %s", exc)


async def run_daily_pipeline() -> None:
    logging.info("daily_pipeline_start")
    async with get_db() as db:
        run_id = await create_pipeline_run(db, "daily")
    posts_collected = 0
    llm_stats: dict[str, int] = {"total": 0, "ok": 0, "failed": 0}
    tts_prefetched = 0
    async with PIPELINE_LOCK:
        try:
            posts_collected = await collect()
            llm_stats = await process_pending()
            settings = load_settings()
            if settings.prefetch_tts:
                since = get_since_iso("24h")
                tts_prefetched = await prefetch_top_posts_tts(since)
                logging.info("tts_prefetch_done generated=%s", tts_prefetched)
        except Exception as exc:
            async with get_db() as db:
                await finish_pipeline_run(
                    db,
                    run_id,
                    posts_collected=posts_collected,
                    llm_total=llm_stats.get("total", 0),
                    llm_ok=llm_stats.get("ok", 0),
                    llm_failed=llm_stats.get("failed", 0),
                    tts_prefetched=tts_prefetched,
                    error=str(exc),
                )
            raise
    async with get_db() as db:
        await finish_pipeline_run(
            db,
            run_id,
            posts_collected=posts_collected,
            llm_total=llm_stats.get("total", 0),
            llm_ok=llm_stats.get("ok", 0),
            llm_failed=llm_stats.get("failed", 0),
            tts_prefetched=tts_prefetched,
            error=None,
        )
    if not settings.bot_token:
        logging.warning("BOT_TOKEN missing; skipping digest broadcast")
        return
    bot = Bot(token=settings.bot_token)
    await send_daily_digests(bot)
    await bot.session.close()
    logging.info("daily_pipeline_done")


async def run_interval_pipeline() -> dict[str, int]:
    logging.info("interval_pipeline_start")
    async with get_db() as db:
        run_id = await create_pipeline_run(db, "interval")
    tts_prefetched = 0
    posts_collected = 0
    llm_stats: dict[str, int] = {"total": 0, "ok": 0, "failed": 0}
    async with PIPELINE_LOCK:
        try:
            posts_collected = await collect()
            llm_stats = await process_pending()
            settings = load_settings()
            if settings.prefetch_tts:
                since = get_since_iso("24h")
                tts_prefetched = await prefetch_top_posts_tts(since)
                logging.info("tts_prefetch_done generated=%s", tts_prefetched)
        except Exception as exc:
            async with get_db() as db:
                await finish_pipeline_run(
                    db,
                    run_id,
                    posts_collected=posts_collected,
                    llm_total=llm_stats.get("total", 0),
                    llm_ok=llm_stats.get("ok", 0),
                    llm_failed=llm_stats.get("failed", 0),
                    tts_prefetched=tts_prefetched,
                    error=str(exc),
                )
            raise
    async with get_db() as db:
        await finish_pipeline_run(
            db,
            run_id,
            posts_collected=posts_collected,
            llm_total=llm_stats.get("total", 0),
            llm_ok=llm_stats.get("ok", 0),
            llm_failed=llm_stats.get("failed", 0),
            tts_prefetched=tts_prefetched,
            error=None,
        )
    logging.info("interval_pipeline_done")
    return {
        "posts_collected": int(posts_collected),
        "llm_total": int(llm_stats.get("total", 0)),
        "llm_ok": int(llm_stats.get("ok", 0)),
        "llm_failed": int(llm_stats.get("failed", 0)),
        "tts_prefetched": int(tts_prefetched),
    }


async def run_backfill_pipeline(hours: int) -> dict[str, int]:
    """Backfill old posts within the last `hours` hours and process more LLM items than a normal interval run."""
    settings = load_settings()
    hours = max(int(hours), 1)
    max_hours = 24 * 90
    if hours > max_hours:
        hours = max_hours

    kind = f"backfill_{hours}h"
    logging.info("backfill_pipeline_start hours=%s", hours)
    async with get_db() as db:
        run_id = await create_pipeline_run(db, kind)

    posts_collected = 0
    llm_total = 0
    llm_ok = 0
    llm_failed = 0
    tts_prefetched = 0
    async with PIPELINE_LOCK:
        try:
            posts_collected = await collect_backfill(
                hours=hours,
                per_channel_limit=int(settings.backfill_max_messages_per_channel),
            )

            for _ in range(int(settings.backfill_llm_max_loops)):
                batch = await process_pending(limit=int(settings.backfill_llm_batch))
                llm_total += int(batch.get("total", 0))
                llm_ok += int(batch.get("ok", 0))
                llm_failed += int(batch.get("failed", 0))
                if int(batch.get("total", 0)) == 0:
                    break
        except Exception as exc:
            async with get_db() as db:
                await finish_pipeline_run(
                    db,
                    run_id,
                    posts_collected=posts_collected,
                    llm_total=llm_total,
                    llm_ok=llm_ok,
                    llm_failed=llm_failed,
                    tts_prefetched=tts_prefetched,
                    error=str(exc),
                )
            raise

    async with get_db() as db:
        await finish_pipeline_run(
            db,
            run_id,
            posts_collected=posts_collected,
            llm_total=llm_total,
            llm_ok=llm_ok,
            llm_failed=llm_failed,
            tts_prefetched=tts_prefetched,
            error=None,
        )
    logging.info("backfill_pipeline_done hours=%s collected=%s llm_ok=%s/%s", hours, posts_collected, llm_ok, llm_total)
    return {
        "hours": int(hours),
        "posts_collected": int(posts_collected),
        "llm_total": int(llm_total),
        "llm_ok": int(llm_ok),
        "llm_failed": int(llm_failed),
        "tts_prefetched": int(tts_prefetched),
    }


async def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_dir, "scheduler", settings.log_level)
    await init_db()
    hour, minute = settings.digest_time.split(":")
    timezone = ZoneInfo(settings.timezone)
    scheduler = AsyncIOScheduler(timezone=timezone)
    scheduler.add_job(
        run_daily_pipeline,
        CronTrigger(hour=int(hour), minute=int(minute), timezone=timezone),
        name="daily_pipeline",
    )
    interval_sec = int(settings.collect_interval_sec or 0)
    interval_min = int(settings.collect_interval_min or 0)
    if interval_sec > 0:
        scheduler.add_job(
            run_interval_pipeline,
            IntervalTrigger(seconds=interval_sec),
            name="interval_pipeline",
            max_instances=1,
            coalesce=True,
        )
    elif interval_min > 0:
        scheduler.add_job(
            run_interval_pipeline,
            IntervalTrigger(minutes=interval_min),
            name="interval_pipeline",
            max_instances=1,
            coalesce=True,
        )
    scheduler.start()
    logging.info("scheduler_started %s %s", settings.digest_time, settings.timezone)
    if interval_sec > 0 or interval_min > 0:
        # Run once on startup so the user doesn't have to wait a full interval.
        asyncio.create_task(run_interval_pipeline())
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    asyncio.run(main())
