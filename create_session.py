import asyncio
import logging

from telethon import TelegramClient

from telecast.config import load_settings
from telecast.logging_utils import setup_logging


async def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_dir, "auth", settings.log_level)
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("TELETHON_API_ID/TELETHON_API_HASH are required")
    if not settings.telethon_session:
        raise RuntimeError("TELETHON_SESSION is required")

    client = TelegramClient(
        settings.telethon_session,
        settings.telethon_api_id,
        settings.telethon_api_hash,
    )
    await client.connect()
    try:
        if await client.is_user_authorized():
            logging.info("Telethon session already authorized: %s", settings.telethon_session)
            return
        logging.info("Starting Telethon auth flow...")
        await client.start()
        logging.info("Telethon session authorized and saved: %s", settings.telethon_session)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
