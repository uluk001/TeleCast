from __future__ import annotations

import asyncio
import logging
import os
import pathlib

from telecast.config import load_settings
from telecast.db import get_db, init_db
from telecast.storage.repository import get_post_text, get_tts_cache, list_all_sources, list_top_posts
from telecast.tts.cache import audio_cache_path, ensure_cache_dir
from telecast.tts.engine import synthesize


async def _write_atomic(path: pathlib.Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")

    def _write() -> None:
        tmp.write_bytes(data)
        tmp.replace(path)

    await asyncio.to_thread(_write)


async def prefetch_top_posts_tts(since_iso: str) -> int:
    """
    Pre-generates audio files on disk for the most likely-to-be-played posts.
    This does NOT create Telegram file_id cache (that requires uploading to Telegram).
    """
    settings = load_settings()
    if not settings.prefetch_tts:
        return 0
    if not settings.openai_api_key:
        logging.warning("PREFETCH_TTS enabled, but OPENAI_API_KEY missing; skipping")
        return 0

    await init_db()
    ensure_cache_dir()

    total_limit = max(int(settings.tts_prefetch_total_limit), 0)
    per_channel = max(int(settings.tts_prefetch_per_channel), 0)
    if total_limit <= 0 or per_channel <= 0:
        return 0

    async with get_db() as db:
        sources = await list_all_sources(db)

    generated = 0
    for src in sources:
        if generated >= total_limit:
            break
        async with get_db() as db:
            posts = await list_top_posts(db, int(src.channel_id), since_iso, per_channel)
        for post in posts:
            if generated >= total_limit:
                break
            audio_path = audio_cache_path(post.id)
            if audio_path.exists():
                continue
            async with get_db() as db:
                file_id = await get_tts_cache(
                    db,
                    post_id=post.id,
                    tts_model=settings.tts_model,
                    voice=settings.tts_voice,
                    audio_format=settings.audio_format,
                )
                if file_id:
                    continue
                text = await get_post_text(db, post.id)
            if not text:
                continue
            try:
                audio_bytes = await synthesize(text)
            except Exception:
                logging.exception("tts_prefetch_failed post_id=%s", post.id)
                continue
            await _write_atomic(audio_path, audio_bytes)
            generated += 1
            logging.info("tts_prefetched post_id=%s path=%s", post.id, audio_path)
            await asyncio.sleep(0)
    return generated

