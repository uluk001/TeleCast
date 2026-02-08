import asyncio
import logging

from telethon import TelegramClient

from telecast.config import load_settings


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("Telethon API credentials are required")
    if not settings.telethon_session:
        raise RuntimeError("Telethon session path is required")
    client = TelegramClient(settings.telethon_session, settings.telethon_api_id, settings.telethon_api_hash)
    await client.start()
    await client.disconnect()
    logging.info("Telethon session authorized and saved: %s", settings.telethon_session)


if __name__ == "__main__":
    asyncio.run(main())
