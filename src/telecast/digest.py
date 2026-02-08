from datetime import datetime, timedelta, timezone
import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from telecast.config import load_settings
from telecast.storage.repository import ChannelCount


_RANGE_RE = re.compile(r"^(?P<n>\\d{1,4})(?P<u>[dh])$", re.IGNORECASE)


def _local_midnight_utc_iso() -> str:
    settings = load_settings()
    tz = timezone.utc
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(settings.timezone)
    except Exception:
        tz = timezone.utc
    now_local = datetime.now(tz)
    midnight_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight_local.astimezone(timezone.utc).isoformat()


def since_24h_iso() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()


def since_today_iso() -> str:
    return _local_midnight_utc_iso()


def _normalize_mode(mode: str) -> str:
    value = (mode or "").strip().lower()
    # Allow user input like "7д", "24ч".
    value = value.replace("д", "d").replace("ч", "h")
    if value in ("today", "сегодня"):
        return "today"
    if value in ("24h", "24", "сутки", "1d"):
        return "24h"
    m = _RANGE_RE.match(value)
    if m:
        n = int(m.group("n"))
        u = m.group("u").lower()
        return f"{n}{u}"
    if value.isdigit():
        return f"{int(value)}d"
    return "24h"


def parse_range_hours(mode: str, *, default_hours: int = 24, max_hours: int = 24 * 90) -> int:
    """Parse modes like 24h/7d/30d into hours. 'today' maps to 24h for backfill purposes."""
    normalized = _normalize_mode(mode)
    if normalized == "today":
        return 24
    if normalized == "24h":
        return 24
    m = _RANGE_RE.match(normalized)
    if not m:
        return int(default_hours)
    n = int(m.group("n"))
    u = m.group("u").lower()
    hours = n * 24 if u == "d" else n
    hours = max(1, min(int(hours), int(max_hours)))
    return hours


def get_since_iso(mode: str) -> str:
    mode = _normalize_mode(mode)
    if mode == "today":
        return since_today_iso()
    if mode == "24h":
        return since_24h_iso()
    hours = parse_range_hours(mode, default_hours=24)
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return few
    return many


def build_digest_text(total_posts: int, channels_count: int, mode: str, action: str | None = None) -> str:
    mode = _normalize_mode(mode)
    if mode == "today":
        range_label = "сегодня"
    elif mode == "24h":
        range_label = "за последние 24 часа"
    else:
        hours = parse_range_hours(mode, default_hours=24)
        if hours % 24 == 0:
            days = hours // 24
            days_word = _ru_plural(days, "день", "дня", "дней")
            range_label = f"за последние {days} {days_word}"
        else:
            hours_word = _ru_plural(hours, "час", "часа", "часов")
            range_label = f"за последние {hours} {hours_word}"
    posts_word = _ru_plural(total_posts, "пост", "поста", "постов")
    channels_word = _ru_plural(channels_count, "канала", "каналов", "каналов")
    base = f"Доброе утро! {range_label} у нас {total_posts} {posts_word} из {channels_count} {channels_word}."
    if action is None:
        action = "Выбери канал ниже."
    return f"{base}\n{action}"


def build_digest_keyboard(channel_counts: list[ChannelCount], mode: str) -> InlineKeyboardMarkup:
    mode = _normalize_mode(mode)
    buttons: list[list[InlineKeyboardButton]] = []
    for item in channel_counts:
        if item.posts_count <= 0:
            continue
        label = f"{item.channel_title} ({item.posts_count})"
        buttons.append([InlineKeyboardButton(text=label, callback_data=f"ch:{mode}:{item.channel_id}")])
    if buttons:
        buttons.append([InlineKeyboardButton(text="▶️ Все одним аудио", callback_data=f"digaudio:{mode}")])
    buttons.append(
        [
            InlineKeyboardButton(text="🔄 Обновить", callback_data=f"refresh:{mode}"),
            InlineKeyboardButton(text="📅 Сегодня", callback_data="mode:today"),
            InlineKeyboardButton(text="🕒 24ч", callback_data="mode:24h"),
        ]
    )
    buttons.append(
        [
            InlineKeyboardButton(text="🗓 7д", callback_data="mode:7d"),
            InlineKeyboardButton(text="🗓 30д", callback_data="mode:30d"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_posts_keyboard(posts: list, mode: str) -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []
    for post in posts:
        label = str(getattr(post, "highlight", "")).strip() or "Пост"
        buttons.append([InlineKeyboardButton(text=label, callback_data=f"hl:{int(post.id)}")])
    toggle = "📅 Сегодня" if mode == "24h" else "🕒 24ч"
    toggle_mode = "today" if mode == "24h" else "24h"
    buttons.append(
        [
            InlineKeyboardButton(text="🔄 Обновить", callback_data=f"refresh:{mode}"),
            InlineKeyboardButton(text=toggle, callback_data=f"mode:{toggle_mode}"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=buttons)
