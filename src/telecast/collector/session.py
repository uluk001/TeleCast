from __future__ import annotations

import pathlib
import sys

from telethon import TelegramClient


def _load_code_from_settings(settings) -> str:
    code = (settings.telethon_code or "").strip()
    if code:
        return code

    code_file = (settings.telethon_code_file or "").strip()
    if not code_file:
        return ""

    path = pathlib.Path(code_file)
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


async def try_authorize(client: TelegramClient, settings) -> bool:
    """
    Attempts to authorize an existing TelegramClient session.

    Strategy:
    - If we have a TTY, run the interactive flow (client.start()).
    - Otherwise try a non-interactive flow using TELETHON_PHONE + code/code_file.
    """
    if sys.stdin.isatty():
        await client.start()
        return await client.is_user_authorized()

    phone = (settings.telethon_phone or "").strip()
    if not phone:
        return False

    code = _load_code_from_settings(settings)
    if not code:
        return False

    def _code_callback() -> str:
        return code

    await client.start(
        phone=phone,
        password=(settings.telethon_password or "").strip() or None,
        code_callback=_code_callback,
    )
    return await client.is_user_authorized()


async def ensure_authorized(client: TelegramClient, settings) -> None:
    if await client.is_user_authorized():
        return
    ok = await try_authorize(client, settings)
    if not ok:
        raise RuntimeError(
            "Telethon session is not authorized. "
            "Run create_session.py once (interactive), or set TELETHON_PHONE + "
            "TELETHON_CODE (or TELETHON_CODE_FILE) for non-interactive auth."
        )

