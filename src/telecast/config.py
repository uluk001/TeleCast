import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    bot_token: str
    openai_api_key: str
    db_dsn: str
    telethon_api_id: int
    telethon_api_hash: str
    telethon_session: str
    telethon_phone: str
    telethon_password: str
    telethon_code: str
    telethon_code_file: str
    digest_time: str
    timezone: str
    llm_model: str
    tts_model: str
    tts_voice: str
    audio_format: str
    llm_retry_failed: bool
    collect_interval_min: int
    collect_interval_sec: int
    prefetch_tts: bool
    tts_prefetch_per_channel: int
    tts_prefetch_total_limit: int
    tts_max_chars: int
    digest_audio_post_limit: int
    digest_audio_item_max_chars: int
    audio_cache_dir: str
    log_dir: str
    log_level: str
    backfill_default_days: int
    backfill_max_messages_per_channel: int
    backfill_llm_batch: int
    backfill_llm_max_loops: int


def load_settings() -> Settings:
    return Settings(
        bot_token=os.getenv("BOT_TOKEN", ""),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        db_dsn=os.getenv("DB_DSN", "sqlite:///telecast.db"),
        telethon_api_id=int(os.getenv("TELETHON_API_ID", "0")),
        telethon_api_hash=os.getenv("TELETHON_API_HASH", ""),
        telethon_session=os.getenv("TELETHON_SESSION", ""),
        telethon_phone=os.getenv("TELETHON_PHONE", ""),
        telethon_password=os.getenv("TELETHON_PASSWORD", ""),
        telethon_code=os.getenv("TELETHON_CODE", ""),
        telethon_code_file=os.getenv("TELETHON_CODE_FILE", ""),
        digest_time=os.getenv("DIGEST_TIME", "08:00"),
        timezone=os.getenv("TIMEZONE", "Asia/Bishkek"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        tts_model=os.getenv("TTS_MODEL", "tts-1"),
        tts_voice=os.getenv("TTS_VOICE", "alloy"),
        audio_format=os.getenv("AUDIO_FORMAT", "mp3"),
        llm_retry_failed=os.getenv("LLM_RETRY_FAILED", "1") == "1",
        collect_interval_min=int(os.getenv("COLLECT_INTERVAL_MIN", "15")),
        collect_interval_sec=int(os.getenv("COLLECT_INTERVAL_SEC", "0")),
        prefetch_tts=os.getenv("PREFETCH_TTS", "0") == "1",
        tts_prefetch_per_channel=int(os.getenv("TTS_PREFETCH_PER_CHANNEL", "3")),
        tts_prefetch_total_limit=int(os.getenv("TTS_PREFETCH_TOTAL_LIMIT", "20")),
        tts_max_chars=int(os.getenv("TTS_MAX_CHARS", "3500")),
        digest_audio_post_limit=int(os.getenv("DIGEST_AUDIO_POST_LIMIT", "12")),
        digest_audio_item_max_chars=int(os.getenv("DIGEST_AUDIO_ITEM_MAX_CHARS", "320")),
        audio_cache_dir=os.getenv("AUDIO_CACHE_DIR", "data/audio"),
        log_dir=os.getenv("LOG_DIR", "logs"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        backfill_default_days=int(os.getenv("BACKFILL_DEFAULT_DAYS", "7")),
        backfill_max_messages_per_channel=int(os.getenv("BACKFILL_MAX_MESSAGES_PER_CHANNEL", "2500")),
        backfill_llm_batch=int(os.getenv("BACKFILL_LLM_BATCH", "50")),
        backfill_llm_max_loops=int(os.getenv("BACKFILL_LLM_MAX_LOOPS", "10")),
    )
