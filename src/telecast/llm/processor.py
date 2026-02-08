import asyncio
import json
import logging
import re
from dataclasses import dataclass

import httpx
from openai import OpenAI

from telecast.config import load_settings
from telecast.db import get_db, init_db
from telecast.logging_utils import get_logger, setup_logging
from telecast.storage.repository import list_pending_posts, update_llm_result


PROMPT_VERSION = "v1"
MAX_INPUT_CHARS = 6000
URL_RE = re.compile(r"https?://\\S+|t\\.me/\\S+")
HASHTAG_RE = re.compile(r"#\\w+")
EMOJI_RE = re.compile(
    "["  # basic emoji ranges
    "\\U0001F300-\\U0001F5FF"
    "\\U0001F600-\\U0001F64F"
    "\\U0001F680-\\U0001F6FF"
    "\\U0001F700-\\U0001F77F"
    "\\U0001F780-\\U0001F7FF"
    "\\U0001F800-\\U0001F8FF"
    "\\U0001F900-\\U0001F9FF"
    "\\U0001FA00-\\U0001FAFF"
    "\\U00002700-\\U000027BF"
    "]",
    flags=re.UNICODE,
)
WHITESPACE_RE = re.compile(r"\\s+")


@dataclass(frozen=True)
class LlmResult:
    highlight: str
    narrated_text: str


def clean_text(text: str) -> str:
    cleaned = URL_RE.sub("", text)
    cleaned = HASHTAG_RE.sub("", cleaned)
    cleaned = EMOJI_RE.sub("", cleaned)
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > MAX_INPUT_CHARS:
        cleaned = cleaned[:MAX_INPUT_CHARS]
    return cleaned


def _build_prompt(cleaned_text: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "You are a strict JSON generator. "
                "Return only valid JSON with keys highlight and narrated_text."
            ),
        },
        {
            "role": "user",
            "content": (
                "Input text:\n"
                f"{cleaned_text}\n\n"
                "Rules:\n"
                "- highlight: 6-12 words, one line, no links/hashtags/emoji\n"
                "- narrated_text: conversational, short sentences, keep facts, remove calls to action\n"
                "- Language: same as input\n"
                "Output JSON:\n"
                "{\"highlight\":\"...\",\"narrated_text\":\"...\"}"
            ),
        },
    ]


def _call_llm_sync(cleaned_text: str) -> LlmResult:
    settings = load_settings()
    with httpx.Client(trust_env=False) as http_client:
        client = OpenAI(api_key=settings.openai_api_key, http_client=http_client)
        response = client.chat.completions.create(
            model=settings.llm_model,
            messages=_build_prompt(cleaned_text),
            temperature=0.4,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or "{}"
        data = json.loads(content)
        highlight = str(data.get("highlight", "")).strip()
        narrated_text = str(data.get("narrated_text", "")).strip()
        if not highlight or not narrated_text:
            raise ValueError("LLM returned empty fields")
        return LlmResult(highlight=highlight, narrated_text=narrated_text)


async def process_pending(limit: int = 25) -> dict[str, int]:
    settings = load_settings()
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required")
    await init_db()

    async with get_db() as db:
        pending = await list_pending_posts(db, limit, include_failed=settings.llm_retry_failed)
    logger = get_logger("llm", pending=len(pending))
    logger.info("llm_batch_start")
    llm_ok = 0
    llm_failed = 0

    for post in pending:
        cleaned = clean_text(post.raw_text)
        try:
            result = await asyncio.to_thread(_call_llm_sync, cleaned)
            llm_status = "ok"
            llm_ok += 1
        except Exception:
            logging.exception("llm_failed post_id=%s", post.id)
            result = LlmResult(highlight="", narrated_text="")
            llm_status = "failed"
            llm_failed += 1
        async with get_db() as db:
            await update_llm_result(
                db,
                post_id=post.id,
                cleaned_text=cleaned,
                highlight=result.highlight,
                narrated_text=result.narrated_text,
                llm_status=llm_status,
                llm_model=settings.llm_model,
                prompt_version=PROMPT_VERSION,
            )
        logger.info("llm_post_done post_id=%s status=%s", post.id, llm_status)
    logger.info("posts_llm_ok=%s posts_llm_failed=%s", llm_ok, llm_failed)
    return {"total": len(pending), "ok": llm_ok, "failed": llm_failed}


def process_post(post_id: int) -> None:
    logging.info("Single post processing not implemented (post_id=%s)", post_id)


async def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_dir, "llm", settings.log_level)
    await process_pending()


if __name__ == "__main__":
    asyncio.run(main())
