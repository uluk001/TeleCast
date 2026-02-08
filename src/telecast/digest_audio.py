from __future__ import annotations

import hashlib
import re

from telecast.storage.repository import DigestPost


_WS_RE = re.compile(r"\s+")


def _compact(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip())


def _truncate_natural(text: str, max_chars: int) -> str:
    cleaned = _compact(text)
    if len(cleaned) <= max_chars:
        return cleaned
    head = cleaned[:max_chars]
    for sep in (". ", "! ", "? "):
        cut = head.rfind(sep)
        if cut >= max_chars - 120:
            return head[: cut + len(sep)].strip()
    return head.strip()


def build_digest_audio_script(
    *,
    mode: str,
    posts: list[DigestPost],
    max_chars: int,
    item_max_chars: int,
) -> str:
    range_label = "сегодня" if mode == "today" else "за последние 24 часа"
    max_chars = max(int(max_chars), 500)
    item_max_chars = max(int(item_max_chars), 80)

    header = f"Дайджест {range_label}."
    lines: list[str] = [header]

    remaining = []
    for idx, post in enumerate(posts, start=1):
        narrated = _truncate_natural(post.narrated_text or post.highlight, item_max_chars)
        title = _compact(post.channel_title) or post.channel_id
        item = f"{idx}. {title}. {narrated}"
        candidate = "\n\n".join(lines + [item] + ["Конец дайджеста."])
        if len(candidate) > max_chars:
            remaining.append(post)
            continue
        lines.append(item)

    if remaining:
        lines.append(f"И еще {len(remaining)} новостей не вошли в аудио-версию.")

    lines.append("Конец дайджеста.")
    script = "\n\n".join(lines)
    return script[:max_chars].strip()


def digest_hash(script: str) -> str:
    return hashlib.sha256((script or "").encode("utf-8")).hexdigest()

