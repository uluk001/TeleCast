import asyncio
import logging
import re
import time

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    BotCommand,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from telecast.collector.client import resolve_channel
from telecast.collector.subscriptions import SubscribedChannel, list_subscribed_public_channels
from telecast.config import load_settings
from telecast.db import get_db, init_db
from telecast.digest import build_digest_keyboard, build_digest_text, get_since_iso, parse_range_hours
from telecast.digest_audio import build_digest_audio_script, digest_hash
from telecast.scheduler import run_backfill_pipeline, run_interval_pipeline
from telecast.storage.repository import (
    count_sources,
    count_posts_by_status_for_user,
    ensure_user,
    get_digest_audio_cache,
    get_channel_counts_since,
    get_last_pipeline_run,
    get_post_text,
    get_tts_cache,
    has_enabled_source,
    list_recent_posts_for_user,
    list_sources,
    list_sources_with_state,
    list_top_posts,
    remove_source,
    add_source,
    save_digest_audio_cache,
    save_tts_cache,
)
from telecast.logging_utils import get_logger, setup_logging
from telecast.tts.cache import audio_cache_path, digest_audio_cache_path, ensure_cache_dir
from telecast.tts.engine import synthesize

MAX_SOURCES = 20
SUBS_PAGE_SIZE = 10
SUBS_CACHE_TTL_SEC = 5 * 60
_subs_cache: dict[int, tuple[float, list[SubscribedChannel]]] = {}


HELP_TEXT = (
    "TeleCast: собирает посты из каналов и делает аудио-дайджест.\n\n"
    "Команды:\n"
    "/add — добавить источник (публичный канал)\n"
    "/channels — импорт каналов из твоих подписок\n"
    "/sources — список источников (можно удалить)\n"
    "/digest [24h|today|7d|30d] — дайджест за период и озвучка\n"
    "/sync — принудительно подтянуть новые посты\n"
    "/backfill [7d|30d|168h] — подтянуть старые посты (дороже/дольше)\n"
    "/status — статус сборки и очереди\n"
    "/help — справка\n\n"
    "Примеры:\n"
    "- /digest 7d\n"
    "- /backfill 30d\n\n"
    "Как добавить канал:\n"
    "1) /add\n"
    "2) Пришли ссылку вида https://t.me/username или @username\n"
    "(можно просто отправить ссылку в чат без /add)\n\n"
    "Как слушать:\n"
    "1) /digest\n"
    "2) Выбери канал\n"
    "3) Нажми на пункт, чтобы получить аудио (кэшируется)\n"
    "Можно нажать '▶️ Все одним аудио' чтобы получить единый аудио-дайджест.\n"
    "Кнопки в дайджесте: Сегодня/24ч/7д/30д переключают период, 'Обновить' подтягивает новые посты.\n\n"
    "Ограничения: приватные каналы и группы не поддерживаются. Лимит источников: 20."
)


def _build_sources_keyboard(sources: list) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=f"❌ {source.channel_title}", callback_data=f"del:{source.id}")]
        for source in sources
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# Telegram usernames are 5-32 chars: letters, digits, underscores.
_CHANNEL_REF_RE = re.compile(r"(^@?[A-Za-z0-9_]{5,32}$)|(t\\.me/)", flags=re.IGNORECASE)


def _looks_like_channel_ref(text: str) -> bool:
    value = (text or "").strip()
    if not value:
        return False
    if value.startswith("https://t.me/") or value.startswith("http://t.me/"):
        return True
    if value.startswith("t.me/"):
        return True
    if _CHANNEL_REF_RE.search(value):
        return True
    return False


def _get_cached_subscriptions(tg_user_id: int) -> list[SubscribedChannel] | None:
    item = _subs_cache.get(int(tg_user_id))
    if not item:
        return None
    ts, channels = item
    if (time.time() - ts) > SUBS_CACHE_TTL_SEC:
        _subs_cache.pop(int(tg_user_id), None)
        return None
    return channels


def _set_cached_subscriptions(tg_user_id: int, channels: list[SubscribedChannel]) -> None:
    _subs_cache[int(tg_user_id)] = (time.time(), channels)


def _build_subscriptions_keyboard(
    *,
    channels: list[SubscribedChannel],
    page: int,
    added_channel_ids: set[int],
) -> InlineKeyboardMarkup:
    total = len(channels)
    page = max(int(page), 0)
    start = page * SUBS_PAGE_SIZE
    end = min(start + SUBS_PAGE_SIZE, total)
    page_items = channels[start:end]

    buttons: list[list[InlineKeyboardButton]] = []
    for ch in page_items:
        prefix = "✅" if int(ch.id) in added_channel_ids else "➕"
        text = f"{prefix} {ch.title}"
        buttons.append([InlineKeyboardButton(text=text, callback_data=f"subadd:{page}:{int(ch.id)}")])

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"subpage:{page - 1}"))
    if end < total:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"subpage:{page + 1}"))
    if nav:
        buttons.append(nav)

    buttons.append([InlineKeyboardButton(text="🔄 Обновить список", callback_data=f"subreload:{page}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def _render_subscriptions_page(message: Message, tg_user_id: int, page: int) -> None:
    channels = _get_cached_subscriptions(tg_user_id)
    if channels is None:
        await message.answer("Список подписок устарел. Запусти /channels ещё раз.")
        return
    total = len(channels)
    pages = max((total + SUBS_PAGE_SIZE - 1) // SUBS_PAGE_SIZE, 1)
    page = max(min(int(page), pages - 1), 0)

    async with get_db() as db:
        user_id = await ensure_user(db, tg_user_id)
        sources = await list_sources(db, user_id)
    added_ids = {int(s.channel_id) for s in sources}

    text = (
        f"Подписки: {total} публичных каналов.\n"
        f"Страница {page + 1}/{pages}.\n"
        "Нажми '➕' чтобы добавить в источники."
    )
    await _edit_text_safe(
        message,
        text,
        reply_markup=_build_subscriptions_keyboard(channels=channels, page=page, added_channel_ids=added_ids),
    )


async def setup_bot_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Краткая инструкция"),
                BotCommand(command="help", description="Справка по командам"),
                BotCommand(command="add", description="Добавить канал-источник"),
                BotCommand(command="channels", description="Импорт из подписок"),
                BotCommand(command="sources", description="Мои источники (удаление)"),
                BotCommand(command="digest", description="Дайджест (24ч/Сегодня/7д/30д)"),
                BotCommand(command="sync", description="Синхронизировать (сбор + обработка)"),
                BotCommand(command="backfill", description="Подтянуть старые посты"),
                BotCommand(command="status", description="Статус системы"),
            ]
        )
    except Exception:
        logging.exception("set_my_commands_failed")


async def _edit_text_safe(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc):
            return
        raise




def _build_channel_keyboard(posts: list, mode: str) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=post.highlight, callback_data=f"hl:{post.id}")]
        for post in posts
    ]
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data=f"back:{mode}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def cmd_start(message: Message) -> None:
    await message.answer(
        "Добро пожаловать!\n\n"
        "Быстрый старт:\n"
        "1) /add и пришли ссылку на канал\n"
        "2) /digest чтобы увидеть дайджест и послушать\n\n"
        "Если запутался: /help"
    )


async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


async def cmd_add(message: Message) -> None:
    await message.answer(
        "Пришли ссылку на публичный канал или @username.\n"
        "Примеры: https://t.me/durov или @durov"
    )


async def cmd_channels(message: Message) -> None:
    if not message.from_user:
        return
    status = await message.answer("Сканирую подписки и ищу публичные каналы…")
    logger = get_logger("channels", tg_user_id=message.from_user.id)
    try:
        channels = await list_subscribed_public_channels()
    except Exception:
        logger.exception("channels_list_failed")
        await status.edit_text(
            "Не смог прочитать подписки.\n"
            "Если сессия Telethon не авторизована, выполни `make auth` и попробуй ещё раз."
        )
        return

    _set_cached_subscriptions(message.from_user.id, channels)
    if not channels:
        await status.edit_text(
            "Не нашёл публичных каналов в подписках (или у каналов нет username).\n"
            "Можно добавить вручную через /add."
        )
        return
    await _render_subscriptions_page(status, message.from_user.id, 0)


async def cmd_sources(message: Message) -> None:
    async with get_db() as db:
        user_id = await ensure_user(db, message.from_user.id)
        sources = await list_sources(db, user_id)
    if not sources:
        await message.answer("Список источников пуст.")
        return
    await message.answer("Ваши источники:", reply_markup=_build_sources_keyboard(sources))


async def cmd_digest(message: Message) -> None:
    mode = "24h"
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1:
            mode = parts[1].strip()
    since = get_since_iso(mode)
    async with get_db() as db:
        user_id = await ensure_user(db, message.from_user.id)
        channel_counts = await get_channel_counts_since(db, user_id, since)
    total_posts = sum(item.posts_count for item in channel_counts)
    channels_count = len([item for item in channel_counts if item.posts_count > 0])
    if total_posts == 0:
        await message.answer("За выбранный период новых текстовых постов нет.")
        return
    text = build_digest_text(total_posts, channels_count, mode)
    await message.answer(text, reply_markup=build_digest_keyboard(channel_counts, mode))


async def cmd_backfill(message: Message) -> None:
    if not message.from_user:
        return
    settings = load_settings()
    raw = ""
    if message.text:
        parts = message.text.split(maxsplit=1)
        raw = parts[1].strip() if len(parts) > 1 else ""

    hours = parse_range_hours(
        raw,
        default_hours=int(settings.backfill_default_days) * 24,
        max_hours=24 * 90,
    )
    status = await message.answer(
        f"Подтягиваю старые посты за ~{hours}ч и прогоняю обработку…\n"
        "Это может занять время."
    )
    logger = get_logger("backfill", tg_user_id=message.from_user.id, hours=hours)
    try:
        stats = await run_backfill_pipeline(hours)
    except Exception:
        logger.exception("backfill_failed")
        await status.edit_text("Backfill не удался. Проверь логи и попробуй позже.")
        return
    await status.edit_text(
        "Готово.\n"
        f"Период: ~{stats['hours']}ч\n"
        f"Новых постов в БД: {stats['posts_collected']}\n"
        f"LLM: ok {stats['llm_ok']}/{stats['llm_total']} (failed {stats['llm_failed']})\n\n"
        "Теперь открой /digest 7d или /digest 30d."
    )


async def cmd_sync(message: Message) -> None:
    if not message.from_user:
        return
    status = await message.answer("Синхронизирую: собираю новые посты и обрабатываю…")
    logger = get_logger("sync", tg_user_id=message.from_user.id)
    try:
        stats = await run_interval_pipeline()
    except Exception:
        logger.exception("sync_failed")
        await status.edit_text("Синхронизация не удалась. Проверь логи и попробуй позже.")
        return
    await status.edit_text(
        "Готово.\n"
        f"Новых постов: {stats['posts_collected']}\n"
        f"LLM: ok {stats['llm_ok']}/{stats['llm_total']} (failed {stats['llm_failed']})"
    )


async def cmd_status(message: Message) -> None:
    if not message.from_user:
        return
    settings = load_settings()
    interval = (
        f"{int(settings.collect_interval_sec)}s"
        if int(settings.collect_interval_sec or 0) > 0
        else f"{int(settings.collect_interval_min)}m"
    )

    async with get_db() as db:
        user_id = await ensure_user(db, message.from_user.id)
        sources_count = await count_sources(db, user_id)
        pending = await count_posts_by_status_for_user(db, user_id, "pending")
        failed = await count_posts_by_status_for_user(db, user_id, "failed")
        last_run = await get_last_pipeline_run(db)
        states = await list_sources_with_state(db, user_id)

    lines: list[str] = []
    lines.append("Статус TeleCast")
    lines.append(f"Интервал сбора: {interval} (таймзона {settings.timezone})")
    lines.append(f"Дайджест: {settings.digest_time}")
    if last_run:
        when = last_run.finished_at or last_run.started_at
        lines.append(
            "Последний прогон: "
            f"{last_run.kind} @ {when} | collected={last_run.posts_collected} "
            f"llm_ok={last_run.llm_ok}/{last_run.llm_total} failed={last_run.llm_failed} "
            f"tts_prefetched={last_run.tts_prefetched}"
        )
        if last_run.error:
            lines.append(f"Ошибка: {last_run.error}")
    else:
        lines.append("Последний прогон: нет данных")

    lines.append(f"Очередь LLM: pending={pending}, failed={failed}")
    lines.append(f"Источники: {sources_count}")
    for st in states[:MAX_SOURCES]:
        lm = str(st.last_message_id) if st.last_message_id is not None else "—"
        updated = st.state_updated_at or "—"
        lines.append(f"- {st.channel_title} (@{st.channel_username}): last_seen={lm} updated={updated}")
    if len(states) > MAX_SOURCES:
        lines.append(f"…и еще {len(states) - MAX_SOURCES}")
    lines.append("Подсказка: /sync или кнопка 🔄 Обновить в /digest")
    await message.answer("\n".join(lines))


async def on_text(message: Message) -> None:
    if not message.text or not message.from_user:
        return
    raw = message.text.strip()

    # Unknown commands should not be treated as channels.
    if raw.startswith("/"):
        await message.answer("Не знаю такую команду. Напиши /help.")
        return

    if not _looks_like_channel_ref(raw):
        await message.answer(
            "Я понимаю команды и ссылки на публичные каналы.\n\n"
            "Чтобы добавить источник: /add и затем пришли https://t.me/username или @username.\n"
            "Справка: /help"
        )
        return

    async with get_db() as db:
        user_id = await ensure_user(db, message.from_user.id)
        current_count = await count_sources(db, user_id)
        if current_count >= MAX_SOURCES:
            await message.answer("Лимит источников достигнут (20). Удали один, чтобы добавить новый.")
            return
        try:
            info = await resolve_channel(raw)
        except ValueError:
            await message.answer("Не могу добавить: канал недоступен или приватный.")
            return
        except RuntimeError as exc:
            logger = get_logger("bot", tg_user_id=message.from_user.id)
            logger.error("add_source_failed: %s", exc)
            await message.answer(str(exc))
            return
        if await has_enabled_source(db, user_id, int(info.id)):
            await message.answer("Этот канал уже добавлен в источники.")
            return
        await add_source(db, user_id, info.username, info.id, info.title)
    await message.answer(f"Канал добавлен: {info.title}")


async def on_delete_source(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user:
        return
    if not callback.data:
        return
    _, source_id_raw = callback.data.split(":", 1)
    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        await remove_source(db, user_id, int(source_id_raw))
        sources = await list_sources(db, user_id)
    if not sources:
        await _edit_text_safe(callback.message, "Список источников пуст.")
        await callback.answer()
        return
    await _edit_text_safe(callback.message, "Ваши источники:", reply_markup=_build_sources_keyboard(sources))
    await callback.answer()


async def on_refresh_digest(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user:
        return
    await callback.answer("Синхронизирую…")
    mode = "24h"
    if callback.data and ":" in callback.data:
        _, mode = callback.data.split(":", 1)
    logger = get_logger("sync", tg_user_id=callback.from_user.id, mode=mode)
    try:
        await run_interval_pipeline()
    except Exception:
        logger.exception("sync_failed")
        await callback.message.answer("Синхронизация не удалась. Попробуй ещё раз позже.")
        return
    since = get_since_iso(mode)
    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        channel_counts = await get_channel_counts_since(db, user_id, since)
    total_posts = sum(item.posts_count for item in channel_counts)
    channels_count = len([item for item in channel_counts if item.posts_count > 0])
    if total_posts == 0:
        await _edit_text_safe(callback.message, "За выбранный период новых текстовых постов нет.")
        return
    text = build_digest_text(total_posts, channels_count, mode)
    await _edit_text_safe(callback.message, text, reply_markup=build_digest_keyboard(channel_counts, mode))


async def on_toggle_mode(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user or not callback.data:
        return
    _, mode = callback.data.split(":", 1)
    since = get_since_iso(mode)
    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        channel_counts = await get_channel_counts_since(db, user_id, since)
    total_posts = sum(item.posts_count for item in channel_counts)
    channels_count = len([item for item in channel_counts if item.posts_count > 0])
    if total_posts == 0:
        await _edit_text_safe(callback.message, "За выбранный период новых текстовых постов нет.")
        await callback.answer()
        return
    text = build_digest_text(total_posts, channels_count, mode)
    await _edit_text_safe(callback.message, text, reply_markup=build_digest_keyboard(channel_counts, mode))
    await callback.answer()


async def on_digest_audio(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user or not callback.data:
        return
    _, mode = callback.data.split(":", 1)
    settings = load_settings()
    logger = get_logger("digest_audio", tg_user_id=callback.from_user.id, mode=mode)
    await callback.answer("Готовлю аудио…")

    since = get_since_iso(mode)
    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        posts = await list_recent_posts_for_user(db, user_id, since, settings.digest_audio_post_limit)
    if not posts:
        await callback.message.answer("Нет новых постов для аудио-дайджеста.")
        return

    script = build_digest_audio_script(
        mode=mode,
        posts=posts,
        max_chars=settings.tts_max_chars,
        item_max_chars=settings.digest_audio_item_max_chars,
    )
    h = digest_hash(script)
    async with get_db() as db:
        cached = await get_digest_audio_cache(
            db,
            user_id=user_id,
            mode=mode,
            digest_hash=h,
            tts_model=settings.tts_model,
            voice=settings.tts_voice,
            audio_format=settings.audio_format,
        )
    if cached:
        logger.info("digest_audio_cache_hit")
        await callback.bot.send_audio(chat_id=callback.message.chat.id, audio=cached)
        return

    ensure_cache_dir()
    local_path = digest_audio_cache_path(user_id, mode, h)
    if local_path.exists():
        logger.info("digest_audio_disk_cache_hit path=%s", local_path)
        sent = await callback.bot.send_audio(
            chat_id=callback.message.chat.id,
            audio=FSInputFile(str(local_path)),
        )
        file_id = sent.audio.file_id if sent.audio else None
        if file_id:
            async with get_db() as db:
                await save_digest_audio_cache(
                    db,
                    user_id=user_id,
                    mode=mode,
                    digest_hash=h,
                    tts_model=settings.tts_model,
                    voice=settings.tts_voice,
                    audio_format=settings.audio_format,
                    telegram_file_id=file_id,
                )
        return

    await callback.message.answer("Готовлю общий аудио-дайджест…")
    try:
        audio_bytes = await synthesize(script)
    except Exception:
        logger.exception("digest_audio_generate_failed")
        await callback.message.answer("Не получилось сделать аудио-дайджест. Попробуй позже.")
        return

    try:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(local_path.write_bytes, audio_bytes)
    except Exception:
        logger.exception("digest_audio_disk_cache_write_failed path=%s", local_path)

    audio_file = BufferedInputFile(audio_bytes, filename=f"digest-{mode}.{settings.audio_format}")
    sent = await callback.bot.send_audio(chat_id=callback.message.chat.id, audio=audio_file)
    file_id = sent.audio.file_id if sent.audio else None
    if file_id:
        async with get_db() as db:
            await save_digest_audio_cache(
                db,
                user_id=user_id,
                mode=mode,
                digest_hash=h,
                tts_model=settings.tts_model,
                voice=settings.tts_voice,
                audio_format=settings.audio_format,
                telegram_file_id=file_id,
            )
        logger.info("digest_audio_cache_saved")


async def on_sub_page(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user or not callback.data:
        return
    _, page_raw = callback.data.split(":", 1)
    await callback.answer()
    await _render_subscriptions_page(callback.message, callback.from_user.id, int(page_raw))


async def on_sub_reload(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user or not callback.data:
        return
    _, page_raw = callback.data.split(":", 1)
    await callback.answer("Обновляю список…")
    logger = get_logger("channels", tg_user_id=callback.from_user.id)
    try:
        channels = await list_subscribed_public_channels()
    except Exception:
        logger.exception("channels_list_failed")
        await callback.message.answer("Не смог обновить подписки. Запусти /channels ещё раз.")
        return
    _set_cached_subscriptions(callback.from_user.id, channels)
    await _render_subscriptions_page(callback.message, callback.from_user.id, int(page_raw))


async def on_sub_add(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user or not callback.data:
        return
    _, page_raw, channel_id_raw = callback.data.split(":", 2)
    page = int(page_raw)
    channel_id = int(channel_id_raw)

    channels = _get_cached_subscriptions(callback.from_user.id)
    if channels is None:
        await callback.answer("Список устарел. Запусти /channels ещё раз.", show_alert=True)
        return
    channel = next((c for c in channels if int(c.id) == channel_id), None)
    if not channel:
        await callback.answer("Канал не найден в списке. Запусти /channels ещё раз.", show_alert=True)
        return

    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        if await has_enabled_source(db, user_id, channel_id):
            await callback.answer("Уже в источниках.")
            await _render_subscriptions_page(callback.message, callback.from_user.id, page)
            return
        current_count = await count_sources(db, user_id)
        if current_count >= MAX_SOURCES:
            await callback.answer("Лимит источников 20. Удали один в /sources.", show_alert=True)
            return
        await add_source(db, user_id, channel.username, channel.id, channel.title)

    await callback.answer("Добавлено.")
    await _render_subscriptions_page(callback.message, callback.from_user.id, page)


async def on_channel_select(callback: CallbackQuery) -> None:
    if not callback.message or not callback.data:
        return
    _, mode, channel_id_raw = callback.data.split(":", 2)
    channel_id = int(channel_id_raw)
    since = get_since_iso(mode)
    async with get_db() as db:
        posts = await list_top_posts(db, channel_id, since, 3)
    if not posts:
        await _edit_text_safe(callback.message, "За выбранный период новых текстовых постов нет.")
        await callback.answer()
        return
    if mode == "today":
        header = "Топ-3 за сегодня:"
    elif mode == "24h":
        header = "Топ-3 за 24 часа:"
    else:
        header = f"Топ-3 за период ({mode}):"
    await _edit_text_safe(callback.message, header, reply_markup=_build_channel_keyboard(posts, mode))
    await callback.answer()


async def on_post_select(callback: CallbackQuery) -> None:
    if not callback.message or not callback.data:
        return
    _, post_id_raw = callback.data.split(":", 1)
    post_id = int(post_id_raw)
    settings = load_settings()
    logger = get_logger("tts", post_id=post_id)
    logger.info("tts_request")
    ensure_cache_dir()
    async with get_db() as db:
        text = await get_post_text(db, post_id)
        cached = await get_tts_cache(
            db,
            post_id=post_id,
            tts_model=settings.tts_model,
            voice=settings.tts_voice,
            audio_format=settings.audio_format,
        )
    if not text:
        await callback.answer("Пост не найден.", show_alert=True)
        return
    if cached:
        logger.info("tts_cache_hit")
        await callback.bot.send_audio(chat_id=callback.message.chat.id, audio=cached)
        await callback.answer()
        return

    local_path = audio_cache_path(post_id)
    if local_path.exists():
        logger.info("tts_disk_cache_hit path=%s", local_path)
        sent = await callback.bot.send_audio(
            chat_id=callback.message.chat.id,
            audio=FSInputFile(str(local_path)),
        )
        file_id = sent.audio.file_id if sent.audio else None
        if file_id:
            async with get_db() as db:
                await save_tts_cache(
                    db,
                    post_id=post_id,
                    tts_model=settings.tts_model,
                    voice=settings.tts_voice,
                    audio_format=settings.audio_format,
                    telegram_file_id=file_id,
                )
            logger.info("tts_cache_saved")
        await callback.answer()
        return

    await callback.message.answer("Готовлю аудио...")
    try:
        logger.info("tts_generate_start")
        audio_bytes = await synthesize(text)
    except Exception:
        logger.exception("tts_generate_failed")
        await callback.message.answer("Не получилось озвучить. Попробуй ещё раз позже.")
        await callback.answer()
        return
    try:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(local_path.write_bytes, audio_bytes)
    except Exception:
        logger.exception("tts_disk_cache_write_failed path=%s", local_path)

    audio_file = BufferedInputFile(audio_bytes, filename=f"post-{post_id}.{settings.audio_format}")
    sent = await callback.bot.send_audio(chat_id=callback.message.chat.id, audio=audio_file)
    file_id = sent.audio.file_id if sent.audio else None
    if file_id:
        async with get_db() as db:
            await save_tts_cache(
                db,
                post_id=post_id,
                tts_model=settings.tts_model,
                voice=settings.tts_voice,
                audio_format=settings.audio_format,
                telegram_file_id=file_id,
            )
        logger.info("tts_cache_saved")
    await callback.answer()


async def on_back(callback: CallbackQuery) -> None:
    if not callback.message or not callback.from_user:
        return
    mode = "24h"
    if callback.data and ":" in callback.data:
        _, mode = callback.data.split(":", 1)
    since = get_since_iso(mode)
    async with get_db() as db:
        user_id = await ensure_user(db, callback.from_user.id)
        channel_counts = await get_channel_counts_since(db, user_id, since)
    total_posts = sum(item.posts_count for item in channel_counts)
    channels_count = len([item for item in channel_counts if item.posts_count > 0])
    if total_posts == 0:
        await _edit_text_safe(callback.message, "За выбранный период новых текстовых постов нет.")
        await callback.answer()
        return
    text = build_digest_text(total_posts, channels_count, mode)
    await _edit_text_safe(callback.message, text, reply_markup=build_digest_keyboard(channel_counts, mode))
    await callback.answer()


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.message.register(cmd_start, Command("start"))
    dp.message.register(cmd_help, Command("help"))
    dp.message.register(cmd_add, Command("add"))
    dp.message.register(cmd_channels, Command("channels"))
    dp.message.register(cmd_sources, Command("sources"))
    dp.message.register(cmd_digest, Command("digest"))
    dp.message.register(cmd_sync, Command("sync"))
    dp.message.register(cmd_backfill, Command("backfill"))
    dp.message.register(cmd_status, Command("status"))
    dp.message.register(on_text, F.text)
    dp.callback_query.register(on_delete_source, F.data.startswith("del:"))
    dp.callback_query.register(on_refresh_digest, F.data.startswith("refresh:"))
    dp.callback_query.register(on_digest_audio, F.data.startswith("digaudio:"))
    dp.callback_query.register(on_channel_select, F.data.startswith("ch:"))
    dp.callback_query.register(on_post_select, F.data.startswith("hl:"))
    dp.callback_query.register(on_back, F.data.startswith("back:"))
    dp.callback_query.register(on_toggle_mode, F.data.startswith("mode:"))
    dp.callback_query.register(on_sub_page, F.data.startswith("subpage:"))
    dp.callback_query.register(on_sub_reload, F.data.startswith("subreload:"))
    dp.callback_query.register(on_sub_add, F.data.startswith("subadd:"))
    return dp


async def main() -> None:
    settings = load_settings()
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is required")

    await init_db()

    setup_logging(settings.log_dir, "bot", settings.log_level)
    bot = Bot(token=settings.bot_token)
    await setup_bot_commands(bot)
    dp = build_dispatcher()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
