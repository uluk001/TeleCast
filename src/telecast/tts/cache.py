from __future__ import annotations

import pathlib
import re

from telecast.config import load_settings


_SAFE_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _safe_component(value: str) -> str:
    cleaned = _SAFE_RE.sub("_", value.strip())
    return cleaned[:80] if cleaned else "x"


def audio_cache_path(post_id: int) -> pathlib.Path:
    settings = load_settings()
    base = pathlib.Path(settings.audio_cache_dir)
    model = _safe_component(settings.tts_model)
    voice = _safe_component(settings.tts_voice)
    fmt = _safe_component(settings.audio_format)
    filename = f"post-{int(post_id)}-{model}-{voice}.{fmt}"
    return base / filename


def digest_audio_cache_path(user_id: int, mode: str, digest_hash: str) -> pathlib.Path:
    settings = load_settings()
    base = pathlib.Path(settings.audio_cache_dir) / "digests"
    model = _safe_component(settings.tts_model)
    voice = _safe_component(settings.tts_voice)
    fmt = _safe_component(settings.audio_format)
    mode_safe = _safe_component(mode)
    hash_safe = _safe_component(digest_hash)[:16]
    filename = f"digest-u{int(user_id)}-{mode_safe}-{hash_safe}-{model}-{voice}.{fmt}"
    return base / filename


def ensure_cache_dir() -> pathlib.Path:
    settings = load_settings()
    base = pathlib.Path(settings.audio_cache_dir)
    base.mkdir(parents=True, exist_ok=True)
    return base
