from __future__ import annotations

from dataclasses import dataclass

from telethon import TelegramClient
from telethon.tl.types import Channel, ChannelForbidden

from telecast.collector.session import ensure_authorized
from telecast.config import load_settings
from telecast.locks import TELETHON_LOCK


@dataclass(frozen=True)
class SubscribedChannel:
    id: int
    username: str
    title: str


async def list_subscribed_public_channels(limit: int = 250) -> list[SubscribedChannel]:
    """
    Lists public broadcast channels from the Telethon account dialogs.
    Private channels and groups are skipped.
    """
    settings = load_settings()
    if not settings.telethon_api_id or not settings.telethon_api_hash:
        raise RuntimeError("Telethon API credentials are required")
    if not settings.telethon_session:
        raise RuntimeError("Telethon session is required")

    client = TelegramClient(settings.telethon_session, settings.telethon_api_id, settings.telethon_api_hash)
    out: list[SubscribedChannel] = []
    async with TELETHON_LOCK:
        await client.connect()
        try:
            await ensure_authorized(client, settings)
            async for dialog in client.iter_dialogs(limit=limit):
                entity = getattr(dialog, "entity", None)
                if not entity:
                    continue
                if isinstance(entity, ChannelForbidden):
                    continue
                if not isinstance(entity, Channel):
                    continue
                if getattr(entity, "megagroup", False):
                    continue
                if not getattr(entity, "broadcast", False):
                    continue
                username = (getattr(entity, "username", None) or "").strip()
                if not username:
                    # Private channels without username are not supported in this MVP.
                    continue
                title = str(getattr(entity, "title", "") or username)
                out.append(SubscribedChannel(id=int(entity.id), username=username, title=title))
        finally:
            await client.disconnect()

    out.sort(key=lambda c: c.title.lower())
    return out

