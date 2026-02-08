import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from zoneinfo import ZoneInfo

from aiogram import Bot

from telecast.bot.app import build_dispatcher, setup_bot_commands
from telecast.config import load_settings
from telecast.db import init_db
from telecast.logging_utils import setup_logging
from telecast.scheduler import run_daily_pipeline, run_interval_pipeline


async def main() -> None:
    settings = load_settings()
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is required")

    setup_logging(settings.log_dir, "app", settings.log_level)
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
    logging.info(
        "app_started digest_time=%s timezone=%s interval_sec=%s interval_min=%s",
        settings.digest_time,
        settings.timezone,
        interval_sec,
        interval_min,
    )
    if interval_sec > 0 or interval_min > 0:
        # First run should happen immediately; otherwise IntervalTrigger waits one full interval.
        asyncio.create_task(run_interval_pipeline())

    bot = Bot(token=settings.bot_token)
    await setup_bot_commands(bot)
    dp = build_dispatcher()
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
