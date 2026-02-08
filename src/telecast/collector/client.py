from __future__ import annotations

import asyncio
import pathlib
from dataclasses import dataclass

from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.tl.types import Channel, ChannelForbidden

from telecast.config import load_settings
from telecast.collector.session import ensure_authorized
from telecast.locks import TELETHON_LOCK
from telecast.logging_utils import get_logger


@dataclass(frozen=True)
class ChannelInfo:
    id: int
    username: str
    title: str


def _normalize_username(raw: str) -> str:
    value = raw.strip()
    if value.startswith("https://t.me/"):
        value = value.replace("https://t.me/", "", 1)
    if value.startswith("t.me/"):
        value = value.replace("t.me/", "", 1)
    if value.startswith("@"):
        value = value[1:]
    return value.strip()


async def resolve_channel(raw: str) -> ChannelInfo:
    settings = load_settings()
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("Telethon API credentials are required")
    if not settings.telethon_session:
        raise RuntimeError("Telethon session is required")

    username = _normalize_username(raw)
    if not username:
        raise ValueError("Empty channel username")

    logger = get_logger("telethon", session=settings.telethon_session)
    session_path = pathlib.Path(settings.telethon_session)
    logger.info("resolve_channel_start session_exists=%s", session_path.exists())
    client = TelegramClient(settings.telethon_session, settings.telethon_api_id, settings.telethon_api_hash)
    async with TELETHON_LOCK:
        await client.connect()
        try:
            if not await client.is_user_authorized():
                logger.warning("telethon_not_authorized")
                await ensure_authorized(client, settings)
            entity = await client.get_entity(username)
            if isinstance(entity, ChannelForbidden):
                raise ValueError("Channel is private or inaccessible")
            if not isinstance(entity, Channel):
                raise ValueError("Entity is not a channel")
            if getattr(entity, "megagroup", False):
                raise ValueError("Entity is a group, not a channel")
            if not getattr(entity, "broadcast", False):
                raise ValueError("Entity is not a broadcast channel")
            channel_username = entity.username or username
            return ChannelInfo(id=int(entity.id), username=channel_username, title=str(entity.title))
        except RPCError as exc:
            raise ValueError("Channel not found or unavailable") from exc
        finally:
            await client.disconnect()
