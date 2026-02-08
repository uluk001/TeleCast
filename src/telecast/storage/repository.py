from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import aiosqlite

from telecast.db import utc_now_iso


@dataclass(frozen=True)
class Source:
    id: int
    channel_username: str
    channel_id: int
    channel_title: str


@dataclass(frozen=True)
class ChannelCount:
    channel_id: int
    channel_title: str
    channel_username: str
    posts_count: int


@dataclass(frozen=True)
class PostItem:
    id: int
    channel_id: int
    highlight: str


@dataclass(frozen=True)
class PendingPost:
    id: int
    raw_text: str
    channel_id: int
    message_id: int


@dataclass(frozen=True)
class ActiveUser:
    id: int
    tg_user_id: int


@dataclass(frozen=True)
class SourceState:
    channel_id: int
    channel_title: str
    channel_username: str
    last_message_id: int | None
    state_updated_at: str | None


@dataclass(frozen=True)
class DigestPost:
    id: int
    channel_id: int
    channel_title: str
    highlight: str
    narrated_text: str
    date_iso: str


@dataclass(frozen=True)
class PipelineRun:
    id: int
    kind: str
    started_at: str
    finished_at: str | None
    posts_collected: int
    llm_total: int
    llm_ok: int
    llm_failed: int
    tts_prefetched: int
    error: str | None


def now_minus_hours(hours: int) -> str:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    return since.isoformat()


async def ensure_user(db: aiosqlite.Connection, tg_user_id: int) -> int:
    cursor = await db.execute(
        "SELECT id FROM users WHERE tg_user_id = ?",
        (tg_user_id,),
    )
    row = await cursor.fetchone()
    if row:
        return int(row["id"])
    cursor = await db.execute(
        "INSERT INTO users (tg_user_id, created_at, is_active) VALUES (?, ?, 1)",
        (tg_user_id, utc_now_iso()),
    )
    await db.commit()
    return int(cursor.lastrowid)


async def list_active_users(db: aiosqlite.Connection) -> list[ActiveUser]:
    cursor = await db.execute(
        "SELECT id, tg_user_id FROM users WHERE is_active = 1",
    )
    rows = await cursor.fetchall()
    return [
        ActiveUser(id=int(row["id"]), tg_user_id=int(row["tg_user_id"])) for row in rows
    ]


async def count_sources(db: aiosqlite.Connection, user_id: int) -> int:
    cursor = await db.execute(
        "SELECT COUNT(*) AS cnt FROM sources WHERE user_id = ? AND is_enabled = 1",
        (user_id,),
    )
    row = await cursor.fetchone()
    return int(row["cnt"]) if row else 0


async def list_sources(db: aiosqlite.Connection, user_id: int) -> list[Source]:
    cursor = await db.execute(
        """
        SELECT id, channel_username, channel_id, channel_title
        FROM sources
        WHERE user_id = ? AND is_enabled = 1
        ORDER BY created_at
        """,
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [
        Source(
            id=int(row["id"]),
            channel_username=str(row["channel_username"]),
            channel_id=int(row["channel_id"]),
            channel_title=str(row["channel_title"]),
        )
        for row in rows
    ]


async def has_enabled_source(db: aiosqlite.Connection, user_id: int, channel_id: int) -> bool:
    cursor = await db.execute(
        "SELECT 1 FROM sources WHERE user_id = ? AND channel_id = ? AND is_enabled = 1 LIMIT 1",
        (user_id, channel_id),
    )
    row = await cursor.fetchone()
    return row is not None


async def list_sources_with_state(db: aiosqlite.Connection, user_id: int) -> list[SourceState]:
    cursor = await db.execute(
        """
        SELECT s.channel_id, s.channel_title, s.channel_username,
               cs.last_message_id, cs.updated_at
        FROM sources s
        LEFT JOIN collector_state cs ON cs.channel_id = s.channel_id
        WHERE s.user_id = ? AND s.is_enabled = 1
        GROUP BY s.channel_id, s.channel_title, s.channel_username
        ORDER BY s.channel_title
        """,
        (user_id,),
    )
    rows = await cursor.fetchall()
    out: list[SourceState] = []
    for row in rows:
        out.append(
            SourceState(
                channel_id=int(row["channel_id"]),
                channel_title=str(row["channel_title"]),
                channel_username=str(row["channel_username"]),
                last_message_id=int(row["last_message_id"]) if row["last_message_id"] is not None else None,
                state_updated_at=str(row["updated_at"]) if row["updated_at"] is not None else None,
            )
        )
    return out


async def list_all_sources(db: aiosqlite.Connection) -> list[Source]:
    cursor = await db.execute(
        """
        SELECT DISTINCT channel_id, channel_username, channel_title, MIN(id) AS id
        FROM sources
        WHERE is_enabled = 1
        GROUP BY channel_id, channel_username, channel_title
        ORDER BY channel_title
        """
    )
    rows = await cursor.fetchall()
    return [
        Source(
            id=int(row["id"]),
            channel_username=str(row["channel_username"]),
            channel_id=int(row["channel_id"]),
            channel_title=str(row["channel_title"]),
        )
        for row in rows
    ]


async def add_source(
    db: aiosqlite.Connection,
    user_id: int,
    channel_username: str,
    channel_id: int,
    channel_title: str,
) -> int:
    cursor = await db.execute(
        """
        INSERT INTO sources (user_id, channel_username, channel_id, channel_title, is_enabled, created_at)
        VALUES (?, ?, ?, ?, 1, ?)
        """,
        (user_id, channel_username, channel_id, channel_title, utc_now_iso()),
    )
    await db.commit()
    return int(cursor.lastrowid)


async def remove_source(db: aiosqlite.Connection, user_id: int, source_id: int) -> None:
    await db.execute(
        "UPDATE sources SET is_enabled = 0 WHERE id = ? AND user_id = ?",
        (source_id, user_id),
    )
    await db.commit()


async def upsert_post(
    db: aiosqlite.Connection,
    channel_id: int,
    channel_username: str,
    message_id: int,
    date_iso: str,
    raw_text: str,
    llm_model: str,
    prompt_version: str,
) -> int | None:
    cursor = await db.execute(
        """
        INSERT OR IGNORE INTO posts (
            channel_id, channel_username, message_id, date, raw_text,
            llm_status, llm_model, prompt_version, created_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)
        """,
        (
            channel_id,
            channel_username,
            message_id,
            date_iso,
            raw_text,
            llm_model,
            prompt_version,
            utc_now_iso(),
        ),
    )
    await db.commit()
    if cursor.lastrowid:
        return int(cursor.lastrowid)
    return None


async def list_pending_posts(
    db: aiosqlite.Connection, limit: int, include_failed: bool = False
) -> list[PendingPost]:
    status_clause = "llm_status = 'pending'"
    if include_failed:
        status_clause = "llm_status IN ('pending', 'failed')"
    cursor = await db.execute(
        f"""
        SELECT id, raw_text, channel_id, message_id
        FROM posts
        WHERE {status_clause}
        ORDER BY date DESC
        LIMIT ?
        """,
        (limit,),
    )
    rows = await cursor.fetchall()
    return [
        PendingPost(
            id=int(row["id"]),
            raw_text=str(row["raw_text"]),
            channel_id=int(row["channel_id"]),
            message_id=int(row["message_id"]),
        )
        for row in rows
    ]


async def update_llm_result(
    db: aiosqlite.Connection,
    post_id: int,
    cleaned_text: str,
    highlight: str,
    narrated_text: str,
    llm_status: str,
    llm_model: str,
    prompt_version: str,
) -> None:
    await db.execute(
        """
        UPDATE posts
        SET cleaned_text = ?,
            highlight = ?,
            narrated_text = ?,
            llm_status = ?,
            llm_model = ?,
            prompt_version = ?
        WHERE id = ?
        """,
        (
            cleaned_text,
            highlight,
            narrated_text,
            llm_status,
            llm_model,
            prompt_version,
            post_id,
        ),
    )
    await db.commit()


async def get_channel_counts_since(
    db: aiosqlite.Connection, user_id: int, since_iso: str
) -> list[ChannelCount]:
    cursor = await db.execute(
        """
        SELECT s.channel_id, s.channel_title, s.channel_username,
               COUNT(DISTINCT p.id) AS posts_count
        FROM sources s
        LEFT JOIN posts p
          ON p.channel_id = s.channel_id
         AND p.date >= ?
         AND p.llm_status = 'ok'
        WHERE s.user_id = ? AND s.is_enabled = 1
        GROUP BY s.channel_id, s.channel_title, s.channel_username
        ORDER BY s.channel_title
        """,
        (since_iso, user_id),
    )
    rows = await cursor.fetchall()
    return [
        ChannelCount(
            channel_id=int(row["channel_id"]),
            channel_title=str(row["channel_title"]),
            channel_username=str(row["channel_username"]),
            posts_count=int(row["posts_count"]),
        )
        for row in rows
    ]


async def list_top_posts(
    db: aiosqlite.Connection, channel_id: int, since_iso: str, limit: int
) -> list[PostItem]:
    cursor = await db.execute(
        """
        SELECT id, channel_id,
               COALESCE(NULLIF(highlight, ''), SUBSTR(COALESCE(cleaned_text, raw_text), 1, 80)) AS label
        FROM posts
        WHERE channel_id = ?
          AND date >= ?
          AND llm_status = 'ok'
        ORDER BY date DESC
        LIMIT ?
        """,
        (channel_id, since_iso, limit),
    )
    rows = await cursor.fetchall()
    return [
        PostItem(
            id=int(row["id"]),
            channel_id=int(row["channel_id"]),
            highlight=str(row["label"]),
        )
        for row in rows
    ]


async def list_recent_posts_for_user(
    db: aiosqlite.Connection,
    user_id: int,
    since_iso: str,
    limit: int,
) -> list[DigestPost]:
    cursor = await db.execute(
        """
        SELECT DISTINCT
            p.id,
            p.channel_id,
            s.channel_title,
            COALESCE(NULLIF(p.highlight, ''), SUBSTR(COALESCE(p.cleaned_text, p.raw_text), 1, 80)) AS highlight,
            COALESCE(NULLIF(p.narrated_text, ''), COALESCE(p.cleaned_text, p.raw_text)) AS narrated_text,
            p.date AS date_iso
        FROM posts p
        JOIN sources s
          ON s.channel_id = p.channel_id
         AND s.user_id = ?
         AND s.is_enabled = 1
        WHERE p.date >= ?
          AND p.llm_status = 'ok'
        ORDER BY p.date DESC
        LIMIT ?
        """,
        (user_id, since_iso, limit),
    )
    rows = await cursor.fetchall()
    out: list[DigestPost] = []
    for row in rows:
        out.append(
            DigestPost(
                id=int(row["id"]),
                channel_id=int(row["channel_id"]),
                channel_title=str(row["channel_title"]),
                highlight=str(row["highlight"]),
                narrated_text=str(row["narrated_text"]),
                date_iso=str(row["date_iso"]),
            )
        )
    return out


async def get_post_text(db: aiosqlite.Connection, post_id: int) -> str | None:
    cursor = await db.execute(
        "SELECT narrated_text, cleaned_text, raw_text FROM posts WHERE id = ?",
        (post_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return None
    for key in ("narrated_text", "cleaned_text", "raw_text"):
        value = row[key]
        if value:
            return str(value)
    return None


async def get_tts_cache(
    db: aiosqlite.Connection,
    post_id: int,
    tts_model: str,
    voice: str,
    audio_format: str,
) -> str | None:
    cursor = await db.execute(
        """
        SELECT telegram_file_id
        FROM tts_cache
        WHERE post_id = ? AND tts_model = ? AND voice = ? AND audio_format = ?
        """,
        (post_id, tts_model, voice, audio_format),
    )
    row = await cursor.fetchone()
    if row:
        return str(row["telegram_file_id"])
    return None


async def save_tts_cache(
    db: aiosqlite.Connection,
    post_id: int,
    tts_model: str,
    voice: str,
    audio_format: str,
    telegram_file_id: str,
) -> None:
    await db.execute(
        """
        INSERT OR REPLACE INTO tts_cache (
            post_id, tts_model, voice, audio_format, telegram_file_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (post_id, tts_model, voice, audio_format, telegram_file_id, utc_now_iso()),
    )
    await db.commit()


async def get_last_seen_message_id(db: aiosqlite.Connection, channel_id: int) -> int:
    cursor = await db.execute(
        "SELECT last_message_id FROM collector_state WHERE channel_id = ?",
        (channel_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return 0
    return int(row["last_message_id"] or 0)


async def set_last_seen_message_id(db: aiosqlite.Connection, channel_id: int, last_message_id: int) -> None:
    await db.execute(
        """
        INSERT OR REPLACE INTO collector_state (channel_id, last_message_id, updated_at)
        VALUES (?, ?, ?)
        """,
        (channel_id, int(last_message_id), utc_now_iso()),
    )
    await db.commit()


async def create_pipeline_run(db: aiosqlite.Connection, kind: str) -> int:
    cursor = await db.execute(
        "INSERT INTO pipeline_runs (kind, started_at) VALUES (?, ?)",
        (kind, utc_now_iso()),
    )
    await db.commit()
    return int(cursor.lastrowid)


async def finish_pipeline_run(
    db: aiosqlite.Connection,
    run_id: int,
    *,
    posts_collected: int,
    llm_total: int,
    llm_ok: int,
    llm_failed: int,
    tts_prefetched: int,
    error: str | None = None,
) -> None:
    await db.execute(
        """
        UPDATE pipeline_runs
        SET finished_at = ?,
            posts_collected = ?,
            llm_total = ?,
            llm_ok = ?,
            llm_failed = ?,
            tts_prefetched = ?,
            error = ?
        WHERE id = ?
        """,
        (
            utc_now_iso(),
            int(posts_collected),
            int(llm_total),
            int(llm_ok),
            int(llm_failed),
            int(tts_prefetched),
            error,
            int(run_id),
        ),
    )
    await db.commit()


async def get_last_pipeline_run(db: aiosqlite.Connection) -> PipelineRun | None:
    cursor = await db.execute(
        """
        SELECT id, kind, started_at, finished_at,
               posts_collected, llm_total, llm_ok, llm_failed, tts_prefetched, error
        FROM pipeline_runs
        ORDER BY id DESC
        LIMIT 1
        """
    )
    row = await cursor.fetchone()
    if not row:
        return None
    return PipelineRun(
        id=int(row["id"]),
        kind=str(row["kind"]),
        started_at=str(row["started_at"]),
        finished_at=str(row["finished_at"]) if row["finished_at"] is not None else None,
        posts_collected=int(row["posts_collected"] or 0),
        llm_total=int(row["llm_total"] or 0),
        llm_ok=int(row["llm_ok"] or 0),
        llm_failed=int(row["llm_failed"] or 0),
        tts_prefetched=int(row["tts_prefetched"] or 0),
        error=str(row["error"]) if row["error"] is not None else None,
    )


async def count_posts_by_status_for_user(
    db: aiosqlite.Connection,
    user_id: int,
    status: str,
    since_iso: str | None = None,
) -> int:
    where_since = ""
    params: list = [user_id, status]
    if since_iso:
        where_since = "AND p.date >= ?"
        params.append(since_iso)
    cursor = await db.execute(
        f"""
        SELECT COUNT(DISTINCT p.id) AS cnt
        FROM posts p
        JOIN sources s
          ON s.channel_id = p.channel_id
         AND s.user_id = ?
         AND s.is_enabled = 1
        WHERE p.llm_status = ?
        {where_since}
        """,
        tuple(params),
    )
    row = await cursor.fetchone()
    return int(row["cnt"] or 0) if row else 0


async def get_digest_audio_cache(
    db: aiosqlite.Connection,
    user_id: int,
    mode: str,
    digest_hash: str,
    tts_model: str,
    voice: str,
    audio_format: str,
) -> str | None:
    cursor = await db.execute(
        """
        SELECT telegram_file_id
        FROM digest_audio_cache
        WHERE user_id = ?
          AND mode = ?
          AND digest_hash = ?
          AND tts_model = ?
          AND voice = ?
          AND audio_format = ?
        LIMIT 1
        """,
        (user_id, mode, digest_hash, tts_model, voice, audio_format),
    )
    row = await cursor.fetchone()
    if not row:
        return None
    return str(row["telegram_file_id"]) if row["telegram_file_id"] else None


async def save_digest_audio_cache(
    db: aiosqlite.Connection,
    user_id: int,
    mode: str,
    digest_hash: str,
    tts_model: str,
    voice: str,
    audio_format: str,
    telegram_file_id: str | None,
) -> None:
    await db.execute(
        """
        INSERT OR REPLACE INTO digest_audio_cache (
            user_id, mode, digest_hash, tts_model, voice, audio_format, telegram_file_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(user_id),
            str(mode),
            str(digest_hash),
            str(tts_model),
            str(voice),
            str(audio_format),
            telegram_file_id,
            utc_now_iso(),
        ),
    )
    await db.commit()
