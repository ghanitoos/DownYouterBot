#!/usr/bin/env python3
"""DownYouterBot — modern Telegram video downloader.

Supports YouTube, Instagram, Facebook and other sites yt-dlp can handle.
User sends a link, sees title/duration and quality buttons, then watches a
live progress message (download percent, size, speed, ETA, upload percent)
that is edited in place. Files are cached and uploaded via a Telethon
userbot to a randomly picked cache channel, then copied to the user with
copy_message (no "forwarded from" header).

BOT_TOKEN may be a real BotFather token or Muse's dynamic-credential
surrogate (hsurr:...); requests then go through the environment HTTP(S)
proxy, which substitutes the real token in the URL path.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import time
from urllib.parse import quote
from datetime import datetime, timezone
from pathlib import Path

from aiogram import BaseMiddleware, Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError,
                                TelegramRetryAfter)
from aiogram.filters import Command
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    ChatMemberUpdated,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardRemove,
)

from backup import backup_loop, send_backup
from db import Database, clamp_page
from display import (button_text, clean_title, display_name,
                     list_item_text, meta_line, truncate_words)
from config import Settings, load_settings
from downloader import (
    AUDIO_BITRATES,
    audio_cache_key,
    build_audio_caption,
    build_caption,
    download_audio,
    download_video,
    extract_metadata,
)
from i18n import CHOOSE_LANGUAGE, LANGUAGES, LanguageStore, source_label, t
from links import detect_source, extract_url, make_media_id
from notify import admin_user_notice, notify_admins
from progress import (format_bytes, format_duration, local_number,
                      progress_bar, render_fetching_info, render_status)
from subscriptions import (
    check_subscriptions,
    resolve_channel,
    subscriptions_loop,
)
from userbot import upload_to_channel

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("downyouter")

QUALITIES = (144, 240, 360, 480, 720, 1080)
QUALITY_LABELS = {
    240: "240p",
    360: "360p • SD",
    480: "480p • SD+",
    720: "720p • HD",
    1080: "1080p • Full HD",
}


def _quality_label(lang: str, quality: int) -> str:
    if quality == 144:
        return t(lang, "quality_low")
    if quality == 0:
        return t(lang, "quality_best")
    return QUALITY_LABELS.get(quality, f"{quality}p")

settings: Settings = load_settings()
db = Database(settings.data_dir)
router = Router()

# Pending link requests, persisted so quality buttons survive restarts.
_PENDING_PATH = settings.data_dir / "pending.json"


def _load_pending() -> dict:
    try:
        if _PENDING_PATH.exists():
            return json.loads(_PENDING_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_pending(pending: dict) -> None:
    try:
        _PENDING_PATH.write_text(json.dumps(pending, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.exception("could not save pending requests")


pending: dict = _load_pending()
languages = LanguageStore(settings.data_dir)
# Link sent before choosing a language; processed right after the choice.
_awaiting_link: dict[int, str] = {}

WELCOME_PHOTO = Path(__file__).resolve().parent / "assets" / "welcome.jpg"


def _user_lang(user) -> str:
    if user is None:
        return "en"
    return languages.resolve(user.id, getattr(user, "language_code", None))


def _main_keyboard(lang: str, user_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=t(lang, "downloads_btn"), callback_data="mydownloads"),
            InlineKeyboardButton(text=t(lang, "profile_btn"), callback_data="myprofile"),
        ],
        [
            InlineKeyboardButton(text=t(lang, "contacts_btn"), callback_data="mycontacts"),
            InlineKeyboardButton(text=t(lang, "help_btn"), callback_data="help"),
        ],
        [InlineKeyboardButton(text=t(lang, "change_language_btn"), callback_data="changelang")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _clear_reply_keyboard(message: Message,
                                user_id: int | None = None,
                                force: bool = False) -> None:
    """Remove a stale reply keyboard (the old share-phone button).

    A message can carry only one reply markup, so the removal rides on a
    throwaway message that is deleted right away; the client still drops
    the keyboard. Done once per user (recorded in settings) so /start does
    not flicker forever.
    """
    key = f"reply_kb_cleared_{user_id}" if user_id else None
    if not force and key and db.get_setting(key):
        return
    try:
        sent = await message.answer("⌨️",
                                    reply_markup=ReplyKeyboardRemove())
    except TelegramBadRequest:
        return
    if key:
        db.set_setting(key, "1")
    try:
        await sent.delete()
    except TelegramBadRequest:
        pass


def _language_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=label, callback_data=f"lang|{code}")]
            for code, label in LANGUAGES.items()]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_welcome(message: Message, lang: str,
                        user_id: int | None = None) -> None:
    await _clear_reply_keyboard(
        message,
        user_id if user_id is not None
        else (message.from_user.id if message.from_user else None))
    if WELCOME_PHOTO.exists():
        await message.answer_photo(
            FSInputFile(WELCOME_PHOTO), caption=t(lang, "welcome"),
            reply_markup=_main_keyboard(lang, message.from_user.id if message.from_user else None),
        )
    else:
        await message.reply(t(lang, "welcome"), reply_markup=_main_keyboard(lang, message.from_user.id if message.from_user else None))


def _parse_referral(text: str | None) -> int | None:
    """Referrer id from a deep link: /start ref_<user_id>."""
    if not text:
        return None
    parts = text.strip().split()
    if len(parts) < 2 or not parts[0].startswith("/start"):
        return None
    match = re.fullmatch(r"ref_(\d+)", parts[1])
    return int(match.group(1)) if match else None


@router.message(Command("start"))
async def start_cmd(message: Message) -> None:
    user = message.from_user
    chosen = languages.get(user.id) if user else None
    if not chosen:
        # First step: ask the language before anything else.
        await message.reply(CHOOSE_LANGUAGE, reply_markup=_language_keyboard())
        return
    await _send_welcome(message, chosen)


@router.message(Command("language"))
async def language_cmd(message: Message) -> None:
    await message.reply(CHOOSE_LANGUAGE, reply_markup=_language_keyboard())


@router.callback_query(lambda c: c.data == "changelang")
async def on_change_language(query: CallbackQuery) -> None:
    await query.answer()
    if query.message:
        await query.message.reply(CHOOSE_LANGUAGE, reply_markup=_language_keyboard())


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("lang|"))
async def on_language_choice(query: CallbackQuery) -> None:
    lang = (query.data or "").split("|", 1)[1]
    if lang not in LANGUAGES:
        await query.answer()
        return
    languages.set(query.from_user.id, lang)
    db.upsert_user(query.from_user.id, username=query.from_user.username,
                   first_name=query.from_user.first_name, language=lang)
    await query.answer(t(lang, "language_saved"))
    if query.message is None:
        return
    try:
        await query.message.delete()
    except TelegramBadRequest:
        pass
    await _send_welcome(query.message, lang, query.from_user.id)
    url = _awaiting_link.pop(query.from_user.id, None)
    if url:
        await _process_link(query.message, url, lang)


@router.message(Command("help"))
async def help_cmd(message: Message) -> None:
    lang = _user_lang(message.from_user)
    await _clear_reply_keyboard(
        message, message.from_user.id if message.from_user else None)
    await message.reply(t(lang, "help"), reply_markup=_main_keyboard(lang, message.from_user.id if message.from_user else None))


@router.callback_query(lambda c: c.data == "help")
async def on_help(query: CallbackQuery) -> None:
    await query.answer()
    if query.message:
        lang = _user_lang(query.from_user)
        await _clear_reply_keyboard(query.message, query.from_user.id)
        await query.message.reply(t(lang, "help"), reply_markup=_main_keyboard(lang, query.from_user.id))


# -- user profile -------------------------------------------------------------
# Account type, daily limits with progress, referral link, and download
# statistics for today / all time broken down by source.

def _format_size(num_bytes: int | float | None, lang: str) -> str:
    """Readable size: MB with one decimal, KB under 1 MB, 0 as 0 MB."""
    value = float(num_bytes or 0)
    if value <= 0:
        text = "0 MB"
    elif value < 1024 * 1024:
        text = f"{value / 1024:.1f} KB"
    elif value < 1024 * 1024 * 1024:
        text = f"{value / (1024 * 1024):.1f} MB"
    else:
        text = f"{value / (1024 * 1024 * 1024):.2f} GB"
    return local_number(lang, text)


def _referral_link(user_id: int) -> str:
    return f"https://t.me/LoadingDownBot?start=ref_{user_id}"


def _invite_share_url(user_id: int, lang: str) -> str:
    link = _referral_link(user_id)
    return ("https://t.me/share/url?url=" + quote(link, safe="")
            + "&text=" + quote(t(lang, "invite_text", link=link), safe=""))


# -- referral reward ---------------------------------------------------------
# Every 3 invited friends permanently raise the daily limit by
# +2 files and +250 MB, up to level 3 (9+ friends: +6 files / +750 MB).
# The bonus stacks on top of the admin-configured base limits.
REFERRAL_FRIENDS_PER_LEVEL = 3
REFERRAL_MAX_LEVEL = 3
REFERRAL_FILES_PER_LEVEL = 2
REFERRAL_MB_PER_LEVEL = 250


def _referral_level(friends: int) -> int:
    return min(REFERRAL_MAX_LEVEL,
               max(0, friends) // REFERRAL_FRIENDS_PER_LEVEL)


def _referral_bonus(friends: int) -> tuple[int, int, int]:
    """(level, bonus files, bonus MB) for an invited-friends count."""
    level = _referral_level(friends)
    return (level, level * REFERRAL_FILES_PER_LEVEL,
            level * REFERRAL_MB_PER_LEVEL)


# Per-user custom daily limits set by an admin (db users columns):
# None = no custom limit for that dimension, -1 = unlimited, otherwise
# the exact cap, replacing base + referral bonus for that dimension.
CUSTOM_UNLIMITED = -1


def _effective_limits(user_id: int | None = None,
                      friends: int | None = None) -> dict:
    """A user's real daily limits.

    Base settings plus referral bonus, unless an admin set a custom
    limit for that dimension (then the custom value wins; -1 stored in
    the database means unlimited and is reported here as None).
    """
    if friends is None:
        friends = db.referral_count(user_id) if user_id is not None else 0
    level, bonus_files, bonus_mb = _referral_bonus(friends)
    needed = None
    if level < REFERRAL_MAX_LEVEL:
        needed = (level + 1) * REFERRAL_FRIENDS_PER_LEVEL - friends
    custom = (db.get_custom_limits(user_id) if user_id is not None
              else {"custom_file_limit": None,
                    "custom_size_limit_mb": None})
    custom_files = custom.get("custom_file_limit")
    custom_mb = custom.get("custom_size_limit_mb")
    if custom_files is None:
        file_limit: int | None = _daily_file_limit() + bonus_files
    elif custom_files == CUSTOM_UNLIMITED:
        file_limit = None
    else:
        file_limit = int(custom_files)
    if custom_mb is None:
        size_limit_mb: int | None = _daily_size_limit_mb() + bonus_mb
    elif custom_mb == CUSTOM_UNLIMITED:
        size_limit_mb = None
    else:
        size_limit_mb = int(custom_mb)
    return {
        "friends": friends,
        "level": level,
        "bonus_files": bonus_files,
        "bonus_mb": bonus_mb,
        "friends_to_next": needed,
        "custom_file_limit": custom_files,
        "custom_size_limit_mb": custom_mb,
        "has_custom": custom_files is not None or custom_mb is not None,
        "file_unlimited": file_limit is None,
        "size_unlimited": size_limit_mb is None,
        "file_limit": file_limit,
        "size_limit_mb": size_limit_mb,
        "size_limit_bytes": (size_limit_mb * 1024 * 1024
                             if size_limit_mb is not None else None),
    }


def _profile_view(user_id: int, lang: str,
                  display_name_: str | None = None,
                  username: str | None = None):
    stats = db.profile_stats(user_id)
    today, total = stats["today"], stats["total"]
    admin = _is_admin(user_id)
    limits = _effective_limits(user_id, friends=stats["referrals"])
    file_limit = limits["file_limit"]
    size_limit = limits["size_limit_bytes"]
    row = db.get_user(user_id) or {}
    name = (row.get("display_name") or display_name_
            or row.get("first_name") or t(lang, "video"))
    uname = username or row.get("username")
    header = f"👤 {name}" + (f" (@{uname})" if uname else "")
    lines = [header, f"🆔 {local_number(lang, user_id)}"]
    meta = []
    if row.get("created_at"):
        meta.append(t(lang, "profile_member_since",
                      date=local_number(lang, str(row["created_at"])[:10])))
    meta.append(t(lang, "profile_language",
                  language=LANGUAGES.get(lang, lang)))
    lines.append(" • ".join(meta))
    if row.get("bio"):
        lines.append(f"📝 {row['bio']}")
    lines += ["─" * 18,
              t(lang, "profile_account_admin" if admin
                else "profile_account_free")]
    if admin:
        lines.append(t(lang, "profile_limit_admin_line"))
    else:
        size_text = (t(lang, "profile_unlimited") if size_limit is None
                     else _format_size(size_limit, lang))
        files_text = (t(lang, "profile_unlimited") if file_limit is None
                      else local_number(lang, file_limit))
        lines.append(t(
            lang,
            "profile_limit_custom_line" if limits["has_custom"]
            else "profile_limit_line",
            size=size_text, files=files_text))
    link = _referral_link(user_id)
    lines.append(t(lang, "profile_referral_line", link=link))
    lines.append(t(lang, "profile_friends_line",
                   count=local_number(lang, stats["referrals"])))
    lines.append(t(lang, "profile_likes_line",
                   count=local_number(lang,
                                      db.total_likes_received(user_id))))
    if not admin and not limits["has_custom"]:
        reward = {
            "level": local_number(lang, limits["level"]),
            "files": local_number(lang, limits["bonus_files"]),
            "size": _format_size(limits["bonus_mb"] * 1024 * 1024, lang),
        }
        if limits["friends_to_next"] is None:
            lines.append(t(lang, "profile_reward_max_line", **reward))
        else:
            lines.append(t(
                lang, "profile_reward_line",
                needed=local_number(lang, limits["friends_to_next"]),
                **reward))
    lines += ["─" * 18, t(lang, "profile_today_title"), ""]
    if admin:
        lines.append(f"📲 {_format_size(today['bytes'], lang)}")
        lines.append(f"📀 {local_number(lang, today['files'])} "
                     f"{t(lang, 'profile_files_word')}")
    else:
        if size_limit is None:
            lines.append(f"📲 {_format_size(today['bytes'], lang)} / "
                         f"{t(lang, 'profile_unlimited')}")
        else:
            lines.append(f"📲 {_format_size(today['bytes'], lang)} / "
                         f"{_format_size(size_limit, lang)}")
            lines.append(progress_bar(
                today["bytes"] / size_limit * 100 if size_limit else 100,
                width=10))
        if file_limit is None:
            lines.append(f"📀 {local_number(lang, today['files'])} / "
                         f"{t(lang, 'profile_unlimited')} "
                         f"{t(lang, 'profile_files_word')}")
        else:
            lines.append(f"📀 {local_number(lang, today['files'])} / "
                         f"{local_number(lang, file_limit)} "
                         f"{t(lang, 'profile_files_word')}")
            lines.append(progress_bar(
                today["files"] / file_limit * 100 if file_limit else 100,
                width=10))
        lines.append(t(
            lang, "profile_remaining",
            files=(t(lang, "profile_unlimited") if file_limit is None
                   else local_number(
                       lang, max(0, file_limit - today["files"]))),
            size=(t(lang, "profile_unlimited") if size_limit is None
                  else _format_size(
                      max(0, size_limit - today["bytes"]), lang))))
    lines.append("")
    for bucket in ("youtube", "tiktok", "instagram", "others"):
        lines.append(f"⚡️ {source_label(lang, bucket)}: "
                     f"{_format_size(today['by_source'][bucket], lang)}")
    lines += ["─" * 18, t(lang, "profile_alltime_title"), "",
              f"📲 {_format_size(total['bytes'], lang)}",
              f"📀 {local_number(lang, total['files'])} "
              f"{t(lang, 'profile_files_word')}", ""]
    for bucket in ("youtube", "tiktok", "instagram", "others"):
        lines.append(f"⚡️ {source_label(lang, bucket)}: "
                     f"{_format_size(total['by_source'][bucket], lang)}")
        if bucket == "youtube":
            lines.append(f"     📺 {t(lang, 'video')}: "
                         f"{_format_size(total['youtube_video'], lang)}")
            lines.append(f"     🎧 {t(lang, 'audio')}: "
                         f"{_format_size(total['youtube_audio'], lang)}")
    if not admin:
        full = ((file_limit is not None
                 and today["files"] >= file_limit)
                or (size_limit is not None
                    and today["bytes"] >= size_limit))
        near = ((file_limit is not None
                 and today["files"] >= file_limit * 0.75)
                or (size_limit is not None
                    and today["bytes"] >= size_limit * 0.75))
        if full:
            lines += ["", t(lang, "profile_limit_full_hint")]
        elif near:
            lines += ["", t(lang, "profile_limit_near_hint")]
    share_url = _invite_share_url(user_id, lang)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "invite_btn"), url=share_url)],
        [
            InlineKeyboardButton(text=t(lang, "downloads_btn"),
                                 callback_data="mydownloads"),
            InlineKeyboardButton(text=t(lang, "my_videos_btn"),
                                 callback_data=f"cvid|{user_id}|0"),
        ],
        [
            InlineKeyboardButton(text=t(lang, "edit_profile_btn"),
                                 callback_data="editprofile"),
            InlineKeyboardButton(text=t(lang, "refresh_btn"),
                                 callback_data="myprofile"),
        ],
    ])
    return "\n".join(lines), keyboard


@router.message(Command("profile", "stats"))
async def profile_cmd(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    lang = _user_lang(user)
    text, keyboard = _profile_view(user.id, lang, user.first_name,
                                   user.username)
    await message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: c.data == "myprofile")
async def on_my_profile(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    text, keyboard = _profile_view(query.from_user.id, lang,
                                   query.from_user.first_name,
                                   query.from_user.username)
    await query.answer()
    if query.message is None:
        return
    try:
        await query.message.edit_text(text, reply_markup=keyboard)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc).lower():
            await query.message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: c.data == "sharephone")
async def on_share_phone(query: CallbackQuery) -> None:
    # The share-phone button is gone; this only cleans up old messages that
    # still carry it: refresh their keyboard and drop any reply keyboard.
    await query.answer()
    if query.message is None:
        return
    lang = _user_lang(query.from_user)
    try:
        await query.message.edit_reply_markup(
            reply_markup=_main_keyboard(lang, query.from_user.id))
    except TelegramBadRequest:
        pass
    await _clear_reply_keyboard(query.message, query.from_user.id,
                                force=True)


@router.message(lambda m: m.contact is not None)
async def on_contact(message: Message) -> None:
    user = message.from_user
    contact = message.contact
    if user is None or contact is None:
        return
    lang = _user_lang(user)
    # Only the sender's own number; never store other people's contacts.
    if contact.user_id != user.id:
        await message.reply(t(lang, "phone_not_own"),
                            reply_markup=ReplyKeyboardRemove())
        return
    phone = (contact.phone_number or "").strip()
    if phone and not phone.startswith("+"):
        phone = "+" + phone
    db.set_phone(user.id, phone, username=user.username,
                 first_name=user.first_name)
    await message.reply(t(lang, "phone_saved"),
                        reply_markup=ReplyKeyboardRemove())


PAGE_SIZE = 10


def _downloads_view(user_id: int, lang: str, page: int, notice: str = ""):
    rows, total = db.list_downloads(user_id, PAGE_SIZE, page * PAGE_SIZE)
    if total == 0:
        text = t(lang, "downloads_empty")
        if notice:
            text = f"{notice}\n\n{text}"
        return text, _main_keyboard(lang, user_id)
    page = clamp_page(total, page, PAGE_SIZE)
    if not rows:  # page emptied by a deletion: reload the clamped page
        rows, total = db.list_downloads(user_id, PAGE_SIZE,
                                        page * PAGE_SIZE)
    buttons = []
    lines = [t(lang, "downloads_title"), ""]
    if notice:
        lines = [notice, ""] + lines
    counts = db.vote_counts([(r["media_id"], r["quality"]) for r in rows])
    for index, row in enumerate(rows):
        number = local_number(lang, page * PAGE_SIZE + index + 1)
        likes, dislikes = counts.get(
            (row["media_id"], str(row["quality"])), (0, 0))
        votes = ""
        if likes or dislikes:
            votes = (f"  👍🏻 {local_number(lang, likes)}"
                     f" • 👎 {local_number(lang, dislikes)}")
        lines.append(f"{number}. " + list_item_text(row, lang) + votes)
        buttons.append([
            InlineKeyboardButton(
                text=f"{number} {button_text(row, lang)}",
                callback_data=f"hist_item|{row['id']}"),
            InlineKeyboardButton(
                text="📤",
                callback_data=f"share|{row['id']}|{page}"),
            InlineKeyboardButton(
                text="🗑️",
                callback_data=f"hist_del|{row['id']}|{page}"),
        ])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text=t(lang, "prev_btn"), callback_data=f"hist|{page - 1}"))
    if (page + 1) * PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(
            text=t(lang, "next_btn"), callback_data=f"hist|{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(
        text=t(lang, "delete_all_btn"),
        callback_data=f"hist_del_all|{page}")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _delete_confirm_view(row: dict, lang: str, page: int):
    text = t(lang, "delete_confirm", title=display_name(row, lang))
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=t(lang, "delete_yes_btn"),
            callback_data=f"hist_del_yes|{row['id']}|{page}")],
        [InlineKeyboardButton(
            text=t(lang, "delete_cancel_btn"),
            callback_data=f"hist|{page}")],
    ])
    return text, keyboard


def _delete_all_confirm_view(lang: str, page: int):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=t(lang, "delete_yes_btn"),
            callback_data="hist_del_all_yes")],
        [InlineKeyboardButton(
            text=t(lang, "delete_cancel_btn"),
            callback_data=f"hist|{page}")],
    ])
    return t(lang, "delete_all_confirm"), keyboard


async def _edit_or_reply(query: CallbackQuery, text: str,
                         keyboard: InlineKeyboardMarkup) -> None:
    if query.message is None:
        return
    try:
        await query.message.edit_text(text, reply_markup=keyboard)
    except TelegramBadRequest:
        await query.message.reply(text, reply_markup=keyboard)


@router.message(Command("downloads"))
async def downloads_cmd(message: Message) -> None:
    lang = _user_lang(message.from_user)
    if message.from_user:
        db.upsert_user(message.from_user.id,
                       username=message.from_user.username,
                       first_name=message.from_user.first_name, language=lang)
    text, keyboard = _downloads_view(message.from_user.id, lang, 0)
    await message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: c.data == "mydownloads")
async def on_my_downloads(query: CallbackQuery) -> None:
    await query.answer()
    if query.message:
        lang = _user_lang(query.from_user)
        text, keyboard = _downloads_view(query.from_user.id, lang, 0)
        await query.message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("hist|"))
async def on_downloads_page(query: CallbackQuery) -> None:
    try:
        page = max(0, int((query.data or "").split("|", 1)[1]))
    except ValueError:
        page = 0
    await query.answer()
    if query.message:
        lang = _user_lang(query.from_user)
        text, keyboard = _downloads_view(query.from_user.id, lang, page)
        try:
            await query.message.edit_text(text, reply_markup=keyboard)
        except TelegramBadRequest:
            await query.message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("hist_del|"))
async def on_download_delete(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        download_id, page = int(parts[1]), max(0, int(parts[2]))
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    row = db.get_download(download_id, query.from_user.id)  # own items only
    if not row:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    await query.answer()
    text, keyboard = _delete_confirm_view(row, lang, page)
    await _edit_or_reply(query, text, keyboard)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("hist_del_yes|"))
async def on_download_delete_yes(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        download_id, page = int(parts[1]), max(0, int(parts[2]))
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    if not db.delete_download(download_id, query.from_user.id):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    await query.answer(t(lang, "deleted_done"))
    _, total = db.list_downloads(query.from_user.id, 1, 0)
    page = clamp_page(total, page, PAGE_SIZE)
    text, keyboard = _downloads_view(query.from_user.id, lang, page,
                                     notice=t(lang, "deleted_done"))
    await _edit_or_reply(query, text, keyboard)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("hist_del_all|"))
async def on_downloads_delete_all(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    try:
        page = max(0, int((query.data or "").split("|", 1)[1]))
    except ValueError:
        page = 0
    await query.answer()
    text, keyboard = _delete_all_confirm_view(lang, page)
    await _edit_or_reply(query, text, keyboard)


@router.callback_query(lambda c: c.data == "hist_del_all_yes")
async def on_downloads_delete_all_yes(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    db.delete_all_downloads(query.from_user.id)
    await query.answer(t(lang, "delete_all_done"))
    text, keyboard = _downloads_view(query.from_user.id, lang, 0,
                                     notice=t(lang, "delete_all_done"))
    await _edit_or_reply(query, text, keyboard)


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("hist_item|"))
async def on_download_item(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    try:
        download_id = int((query.data or "").split("|", 1)[1])
    except ValueError:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    row = db.get_download(download_id, query.from_user.id)
    if not row:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    await query.answer()
    # Re-send purely from Telegram identifiers; nothing is stored locally.
    entry = {"file_id": row["file_id"], "title": row["title"],
             "performer": row.get("performer") or row.get("uploader")}
    cached = db.cache_get(row["media_id"], row["quality"]) or {}
    entry["performer"] = entry["performer"] or cached.get("performer")
    caption = cached.get("caption")
    sent = False
    if row["file_id"]:
        sent, _ = await _send_cached(query.bot, query.from_user.id, entry,
                                     caption, kind=row["kind"])
    if not sent and row["channel_id"] and row["channel_msg_id"]:
        try:
            await query.bot.copy_message(
                chat_id=query.from_user.id, from_chat_id=int(row["channel_id"]),
                message_id=int(row["channel_msg_id"]))
            sent = True
        except (TelegramBadRequest, TelegramForbiddenError):
            sent = False
    if not sent and cached.get("channel_id") and cached.get("channel_msg_id"):
        try:
            await query.bot.copy_message(
                chat_id=query.from_user.id,
                from_chat_id=int(cached["channel_id"]),
                message_id=int(cached["channel_msg_id"]))
            sent = True
        except (TelegramBadRequest, TelegramForbiddenError):
            sent = False
    if not sent and query.message:
        await query.message.reply(t(lang, "resend_failed"))



# -- contacts & sharing ---------------------------------------------------
# Contacts come from the referral relationship (invited + inviter, both
# ways) plus explicit contact_links: an existing user who opens
# someone's invite link, or a contact added by @username / numeric id
# (see db.list_contacts). A downloaded file can be shared with a
# contact right inside the bot: it is re-sent from its Telegram ids,
# recorded in the recipient's history, and counts toward neither user's
# daily download limit. Anti-spam: only real contacts, capped per day.

SHARE_DAILY_LIMIT = 20
CONTACT_PAGE_SIZE = 10


def _contact_label(row: dict, lang: str) -> str:
    name = (row.get("display_name") or row.get("first_name") or "").strip()
    username = (row.get("username") or "").strip()
    if name and username:
        return f"{name} (@{username})"
    if name:
        return name
    if username:
        return f"@{username}"
    return local_number(lang, row.get("user_id") or "")


def _contacts_view(user_id: int, lang: str, page: int = 0,
                   notice: str = ""):
    contacts = db.list_contacts(user_id)
    link = _referral_link(user_id)
    invite = InlineKeyboardButton(text=t(lang, "invite_btn"),
                                  url=_invite_share_url(user_id, lang))
    add_contact = InlineKeyboardButton(
        text=t(lang, "add_contact_btn"), callback_data="addcontact")
    if not contacts:
        text = t(lang, "contacts_empty", link=link)
        if notice:
            text = notice + "\n\n" + text
        return (text, InlineKeyboardMarkup(
            inline_keyboard=[[add_contact], [invite]]))
    page = clamp_page(len(contacts), page, CONTACT_PAGE_SIZE)
    chunk = contacts[page * CONTACT_PAGE_SIZE:(page + 1) * CONTACT_PAGE_SIZE]
    lines = [t(lang, "contacts_title",
               count=local_number(lang, len(contacts))), ""]
    if notice:
        lines = [notice, ""] + lines
    for row in chunk:
        relation = t(lang, {"inviter": "contact_inviter",
                            "invited": "contact_invited"}.get(
                                row.get("relation"), "contact_linked"))
        lines.append(f"👤 {_contact_label(row, lang)} — {relation}")
    lines += ["", t(lang, "contacts_tap_hint")]
    if _is_admin(user_id):
        lines.append("👑 در پروفایل هر مخاطب، مصرف و تنظیم سقف "
                     "روزانه‌اش هم هست.")
    buttons = [[InlineKeyboardButton(
        text=f"👤 {_contact_label(row, lang)}",
        callback_data=f"cprofile|{row['user_id']}")]
        for row in chunk]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text=t(lang, "prev_btn"), callback_data=f"contacts|{page - 1}"))
    if (page + 1) * CONTACT_PAGE_SIZE < len(contacts):
        nav.append(InlineKeyboardButton(
            text=t(lang, "next_btn"), callback_data=f"contacts|{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([add_contact])
    buttons.append([invite])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@router.message(Command("contacts"))
async def contacts_cmd(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    _AWAITING_ADD_CONTACT.pop(user.id, None)
    lang = _user_lang(user)
    db.upsert_user(user.id, username=user.username,
                   first_name=user.first_name, language=lang)
    text, keyboard = _contacts_view(user.id, lang)
    await message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: c.data == "mycontacts")
async def on_my_contacts(query: CallbackQuery) -> None:
    _AWAITING_ADD_CONTACT.pop(query.from_user.id, None)
    await query.answer()
    if query.message:
        lang = _user_lang(query.from_user)
        text, keyboard = _contacts_view(query.from_user.id, lang)
        await query.message.reply(text, reply_markup=keyboard)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("contacts|"))
async def on_contacts_page(query: CallbackQuery) -> None:
    _AWAITING_ADD_CONTACT.pop(query.from_user.id, None)
    try:
        page = max(0, int((query.data or "").split("|", 1)[1]))
    except ValueError:
        page = 0
    await query.answer()
    lang = _user_lang(query.from_user)
    text, keyboard = _contacts_view(query.from_user.id, lang, page)
    await _edit_or_reply(query, text, keyboard)


# Adding a contact by @username / numeric id, for people who already
# use the bot (an invite link only created a contact for brand-new
# users before contact_links existed).
_AWAITING_ADD_CONTACT: dict[int, float] = {}
_AWAITING_ADD_CONTACT_TTL = 300  # seconds


def _awaiting_add_contact(user_id: int | None) -> bool:
    if user_id is None:
        return False
    expiry = _AWAITING_ADD_CONTACT.get(user_id)
    if expiry is None:
        return False
    if time.time() > expiry:
        _AWAITING_ADD_CONTACT.pop(user_id, None)
        return False
    return True


def _stored_lang(user_id: int) -> str:
    lang = languages.get(user_id)
    if lang in LANGUAGES:
        return lang
    row = db.get_user(user_id) or {}
    return row.get("language") if row.get("language") in LANGUAGES else "en"


@router.callback_query(lambda c: c.data == "addcontact")
async def on_add_contact(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    user_id = query.from_user.id
    # One pending typed input at a time.
    _AWAITING_PROFILE_EDIT.pop(user_id, None)
    for name_ in ("_AWAITING_ADMIN_ID", "_AWAITING_CUSTOM_LIMIT",
                  "_AWAITING_SUB_CHANNEL"):
        pending_map = globals().get(name_)
        if isinstance(pending_map, dict):
            pending_map.pop(user_id, None)
    _AWAITING_ADD_CONTACT[user_id] = (
        time.time() + _AWAITING_ADD_CONTACT_TTL)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "delete_cancel_btn"),
                              callback_data="contacts|0")],
    ])
    await query.answer()
    await _edit_or_reply(query, t(lang, "add_contact_prompt"), keyboard)


@router.message(lambda m: bool(m.text) and not m.text.startswith("/")
                and _awaiting_add_contact(
                    m.from_user.id if m.from_user else None))
async def receive_add_contact(message: Message) -> None:
    """Next message: @username or numeric id of an existing bot user."""
    user = message.from_user
    if user is None:
        return
    lang = _user_lang(user)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "delete_cancel_btn"),
                              callback_data="contacts|0")],
    ])
    raw = (message.text or "").strip()
    # Persian/Arabic digits are fine for a numeric id.
    digits = raw.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
                                         "01234567890123456789"))
    target = None
    if re.fullmatch(r"\d{5,15}", digits):
        target = db.get_user(int(digits))
    else:
        match = re.fullmatch(
            r"(?:https?://)?(?:t\.me/|@)?([A-Za-z][A-Za-z0-9_]{4,31})",
            raw)
        if match:
            target = db.find_user_by_username(match.group(1))
        else:
            await message.reply(t(lang, "add_contact_invalid"),
                                reply_markup=keyboard)
            return  # still waiting for a corrected input
    if target is None:
        await message.reply(t(lang, "add_contact_not_found"),
                            reply_markup=keyboard)
        return
    if target["user_id"] == user.id:
        await message.reply(t(lang, "add_contact_self"),
                            reply_markup=keyboard)
        return
    if target.get("blocked_at"):
        await message.reply(
            t(lang, "add_contact_blocked",
              name=_contact_label(target, lang)),
            reply_markup=keyboard)
        return
    db.upsert_user(user.id, username=user.username,
                   first_name=user.first_name, language=lang)
    # Manual add by @username/id only sends a request; they become
    # contacts when the other side accepts. (An invite link still
    # links directly - opening it is the acceptance.)
    result = db.create_contact_request(user.id, target["user_id"])
    if result not in ("created", "pending", "exists"):
        await message.reply(t(lang, "add_contact_not_found"),
                            reply_markup=keyboard)
        return
    _AWAITING_ADD_CONTACT.pop(user.id, None)
    name = _contact_label(target, lang)
    notice = t(lang, {"created": "contact_request_sent",
                      "pending": "contact_request_pending"}.get(
                          result, "contact_already"), name=name)
    if result == "created":
        task = asyncio.create_task(
            _notify_contact_request(message.bot, target["user_id"],
                                    user.id))
        _notify_tasks.add(task)
        task.add_done_callback(_notify_tasks.discard)
    text, kb = _contacts_view(user.id, lang, notice=notice)
    await message.reply(text, reply_markup=kb)


async def _notify_contact_request(bot: Bot, recipient_id: int,
                                  actor_id: int) -> None:
    """Ask someone to accept a contact request; failures are silent.

    The request itself lives in the database, so the accept/decline
    buttons keep working after a bot restart.
    """
    try:
        lang = _stored_lang(recipient_id)
        actor = db.get_user(actor_id) or {}
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=t(lang, "contact_request_accept_btn"),
                callback_data=f"creq_yes|{actor_id}"),
            InlineKeyboardButton(
                text=t(lang, "contact_request_decline_btn"),
                callback_data=f"creq_no|{actor_id}"),
        ]])
        await bot.send_message(
            recipient_id,
            t(lang, "contact_request_notice",
              name=_contact_label(actor, lang)),
            reply_markup=keyboard)
    except Exception:
        logger.info("contact request to %s not delivered", recipient_id)


async def _notify_contact_request_answer(bot: Bot, recipient_id: int,
                                         actor_id: int,
                                         accepted: bool) -> None:
    """Tell the requester the answer; failures are silent."""
    try:
        lang = _stored_lang(recipient_id)
        actor = db.get_user(actor_id) or {}
        await bot.send_message(
            recipient_id,
            t(lang, "contact_request_accepted_notice" if accepted
              else "contact_request_declined_notice",
              name=_contact_label(actor, lang)))
    except Exception:
        logger.info("contact request answer to %s not delivered",
                    recipient_id)


@router.callback_query(
    lambda c: bool(c.data) and (c.data.startswith("creq_yes|")
                                or c.data.startswith("creq_no|")))
async def on_contact_request_answer(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    accept = (query.data or "").startswith("creq_yes|")
    try:
        requester_id = int((query.data or "").split("|", 1)[1])
    except ValueError:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    result = db.answer_contact_request(requester_id, query.from_user.id,
                                       accept)
    if result == "not_pending":
        await query.answer(t(lang, "contact_request_gone"),
                           show_alert=True)
        return
    requester = db.get_user(requester_id) or {}
    name = _contact_label(requester, lang)
    await query.answer()
    task = asyncio.create_task(
        _notify_contact_request_answer(query.bot, requester_id,
                                       query.from_user.id, accept))
    _notify_tasks.add(task)
    task.add_done_callback(_notify_tasks.discard)
    notice = t(lang, "contact_request_accepted_done" if accept
               else "contact_request_declined_done", name=name)
    text, keyboard = _contacts_view(query.from_user.id, lang,
                                    notice=notice)
    await _edit_or_reply(query, text, keyboard)


# -- contact profiles, their videos, and editing your own profile ----------
# Contacts can open each other's profile (edited display name, bio,
# member-since, video count) and browse the video list, receiving items
# right inside the bot. A contact's videos are always visible to their
# contacts - there is no private mode and no approval step. Items taken
# from a profile are recorded
# in the viewer's history with origin='profile', so they never count
# toward the daily download limit, and the same daily anti-spam cap as
# sharing applies to sends from profiles.

PROFILE_NAME_MAX = 50
PROFILE_BIO_MAX = 150
_AWAITING_PROFILE_EDIT: dict[int, tuple[str, float]] = {}
_AWAITING_PROFILE_TTL = 300  # seconds


def _profile_access(viewer_id: int, owner_id: int) -> str:
    """'ok', 'denied' or 'not_found' for a profile's videos.

    Contacts always see each other's videos (no approval, no private
    mode); only non-contacts are turned away.
    """
    if db.get_user(owner_id) is None:
        return "not_found"
    if viewer_id == owner_id or _is_admin(viewer_id):
        return "ok"
    return "ok" if db.is_contact(viewer_id, owner_id) else "denied"


def _contact_profile_view(viewer_id: int, owner_id: int, lang: str,
                          notice: str = ""):
    """A contact's profile page; None when the viewer may not see it."""
    owner = db.get_user(owner_id)
    if owner is None:
        return None
    if viewer_id != owner_id and not _is_admin(viewer_id) \
            and not db.is_contact(viewer_id, owner_id):
        return None
    _, total = db.list_downloads(owner_id, 1, 0)
    lines = [f"👤 {_contact_label(owner, lang)}"]
    if notice:
        lines += ["", notice]
    if owner.get("bio"):
        lines.append(f"📝 {owner['bio']}")
    if owner.get("created_at"):
        lines.append(t(lang, "profile_member_since",
                       date=local_number(lang,
                                         str(owner["created_at"])[:10])))
    lines.append(t(lang, "contact_profile_videos_count",
                   count=local_number(lang, total)))
    lines.append(t(lang, "profile_likes_line",
                   count=local_number(lang,
                                      db.total_likes_received(owner_id))))
    buttons = [[InlineKeyboardButton(
        text=t(lang, "contact_videos_btn"),
        callback_data=f"cvid|{owner_id}|0")]]
    if viewer_id == owner_id:
        buttons.append([InlineKeyboardButton(
            text=t(lang, "edit_profile_btn"),
            callback_data="editprofile")])
    if _is_admin(viewer_id):
        # Keep the admin custom-limit section on the same page.
        stats = db.get_user_stats(owner_id) or {}
        limits = _effective_limits(
            owner_id, friends=stats.get("referral_count", 0))
        usage = db.usage_today(owner_id)
        lines += [
            "",
            f"☀️ مصرف امروز: {usage['files']} فایل • "
            f"{_format_size(usage['bytes'], 'fa')}",
            f"🔐 سقف مؤثر روزانه: {_files_limit_fa(limits)} • "
            f"{_size_limit_fa(limits)}",
            f"منشأ سقف: {_limit_source_fa(limits)}",
        ]
        if _is_admin(owner_id):
            lines.append("👑 این کاربر ادمین است و سقف روزانه ندارد؛ "
                         "تنظیم سقف اختصاصی روی ادمین اعمال نمی‌شود.")
        else:
            buttons.append([InlineKeyboardButton(
                text="🎚 تغییر تعداد فایل روزانه",
                callback_data=f"adm_cl_files|{owner_id}")])
            buttons.append([InlineKeyboardButton(
                text="🎚 تغییر حجم روزانه",
                callback_data=f"adm_cl_size|{owner_id}")])
            if limits["has_custom"]:
                buttons.append([InlineKeyboardButton(
                    text="↩️ بازگرداندن به حالت عادی (پایه + پاداش دعوت)",
                    callback_data=f"adm_cl_reset|{owner_id}")])
    if viewer_id != owner_id and db.is_contact(viewer_id, owner_id):
        buttons.append([InlineKeyboardButton(
            text=t(lang, "remove_contact_btn"),
            callback_data=f"rmcontact|{owner_id}")])
    buttons.append([InlineKeyboardButton(
        text=t(lang, "back_contacts_btn"), callback_data="contacts|0")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cprofile|"))
async def on_contact_profile(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    try:
        owner_id = int((query.data or "").split("|", 1)[1])
    except ValueError:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    view = _contact_profile_view(query.from_user.id, owner_id, lang)
    if view is None:
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
        return
    await query.answer()
    await _edit_or_reply(query, view[0], view[1])


async def _notify_contact_removed(bot: Bot, recipient_id: int,
                                  actor_id: int) -> None:
    """Tell someone they were removed; failures are silent."""
    try:
        lang = _stored_lang(recipient_id)
        actor = db.get_user(actor_id) or {}
        await bot.send_message(
            recipient_id,
            t(lang, "contact_removed_notice",
              name=_contact_label(actor, lang)))
    except Exception:
        logger.info("contact removal notice to %s not delivered",
                    recipient_id)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("rmcontact|"))
async def on_remove_contact_ask(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    try:
        owner_id = int((query.data or "").split("|", 1)[1])
    except ValueError:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    owner = db.get_user(owner_id)
    if owner is None or not db.is_contact(query.from_user.id, owner_id):
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=t(lang, "remove_contact_yes_btn"),
            callback_data=f"rmcontact_yes|{owner_id}")],
        [InlineKeyboardButton(
            text=t(lang, "delete_cancel_btn"),
            callback_data=f"cprofile|{owner_id}")],
    ])
    await query.answer()
    await _edit_or_reply(
        query,
        t(lang, "remove_contact_confirm",
          name=_contact_label(owner, lang)),
        keyboard)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("rmcontact_yes|"))
async def on_remove_contact_confirm(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    try:
        owner_id = int((query.data or "").split("|", 1)[1])
    except ValueError:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    owner = db.get_user(owner_id) or {}
    result = db.remove_contact(query.from_user.id, owner_id)
    if result != "removed":
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
        return
    await query.answer()
    task = asyncio.create_task(
        _notify_contact_removed(query.bot, owner_id, query.from_user.id))
    _notify_tasks.add(task)
    task.add_done_callback(_notify_tasks.discard)
    notice = t(lang, "contact_removed_done",
               name=_contact_label(owner, lang))
    text, keyboard = _contacts_view(query.from_user.id, lang,
                                    notice=notice)
    await _edit_or_reply(query, text, keyboard)


def _contact_videos_view(viewer_id: int, owner_id: int, lang: str,
                         page: int = 0):
    """(status, text, keyboard); status 'ok'/'denied'/'not_found'."""
    owner = db.get_user(owner_id) or {}
    access = _profile_access(viewer_id, owner_id)
    back = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=t(lang, "back_profile_btn"),
            callback_data=("myprofile" if viewer_id == owner_id
                           else f"cprofile|{owner_id}")),
         InlineKeyboardButton(
            text=t(lang, "back_contacts_btn"), callback_data="contacts|0")],
    ])
    if access != "ok":
        return access, t(lang, "contact_not_allowed"), back
    name = _contact_label(owner, lang)
    rows, total = db.list_downloads(owner_id, PAGE_SIZE, page * PAGE_SIZE)
    if total == 0:
        return "ok", t(lang, "profile_videos_empty", name=name), back
    page = clamp_page(total, page, PAGE_SIZE)
    if not rows:
        rows, total = db.list_downloads(owner_id, PAGE_SIZE,
                                        page * PAGE_SIZE)
    lines = [t(lang, "profile_videos_title", name=name), ""]
    buttons = []
    pairs = [(r["media_id"], r["quality"]) for r in rows]
    views = db.view_counts(pairs)
    for index, row in enumerate(rows):
        number = local_number(lang, page * PAGE_SIZE + index + 1)
        icon = "🎵" if row.get("kind") == "audio" else "🎬"
        count = views.get((row["media_id"], str(row["quality"])), 0)
        # Simple rows only: number, title, view count. Likes/dislikes
        # and the rest of the details live on the video page.
        lines.append(
            f"{number}. {icon} "
            f"{truncate_words(display_name(row, lang), 50)}"
            f"  👁 {local_number(lang, count)}")
        buttons.append([InlineKeyboardButton(
            text=f"{number} {button_text(row, lang)}",
            callback_data=f"cvid_open|{owner_id}|{row['id']}|{page}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text=t(lang, "prev_btn"),
            callback_data=f"cvid|{owner_id}|{page - 1}"))
    if (page + 1) * PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(
            text=t(lang, "next_btn"),
            callback_data=f"cvid|{owner_id}|{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton(
            text=t(lang, "back_profile_btn"),
            callback_data=("myprofile" if viewer_id == owner_id
                           else f"cprofile|{owner_id}")),
        InlineKeyboardButton(
            text=t(lang, "back_contacts_btn"), callback_data="contacts|0"),
    ])
    return ("ok", "\n".join(lines),
            InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid|"))
async def on_contact_videos(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id = int(parts[1])
        page = max(0, int(parts[2])) if len(parts) > 2 else 0
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status, text, keyboard = _contact_videos_view(
        query.from_user.id, owner_id, lang, page)
    if status != "ok":
        await query.answer(text, show_alert=True)
        return
    await query.answer()
    await _edit_or_reply(query, text, keyboard)


def _contact_video_page(viewer_id: int, owner_id: int, download_id: int,
                        lang: str, page: int = 0,
                        count_view: bool = False):
    """(status, text, keyboard) for one video opened from a list.

    Like/dislike, add-to-my-list and receive all live here; the back
    button returns to the same list page the viewer came from.
    """
    access = _profile_access(viewer_id, owner_id)
    if access != "ok":
        return access, t(lang, "contact_not_allowed"), None
    row = db.get_download(download_id, owner_id)
    if not row:
        return "not_found", t(lang, "invalid_request"), None
    owner = db.get_user(owner_id) or {}
    pair = (row["media_id"], str(row["quality"]))
    likes, dislikes = db.vote_counts([pair]).get(pair, (0, 0))
    if count_view and viewer_id != owner_id:
        # Opening the page is a view (owner excluded; repeat taps by
        # the same viewer within an hour count once, see record_view).
        views = db.record_view(viewer_id, row["media_id"], row["quality"])
    else:
        views = db.view_counts([pair]).get(pair, 0)
    vote = db.user_votes(viewer_id, [pair]).get(pair, 0)
    icon = "🎵" if row.get("kind") == "audio" else "🎬"
    lines = [f"{icon} {display_name(row, lang)}"]
    meta = meta_line(row, lang)
    if meta:
        lines.append(meta)
    if viewer_id != owner_id:
        lines.append(t(lang, "profile_from_line",
                       name=_contact_label(owner, lang)))
    if row.get("size_bytes"):
        lines.append(f"📦 {format_bytes(row['size_bytes'], lang)}")
    lines += ["", t(lang, "video_votes_line",
                    likes=local_number(lang, likes),
                    dislikes=local_number(lang, dislikes),
                    views=local_number(lang, views))]
    like_text = (f"{'✅ ' if vote == 1 else ''}{t(lang, 'like_btn')} "
                 f"({local_number(lang, likes)})")
    dislike_text = (f"{'✅ ' if vote == -1 else ''}"
                    f"{t(lang, 'dislike_btn')} "
                    f"({local_number(lang, dislikes)})")
    buttons = [[
        InlineKeyboardButton(
            text=like_text,
            callback_data=f"cvid_vote|{owner_id}|{download_id}|{page}|1"),
        InlineKeyboardButton(
            text=dislike_text,
            callback_data=f"cvid_vote|{owner_id}|{download_id}|{page}|-1"),
    ]]
    if viewer_id != owner_id:
        in_list = db.has_download(viewer_id, row["media_id"],
                                  row["quality"])
        buttons.append([InlineKeyboardButton(
            text=(t(lang, "already_in_list") if in_list
                  else t(lang, "add_to_list_btn")),
            callback_data=f"cvid_add|{owner_id}|{download_id}|{page}")])
    else:
        buttons.append([
            InlineKeyboardButton(
                text=t(lang, "share_btn"),
                callback_data=f"share|{download_id}|{page}"),
            InlineKeyboardButton(
                text=t(lang, "delete_item_btn"),
                callback_data=f"hist_del|{download_id}|{page}"),
        ])
    buttons.append([InlineKeyboardButton(
        text=t(lang, "get_video_btn"),
        callback_data=f"cvid_item|{owner_id}|{download_id}|{page}")])
    buttons.append([InlineKeyboardButton(
        text=t(lang, "back_list_btn"),
        callback_data=f"cvid|{owner_id}|{page}")])
    return ("ok", "\n".join(lines),
            InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid_open|"))
async def on_contact_video_open(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id, download_id = int(parts[1]), int(parts[2])
        page = max(0, int(parts[3])) if len(parts) > 3 else 0
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status, text, keyboard = _contact_video_page(
        query.from_user.id, owner_id, download_id, lang, page,
        count_view=True)
    if status != "ok" or keyboard is None:
        await query.answer(text, show_alert=True)
        return
    await query.answer()
    await _edit_or_reply(query, text, keyboard)


async def _send_profile_item(bot: Bot, viewer_id: int, owner_id: int,
                             download_id: int) -> str:
    """Send one item from a contact's profile to the viewer.

    Returns 'ok', 'denied', 'not_found', 'limit' or 'failed'.
    Recorded in the viewer's history with origin='profile' (never
    counts toward the daily limit); the daily share cap doubles as the
    anti-spam cap here. Taking your own item just re-sends it.
    """
    access = _profile_access(viewer_id, owner_id)
    if access != "ok":
        return access
    row = db.get_download(download_id, owner_id)
    if not row:
        return "not_found"
    if viewer_id != owner_id \
            and db.count_shares_today(viewer_id) >= SHARE_DAILY_LIMIT:
        return "limit"
    viewer = db.get_user(viewer_id) or {}
    viewer_lang = languages.get(viewer_id) or viewer.get("language") or "en"
    if viewer_lang not in LANGUAGES:
        viewer_lang = "en"
    owner = db.get_user(owner_id) or {}
    cached = db.cache_get(row["media_id"], row["quality"]) or {}
    caption = _append_caption_line(
        cached.get("caption"), row.get("title"),
        t(viewer_lang, "profile_from_line",
          name=_contact_label(owner, viewer_lang)))
    entry = {"file_id": row.get("file_id") or cached.get("file_id"),
             "title": row.get("title"),
             "performer": row.get("performer") or cached.get("performer")}
    sent = False
    size = row.get("size_bytes") or cached.get("size_bytes")
    if entry["file_id"]:
        sent, sent_size = await _send_cached(
            bot, viewer_id, entry, caption, kind=row["kind"])
        size = size or sent_size
    channel_id = row.get("channel_id") or cached.get("channel_id")
    channel_msg_id = row.get("channel_msg_id") or cached.get("channel_msg_id")
    if not sent and channel_id and channel_msg_id:
        try:
            await bot.copy_message(
                chat_id=viewer_id, from_chat_id=int(channel_id),
                message_id=int(channel_msg_id), caption=caption)
            sent = True
        except (TelegramBadRequest, TelegramForbiddenError):
            sent = False
    if not sent:
        return "failed"
    if viewer_id != owner_id:
        db.record_view(viewer_id, row["media_id"], row["quality"])
        new_id = db.record_download(
            viewer_id, row["media_id"], row["quality"], kind=row["kind"],
            title=row.get("title"), performer=row.get("performer"),
            uploader=row.get("uploader"), duration=row.get("duration"),
            source=row.get("source"), upload_date=row.get("upload_date"),
            source_url=row.get("source_url"), file_id=entry["file_id"],
            channel_id=int(channel_id) if channel_id else None,
            channel_msg_id=int(channel_msg_id) if channel_msg_id else None,
            size_bytes=size, origin="profile", shared_from=owner_id)
        db.record_share(viewer_id, viewer_id, download_id, new_id)
    return "ok"


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid_item|"))
async def on_contact_video_item(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id, download_id = int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status = await _send_profile_item(
        query.bot, query.from_user.id, owner_id, download_id)
    if status == "ok":
        await query.answer()
    elif status == "limit":
        await query.answer(
            t(lang, "profile_limit",
              limit=local_number(lang, SHARE_DAILY_LIMIT)),
            show_alert=True)
    elif status == "denied":
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
    elif status == "failed":
        await query.answer(t(lang, "profile_send_failed"),
                           show_alert=True)
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)


async def _vote_profile_item(bot: Bot, viewer_id: int, owner_id: int,
                             download_id: int, desired: int) -> str:
    """Toggle the viewer's like (1) or dislike (-1) on one item.

    Returns 'liked', 'unliked', 'disliked', 'undisliked', 'denied' or
    'not_found'. Like and dislike exclude each other; tapping the
    current vote removes it. The owner gets a short notice on a new
    like, but only the first time this liker likes this video in
    their list, so toggling cannot spam them. Dislikes never notify.
    Voting on your own item just toggles it without a notice.
    """
    if _profile_access(viewer_id, owner_id) != "ok":
        return "denied"
    row = db.get_download(download_id, owner_id)
    if not row:
        return "not_found"
    vote, _likes, _dislikes = db.toggle_vote(
        viewer_id, row["media_id"], row["quality"], desired)
    if vote == 1 and viewer_id != owner_id \
            and db.claim_like_notification(
                viewer_id, row["media_id"], row["quality"], owner_id):
        owner = db.get_user(owner_id) or {}
        owner_lang = languages.get(owner_id) or owner.get("language") or "en"
        if owner_lang not in LANGUAGES:
            owner_lang = "en"
        viewer = db.get_user(viewer_id) or {}
        try:
            await bot.send_message(
                owner_id,
                t(owner_lang, "like_notice",
                  name=_contact_label(viewer, owner_lang),
                  title=display_name(row, owner_lang)))
        except (TelegramBadRequest, TelegramForbiddenError):
            pass  # owner blocked the bot; the like still counts
    if vote == 1:
        return "liked"
    if vote == -1:
        return "disliked"
    return "unliked" if desired == 1 else "undisliked"


async def _like_profile_item(bot: Bot, viewer_id: int, owner_id: int,
                             download_id: int) -> str:
    """Backward-compatible like toggle (old inline buttons)."""
    return await _vote_profile_item(bot, viewer_id, owner_id,
                                    download_id, 1)


def _add_profile_item_to_list(viewer_id: int, owner_id: int,
                              download_id: int) -> str:
    """Copy one item from a contact's list into the viewer's own list.

    No file is sent; the history row carries the same Telegram ids and
    metadata with origin='profile', so it never counts toward the daily
    limit. Returns 'added', 'exists', 'denied' or 'not_found'.
    """
    if _profile_access(viewer_id, owner_id) != "ok":
        return "denied"
    row = db.get_download(download_id, owner_id)
    if not row:
        return "not_found"
    if db.has_download(viewer_id, row["media_id"], row["quality"]):
        return "exists"
    cached = db.cache_get(row["media_id"], row["quality"]) or {}
    channel_id = row.get("channel_id") or cached.get("channel_id")
    channel_msg_id = row.get("channel_msg_id") or cached.get("channel_msg_id")
    db.record_download(
        viewer_id, row["media_id"], row["quality"], kind=row["kind"],
        title=row.get("title"), performer=row.get("performer"),
        uploader=row.get("uploader"), duration=row.get("duration"),
        source=row.get("source"), upload_date=row.get("upload_date"),
        source_url=row.get("source_url"),
        file_id=row.get("file_id") or cached.get("file_id"),
        channel_id=int(channel_id) if channel_id else None,
        channel_msg_id=int(channel_msg_id) if channel_msg_id else None,
        size_bytes=row.get("size_bytes") or cached.get("size_bytes"),
        origin="profile", shared_from=owner_id)
    return "added"


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid_vote|"))
async def on_contact_video_vote(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id, download_id = int(parts[1]), int(parts[2])
        page = max(0, int(parts[3])) if len(parts) > 3 else 0
        desired = int(parts[4]) if len(parts) > 4 else 1
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    if desired not in (1, -1):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status = await _vote_profile_item(
        query.bot, query.from_user.id, owner_id, download_id, desired)
    if status in ("liked", "unliked", "disliked", "undisliked"):
        await query.answer({"liked": "👍🏻", "unliked": "👍🏻",
                            "disliked": "👎",
                            "undisliked": "👍🏻"}[status])
        _status, text, keyboard = _contact_video_page(
            query.from_user.id, owner_id, download_id, lang, page)
        if keyboard is not None:
            await _edit_or_reply(query, text, keyboard)
    elif status == "denied":
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid_like|"))
async def on_contact_video_like(query: CallbackQuery) -> None:
    # Old buttons in existing chats: same as tapping Like, then the
    # refreshed video page is shown.
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id, download_id = int(parts[1]), int(parts[2])
        page = max(0, int(parts[3])) if len(parts) > 3 else 0
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status = await _like_profile_item(
        query.bot, query.from_user.id, owner_id, download_id)
    if status in ("liked", "unliked"):
        await query.answer("👍🏻")
        _status, text, keyboard = _contact_video_page(
            query.from_user.id, owner_id, download_id, lang, page)
        if keyboard is not None:
            await _edit_or_reply(query, text, keyboard)
    elif status == "denied":
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("cvid_add|"))
async def on_contact_video_add(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        owner_id, download_id = int(parts[1]), int(parts[2])
        page = max(0, int(parts[3])) if len(parts) > 3 else 0
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status = _add_profile_item_to_list(
        query.from_user.id, owner_id, download_id)
    if status == "added":
        await query.answer(t(lang, "added_to_list"), show_alert=True)
        _status, text, keyboard = _contact_video_page(
            query.from_user.id, owner_id, download_id, lang, page)
        if keyboard is not None:
            await _edit_or_reply(query, text, keyboard)
    elif status == "exists":
        await query.answer(t(lang, "already_in_list"), show_alert=True)
    elif status == "denied":
        await query.answer(t(lang, "contact_not_allowed"),
                           show_alert=True)
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)


def _edit_profile_view(user_id: int, lang: str, notice: str = ""):
    row = db.get_user(user_id) or {}
    name = (row.get("display_name") or row.get("first_name")
            or local_number(lang, user_id))
    lines = [t(lang, "edit_profile_title"), ""]
    if notice:
        lines += [notice, ""]
    lines.append(t(lang, "edit_profile_name_line", name=name))
    lines.append(t(lang, "edit_profile_bio_line", bio=row["bio"])
                 if row.get("bio") else t(lang, "edit_profile_bio_empty"))
    buttons = [[InlineKeyboardButton(
        text=t(lang, "edit_name_btn"), callback_data="ep_name")]]
    if row.get("display_name"):
        buttons.append([InlineKeyboardButton(
            text=t(lang, "reset_name_btn"),
            callback_data="ep_name_reset")])
    buttons.append([InlineKeyboardButton(
        text=t(lang, "edit_bio_btn"), callback_data="ep_bio")])
    if row.get("bio"):
        buttons.append([InlineKeyboardButton(
            text=t(lang, "delete_bio_btn"), callback_data="ep_bio_del")])
    buttons.append([InlineKeyboardButton(
        text=t(lang, "back_profile_btn"), callback_data="myprofile")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _awaiting_profile_edit(user_id: int | None):
    if user_id is None:
        return None
    entry = _AWAITING_PROFILE_EDIT.get(user_id)
    if entry is None:
        return None
    if time.time() > entry[1]:
        _AWAITING_PROFILE_EDIT.pop(user_id, None)
        return None
    return entry


@router.callback_query(lambda c: c.data == "editprofile")
async def on_edit_profile(query: CallbackQuery) -> None:
    _AWAITING_PROFILE_EDIT.pop(query.from_user.id, None)
    await query.answer()
    lang = _user_lang(query.from_user)
    text, keyboard = _edit_profile_view(query.from_user.id, lang)
    await _edit_or_reply(query, text, keyboard)


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("ep_"))
async def on_edit_profile_action(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    user_id = query.from_user.id
    action = query.data or ""
    if action in ("ep_name", "ep_bio"):
        field = "name" if action == "ep_name" else "bio"
        # One pending typed input at a time.
        for name_ in ("_AWAITING_ADMIN_ID", "_AWAITING_CUSTOM_LIMIT",
                      "_AWAITING_SUB_CHANNEL", "_AWAITING_ADD_CONTACT"):
            pending_map = globals().get(name_)
            if isinstance(pending_map, dict):
                pending_map.pop(user_id, None)
        _AWAITING_PROFILE_EDIT[user_id] = (
            field, time.time() + _AWAITING_PROFILE_TTL)
        prompt = t(lang, "edit_name_prompt" if field == "name"
                   else "edit_bio_prompt",
                   limit=local_number(
                       lang, PROFILE_NAME_MAX if field == "name"
                       else PROFILE_BIO_MAX))
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "delete_cancel_btn"),
                                  callback_data="editprofile")],
        ])
        await query.answer()
        await _edit_or_reply(query, prompt, keyboard)
        return
    _AWAITING_PROFILE_EDIT.pop(user_id, None)
    notice = ""
    if action == "ep_name_reset":
        db.set_display_name(user_id, None)
        notice = t(lang, "edit_name_reset_done")
    elif action == "ep_bio_del":
        db.set_bio(user_id, None)
        notice = t(lang, "edit_bio_deleted")
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    await query.answer(notice)
    text, keyboard = _edit_profile_view(user_id, lang, notice)
    await _edit_or_reply(query, text, keyboard)


@router.message(lambda m: bool(m.text) and not m.text.startswith("/")
                and _awaiting_profile_edit(
                    m.from_user.id if m.from_user else None) is not None)
async def receive_profile_edit(message: Message) -> None:
    """Next message from a user editing their display name or bio."""
    user = message.from_user
    if user is None:
        return
    entry = _awaiting_profile_edit(user.id)
    if entry is None:
        return
    field = entry[0]
    lang = _user_lang(user)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "delete_cancel_btn"),
                              callback_data="editprofile")],
    ])
    raw = (message.text or "").strip()
    if field == "name":
        value = " ".join(raw.split())
        if not value:
            await message.reply(t(lang, "edit_invalid_empty"),
                                reply_markup=keyboard)
            return  # still waiting for a corrected input
        if len(value) > PROFILE_NAME_MAX:
            await message.reply(
                t(lang, "edit_name_too_long",
                  limit=local_number(lang, PROFILE_NAME_MAX)),
                reply_markup=keyboard)
            return
        db.upsert_user(user.id, username=user.username,
                       first_name=user.first_name, language=lang)
        db.set_display_name(user.id, value)
        notice = t(lang, "edit_name_saved")
    else:
        value = raw
        if not value:
            await message.reply(t(lang, "edit_invalid_empty"),
                                reply_markup=keyboard)
            return
        if len(value) > PROFILE_BIO_MAX:
            await message.reply(
                t(lang, "edit_bio_too_long",
                  limit=local_number(lang, PROFILE_BIO_MAX)),
                reply_markup=keyboard)
            return
        db.upsert_user(user.id, username=user.username,
                       first_name=user.first_name, language=lang)
        db.set_bio(user.id, value)
        notice = t(lang, "edit_bio_saved")
    _AWAITING_PROFILE_EDIT.pop(user.id, None)
    text, kb = _edit_profile_view(user.id, lang, notice)
    await message.reply(text, reply_markup=kb)


def _share_picker_view(user_id: int, lang: str, download_id: int,
                       page: int = 0):
    """Contact picker for sharing one history item (None if not owned)."""
    row = db.get_download(download_id, user_id)
    if not row:
        return None
    contacts = db.list_contacts(user_id)
    if not contacts:
        link = _referral_link(user_id)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "invite_btn"),
                                  url=_invite_share_url(user_id, lang))],
            [InlineKeyboardButton(text=t(lang, "delete_cancel_btn"),
                                  callback_data="share_cancel")],
        ])
        return t(lang, "share_no_contacts", link=link), keyboard
    page = clamp_page(len(contacts), page, CONTACT_PAGE_SIZE)
    chunk = contacts[page * CONTACT_PAGE_SIZE:(page + 1) * CONTACT_PAGE_SIZE]
    buttons = [[InlineKeyboardButton(
        text=f"👤 {_contact_label(contact, lang)}",
        callback_data=f"share_to|{download_id}|{contact['user_id']}")]
        for contact in chunk]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text=t(lang, "prev_btn"),
            callback_data=f"share|{download_id}|{page - 1}"))
    if (page + 1) * CONTACT_PAGE_SIZE < len(contacts):
        nav.append(InlineKeyboardButton(
            text=t(lang, "next_btn"),
            callback_data=f"share|{download_id}|{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(
        text=t(lang, "delete_cancel_btn"), callback_data="share_cancel")])
    text = t(lang, "share_pick_title", title=display_name(row, lang))
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("share|"))
async def on_share_pick(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        download_id = int(parts[1])
        page = max(0, int(parts[2])) if len(parts) > 2 else 0
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    view = _share_picker_view(query.from_user.id, lang, download_id, page)
    if view is None:
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    await query.answer()
    if query.message:
        await query.message.reply(view[0], reply_markup=view[1])


@router.callback_query(lambda c: c.data == "share_cancel")
async def on_share_cancel(query: CallbackQuery) -> None:
    await query.answer()
    if query.message:
        try:
            await query.message.delete()
        except TelegramBadRequest:
            pass


def _append_caption_line(original: str | None, title: str | None,
                         line: str) -> str:
    """Original caption kept, one line appended, 1024-char cap honored."""
    base = (original or title or "").strip()
    if not base:
        return line
    caption = f"{base}\n\n{line}"
    if len(caption) <= 1024:
        return caption
    keep = max(0, 1024 - len(line) - 3)
    return f"{base[:keep].rstrip()}…\n\n{line}"


def _share_caption(original: str | None, title: str | None,
                   sender_name: str, recipient_lang: str) -> str:
    return _append_caption_line(
        original, title,
        t(recipient_lang, "share_received_line", name=sender_name))


async def _share_download(bot: Bot, sender_id: int, download_id: int,
                          recipient_id: int) -> tuple[str, str]:
    """Share one of the sender's history items with a contact.

    Returns (status, recipient_label): status is "ok", "not_found",
    "not_contact", "limit" or "failed". On success the item is recorded
    in the recipient's history with origin='share', so it counts toward
    neither user's daily download limit.
    """
    sender = db.get_user(sender_id) or {}
    sender_lang = languages.get(sender_id) or sender.get("language") or "en"
    recipient = db.get_user(recipient_id) or {}
    label = _contact_label(recipient, sender_lang) if recipient else ""
    row = db.get_download(download_id, sender_id)  # own items only
    if not row:
        return "not_found", label
    if not db.is_contact(sender_id, recipient_id):
        return "not_contact", label
    if db.count_shares_today(sender_id) >= SHARE_DAILY_LIMIT:
        return "limit", label
    recipient_lang = (languages.get(recipient_id)
                      or recipient.get("language") or "en")
    if recipient_lang not in LANGUAGES:
        recipient_lang = "en"
    sender_name = _contact_label(sender, recipient_lang) if sender else ""
    cached = db.cache_get(row["media_id"], row["quality"]) or {}
    caption = _share_caption(cached.get("caption"), row.get("title"),
                             sender_name, recipient_lang)
    entry = {"file_id": row.get("file_id") or cached.get("file_id"),
             "title": row.get("title"),
             "performer": row.get("performer") or cached.get("performer")}
    sent = False
    size = row.get("size_bytes") or cached.get("size_bytes")
    if entry["file_id"]:
        sent, sent_size = await _send_cached(
            bot, recipient_id, entry, caption, kind=row["kind"])
        size = size or sent_size
    channel_id = row.get("channel_id") or cached.get("channel_id")
    channel_msg_id = row.get("channel_msg_id") or cached.get("channel_msg_id")
    if not sent and channel_id and channel_msg_id:
        try:
            await bot.copy_message(
                chat_id=recipient_id, from_chat_id=int(channel_id),
                message_id=int(channel_msg_id), caption=caption)
            sent = True
        except (TelegramBadRequest, TelegramForbiddenError):
            sent = False
    if not sent:
        return "failed", label
    recipient_download_id = db.record_download(
        recipient_id, row["media_id"], row["quality"], kind=row["kind"],
        title=row.get("title"), performer=row.get("performer"),
        uploader=row.get("uploader"), duration=row.get("duration"),
        source=row.get("source"), upload_date=row.get("upload_date"),
        source_url=row.get("source_url"), file_id=entry["file_id"],
        channel_id=int(channel_id) if channel_id else None,
        channel_msg_id=int(channel_msg_id) if channel_msg_id else None,
        size_bytes=size, origin="share", shared_from=sender_id)
    db.record_share(sender_id, recipient_id, download_id,
                    recipient_download_id)
    return "ok", label


@router.callback_query(
    lambda c: bool(c.data) and c.data.startswith("share_to|"))
async def on_share_to(query: CallbackQuery) -> None:
    lang = _user_lang(query.from_user)
    parts = (query.data or "").split("|")
    try:
        download_id, recipient_id = int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        await query.answer(t(lang, "invalid_request"), show_alert=True)
        return
    status, label = await _share_download(
        query.bot, query.from_user.id, download_id, recipient_id)
    if status == "ok":
        text = t(lang, "share_done", name=label)
        await query.answer(text)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=t(lang, "downloads_btn"),
                                 callback_data="mydownloads"),
            InlineKeyboardButton(text=t(lang, "contacts_btn"),
                                 callback_data="mycontacts"),
        ]])
        await _edit_or_reply(query, text, keyboard)
    elif status == "limit":
        await query.answer(
            t(lang, "share_limit",
              limit=local_number(lang, SHARE_DAILY_LIMIT)),
            show_alert=True)
    elif status == "not_contact":
        await query.answer(t(lang, "share_not_contact"), show_alert=True)
    elif status == "failed":
        await query.answer(t(lang, "share_failed", name=label),
                           show_alert=True)
    else:
        await query.answer(t(lang, "invalid_request"), show_alert=True)


# -- admins + daily limit --------------------------------------------------
# Admins come from ADMIN_IDS env and/or data/admins.json (JSON list of
# numeric Telegram ids). The file is re-read on every check, so adding an
# admin needs no restart. No admin id is hardcoded.

def _admins_path() -> Path:
    return settings.data_dir / "admins.json"


def _file_admin_ids(path: Path | None = None) -> list[int]:
    """Admin ids stored in admins.json (ordered, de-duplicated)."""
    path = path or _admins_path()
    try:
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                ids: list[int] = []
                for item in loaded:
                    if isinstance(item, int) or str(item).isdigit():
                        value = int(item)
                        if value not in ids:
                            ids.append(value)
                return ids
    except Exception:
        logger.exception("could not read admins.json")
    return []


def _write_admin_ids(ids: list[int], path: Path | None = None) -> None:
    """Atomically rewrite admins.json as a JSON list of numeric ids."""
    path = path or _admins_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(ids) + "\n", encoding="utf-8")
    tmp.replace(path)


def add_admin_id(new_id: int, path: Path | None = None,
                 env_ids: set[int] | None = None) -> str:
    """Add an admin to admins.json. Returns 'added' or 'exists'."""
    env = set(settings.admin_ids) if env_ids is None else set(env_ids)
    current = _file_admin_ids(path)
    if new_id in current or new_id in env:
        return "exists"
    current.append(new_id)
    _write_admin_ids(current, path)
    return "added"


def remove_admin_id(target_id: int, actor_id: int,
                    path: Path | None = None,
                    env_ids: set[int] | None = None) -> str:
    """Remove an admin from admins.json.

    Returns 'removed', 'self' (cannot remove yourself), 'last' (cannot
    remove the last remaining admin), 'env' (defined via ADMIN_IDS, not
    removable from the panel) or 'not_found'.
    """
    env = set(settings.admin_ids) if env_ids is None else set(env_ids)
    current = _file_admin_ids(path)
    if target_id == actor_id:
        return "self"
    if target_id in env and target_id not in current:
        return "env"
    if target_id not in current:
        return "not_found"
    if len(set(current) | env) <= 1:
        return "last"
    _write_admin_ids([i for i in current if i != target_id], path)
    return "removed"


def _admin_ids() -> set[int]:
    return set(settings.admin_ids) | set(_file_admin_ids())


def _is_admin(user_id: int | None) -> bool:
    return user_id is not None and user_id in _admin_ids()


def _daily_file_limit() -> int:
    return db.daily_file_limit(settings.daily_file_limit)


def _daily_size_limit_mb() -> int:
    return db.daily_size_limit_mb(settings.daily_size_limit_mb)


def _daily_size_limit_bytes() -> int:
    return _daily_size_limit_mb() * 1024 * 1024


def _limit_status(user_id: int,
                  approx_size: int | None = None) -> str | None:
    """Which daily limit blocks this user, if any.

    Returns "files" (file count reached), "size" (byte quota reached),
    "too_big" (this file's approximate size exceeds what is left
    today) or None. Admins are exempt. Cache deliveries count too,
    and deleting history items does not free quota.
    """
    if _is_admin(user_id):
        return None
    limits = _effective_limits(user_id)
    usage = db.usage_today(user_id)
    if limits["file_limit"] is not None \
            and usage["files"] >= limits["file_limit"]:
        return "files"
    if limits["size_limit_bytes"] is not None \
            and usage["bytes"] >= limits["size_limit_bytes"]:
        return "size"
    if approx_size and limits["size_limit_bytes"] is not None \
            and usage["bytes"] + approx_size > \
            limits["size_limit_bytes"]:
        return "too_big"
    return None


def _limit_reached(user_id: int) -> bool:
    return _limit_status(user_id) is not None


def _limit_message(lang: str, user_id: int | None = None,
                   reason: str | None = None,
                   approx_size: int | None = None) -> str:
    limits = _effective_limits(user_id)
    if reason == "size":
        text = t(lang, "daily_size_limit_reached",
                 limit=_format_size(limits["size_limit_bytes"] or 0, lang))
    elif reason == "too_big":
        remaining = limits["size_limit_bytes"] or 0
        if user_id is not None:
            remaining -= db.usage_today(user_id)["bytes"]
        text = t(lang, "daily_size_too_big",
                 size=_format_size(approx_size or 0, lang),
                 remaining=_format_size(max(0, remaining), lang))
    else:
        text = t(lang, "daily_file_limit_reached",
                 limit=local_number(lang, limits["file_limit"] or 0))
    # While there is still room to grow, point at the invite reward —
    # unless the blocked dimension has a custom admin-set limit, where
    # inviting friends would not change it.
    custom_blocked = (
        limits["custom_file_limit"] is not None if reason == "files"
        else limits["custom_size_limit_mb"] is not None)
    if user_id is not None and not _is_admin(user_id) \
            and not custom_blocked \
            and limits["friends_to_next"] is not None:
        text += "\n" + t(lang, "referral_limit_hint")
    return text


# -- admin notifications: new / blocked / returned users ---------------------
# Fire-and-forget: notifying admins must never delay or break the user's
# own flow, and a failed send to one admin is logged and skipped.
_notify_tasks: set[asyncio.Task] = set()


def _schedule_admin_notice(bot: Bot, kind: str, user) -> None:
    text = admin_user_notice(
        kind,
        user_id=user.id,
        first_name=getattr(user, "first_name", None),
        last_name=getattr(user, "last_name", None),
        username=getattr(user, "username", None),
        language=(languages.get(user.id)
                  or getattr(user, "language_code", None)),
    )
    task = asyncio.create_task(
        notify_admins(bot, _admin_ids(), text, exclude_id=user.id))
    _notify_tasks.add(task)
    task.add_done_callback(_notify_tasks.discard)


class _AdminNoticeMiddleware(BaseMiddleware):
    """Report a user's first private contact (and return after a block).

    Runs on messages and callbacks, so /start and any other first
    contact are covered; db.register_user only reports a transition
    once, so repeat /start presses stay silent.
    """

    async def __call__(self, handler, event, data):
        try:
            self._maybe_notify(event, data)
        except Exception:
            logger.exception("admin notice check failed")
        return await handler(event, data)

    @staticmethod
    def _maybe_notify(event, data) -> None:
        user = getattr(event, "from_user", None)
        if user is None or getattr(user, "is_bot", False):
            return
        message = event if isinstance(event, Message) \
            else getattr(event, "message", None)
        if message is not None and message.chat.type != "private":
            return
        # language stays untouched here: the chosen UI language is stored
        # on language selection, not overwritten by the Telegram locale.
        status = db.register_user(user.id, username=user.username,
                                  first_name=user.first_name)
        bot = data.get("bot") or getattr(event, "bot", None)
        if isinstance(event, Message):
            referrer = _parse_referral(event.text)
            if referrer and status == "new":
                # Brand-new user: referral + reward apply silently;
                # opening an invite link sends no extra message to
                # either side (the reward shows in the profile).
                db.set_referrer(user.id, referrer)
            elif referrer and referrer != user.id:
                # Existing user with someone's invite link: they become
                # contacts silently, without touching referral
                # count/reward. Unknown/blocked inviters are ignored.
                db.link_contacts(user.id, referrer)
        if status is None:
            return
        if bot is not None:
            _schedule_admin_notice(bot, status, user)


router.message.outer_middleware(_AdminNoticeMiddleware())
router.callback_query.outer_middleware(_AdminNoticeMiddleware())


@router.my_chat_member()
async def on_my_chat_member(event: ChatMemberUpdated, bot: Bot) -> None:
    """User blocked (kicked) or unblocked (member) the bot in private."""
    if event.chat.type != "private":
        return
    user = event.from_user
    if user is None or user.is_bot:
        return
    new_status = event.new_chat_member.status
    if new_status == ChatMemberStatus.KICKED:
        blocked = True
    elif new_status in (ChatMemberStatus.MEMBER,
                        ChatMemberStatus.RESTRICTED):
        blocked = False
    else:
        return
    status = db.set_blocked(user.id, blocked, username=user.username,
                            first_name=user.first_name)
    if status is not None:
        _schedule_admin_notice(bot, status, user)


# -- admin panel -------------------------------------------------------------
# Panel texts are Persian (the admin's language); user-facing limit/access
# messages stay localized via i18n.

_ADMIN_SORTS = {
    "total": "🏆 بیشترین دانلود",
    "today": "🔥 بیشترین مصرف امروز",
    "newest": "🆕 جدیدترین کاربر",
    "active": "🕐 آخرین فعالیت",
}
ADMIN_PAGE_SIZE = 10


def _admin_home_view(notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
    stats = db.stats()
    top_quality = stats["top_quality"]
    top_kind = stats["top_kind"]
    lines = [
        "🛠 پنل مدیریت LoadingDown",
        "",
    ]
    if notice:
        lines += [notice, ""]
    lines += [
        f"👥 کاربران: {stats['users']}",
        f"🚫 بلاک‌کرده‌ها: {stats.get('blocked_users', 0)}",
        f"📥 دانلود امروز: {stats['downloads_today']} فایل • "
        f"{_format_size(stats.get('bytes_today', 0), 'fa')}",
        f"📦 دانلود کل: {stats['downloads_total']} فایل • "
        f"{_format_size(stats.get('bytes_total', 0), 'fa')}",
        f"🗄 ورودی‌های کش: {stats['cache_entries']}",
    ]
    if top_quality:
        lines.append(f"🎞 محبوب‌ترین کیفیت: {top_quality[0]} ({top_quality[1]} بار)")
    if top_kind:
        kind_label = "صدا 🎵" if top_kind[0] == "audio" else "ویدیو 🎬"
        lines.append(f"⭐ محبوب‌ترین نوع: {kind_label} ({top_kind[1]} بار)")
    lines.append(f"🌙 سقف پایه‌ی روزانه هر کاربر: {_daily_file_limit()} فایل • "
                 f"{_format_size(_daily_size_limit_bytes(), 'fa')}")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 کاربران", callback_data="adm_users|total|0")],
        [InlineKeyboardButton(text="📊 آمار و سقف روزانه", callback_data="adm_stats")],
        [InlineKeyboardButton(text="👑 مدیریت ادمین‌ها", callback_data="adm_admins")],
        [InlineKeyboardButton(text="📺 کانال‌های یوتیوب من", callback_data="adm_subs")],
        [InlineKeyboardButton(text="🗄️ پشتیبان‌گیری الان", callback_data="adm_backup")],
    ])
    return "\n".join(lines), keyboard


def _admin_stats_view() -> tuple[str, InlineKeyboardMarkup]:
    stats = db.stats()
    file_limit = _daily_file_limit()
    size_mb = _daily_size_limit_mb()
    lines = [
        "📊 آمار کلی",
        "",
        f"👥 کاربران: {stats['users']}",
        f"📥 دانلود امروز: {stats['downloads_today']} فایل • "
        f"{_format_size(stats.get('bytes_today', 0), 'fa')}",
        f"📦 دانلود کل: {stats['downloads_total']} فایل • "
        f"{_format_size(stats.get('bytes_total', 0), 'fa')}",
        f"🗄 ورودی‌های کش: {stats['cache_entries']}",
        "",
        f"🌙 سقف پایه‌ی روزانه فعلی: {file_limit} فایل • {size_mb} مگابایت "
        "برای هر کاربر",
        "(ادمین‌ها از سقف معاف‌اند؛ پاداش دعوت روی همین سقف پایه اضافه "
        "می‌شود؛ روز بر اساس ساعت برلین محاسبه می‌شود)",
        "",
        "تغییر سقف تعداد فایل:",
    ]
    file_options = sorted({2, 4, 10, 20, file_limit})
    size_options = sorted({100, 500, 1000, 2000, size_mb})
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"{'✅ ' if value == file_limit else ''}{value} فایل",
            callback_data=f"adm_limit_files|{value}")
         for value in file_options],
        [InlineKeyboardButton(
            text=f"{'✅ ' if value == size_mb else ''}{value} مگ",
            callback_data=f"adm_limit_mb|{value}")
         for value in size_options],
        [InlineKeyboardButton(text="⬅️ بازگشت", callback_data="adm_home")],
    ])
    return "\n".join(lines), keyboard


def _user_label(row: dict) -> str:
    name = row.get("display_name") or row.get("first_name") or ""
    username = f"@{row['username']}" if row.get("username") else ""
    label = " ".join(part for part in (name, username) if part).strip()
    return label or f"کاربر {row['user_id']}"


def _admin_users_view(sort: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    if sort not in _ADMIN_SORTS:
        sort = "total"
    rows, total = db.list_users(sort, ADMIN_PAGE_SIZE, page * ADMIN_PAGE_SIZE)
    lines = [f"👥 کاربران ({total}) — سورت: {_ADMIN_SORTS[sort]}", ""]
    buttons = []
    for row in rows:
        username = f"@{row['username']}" if row.get("username") else "—"
        phone = row.get("phone") or "—"
        blocked = " • 🚫 بلاک" if row.get("blocked_at") else ""
        if row.get("custom_file_limit") is not None or \
                row.get("custom_size_limit_mb") is not None:
            blocked += " • 🎚 سقف اختصاصی"
        lines.append(
            f"• {_user_label(row)}{blocked}\n"
            f"   🆔 {row['user_id']} • {username} • 📱 {phone}\n"
            f"   📥 کل: {row['total_downloads']} فایل • "
            f"{_format_size(row.get('total_bytes', 0), 'fa')} • "
            f"امروز: {row['today_downloads']} فایل • "
            f"{_format_size(row.get('today_bytes', 0), 'fa')}\n"
            f"   🎁 دعوت‌شده‌ها: {row.get('referral_count', 0)} • "
            f"آخرین فعالیت: {str(row['last_seen_at'])[:10]}")
        buttons.append([InlineKeyboardButton(
            text=f"{_user_label(row)} • {row['total_downloads']} دانلود",
            callback_data=f"adm_user|{row['user_id']}|0")])
    sort_row = [InlineKeyboardButton(
        text=f"{'✅ ' if key == sort else ''}{label}",
        callback_data=f"adm_users|{key}|0")
        for key, label in _ADMIN_SORTS.items()]
    buttons.append(sort_row[:2])
    buttons.append(sort_row[2:])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text="⬅️ قبلی", callback_data=f"adm_users|{sort}|{page - 1}"))
    if (page + 1) * ADMIN_PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(
            text="بعدی ➡️", callback_data=f"adm_users|{sort}|{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="⬅️ بازگشت", callback_data="adm_home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


# -- per-user custom daily limit (admin) -------------------------------------
# From the contacts list (admins only) or the admin panel user page, an
# admin opens a user and sets an exact daily cap for files and/or size,
# or unlimited, or clears it back to base + referral bonus.

_CUSTOM_FILE_OPTIONS = (2, 4, 10, 20, 50)
_CUSTOM_SIZE_OPTIONS_MB = (100, 500, 1024, 2048, 5120)
_AWAITING_CUSTOM_LIMIT: dict[int, tuple[int, str, float]] = {}
_AWAITING_CUSTOM_TTL = 300  # seconds


def _files_limit_fa(limits: dict) -> str:
    if limits["file_limit"] is None:
        return "نامحدود ♾️"
    return f"{limits['file_limit']} فایل"


def _size_limit_fa(limits: dict) -> str:
    if limits["size_limit_bytes"] is None:
        return "نامحدود ♾️"
    return _format_size(limits["size_limit_bytes"], "fa")


def _limit_source_fa(limits: dict) -> str:
    parts = []
    if limits["custom_file_limit"] is not None:
        parts.append("تعداد فایل: تنظیم اختصاصی ادمین 🎚")
    if limits["custom_size_limit_mb"] is not None:
        parts.append("حجم: تنظیم اختصاصی ادمین 🎚")
    if not parts:
        if limits["level"] > 0:
            return (f"سقف پایه + پاداش دعوت (سطح {limits['level']}: "
                    f"+{limits['bonus_files']} فایل • "
                    f"+{limits['bonus_mb']} مگ)")
        return "سقف پایه"
    if limits["custom_file_limit"] is None or \
            limits["custom_size_limit_mb"] is None:
        parts.append("بقیه: سقف پایه + پاداش دعوت")
    return " • ".join(parts)


def _admin_user_limit_view(user_id: int, notice: str = ""):
    """One user's usage + effective limit + custom-limit buttons."""
    stats = db.get_user_stats(user_id)
    if stats is None:
        return ("ℹ️ این کاربر پیدا نشد.",
                InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(
                        text="⬅️ بازگشت به مخاطب‌ها",
                        callback_data="contacts|0")]]))
    limits = _effective_limits(
        user_id, friends=stats.get("referral_count", 0))
    username = f"@{stats['username']}" if stats.get("username") else "—"
    lines = [f"👤 {_user_label(stats)}"]
    if notice:
        lines += ["", notice]
    lines += [
        f"🆔 آیدی: {user_id} • یوزرنیم: {username}",
    ]
    if stats.get("blocked_at"):
        lines.append("🚫 ربات را بلاک کرده است")
    usage = db.usage_today(user_id)
    lines.append(
        f"☀️ مصرف امروز: {usage['files']} فایل • "
        f"{_format_size(usage['bytes'], 'fa')}")
    lines.append(
        f"🔐 سقف مؤثر روزانه: {_files_limit_fa(limits)} • "
        f"{_size_limit_fa(limits)}")
    lines.append(f"منشأ سقف: {_limit_source_fa(limits)}")
    buttons = []
    if _is_admin(user_id):
        lines += ["", "👑 این کاربر ادمین است و سقف روزانه ندارد؛ "
                      "تنظیم سقف اختصاصی روی ادمین اعمال نمی‌شود."]
    else:
        buttons.append([InlineKeyboardButton(
            text="🎚 تغییر تعداد فایل روزانه",
            callback_data=f"adm_cl_files|{user_id}")])
        buttons.append([InlineKeyboardButton(
            text="🎚 تغییر حجم روزانه",
            callback_data=f"adm_cl_size|{user_id}")])
        if limits["has_custom"]:
            buttons.append([InlineKeyboardButton(
                text="↩️ بازگرداندن به حالت عادی (پایه + پاداش دعوت)",
                callback_data=f"adm_cl_reset|{user_id}")])
    buttons.append([InlineKeyboardButton(
        text="🎬 ویدیوهای او", callback_data=f"cvid|{user_id}|0")])
    buttons.append([
        InlineKeyboardButton(text="👥 مخاطب‌ها",
                             callback_data="contacts|0"),
        InlineKeyboardButton(text="⬅️ کاربران پنل",
                             callback_data="adm_users|total|0"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _admin_custom_files_view(user_id: int):
    limits = _effective_limits(user_id)
    lines = [
        "🎚 تعداد فایل روزانه",
        "",
        f"👤 {_admin_display(user_id)}",
        f"سقف فعلی: {_files_limit_fa(limits)} "
        f"({_limit_source_fa(limits)})",
        "",
        "تعداد جدید را انتخاب کن یا عدد دلخواه بفرست:",
    ]
    current = limits["custom_file_limit"]
    row = [InlineKeyboardButton(
        text=f"{'✅ ' if current == value else ''}{value} فایل",
        callback_data=f"adm_cl_setf|{user_id}|{value}")
        for value in _CUSTOM_FILE_OPTIONS]
    buttons = [row[:3], row[3:] + [InlineKeyboardButton(
        text=f"{'✅ ' if current == CUSTOM_UNLIMITED else ''}نامحدود ♾️",
        callback_data=f"adm_cl_setf|{user_id}|{CUSTOM_UNLIMITED}")]]
    buttons.append([InlineKeyboardButton(
        text="✏️ عدد دلخواه",
        callback_data=f"adm_cl_customf|{user_id}")])
    buttons.append([InlineKeyboardButton(
        text="⬅️ بازگشت", callback_data=f"adm_contact|{user_id}")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _admin_custom_size_view(user_id: int):
    limits = _effective_limits(user_id)
    lines = [
        "🎚 حجم روزانه",
        "",
        f"👤 {_admin_display(user_id)}",
        f"سقف فعلی: {_size_limit_fa(limits)} "
        f"({_limit_source_fa(limits)})",
        "",
        "حجم جدید را انتخاب کن یا عدد دلخواه بفرست:",
    ]
    current = limits["custom_size_limit_mb"]
    labels = {100: "۱۰۰ مگ", 500: "۵۰۰ مگ", 1024: "۱ گیگ",
              2048: "۲ گیگ", 5120: "۵ گیگ"}
    row = [InlineKeyboardButton(
        text=f"{'✅ ' if current == value else ''}{labels[value]}",
        callback_data=f"adm_cl_sets|{user_id}|{value}")
        for value in _CUSTOM_SIZE_OPTIONS_MB]
    buttons = [row[:3], row[3:] + [InlineKeyboardButton(
        text=f"{'✅ ' if current == CUSTOM_UNLIMITED else ''}نامحدود ♾️",
        callback_data=f"adm_cl_sets|{user_id}|{CUSTOM_UNLIMITED}")]]
    buttons.append([InlineKeyboardButton(
        text="✏️ عدد دلخواه",
        callback_data=f"adm_cl_customs|{user_id}")])
    buttons.append([InlineKeyboardButton(
        text="⬅️ بازگشت", callback_data=f"adm_contact|{user_id}")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _normalize_digits(text: str) -> str:
    table = {}
    for i in range(10):
        table[ord("۰۱۲۳۴۵۶۷۸۹"[i])] = str(i)
        table[ord("٠١٢٣٤٥٦٧٨٩"[i])] = str(i)
    return text.translate(table)


def _parse_custom_file_limit(text: str) -> int | None:
    """Admin-typed file cap: a positive integer (or «نامحدود»)."""
    value = _normalize_digits((text or "").strip().lower())
    if value in ("نامحدود", "unlimited", "∞"):
        return CUSTOM_UNLIMITED
    if not re.fullmatch(r"\d{1,6}", value):
        return None
    number = int(value)
    return number if 1 <= number <= 100000 else None


def _parse_custom_size_limit_mb(text: str) -> int | None:
    """Admin-typed size cap in MB.

    Accepts a bare number (megabytes) or a number with a unit:
    750, 750MB, 750 مگ, 2GB, ۲ گیگ, ۱٫۵ گیگابایت, 1.5gb.
    """
    value = _normalize_digits((text or "").strip().lower())
    if value in ("نامحدود", "unlimited", "∞"):
        return CUSTOM_UNLIMITED
    value = value.replace("٫", ".").replace(",", ".").replace("‌", "")
    match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*"
        r"(gb|g|گیگابایت|گیگ|mb|m|مگابایت|مگ|kb|k|کیلوبایت|کیلو)?",
        value)
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2) or "mb"
    if unit in ("gb", "g", "گیگابایت", "گیگ"):
        mb = amount * 1024
    elif unit in ("kb", "k", "کیلوبایت", "کیلو"):
        mb = amount / 1024
    else:
        mb = amount
    result = int(round(mb))
    return result if 1 <= result <= 1024 * 1024 else None


def _awaiting_custom_limit(user_id: int | None):
    if user_id is None:
        return None
    entry = _AWAITING_CUSTOM_LIMIT.get(user_id)
    if entry is None:
        return None
    if time.time() > entry[2]:
        _AWAITING_CUSTOM_LIMIT.pop(user_id, None)
        return None
    return entry


def _admin_user_downloads_view(user_id: int, page: int, notice: str = ""):
    stats = db.get_user_stats(user_id)
    rows, total = db.list_downloads(user_id, ADMIN_PAGE_SIZE,
                                    page * ADMIN_PAGE_SIZE)
    page = clamp_page(total, page, ADMIN_PAGE_SIZE)
    if total and not rows:  # page emptied by a deletion
        rows, total = db.list_downloads(user_id, ADMIN_PAGE_SIZE,
                                        page * ADMIN_PAGE_SIZE)
    header = _user_label(stats) if stats else f"کاربر {user_id}"
    lines = [f"👤 {header}"]
    if notice:
        lines += ["", notice]
    if stats:
        username = f"@{stats['username']}" if stats.get("username") else "—"
        phone = stats.get("phone") or "—"
        lines.append(f"🆔 آیدی: {user_id} • یوزرنیم: {username} • 📱 موبایل: {phone}")
        if stats.get("blocked_at"):
            lines.append(f"🚫 ربات را بلاک کرده است (از {str(stats['blocked_at'])[:10]})")
        lines.append(
            f"📥 دانلود کل: {stats['total_downloads']} فایل • "
            f"{_format_size(stats.get('total_bytes', 0), 'fa')}")
        limits = _effective_limits(
            user_id, friends=stats.get("referral_count", 0))
        lines.append(
            f"☀️ امروز: {stats['today_downloads']} از "
            f"{_files_limit_fa(limits)} • "
            f"{_format_size(stats.get('today_bytes', 0), 'fa')} از "
            f"{_size_limit_fa(limits)}")
        lines.append(f"🎁 دوستان دعوت‌شده: "
                     f"{stats.get('referral_count', 0)}"
                     + (f" • دعوت‌کننده: {stats['referred_by']}"
                        if stats.get("referred_by") else ""))
        lines.append(
            f"🏆 سطح پاداش دعوت: {limits['level']} "
            f"(+{limits['bonus_files']} فایل • +{limits['bonus_mb']} مگ) • "
            f"سقف مؤثر روزانه: {_files_limit_fa(limits)} • "
            f"{_size_limit_fa(limits)}")
        lines.append(f"منشأ سقف: {_limit_source_fa(limits)}")
    lines.append("")
    buttons = []
    if total == 0:
        lines.append("هنوز دانلودی ندارد.")
    for row in rows:
        lines.append(list_item_text(row, "fa"))
        buttons.append([
            InlineKeyboardButton(
                text=f"▶️ {button_text(row, 'fa')}",
                callback_data=f"adm_item|{row['id']}"),
            InlineKeyboardButton(
                text="🗑️",
                callback_data=f"adm_del|{row['id']}|{user_id}|{page}"),
        ])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text="⬅️ جدیدترها", callback_data=f"adm_user|{user_id}|{page - 1}"))
    if (page + 1) * ADMIN_PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(
            text="قدیمی‌ترها ➡️", callback_data=f"adm_user|{user_id}|{page + 1}"))
    if nav:
        buttons.append(nav)
    if stats and not _is_admin(user_id):
        buttons.append([InlineKeyboardButton(
            text="🎚 تنظیم سقف روزانه‌ی این کاربر",
            callback_data=f"adm_contact|{user_id}")])
    buttons.append([InlineKeyboardButton(
        text="⬅️ بازگشت به کاربران", callback_data="adm_users|total|0")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


# Admins waiting to send a numeric id for a new admin: user_id -> expiry.
_AWAITING_ADMIN_ID: dict[int, float] = {}
_AWAITING_ADMIN_TTL = 300  # seconds


def _admin_display(admin_id: int) -> str:
    stats = db.get_user_stats(admin_id)
    if stats:
        return f"{_user_label(stats)} (آیدی: {admin_id})"
    return f"آیدی: {admin_id}"


def _admin_admins_view(notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
    file_ids = _file_admin_ids()
    env_ids = sorted(set(settings.admin_ids) - set(file_ids))
    lines = ["👑 مدیریت ادمین‌ها", ""]
    if notice:
        lines += [notice, ""]
    buttons = []
    for admin_id in file_ids:
        lines.append(f"👑 {_admin_display(admin_id)}")
        buttons.append([InlineKeyboardButton(
            text=f"🗑 حذف {_admin_display(admin_id)}",
            callback_data=f"adm_admin_del|{admin_id}")])
    for admin_id in env_ids:
        lines.append(f"👑 {_admin_display(admin_id)} (از تنظیمات سرور)")
    if not file_ids and not env_ids:
        lines.append("هنوز ادمینی تعریف نشده است.")
    buttons.append([InlineKeyboardButton(
        text="➕ افزودن ادمین", callback_data="adm_admin_add")])
    buttons.append([InlineKeyboardButton(text="⬅️ بازگشت", callback_data="adm_home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _admin_delete_confirm_view(target_id: int):
    text = (f"⚠️ ادمین «{_admin_display(target_id)}» حذف شود؟\n"
            "دسترسی او به پنل مدیریت بلافاصله قطع می‌شود.")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ بله، حذف کن",
                              callback_data=f"adm_admin_del_yes|{target_id}")],
        [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_admins")],
    ])
    return text, keyboard


def _admin_download_delete_confirm_view(row: dict, user_id: int, page: int):
    text = (f"🗑️ «{display_name(row, 'fa')}» از تاریخچه‌ی این کاربر "
            "حذف شود؟\nفقط از لیست او حذف می‌شود؛ فایل در کانال کش و "
            "برای بقیه در دسترس می‌ماند.")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="✅ بله، حذف کن",
            callback_data=f"adm_del_yes|{row['id']}|{user_id}|{page}")],
        [InlineKeyboardButton(
            text="❌ انصراف",
            callback_data=f"adm_user|{user_id}|{page}")],
    ])
    return text, keyboard


async def _admin_reply(message: Message, view) -> None:
    text, keyboard = view
    await message.reply(text, reply_markup=keyboard)


async def _admin_edit(query: CallbackQuery, view) -> None:
    if query.message is None:
        return
    text, keyboard = view
    try:
        await query.message.edit_text(text, reply_markup=keyboard)
    except TelegramBadRequest:
        await query.message.reply(text, reply_markup=keyboard)


@router.message(Command("admin"))
async def admin_cmd(message: Message) -> None:
    user = message.from_user
    if not _is_admin(user.id if user else None):
        await message.reply(t(_user_lang(user), "no_access"))
        return
    await _admin_reply(message, _admin_home_view())


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("adm_"))
async def on_admin_callback(query: CallbackQuery) -> None:
    if not _is_admin(query.from_user.id):
        await query.answer(t(_user_lang(query.from_user), "no_access"),
                           show_alert=True)
        return
    data = query.data or ""
    parts = data.split("|")
    action = parts[0]
    await query.answer()
    if action == "adm_home":
        _AWAITING_ADMIN_ID.pop(query.from_user.id, None)
        _AWAITING_SUB_CHANNEL.pop(query.from_user.id, None)
        _AWAITING_CUSTOM_LIMIT.pop(query.from_user.id, None)
        await _admin_edit(query, _admin_home_view())
    elif action == "adm_admins":
        _AWAITING_ADMIN_ID.pop(query.from_user.id, None)
        await _admin_edit(query, _admin_admins_view())
    elif action == "adm_admin_add":
        _AWAITING_SUB_CHANNEL.pop(query.from_user.id, None)
        _AWAITING_CUSTOM_LIMIT.pop(query.from_user.id, None)
        _AWAITING_ADMIN_ID[query.from_user.id] = time.time() + _AWAITING_ADMIN_TTL
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_admins")],
        ])
        await _admin_edit(query, (
            "➕ افزودن ادمین\n\n"
            "آیدی عددی تلگرام شخص جدید را در پیام بعدی بفرست.\n"
            "(مثلاً 123456789 — اگر آیدی را نمی‌دانی، از خودش بخواه "
            "یک بار به ربات پیام بدهد و آیدی‌اش را از لیست کاربران بردار)",
            keyboard))
    elif action == "adm_admin_del" and len(parts) == 2 and parts[1].isdigit():
        target_id = int(parts[1])
        if target_id == query.from_user.id:
            await _admin_edit(query, _admin_admins_view(
                "⛔ نمی‌توانی خودت را از ادمین‌ها حذف کنی."))
        elif len(_admin_ids()) <= 1:
            await _admin_edit(query, _admin_admins_view(
                "⛔ آخرین ادمین قابل حذف نیست تا پنل قفل نشود."))
        else:
            await _admin_edit(query, _admin_delete_confirm_view(target_id))
    elif action == "adm_admin_del_yes" and len(parts) == 2 and parts[1].isdigit():
        target_id = int(parts[1])
        result = remove_admin_id(target_id, query.from_user.id)
        notices = {
            "removed": f"✅ {_admin_display(target_id)} از ادمین‌ها حذف شد.",
            "self": "⛔ نمی‌توانی خودت را از ادمین‌ها حذف کنی.",
            "last": "⛔ آخرین ادمین قابل حذف نیست تا پنل قفل نشود.",
            "env": "⛔ این ادمین از تنظیمات سرور تعریف شده و از پنل حذف نمی‌شود.",
            "not_found": "ℹ️ این آیدی در لیست ادمین‌ها نبود.",
        }
        await _admin_edit(query, _admin_admins_view(notices[result]))
    elif action == "adm_backup":
        # Manual backup: sent to the requesting admin right away. It
        # does not reset the weekly schedule.
        try:
            _, sent = await send_backup(
                query.bot, db, [query.from_user.id], manual=True)
            notice = ("✅ پشتیبان دیتابیس برایت ارسال شد." if sent
                      else "😕 ارسال پشتیبان ناموفق بود.")
        except Exception:
            logger.exception("manual backup failed")
            notice = "😕 پشتیبان‌گیری ناموفق بود."
        await _admin_edit(query, _admin_home_view(notice))
    elif action == "adm_subs":
        _AWAITING_SUB_CHANNEL.pop(query.from_user.id, None)
        await _admin_edit(query, _admin_subs_view(query.from_user.id))
    elif action == "adm_sub_add":
        _AWAITING_ADMIN_ID.pop(query.from_user.id, None)
        _AWAITING_CUSTOM_LIMIT.pop(query.from_user.id, None)
        _AWAITING_SUB_CHANNEL[query.from_user.id] = (
            time.time() + _AWAITING_SUB_TTL)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_subs")],
        ])
        await _admin_edit(query, (
            "➕ افزودن کانال یوتیوب\n\n"
            "لینک کانال، @هندل کانال، یا لینک یکی از ویدیوهایش را "
            "در پیام بعدی بفرست.\n"
            "بعد کیفیت را انتخاب می‌کنی و از آن به بعد هر ویدیوی "
            "جدید کانال خودکار برایت ارسال می‌شود.",
            keyboard))
    elif action == "adm_sub_q" and len(parts) == 2:
        await _admin_sub_quality_choice(query, parts[1])
    elif action == "adm_sub_del" and len(parts) == 2 and parts[1].isdigit():
        sub = db.get_subscription(int(parts[1]), query.from_user.id)
        if sub is None:
            await _admin_edit(query, _admin_subs_view(
                query.from_user.id, "ℹ️ این اشتراک دیگر وجود ندارد."))
        else:
            await _admin_edit(query, _admin_sub_delete_confirm_view(sub))
    elif action == "adm_sub_del_yes" and len(parts) == 2 and parts[1].isdigit():
        deleted = db.delete_subscription(int(parts[1]), query.from_user.id)
        notice = ("🗑️ اشتراک حذف شد؛ دیگر ویدیویی از این کانال "
                  "ارسال نمی‌شود." if deleted
                  else "ℹ️ این اشتراک دیگر وجود ندارد.")
        await _admin_edit(query, _admin_subs_view(query.from_user.id, notice))
    elif action == "adm_sub_check":
        await _admin_sub_check_now(query)
    elif action == "adm_stats":
        await _admin_edit(query, _admin_stats_view())
    elif action == "adm_limit_files" and len(parts) == 2 \
            and parts[1].isdigit():
        db.set_setting("daily_file_limit", parts[1])
        await _admin_edit(query, _admin_stats_view())
    elif action == "adm_limit_mb" and len(parts) == 2 \
            and parts[1].isdigit():
        db.set_setting("daily_size_limit_mb", parts[1])
        await _admin_edit(query, _admin_stats_view())
    elif action == "adm_users" and len(parts) == 3:
        page = int(parts[2]) if parts[2].isdigit() else 0
        await _admin_edit(query, _admin_users_view(parts[1], max(0, page)))
    elif action == "adm_user" and len(parts) == 3:
        user_id = int(parts[1]) if parts[1].lstrip("-").isdigit() else 0
        page = int(parts[2]) if parts[2].isdigit() else 0
        await _admin_edit(query, _admin_user_downloads_view(user_id, max(0, page)))
    elif action == "adm_contact" and len(parts) == 2 \
            and parts[1].lstrip("-").isdigit():
        _AWAITING_CUSTOM_LIMIT.pop(query.from_user.id, None)
        await _admin_edit(query, _admin_user_limit_view(int(parts[1])))
    elif action == "adm_cl_files" and len(parts) == 2 \
            and parts[1].lstrip("-").isdigit():
        target_id = int(parts[1])
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(target_id))
        else:
            await _admin_edit(query, _admin_custom_files_view(target_id))
    elif action == "adm_cl_size" and len(parts) == 2 \
            and parts[1].lstrip("-").isdigit():
        target_id = int(parts[1])
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(target_id))
        else:
            await _admin_edit(query, _admin_custom_size_view(target_id))
    elif action == "adm_cl_setf" and len(parts) == 3 \
            and parts[1].lstrip("-").isdigit() \
            and parts[2].lstrip("-").isdigit():
        target_id, value = int(parts[1]), int(parts[2])
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                "⛔ سقف اختصاصی روی ادمین اعمال نمی‌شود."))
        elif value == CUSTOM_UNLIMITED or value in _CUSTOM_FILE_OPTIONS:
            db.set_custom_file_limit(target_id, value)
            limits = _effective_limits(target_id)
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                f"✅ سقف تعداد فایل روزانه شد: {_files_limit_fa(limits)}"))
        else:
            await _admin_edit(query, _admin_custom_files_view(target_id))
    elif action == "adm_cl_sets" and len(parts) == 3 \
            and parts[1].lstrip("-").isdigit() \
            and parts[2].lstrip("-").isdigit():
        target_id, value = int(parts[1]), int(parts[2])
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                "⛔ سقف اختصاصی روی ادمین اعمال نمی‌شود."))
        elif value == CUSTOM_UNLIMITED or \
                value in _CUSTOM_SIZE_OPTIONS_MB:
            db.set_custom_size_limit_mb(target_id, value)
            limits = _effective_limits(target_id)
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                f"✅ سقف حجم روزانه شد: {_size_limit_fa(limits)}"))
        else:
            await _admin_edit(query, _admin_custom_size_view(target_id))
    elif action in ("adm_cl_customf", "adm_cl_customs") \
            and len(parts) == 2 and parts[1].lstrip("-").isdigit():
        target_id = int(parts[1])
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                "⛔ سقف اختصاصی روی ادمین اعمال نمی‌شود."))
        else:
            kind = "files" if action == "adm_cl_customf" else "size"
            _AWAITING_ADMIN_ID.pop(query.from_user.id, None)
            _AWAITING_SUB_CHANNEL.pop(query.from_user.id, None)
            _AWAITING_CUSTOM_LIMIT[query.from_user.id] = (
                target_id, kind, time.time() + _AWAITING_CUSTOM_TTL)
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="❌ انصراف",
                    callback_data=f"adm_contact|{target_id}")],
            ])
            if kind == "files":
                prompt = (
                    "✏️ عدد دلخواه — تعداد فایل روزانه\n\n"
                    f"برای {_admin_display(target_id)} چند فایل در روز؟\n"
                    "عدد را در پیام بعدی بفرست (مثلاً ۷ یا 15)، "
                    "یا «نامحدود» بنویس.")
            else:
                prompt = (
                    "✏️ عدد دلخواه — حجم روزانه\n\n"
                    f"برای {_admin_display(target_id)} چقدر حجم در روز؟\n"
                    "در پیام بعدی بفرست؛ مثلاً 750 یا 750MB یا ۲ گیگ "
                    "یا ۱٫۵ گیگابایت، یا «نامحدود» بنویس.")
            await _admin_edit(query, (prompt, keyboard))
    elif action == "adm_cl_reset" and len(parts) == 2 \
            and parts[1].lstrip("-").isdigit():
        target_id = int(parts[1])
        _AWAITING_CUSTOM_LIMIT.pop(query.from_user.id, None)
        if _is_admin(target_id):
            await _admin_edit(query, _admin_user_limit_view(target_id))
        else:
            db.clear_custom_limits(target_id)
            limits = _effective_limits(target_id)
            await _admin_edit(query, _admin_user_limit_view(
                target_id,
                "↩️ سقف اختصاصی پاک شد؛ حالا سقف عادی اعمال می‌شود: "
                f"{_files_limit_fa(limits)} • {_size_limit_fa(limits)}"))
    elif action == "adm_del" and len(parts) == 4:
        download_id = int(parts[1]) if parts[1].isdigit() else 0
        user_id = int(parts[2]) if parts[2].lstrip("-").isdigit() else 0
        page = int(parts[3]) if parts[3].isdigit() else 0
        row = db.get_download_any(download_id)
        if not row or row["user_id"] != user_id:
            await _admin_edit(query, _admin_user_downloads_view(
                user_id, max(0, page), notice="ℹ️ این آیتم دیگر وجود ندارد."))
        else:
            await _admin_edit(query, _admin_download_delete_confirm_view(
                row, user_id, max(0, page)))
    elif action == "adm_del_yes" and len(parts) == 4:
        download_id = int(parts[1]) if parts[1].isdigit() else 0
        user_id = int(parts[2]) if parts[2].lstrip("-").isdigit() else 0
        page = int(parts[3]) if parts[3].isdigit() else 0
        row = db.get_download_any(download_id)
        if row and row["user_id"] == user_id and \
                db.delete_download_any(download_id):
            notice = "🗑️ آیتم از تاریخچه‌ی کاربر حذف شد."
        else:
            notice = "ℹ️ این آیتم دیگر وجود ندارد."
        _, total = db.list_downloads(user_id, 1, 0)
        page = clamp_page(total, max(0, page), ADMIN_PAGE_SIZE)
        await _admin_edit(query, _admin_user_downloads_view(
            user_id, page, notice=notice))
    elif action == "adm_item" and len(parts) == 2 and parts[1].isdigit():
        row = db.get_download_any(int(parts[1]))
        if not row or query.message is None:
            return
        # Re-send the user's file to the admin, from Telegram ids only.
        entry = {"file_id": row["file_id"], "title": row["title"],
                 "performer": row.get("performer") or row.get("uploader")}
        cached = db.cache_get(row["media_id"], row["quality"]) or {}
        entry["performer"] = entry["performer"] or cached.get("performer")
        sent = False
        if row["file_id"]:
            sent, _ = await _send_cached(
                query.bot, query.from_user.id, entry,
                cached.get("caption"), kind=row["kind"])
        if not sent and row["channel_id"] and row["channel_msg_id"]:
            try:
                await query.bot.copy_message(
                    chat_id=query.from_user.id,
                    from_chat_id=int(row["channel_id"]),
                    message_id=int(row["channel_msg_id"]))
                sent = True
            except TelegramBadRequest:
                sent = False
        if not sent:
            await query.message.reply("😕 این فایل دیگر در دسترس نیست.")


def _awaiting_admin_id(user_id: int | None) -> bool:
    if user_id is None:
        return False
    expiry = _AWAITING_ADMIN_ID.get(user_id)
    if expiry is None:
        return False
    if time.time() > expiry:
        _AWAITING_ADMIN_ID.pop(user_id, None)
        return False
    return True


@router.message(lambda m: bool(m.text) and not m.text.startswith("/")
                and _awaiting_admin_id(m.from_user.id if m.from_user else None))
async def receive_new_admin_id(message: Message) -> None:
    """Next message from an admin who tapped «افزودن ادمین»: numeric id."""
    user = message.from_user
    if user is None or not _is_admin(user.id):
        _AWAITING_ADMIN_ID.pop(user.id if user else 0, None)
        return
    text = (message.text or "").strip()
    # Accept a bare numeric id (also inside a forwarded info text with Id:).
    match = re.fullmatch(r"\d{5,15}", text) or re.search(
        r"(?i)\bid\s*:\s*(\d{5,15})", text)
    if not match:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_admins")],
        ])
        await message.reply(
            "⚠️ آیدی معتبر نیست؛ فقط آیدی عددی تلگرام را بفرست "
            "(مثلاً 123456789) یا انصراف را بزن.",
            reply_markup=keyboard)
        return
    new_id = int(match.group(1) if match.lastindex else match.group(0))
    _AWAITING_ADMIN_ID.pop(user.id, None)
    result = add_admin_id(new_id)
    if result == "exists":
        notice = f"ℹ️ {_admin_display(new_id)} از قبل ادمین است."
    else:
        notice = f"✅ {_admin_display(new_id)} به ادمین‌ها اضافه شد."
    text_out, keyboard = _admin_admins_view(notice)
    await message.reply(text_out, reply_markup=keyboard)


@router.message(lambda m: bool(m.text) and not m.text.startswith("/")
                and _awaiting_custom_limit(
                    m.from_user.id if m.from_user else None) is not None)
async def receive_custom_limit(message: Message) -> None:
    """Next message from an admin typing a custom daily limit."""
    user = message.from_user
    if user is None or not _is_admin(user.id):
        _AWAITING_CUSTOM_LIMIT.pop(user.id if user else 0, None)
        return
    entry = _awaiting_custom_limit(user.id)
    if entry is None:
        return
    target_id, kind, _expiry = entry
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ انصراف",
                              callback_data=f"adm_contact|{target_id}")],
    ])
    if _is_admin(target_id):
        _AWAITING_CUSTOM_LIMIT.pop(user.id, None)
        text, kb = _admin_user_limit_view(
            target_id, "⛔ سقف اختصاصی روی ادمین اعمال نمی‌شود.")
        await message.reply(text, reply_markup=kb)
        return
    if kind == "files":
        value = _parse_custom_file_limit(message.text or "")
        if value is None:
            await message.reply(
                "⚠️ عدد معتبر نیست؛ تعداد فایل روزانه را به‌صورت عدد "
                "صحیح بفرست (مثلاً ۷ یا 15) یا «نامحدود» بنویس، "
                "یا انصراف را بزن.",
                reply_markup=keyboard)
            return  # still waiting for a corrected input
        db.set_custom_file_limit(target_id, value)
        notice = (f"✅ سقف تعداد فایل روزانه شد: "
                  f"{_files_limit_fa(_effective_limits(target_id))}")
    else:
        value = _parse_custom_size_limit_mb(message.text or "")
        if value is None:
            await message.reply(
                "⚠️ حجم معتبر نیست؛ مثلاً 750 یا 750MB یا ۲ گیگ یا "
                "۱٫۵ گیگابایت بفرست، یا «نامحدود» بنویس، "
                "یا انصراف را بزن.",
                reply_markup=keyboard)
            return  # still waiting for a corrected input
        db.set_custom_size_limit_mb(target_id, value)
        notice = (f"✅ سقف حجم روزانه شد: "
                  f"{_size_limit_fa(_effective_limits(target_id))}")
    _AWAITING_CUSTOM_LIMIT.pop(user.id, None)
    text, kb = _admin_user_limit_view(target_id, notice)
    await message.reply(text, reply_markup=kb)


# -- YouTube channel subscriptions (admins only) ------------------------------
# Each admin subscribes independently; new uploads are checked every
# 15 minutes (subscriptions.py) and delivered only to that admin,
# through the same cache/delivery path as manual downloads. Automatic
# deliveries never check the daily limit: admins are exempt anyway,
# and this path deliberately does not call _limit_reached.

_SUB_QUALITIES = (360, 480, 720, 1080)
_SUB_AUDIO_KBPS = 128
# Admins waiting to send a channel link/handle: user_id -> expiry.
_AWAITING_SUB_CHANNEL: dict[int, float] = {}
_AWAITING_SUB_TTL = 600  # seconds
# Resolved channels waiting for a quality choice: user_id -> draft.
_SUB_DRAFTS: dict[int, dict] = {}


def _sub_quality_label(sub: dict) -> str:
    if sub.get("kind") == "audio":
        return f"🎵 فقط صدا {sub['quality']} kbps"
    return _quality_label("fa", int(sub["quality"]))


def _admin_subs_view(admin_id: int, notice: str = ""):
    subs = db.list_subscriptions(admin_id)
    lines = ["📺 کانال‌های یوتیوب من", ""]
    if notice:
        lines += [notice, ""]
    buttons = []
    if not subs:
        lines.append(
            "هنوز کانالی اضافه نکرده‌ای.\n"
            "کانال یوتیوب موردعلاقه‌ات را اضافه کن تا هر ویدیوی جدیدش "
            "خودکار با کیفیت انتخابی‌ات برایت ارسال شود؛ "
            "دیگر لازم نیست لینک ویدیو را بفرستی.")
    for sub in subs:
        lines.append(f"📺 {sub.get('channel_title') or sub['channel_id']}")
        lines.append(f"   کیفیت: {_sub_quality_label(sub)}")
        last_title = sub.get("last_video_title")
        lines.append(f"   آخرین ویدیوی ارسال‌شده: {last_title or '—'}")
        if sub.get("last_checked_at"):
            lines.append(
                f"   آخرین بررسی: {str(sub['last_checked_at'])[:16]} (UTC)")
        buttons.append([InlineKeyboardButton(
            text=f"🗑 حذف {sub.get('channel_title') or sub['channel_id']}",
            callback_data=f"adm_sub_del|{sub['id']}")])
    if subs:
        lines += ["", "کانال‌ها هر ۱۵ دقیقه بررسی می‌شوند و ویدیوهای "
                      "جدید خودکار برایت ارسال می‌شوند."]
    buttons.append([InlineKeyboardButton(
        text="➕ افزودن کانال", callback_data="adm_sub_add")])
    if subs:
        buttons.append([InlineKeyboardButton(
            text="🔄 بررسی الان", callback_data="adm_sub_check")])
    buttons.append([InlineKeyboardButton(
        text="⬅️ بازگشت", callback_data="adm_home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def _admin_sub_delete_confirm_view(sub: dict):
    text = (f"⚠️ اشتراک کانال «{sub.get('channel_title') or sub['channel_id']}» "
            "حذف شود؟\nدیگر ویدیوهای جدید این کانال برایت ارسال نمی‌شوند.")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ بله، حذف کن",
                              callback_data=f"adm_sub_del_yes|{sub['id']}")],
        [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_subs")],
    ])
    return text, keyboard


def _sub_quality_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text=_quality_label("fa", quality),
        callback_data=f"adm_sub_q|{quality}")] for quality in _SUB_QUALITIES]
    rows.append([InlineKeyboardButton(
        text=f"🎵 فقط صدا {_SUB_AUDIO_KBPS} kbps",
        callback_data=f"adm_sub_q|audio{_SUB_AUDIO_KBPS}")])
    rows.append([InlineKeyboardButton(
        text="❌ انصراف", callback_data="adm_subs")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _awaiting_sub_channel(user_id: int | None) -> bool:
    if user_id is None:
        return False
    expiry = _AWAITING_SUB_CHANNEL.get(user_id)
    if expiry is None:
        return False
    if time.time() > expiry:
        _AWAITING_SUB_CHANNEL.pop(user_id, None)
        return False
    return True


@router.message(lambda m: bool(m.text) and not m.text.startswith("/")
                and _awaiting_sub_channel(
                    m.from_user.id if m.from_user else None))
async def receive_sub_channel(message: Message) -> None:
    """Next message from an admin who tapped «افزودن کانال»."""
    user = message.from_user
    if user is None or not _is_admin(user.id):
        _AWAITING_SUB_CHANNEL.pop(user.id if user else 0, None)
        return
    status = await message.reply("🔎 در حال پیدا کردن کانال…")
    try:
        resolved = await resolve_channel(settings, message.text or "")
    except Exception:
        logger.exception("subscription channel resolve failed")
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data="adm_subs")],
        ])
        await _edit_safe(
            status,
            "😕 این کانال پیدا نشد. لینک کانال، @هندل یا لینک یکی از "
            "ویدیوهایش را دوباره بفرست یا انصراف را بزن.")
        try:
            await status.edit_reply_markup(reply_markup=keyboard)
        except TelegramBadRequest:
            pass
        return  # still waiting for a corrected input
    _AWAITING_SUB_CHANNEL.pop(user.id, None)
    existing = {s["channel_id"] for s in db.list_subscriptions(user.id)}
    if resolved["channel_id"] in existing:
        text, keyboard = _admin_subs_view(
            user.id,
            f"ℹ️ کانال «{resolved['channel_title']}» از قبل در "
            "اشتراک‌هایت هست.")
        try:
            await status.edit_text(text, reply_markup=keyboard)
        except TelegramBadRequest:
            await message.reply(text, reply_markup=keyboard)
        return
    _SUB_DRAFTS[user.id] = {**resolved,
                            "expires": time.time() + _AWAITING_SUB_TTL}
    latest = resolved.get("latest")
    lines = [f"📺 کانال «{resolved['channel_title']}» پیدا شد.", ""]
    if latest:
        lines.append(f"آخرین ویدیوی فعلی: {latest.get('title') or '—'}")
    lines += [
        "فقط ویدیوهایی که از این به بعد منتشر شوند ارسال می‌شوند؛ "
        "ویدیوهای قدیمی ارسال نمی‌شوند.",
        "",
        "با چه کیفیتی برایت ارسال شود؟",
    ]
    try:
        await status.edit_text("\n".join(lines),
                               reply_markup=_sub_quality_keyboard())
    except TelegramBadRequest:
        await message.reply("\n".join(lines),
                            reply_markup=_sub_quality_keyboard())


async def _admin_sub_quality_choice(query: CallbackQuery,
                                    choice: str) -> None:
    draft = _SUB_DRAFTS.pop(query.from_user.id, None)
    if draft is None or time.time() > draft.get("expires", 0):
        await _admin_edit(query, _admin_subs_view(
            query.from_user.id,
            "ℹ️ این درخواست منقضی شده؛ کانال را دوباره اضافه کن."))
        return
    if choice == f"audio{_SUB_AUDIO_KBPS}":
        kind, quality = "audio", _SUB_AUDIO_KBPS
    elif choice.isdigit() and int(choice) in _SUB_QUALITIES:
        kind, quality = "video", int(choice)
    else:
        await _admin_edit(query, _admin_subs_view(
            query.from_user.id, "⚠️ کیفیت معتبر نیست."))
        return
    latest = draft.get("latest") or {}
    sub_id = db.add_subscription(
        query.from_user.id, draft["channel_id"],
        channel_title=draft["channel_title"],
        channel_url=draft["channel_url"], kind=kind, quality=quality,
        last_video_id=latest.get("video_id"),
        last_video_title=latest.get("title"),
        last_video_published=latest.get("published"))
    if sub_id is None:
        notice = (f"ℹ️ کانال «{draft['channel_title']}» از قبل در "
                  "اشتراک‌هایت هست.")
    else:
        label = (f"🎵 فقط صدا {quality} kbps" if kind == "audio"
                 else _quality_label("fa", quality))
        notice = (f"✅ اشتراک کانال «{draft['channel_title']}» با کیفیت "
                  f"{label} فعال شد.\n"
                  "هر ۱۵ دقیقه بررسی می‌شود و فقط ویدیوهای جدید از "
                  "این به بعد برایت ارسال می‌شوند؛ ویدیوهای قبلی "
                  "ارسال نمی‌شوند.")
    await _admin_edit(query, _admin_subs_view(query.from_user.id, notice))


async def _deliver_subscription_video(bot: Bot, sub: dict,
                                      entry: dict) -> None:
    """Download one new upload and deliver it to the subscribed admin.

    Same path as a manual download (cache, cache channels,
    copy_message, history, no local file kept). Raises on failure so
    the subscription checker can retry on the next round. The daily
    limit is not consulted: only admins have subscriptions and admins
    are exempt.
    """
    admin_id = int(sub["admin_id"])
    if not _is_admin(admin_id):
        raise RuntimeError("subscriber is no longer an admin")
    video_id = entry["video_id"]
    url = entry.get("url") or f"https://www.youtube.com/watch?v={video_id}"
    kind = sub.get("kind") or "video"
    requested = int(sub["quality"])
    lang = languages.get(admin_id) or "fa"
    info = await extract_metadata(settings, url)
    if info is None:
        raise RuntimeError(f"metadata unavailable for {video_id}")
    if kind == "audio":
        effective = requested
    else:
        available = _available_qualities(info)
        at_or_below = [q for q in available if 0 < q <= requested]
        if at_or_below:
            effective = max(at_or_below)
        elif available and available != [0]:
            effective = min(available)  # nothing lower: smallest exists
        else:
            effective = 0  # best available
    slim_info = {
        key: info.get(key)
        for key in ("title", "duration", "uploader", "channel", "artist",
                    "track", "upload_date", "timestamp", "description")
    }
    slim_info.setdefault("title", entry.get("title"))
    slim_info["formats"] = [
        {k: f.get(k) for k in ("width", "height", "filesize",
                               "filesize_approx")}
        for f in (info.get("formats") or [])
    ]
    pending[video_id] = {"url": url, "source": "youtube",
                         "info": slim_info,
                         "qualities": _available_qualities(info)}
    _save_pending(pending)
    channel_title = sub.get("channel_title") or sub["channel_id"]
    title = info.get("title") or entry.get("title") or video_id
    await bot.send_message(
        admin_id, f"📺 ویدیوی جدید از کانال {channel_title}\n🎬 {title}")
    stages = (("info", "download", "convert", "upload", "send")
              if kind == "audio" else None)
    status = await bot.send_message(
        admin_id, render_status(title, "info", lang=lang, stages=stages))
    await _background_download(bot, admin_id, video_id, effective, status,
                               lang, kind=kind, raise_on_error=True)


async def _admin_sub_check_now(query: CallbackQuery) -> None:
    """«🔄 بررسی الان»: force-check this admin's subscriptions now."""
    admin_id = query.from_user.id
    if not db.list_subscriptions(admin_id):
        await _admin_edit(query, _admin_subs_view(admin_id))
        return
    await _admin_edit(query, (
        "🔄 در حال بررسی کانال‌هایت…\n"
        "اگر ویدیوی جدیدی باشد همین حالا دانلود و ارسال می‌شود.",
        InlineKeyboardMarkup(inline_keyboard=[])))
    try:
        summary = await check_subscriptions(
            db, settings,
            deliver=lambda sub, entry: _deliver_subscription_video(
                query.bot, sub, entry),
            is_admin=_is_admin,
            notify=lambda uid, text: query.bot.send_message(uid, text),
            only_admin_id=admin_id, force=True)
    except Exception:
        logger.exception("manual subscription check failed")
        summary = None
    if summary is None:
        notice = "😕 بررسی ناموفق بود؛ در بررسی خودکار بعدی دوباره تلاش می‌شود."
    elif summary["sent"]:
        notice = f"✅ بررسی تمام شد: {summary['sent']} ویدیوی جدید ارسال شد."
    elif summary["errors"] or summary["failed"]:
        notice = ("⚠️ بررسی انجام شد ولی بعضی ویدیوها ارسال نشدند؛ "
                  "در بررسی بعدی دوباره تلاش می‌شود.")
    else:
        notice = "✅ بررسی تمام شد: ویدیوی جدیدی نبود."
    await _admin_edit(query, _admin_subs_view(admin_id, notice))


OWNER_TELEGRAM_IDS = {647462399, 8172765210}  # SalmaN's accounts (@HugTheWorId, @Sackgasse)


@router.message(lambda m: m.document is not None)
async def receive_telethon_credentials(message: Message, bot: Bot) -> None:
    """Owner-only: accept a text file with TELETHON_API_ID/HASH for userbot setup."""
    if not message.from_user or message.from_user.id not in OWNER_TELEGRAM_IDS:
        return
    document = message.document
    assert document is not None
    name = (document.file_name or "").lower()
    if not (name.endswith(".txt") or name.endswith(".env")):
        await message.reply("فایل باید متنی (.txt) باشد.")
        return
    buffer = await bot.download(document)
    text = buffer.read().decode("utf-8", errors="replace") if buffer else ""
    values: dict[str, str] = {}
    bare: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip().upper()] = value.strip().strip('"').strip("'")
        else:
            bare.append(line)
    # A BotFather token file switches the downloader to that bot
    # (e.g. @LoadingDownBot) on next restart.
    token_match = re.search(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b", text)
    if token_match and "token" in name:
        token_path = settings.data_dir / "bot_token.txt"
        token_path.write_text(token_match.group(0) + "\n")
        token_path.chmod(0o600)
        logger.info("Bot token received from owner and stored (value not logged)")
        await message.reply("توکن ربات جدید دریافت و ذخیره شد ✅")
        try:
            await message.delete()
        except TelegramBadRequest:
            pass
        return
    api_id = values.get("TELETHON_API_ID") or values.get("API_ID")
    api_hash = values.get("TELETHON_API_HASH") or values.get("API_HASH")
    if (not api_id or not api_hash) and len(bare) >= 2:
        api_id, api_hash = bare[0], bare[1]
    if not api_id or not api_id.isdigit() or not api_hash or len(api_hash) < 16:
        await message.reply(
            "فایل خوانده شد ولی API ID و API Hash معتبر در آن پیدا نشد. "
            "لطفاً فایل را با دو خط TELETHON_API_ID و TELETHON_API_HASH بفرستید."
        )
        return
    env_path = settings.data_dir / "telethon.env"
    env_path.write_text(f"TELETHON_API_ID={api_id}\nTELETHON_API_HASH={api_hash}\n")
    env_path.chmod(0o600)
    logger.info("Telethon API credentials received from owner and stored (values not logged)")
    await message.reply("دریافت شد ✅ API ID و Hash در جای امن روی سرور ذخیره شد.")
    try:
        await message.delete()
    except TelegramBadRequest:
        pass


def _available_qualities(info: dict | None) -> list[int]:
    """Standard qualities actually present in the format list."""
    if not info or not info.get("formats"):
        return [0]
    resolutions = set()
    for fmt in info["formats"]:
        width, height = fmt.get("width"), fmt.get("height")
        if width and height:
            resolutions.add(min(width, height))
    if not resolutions:
        return [0]
    available = [q for q in QUALITIES if any(r >= q * 0.9 for r in resolutions)]
    return available or [0]


def _approx_size(info: dict | None, quality: int) -> int | None:
    if not info or not quality:
        return None
    best = None
    for fmt in info.get("formats") or []:
        width, height = fmt.get("width"), fmt.get("height")
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if not (width and height and size):
            continue
        if abs(min(width, height) - quality) <= quality * 0.15:
            if best is None or size > best:
                best = size
    return best


def _quality_keyboard(media_id: str, qualities: list[int], info: dict | None, lang: str) -> InlineKeyboardMarkup:
    buttons = []
    for quality in qualities:
        label = _quality_label(lang, quality)
        size = _approx_size(info, quality)
        if size:
            label += f" • ~{format_bytes(size, lang)}"
        buttons.append(InlineKeyboardButton(text=label, callback_data=f"dl|{media_id}|{quality}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(
        text=t(lang, "audio_only_btn"), callback_data=f"audio|{media_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _audio_keyboard(media_id: str, info: dict | None, lang: str) -> InlineKeyboardMarkup:
    duration = (info or {}).get("duration") or 0
    buttons = []
    for kbps in AUDIO_BITRATES:
        label = f"🎵 {kbps} kbps"
        if duration:
            approx = int(duration * kbps * 1000 / 8)
            label += f" • ~{format_bytes(approx, lang)}"
        buttons.append(InlineKeyboardButton(
            text=label, callback_data=f"dl_audio|{media_id}|{kbps}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(
        text=t(lang, "back_btn"), callback_data=f"again|{media_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _show_quality_menu(message: Message, media_id: str, lang: str) -> None:
    request = pending.get(media_id) or {}
    info = request.get("info") or {}
    title = info.get("title") or t(lang, "video")
    lines = [f"🎬 {title}"]
    meta = []
    if info.get("duration"):
        meta.append(t(lang, "duration_label", duration=format_duration(info["duration"])))
    if info.get("uploader"):
        meta.append(f"👤 {info['uploader']}")
    meta.append(t(lang, "source_label",
                  source=source_label(lang, request.get("source", "generic"))))
    lines.append(" • ".join(meta))
    lines.append("\n" + t(lang, "choose_quality"))
    await message.reply(
        "\n".join(lines),
        reply_markup=_quality_keyboard(media_id, request.get("qualities") or [0], info, lang),
    )


@router.message()
async def catch_link(message: Message) -> None:
    url = extract_url(message.text)
    user = message.from_user
    if not url:
        if message.text and not message.text.startswith("/"):
            lang = _user_lang(user)
            await message.reply(t(lang, "no_link"), reply_markup=_main_keyboard(lang, message.from_user.id if message.from_user else None))
        return
    if user and not languages.get(user.id):
        # Language first; the link is processed right after the choice.
        _awaiting_link[user.id] = url
        await message.reply(CHOOSE_LANGUAGE, reply_markup=_language_keyboard())
        return
    await _process_link(message, url, _user_lang(user))


FETCHING_HEARTBEAT_SECONDS = 10.0


async def _fetching_heartbeat(status: Message, lang: str, source: str,
                              started_at: float,
                              interval: float = FETCHING_HEARTBEAT_SECONDS
                              ) -> None:
    """Re-edit the "fetching info" message with the elapsed time.

    Instagram metadata can legitimately take a while; without this
    the message looked frozen and users reported it as stuck. Edits
    only happen when the text changes, well inside Telegram limits.
    """
    last_text = ""
    try:
        while True:
            await asyncio.sleep(interval)
            text = render_fetching_info(
                lang, source_label(lang, source),
                elapsed=time.monotonic() - started_at)
            if text != last_text:
                last_text = text
                await _edit_safe(status, text)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 - heartbeat must never kill the flow
        logger.exception("fetching heartbeat failed")


async def _stop_heartbeat(task: asyncio.Task) -> None:
    """Cancel a heartbeat task; its failure must never break the flow.

    Awaiting a heartbeat that died on a network error used to raise
    here, before the final edit, leaving the user staring at the
    frozen "fetching info… 0:01" message forever.
    """
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        logger.exception("fetching heartbeat ended with an error")


async def _process_link(message: Message, url: str, lang: str) -> None:
    if message.from_user:
        reason = _limit_status(message.from_user.id)
        if reason:
            await message.reply(
                _limit_message(lang, message.from_user.id, reason),
                reply_markup=ReplyKeyboardRemove())
            return
    source = detect_source(url)
    started_at = time.monotonic()
    # ReplyKeyboardRemove also drops the old share-phone reply keyboard.
    status = await message.reply(
        render_fetching_info(lang, source_label(lang, source), elapsed=0),
        reply_markup=ReplyKeyboardRemove())
    heartbeat = asyncio.ensure_future(
        _fetching_heartbeat(status, lang, source, started_at))
    # Whatever happens below, the user must never be left staring at
    # the "fetching info" message: metadata runs in a killable child
    # process with a hard cap and one retry (see downloader), the
    # heartbeat above keeps the elapsed time ticking, and every
    # failure path edits the message into a clear localized error.
    # Facebook share links are resolved inside that child process
    # (yt-dlp rejects /share/… URLs) and come back as _resolved_url.
    # Independent overall cap on top of the per-attempt caps inside
    # extract_metadata: whatever happens in there, this handler
    # reaches the quality menu or a clear error, never a frozen
    # "fetching info" message. Instagram/Facebook/generic get
    # 2 x 30 s attempts + retry delay; YouTube 2 x 90 s.
    overall_cap = 200.0 if source == "youtube" else 75.0
    logger.info("metadata fetch started source=%s", source)
    try:
        info = await asyncio.wait_for(
            extract_metadata(settings, url), timeout=overall_cap)
    except (asyncio.TimeoutError, TimeoutError):
        await _stop_heartbeat(heartbeat)
        logger.warning(
            "metadata fetch timed out source=%s after %.0fs",
            source, time.monotonic() - started_at)
        # Instagram/Facebook going silent is almost always the login
        # wall; other sources get the plain network error.
        await _edit_final(status, _friendly_error(
            source, "metadata timeout login", lang)
            if source in ("instagram", "facebook")
            else t(lang, "error_network"))
        return
    except Exception as exc:  # noqa: BLE001 - friendly error, log details
        await _stop_heartbeat(heartbeat)
        logger.exception("metadata fetch failed for %s link", source)
        await _edit_final(status, _friendly_error(source, str(exc), lang))
        return
    await _stop_heartbeat(heartbeat)
    logger.info(
        "metadata fetch done source=%s ok=%s in %.1fs",
        source, info is not None, time.monotonic() - started_at)
    if info is not None:
        url = info.pop("_resolved_url", None) or url
    media_id = make_media_id(url, source)
    if info is None:
        await _edit_final(status, _friendly_error(source, "metadata", lang))
        return
    slim_info = {
        key: info.get(key)
        for key in ("title", "duration", "uploader", "channel", "artist",
                    "track", "upload_date", "timestamp", "description")
    }
    slim_info["formats"] = [
        {k: f.get(k) for k in ("width", "height", "filesize", "filesize_approx")}
        for f in (info.get("formats") or [])
    ]
    pending[media_id] = {
        "url": url,
        "source": source,
        "info": slim_info,
        "qualities": _available_qualities(info),
    }
    _save_pending(pending)
    try:
        await status.delete()
    except TelegramBadRequest:
        pass
    await _show_quality_menu(message, media_id, lang)


def _meta_from(info: dict | None, source: str) -> dict:
    """Readable metadata stored with cache/history rows."""
    info = info or {}
    upload_date = info.get("upload_date")
    if not upload_date and info.get("timestamp"):
        try:
            upload_date = datetime.fromtimestamp(
                int(info["timestamp"]), tz=timezone.utc).strftime("%Y%m%d")
        except (TypeError, ValueError, OSError):
            upload_date = None
    return {
        "uploader": (info.get("uploader") or info.get("channel")
                     or info.get("artist")),
        "duration": int(info["duration"]) if info.get("duration") else None,
        "source": source,
        "upload_date": str(upload_date) if upload_date else None,
    }


def _friendly_error(source: str, text: str, lang: str) -> str:
    lowered = text.lower()
    if "drm protected" in lowered:
        return t(lang, "error_drm")
    if "sign in" in lowered or "login" in lowered or "cookies" in lowered or "private" in lowered:
        if source in ("instagram", "facebook"):
            return t(lang, "error_login", source=source_label(lang, source))
        return t(lang, "error_rejected")
    if "unsupported url" in lowered or "no video" in lowered or "metadata" in lowered:
        # Facebook/Instagram metadata failures are almost always the
        # login wall (e.g. unresolved share links), not a missing video.
        if source in ("instagram", "facebook"):
            return t(lang, "error_login", source=source_label(lang, source))
        return t(lang, "error_not_found")
    if "403" in lowered or "forbidden" in lowered:
        return t(lang, "error_forbidden")
    if "too large" in lowered or "max_filesize" in lowered or "file is larger" in lowered:
        return t(lang, "error_too_large")
    if ("timed out" in lowered or "timeout" in lowered
            or "network" in lowered or "stalled" in lowered):
        return t(lang, "error_network")
    return t(lang, "error_generic")


class ProgressReporter:
    """Edits one status message with stage + progress, throttled.

    A heartbeat re-edits the card every HEARTBEAT_SECONDS with the
    elapsed time even when the percent is frozen, so the user can see
    the bot is alive (and for how long) instead of staring at a card
    that looks stuck. Edits happen only when the text actually
    changes, staying well inside Telegram's edit limits.
    """

    HEARTBEAT_SECONDS = 30.0

    def __init__(self, message: Message, title: str, lang: str = "en",
                 kind: str = "video",
                 heartbeat_seconds: float | None = None):
        self.message = message
        self.title = title
        self.lang = lang
        self.stages = (
            ("info", "download", "convert", "upload", "send")
            if kind == "audio" else None
        )
        self.loop = asyncio.get_running_loop()
        self._last_edit = 0.0
        self._last_percent: float | None = None
        self._last_text = ""
        self._started_at = time.monotonic()
        self._state: dict = {"stage": "info"}
        self._heartbeat_seconds = (
            heartbeat_seconds if heartbeat_seconds is not None
            else self.HEARTBEAT_SECONDS)
        self._heartbeat_task: asyncio.Task | None = None

    def start_heartbeat(self) -> None:
        if self._heartbeat_task is None:
            self._heartbeat_task = asyncio.ensure_future(self._heartbeat())

    def stop(self) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

    async def _heartbeat(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._heartbeat_seconds)
                await self.update(**self._state, force=True)
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            logger.exception("progress heartbeat failed")

    async def update(self, stage: str, percent=None, downloaded=None,
                     total=None, speed=None, eta=None, force: bool = False) -> None:
        self._state = {"stage": stage, "percent": percent,
                       "downloaded": downloaded, "total": total,
                       "speed": speed, "eta": eta}
        now = time.monotonic()
        if not force:
            if now - self._last_edit < 2.0:
                if percent is None or self._last_percent is None:
                    return
                if abs(percent - self._last_percent) < 5:
                    return
        text = render_status(
            self.title, stage, percent, downloaded, total, speed, eta,
            lang=self.lang, stages=self.stages,
            elapsed=now - self._started_at)
        if text == self._last_text:
            return
        self._last_text = text
        self._last_edit = now
        self._last_percent = percent
        await _edit_safe(self.message, text)

    def from_thread(self, payload: dict) -> None:
        """yt-dlp progress hook runs in a worker thread."""
        asyncio.run_coroutine_threadsafe(
            self.update(
                payload.get("stage", "download"),
                percent=payload.get("percent"),
                downloaded=payload.get("downloaded"),
                total=payload.get("total"),
                speed=payload.get("speed"),
                eta=payload.get("eta"),
            ),
            self.loop,
        )

    async def upload_progress(self, current: int, total: int) -> None:
        percent = (current / total * 100) if total else None
        await self.update("upload", percent=percent, downloaded=current, total=total)


async def _edit_safe(message: Message, text: str) -> None:
    try:
        await message.edit_text(text)
    except TelegramRetryAfter as exc:
        # flood limit: skip this update, the next one will land
        logger.info("status edit flood-limited, retry after %ss",
                    exc.retry_after)
    except TelegramBadRequest as exc:
        logger.info("status edit rejected: %s", exc)
    except Exception:  # noqa: BLE001 - a progress edit must never crash
        logger.exception("status edit failed")


async def _edit_final(message: Message, text: str) -> None:
    """Edit a status message into its final text, flood limit or not.

    Unlike progress updates this one must land: if it is swallowed by
    a TelegramRetryAfter the user is left staring at "fetching info…"
    forever, which is exactly the stuck message users reported.
    """
    for attempt in range(3):
        try:
            await message.edit_text(text)
            return
        except TelegramRetryAfter as exc:
            logger.info("final edit flood-limited, retry after %ss",
                        exc.retry_after)
            await asyncio.sleep(min(max(exc.retry_after, 1), 35))
        except TelegramBadRequest as exc:
            # Not modified is fine; anything else (message gone, can't
            # be edited) must not leave the frozen status as the last
            # word -- send the final text as a fresh message instead.
            if "not modified" in str(exc).lower():
                return
            logger.warning("final edit rejected: %s", exc)
            break
        except Exception:  # noqa: BLE001 - network etc.: retry, then send
            logger.exception("final edit failed (attempt %s)", attempt + 1)
            await asyncio.sleep(2)
    try:
        await message.answer(text)
    except Exception:  # noqa: BLE001
        logger.exception("final message could not be delivered")


def _file_id_of(message) -> str | None:
    # copy_message returns a MessageId, which carries no file_id.
    video = getattr(message, "video", None)
    if video:
        return video.file_id
    audio = getattr(message, "audio", None)
    if audio:
        return audio.file_id
    document = getattr(message, "document", None)
    if document:
        return document.file_id
    return None


def _file_size_of(message) -> int | None:
    for attr in ("video", "audio", "document"):
        media = getattr(message, attr, None)
        if media is not None and getattr(media, "file_size", None):
            return int(media.file_size)
    return None


async def _send_cached(bot: Bot, user_id: int, entry: dict, caption: str | None,
                       kind: str = "video") -> tuple[bool, int | None]:
    """Send by file_id; returns (sent, file_size from Telegram)."""
    file_id = entry.get("file_id")
    if not file_id:
        return False, None
    try:
        if kind == "audio":
            sent = await bot.send_audio(
                chat_id=user_id, audio=file_id, caption=caption,
                title=entry.get("title"), performer=entry.get("performer"))
        else:
            sent = await bot.send_video(chat_id=user_id, video=file_id,
                                        caption=caption)
        return True, _file_size_of(sent)
    except (TelegramBadRequest, TelegramForbiddenError):
        try:
            sent = await bot.send_document(chat_id=user_id,
                                           document=file_id, caption=caption)
            return True, _file_size_of(sent)
        except (TelegramBadRequest, TelegramForbiddenError):
            return False, None


def _delete_local(path: Path | None) -> None:
    """Files never stay on this machine once Telegram has them."""
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except OSError:
        logger.exception("could not delete local file %s", path)


async def _deliver(bot: Bot, user_id: int, media_id: str, quality: int | str,
                   path: Path, caption: str, reporter: ProgressReporter,
                   kind: str = "video", title: str | None = None,
                   performer: str | None = None,
                   duration: int | None = None,
                   source_url: str | None = None,
                   meta: dict | None = None) -> dict:
    """Upload/send the file, store only Telegram ids, delete the local file.

    Returns {"file_id":..., "channel_id":..., "channel_msg_id":...,
    "size_bytes":...} with the real local file size.
    """
    size_bytes = path.stat().st_size if path.exists() else None
    if settings.userbot_configured:
        try:
            await reporter.update("upload", percent=0, force=True)
            channel_id, channel_msg_id = await upload_to_channel(
                settings, path, caption, progress_cb=reporter.upload_progress,
                title=title, performer=performer,
            )
        except Exception:
            if path.stat().st_size > 49_000_000:
                raise
            logger.exception("userbot channel upload failed; sending directly")
        else:
            # The file now lives in the cache channel: delete the local
            # copy immediately, keep only the Telegram identifiers.
            _delete_local(path)
            await reporter.update("send", percent=100, force=True)
            # copyMessage sends a fresh copy without the
            # "Forwarded from ..." header.
            copied = await bot.copy_message(
                chat_id=user_id, from_chat_id=channel_id, message_id=channel_msg_id
            )
            ids = {"file_id": _file_id_of(copied), "channel_id": channel_id,
                   "channel_msg_id": channel_msg_id,
                   "size_bytes": size_bytes}
            db.cache_store(media_id, quality, caption=caption, title=title,
                           performer=performer, source_url=source_url,
                           kind=kind, **(meta or {}), **ids)
            return ids
    if path.stat().st_size > settings.max_filesize:
        raise RuntimeError("file is larger than direct-send limit (too large)")
    await reporter.update("send", force=True)
    try:
        if kind == "audio":
            sent = await bot.send_audio(
                chat_id=user_id, audio=FSInputFile(path), caption=caption,
                title=title, performer=performer, duration=duration,
            )
        else:
            sent = await bot.send_video(
                chat_id=user_id, video=FSInputFile(path), caption=caption,
                supports_streaming=True,
            )
    except TelegramBadRequest:
        sent = await bot.send_document(chat_id=user_id, document=FSInputFile(path), caption=caption)
    ids = {"file_id": _file_id_of(sent), "channel_id": None,
           "channel_msg_id": None,
           "size_bytes": _file_size_of(sent) or size_bytes}
    db.cache_store(media_id, quality, caption=caption, title=title,
                   performer=performer, source_url=source_url, kind=kind,
                   **(meta or {}), **ids)
    _delete_local(path)
    return ids


async def _finish(bot: Bot, user_id: int, media_id: str, quality: int | str,
                  status: Message, lang: str, kind: str = "video",
                  title: str | None = None, source_url: str | None = None,
                  ids: dict | None = None, meta: dict | None = None,
                  performer: str | None = None) -> None:
    ids = ids or {}
    download_id = db.record_download(
        user_id, media_id, quality, kind=kind, title=title,
        performer=performer, **(meta or {}),
        source_url=source_url, file_id=ids.get("file_id"),
        channel_id=ids.get("channel_id"),
        channel_msg_id=ids.get("channel_msg_id"),
        size_bytes=ids.get("size_bytes"))
    try:
        await status.delete()
    except TelegramBadRequest:
        pass
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "again_btn"),
                              callback_data=f"again|{media_id}")],
        [InlineKeyboardButton(text=t(lang, "share_btn"),
                              callback_data=f"share|{download_id}|0"),
         InlineKeyboardButton(text=t(lang, "downloads_btn"),
                               callback_data="mydownloads")],
    ])
    await bot.send_message(user_id, t(lang, "done_audio" if kind == "audio" else "done"), reply_markup=keyboard)


async def _background_download(bot: Bot, user_id: int, media_id: str, quality: int,
                               status: Message, lang: str,
                               kind: str = "video",
                               raise_on_error: bool = False) -> bool:
    # quality is the video height for kind="video", kbps for kind="audio".
    # Returns True once delivered. With raise_on_error (automatic
    # subscription delivery) failures propagate so the caller can retry
    # later instead of marking the video as sent.
    cache_quality: int | str = audio_cache_key(quality) if kind == "audio" else quality
    request = pending.get(media_id) or {}
    url = request.get("url") or f"https://www.youtube.com/watch?v={media_id}"
    source = request.get("source") or detect_source(url)
    info = request.get("info") or {}
    # Clean, readable title for storage/display; raw info stays for captions.
    title = clean_title(info.get("title") or info.get("track")) or t(lang, "video")
    performer = info.get("uploader") or info.get("channel") or info.get("artist")
    duration = int(info["duration"]) if info.get("duration") else None
    meta = _meta_from(info, source)
    reporter = ProgressReporter(status, title, lang, kind=kind)
    reporter.start_heartbeat()
    path: Path | None = None
    try:
        db.upsert_user(user_id, language=lang)
        entry = db.cache_get(media_id, cache_quality) or {}
        caption = entry.get("caption")
        entry_meta = {k: entry.get(k) or meta.get(k)
                      for k in ("uploader", "duration", "source", "upload_date")}
        entry_performer = entry.get("performer") or performer
        if entry.get("file_id"):
            sent_cached, cached_size = await _send_cached(
                bot, user_id, entry, caption, kind=kind)
            if sent_cached:
                size = entry.get("size_bytes") or cached_size
                if size and not entry.get("size_bytes"):
                    db.cache_store(media_id, cache_quality, kind=kind, size_bytes=size)
                await _finish(
                    bot, user_id, media_id, cache_quality, status, lang,
                    kind=kind,
                    title=clean_title(entry.get("title")) or title,
                    source_url=entry.get("source_url") or url,
                    meta=entry_meta, performer=entry_performer,
                    ids={"file_id": entry.get("file_id"),
                         "channel_id": entry.get("channel_id"),
                         "channel_msg_id": entry.get("channel_msg_id"),
                         "size_bytes": size})
                return True
        if entry.get("channel_msg_id"):
            channel_id = entry.get("channel_id") or settings.down_channel
            if isinstance(channel_id, str) and channel_id.lstrip("-").isdigit():
                channel_id = int(channel_id)
            try:
                await bot.copy_message(
                    chat_id=user_id, from_chat_id=channel_id,
                    message_id=int(entry["channel_msg_id"]),
                )
                await _finish(bot, user_id, media_id, cache_quality, status, lang,
                              kind=kind, title=clean_title(entry.get("title")) or title,
                              source_url=entry.get("source_url") or url,
                              meta=entry_meta, performer=entry_performer,
                              ids={"file_id": entry.get("file_id"),
                                   "channel_id": int(channel_id),
                                   "channel_msg_id": int(entry["channel_msg_id"]),
                                   "size_bytes": entry.get("size_bytes")})
                return True
            except TelegramBadRequest:
                pass

        # No usable Telegram identifier: download fresh. Local files are
        # never reused as a cache; they are deleted after delivery.
        await reporter.update("info", force=True)
        await reporter.update("download", percent=0, force=True)
        if kind == "audio":
            path = await download_audio(
                settings, url, media_id, quality, progress_cb=reporter.from_thread
            )
        else:
            path = await download_video(
                settings, url, media_id, quality, progress_cb=reporter.from_thread
            )
        await reporter.update(
            "convert" if kind == "audio" else "prepare", percent=100, force=True)

        if not caption:
            if not info.get("title"):
                # Best-effort caption metadata only: the file is already
                # downloaded, a slow source must not fail the delivery.
                try:
                    info = await extract_metadata(settings, url) or {}
                except Exception:  # noqa: BLE001
                    info = {}
                title = clean_title(info.get("title")) or title
                performer = (info.get("uploader") or info.get("channel")
                             or performer)
                duration = int(info["duration"]) if info.get("duration") else duration
                meta = _meta_from(info, source)
            caption = (build_audio_caption(info, url, quality) if kind == "audio"
                       else build_caption(info, url, quality))

        ids = await _deliver(bot, user_id, media_id, cache_quality, path, caption, reporter,
                       kind=kind,
                       title=title if kind == "audio" else title,
                       performer=performer if kind == "audio" else None,
                       duration=duration if kind == "audio" else None,
                       source_url=url, meta=meta)
        path = None  # already deleted by _deliver
        await _finish(bot, user_id, media_id, cache_quality, status, lang,
                      kind=kind, title=title, source_url=url, ids=ids,
                      meta=meta, performer=performer)
        return True
    except Exception as exc:  # noqa: BLE001 - report to user, log details
        logger.exception("download failed for %s@%s", media_id, cache_quality)
        reporter.stop()
        _delete_local(path)
        await _edit_safe(status, _friendly_error(source, str(exc), lang))
        if raise_on_error:
            raise
        return False
    finally:
        reporter.stop()


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("again|"))
async def on_again(query: CallbackQuery) -> None:
    media_id = (query.data or "").split("|", 1)[1]
    await query.answer()
    lang = _user_lang(query.from_user)
    if media_id not in pending:
        if query.message:
            await query.message.reply(t(lang, "resend_link"))
        return
    if query.message:
        await _show_quality_menu(query.message, media_id, lang)


def _approx_delivery_size(media_id: str, quality: int,
                          kind: str = "video") -> int | None:
    """Best size estimate before downloading: cache size, else format
    metadata (audio: duration x bitrate)."""
    cache_quality = audio_cache_key(quality) if kind == "audio" else quality
    entry = db.cache_get(media_id, cache_quality) or {}
    if entry.get("size_bytes"):
        return int(entry["size_bytes"])
    info = (pending.get(media_id) or {}).get("info") or {}
    if kind == "audio":
        duration = info.get("duration")
        return int(duration * quality * 1000 / 8) if duration else None
    size = _approx_size(info, quality)
    if size:
        return size
    if not quality:  # best quality: largest known format
        sizes = [f.get("filesize") or f.get("filesize_approx")
                 for f in info.get("formats") or []]
        sizes = [int(x) for x in sizes if x]
        return max(sizes) if sizes else None
    return None


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("dl|"))
async def on_quality_choice(query: CallbackQuery) -> None:
    try:
        _, media_id, quality_raw = (query.data or "").split("|", 2)
        quality = int(quality_raw)
    except (ValueError, AttributeError):
        await query.answer(t(_user_lang(query.from_user), "invalid_request"), show_alert=True)
        return
    lang = _user_lang(query.from_user)
    approx = _approx_delivery_size(media_id, quality)
    reason = _limit_status(query.from_user.id, approx)
    if reason:
        await query.answer(
            _limit_message(lang, query.from_user.id, reason, approx),
            show_alert=True)
        return
    await query.answer()
    if query.message is None:
        return
    title = ((pending.get(media_id) or {}).get("info") or {}).get("title") or t(lang, "video")
    status = await query.message.reply(render_status(title, "info", lang=lang))
    asyncio.create_task(
        _background_download(query.bot, query.from_user.id, media_id, quality, status, lang)
    )


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("audio|"))
async def on_audio_menu(query: CallbackQuery) -> None:
    media_id = (query.data or "").split("|", 1)[1]
    await query.answer()
    if query.message is None:
        return
    lang = _user_lang(query.from_user)
    request = pending.get(media_id) or {}
    if not request:
        await query.message.reply(t(lang, "resend_link"))
        return
    info = request.get("info") or {}
    title = info.get("title") or t(lang, "video")
    text = f"🎵 {title}\n\n{t(lang, 'choose_audio_quality')}"
    keyboard = _audio_keyboard(media_id, info, lang)
    try:
        await query.message.edit_text(text, reply_markup=keyboard)
    except TelegramBadRequest:
        await query.message.reply(text, reply_markup=keyboard)


@router.callback_query(lambda c: bool(c.data) and c.data.startswith("dl_audio|"))
async def on_audio_choice(query: CallbackQuery) -> None:
    try:
        _, media_id, kbps_raw = (query.data or "").split("|", 2)
        kbps = int(kbps_raw)
        if kbps not in AUDIO_BITRATES:
            raise ValueError(kbps)
    except (ValueError, AttributeError):
        await query.answer(t(_user_lang(query.from_user), "invalid_request"), show_alert=True)
        return
    lang = _user_lang(query.from_user)
    approx = _approx_delivery_size(media_id, kbps, kind="audio")
    reason = _limit_status(query.from_user.id, approx)
    if reason:
        await query.answer(
            _limit_message(lang, query.from_user.id, reason, approx),
            show_alert=True)
        return
    await query.answer()
    if query.message is None:
        return
    title = ((pending.get(media_id) or {}).get("info") or {}).get("title") or t(lang, "video")
    status = await query.message.reply(
        render_status(title, "info", lang=lang,
                      stages=("info", "download", "convert", "upload", "send")))
    asyncio.create_task(
        _background_download(query.bot, query.from_user.id, media_id, kbps,
                             status, lang, kind="audio")
    )


class SurrogateBot(Bot):
    """Bot whose token is a Muse dynamic-credential surrogate.

    aiogram derives Bot.id by parsing the token, which fails for a
    surrogate, so the real id (learned from get_me) is stored and
    returned instead.
    """

    _real_id: int | None = None

    @property
    def id(self) -> int:  # type: ignore[override]
        if self._real_id is not None:
            return self._real_id
        return super().id


def build_bot(settings_: Settings) -> Bot:
    """Create the Bot without connecting. Handles surrogate tokens."""
    if not settings_.bot_token:
        raise RuntimeError("BOT_TOKEN is not set")
    session = AiohttpSession(proxy=settings_.proxy_url) if settings_.proxy_url else AiohttpSession()
    try:
        return Bot(token=settings_.bot_token, session=session)
    except Exception:
        # Muse dynamic-credential surrogate (hsurr:...) is not in BotFather
        # token format, so aiogram's format validation rejects it. Build with
        # a syntactically valid placeholder, then swap in the surrogate; the
        # egress proxy substitutes the real token in the URL path.
        bot = SurrogateBot(token="123456789:AAEplaceholderplaceholderplaceholder12", session=session)
        # Bot.token is a read-only property over the name-mangled __token.
        bot._Bot__token = settings_.bot_token  # noqa: SLF001
        return bot


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(router)
    return dp


async def _register_commands(bot: Bot) -> None:
    """Slash-command menu next to the message box, in all five languages."""
    for lang in LANGUAGES:
        commands = [
            BotCommand(command="start", description=t(lang, "cmd_start")),
            BotCommand(command="downloads", description=t(lang, "cmd_downloads")),
            BotCommand(command="profile", description=t(lang, "cmd_profile")),
            BotCommand(command="contacts", description=t(lang, "cmd_contacts")),
            BotCommand(command="language", description=t(lang, "cmd_language")),
            BotCommand(command="help", description=t(lang, "cmd_help")),
            BotCommand(command="admin", description=t(lang, "cmd_admin")),
        ]
        try:
            await bot.set_my_commands(commands, language_code=lang)
        except TelegramBadRequest:
            logger.exception("set_my_commands failed for %s", lang)
    # Default menu (users without one of the five languages): English.
    await bot.set_my_commands([
        BotCommand(command="start", description=t("en", "cmd_start")),
        BotCommand(command="downloads", description=t("en", "cmd_downloads")),
        BotCommand(command="profile", description=t("en", "cmd_profile")),
        BotCommand(command="contacts", description=t("en", "cmd_contacts")),
        BotCommand(command="language", description=t("en", "cmd_language")),
        BotCommand(command="help", description=t("en", "cmd_help")),
        BotCommand(command="admin", description=t("en", "cmd_admin")),
    ])


async def main() -> None:
    report = db.migrate_legacy(settings.cache_dir)
    logger.info("legacy migration: %s", report)
    bot = build_bot(settings)
    me = await bot.get_me()
    if isinstance(bot, SurrogateBot):
        bot._real_id = me.id
    logger.info("Bot running: @%s (userbot configured: %s)", me.username, settings.userbot_configured)
    await _register_commands(bot)
    # Weekly database backup to the admins; checks at startup (the very
    # first backup goes out immediately) and then hourly.
    backup_task = asyncio.create_task(backup_loop(bot, db, _admin_ids))
    # Admin YouTube subscriptions: due channels are checked every
    # 15 minutes and new uploads delivered to the subscribed admin.
    subs_task = asyncio.create_task(subscriptions_loop(
        db, settings,
        deliver=lambda sub, entry: _deliver_subscription_video(
            bot, sub, entry),
        is_admin=_is_admin,
        notify=lambda uid, text: bot.send_message(uid, text)))
    try:
        await build_dispatcher().start_polling(bot)
    finally:
        backup_task.cancel()
        subs_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Stopped")
        sys.exit(0)
