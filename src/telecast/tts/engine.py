import asyncio
import logging
import re

import httpx
from openai import OpenAI

from telecast.config import load_settings


def _synthesize_sync(text: str) -> bytes:
    settings = load_settings()
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required")
    with httpx.Client(trust_env=False) as http_client:
        client = OpenAI(api_key=settings.openai_api_key, http_client=http_client)
        response = client.audio.speech.create(
            model=settings.tts_model,
            voice=settings.tts_voice,
            response_format=settings.audio_format,
            input=text,
        )
        return response.read()


_WS_RE = re.compile(r"\s+")


def prepare_tts_input(text: str) -> str:
    settings = load_settings()
    max_chars = max(int(settings.tts_max_chars), 200)
    cleaned = _WS_RE.sub(" ", (text or "").strip())
    if not cleaned:
        raise ValueError("Empty text for TTS")
    if len(cleaned) <= max_chars:
        return cleaned

    # Prefer cutting at a sentence boundary to avoid awkward truncation.
    head = cleaned[:max_chars]
    for sep in (". ", "! ", "? "):
        cut = head.rfind(sep)
        if cut >= max_chars - 250:
            return head[: cut + len(sep)].strip()
    return head.strip()


async def synthesize(text: str) -> bytes:
    prepared = prepare_tts_input(text)
    return await asyncio.to_thread(_synthesize_sync, prepared)


def synthesize_sync(text: str) -> bytes:
    logging.info("Running sync TTS")
    prepared = prepare_tts_input(text)
    return _synthesize_sync(prepared)
