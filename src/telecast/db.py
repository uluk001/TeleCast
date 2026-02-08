import asyncio
import pathlib
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

import aiosqlite

from telecast.config import load_settings

SCHEMA_PATH = pathlib.Path(__file__).with_name("schema.sql")


def _sqlite_path(dsn: str) -> str:
    if dsn.startswith("sqlite:///"):
        return dsn.replace("sqlite:///", "", 1)
    return dsn


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@asynccontextmanager
async def get_db() -> AsyncIterator[aiosqlite.Connection]:
    settings = load_settings()
    db_path = _sqlite_path(settings.db_dsn)
    conn = await aiosqlite.connect(db_path)
    conn.row_factory = aiosqlite.Row
    try:
        yield conn
    finally:
        await conn.close()


async def init_db() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    async with get_db() as db:
        await db.executescript(schema)
        await db.commit()


def init_db_sync() -> None:
    asyncio.run(init_db())
