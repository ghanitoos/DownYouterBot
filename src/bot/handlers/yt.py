from aiogram import Router
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
import re
import asyncio
from urllib.parse import urlparse, parse_qs
import yt_dlp
from pathlib import Path
import os
from loguru import logger
import uuid
import json
from typing import Optional

from src.services.wrapper import (
    ensure_video_file,
    ensure_video_file_with_height,
)
from src.services.wrapper import (
    get_cached_telegram_file_id_with_quality,
    store_telegram_file_id_with_quality,
    get_caption_for_cached,
)
from src.services.userbot import upload_file
from src.config import settings
from src.services.limits import log_download

router = Router()
YOUTUBE_RE = re.compile(r"(https?://(?:www\.)?youtu(?:\.be|be\.com)/\S+)")

# keep a short-lived mapping of token -> url so callback_data stays small
_CALLBACK_MAP_PATH = Path("/home/salman/downyouter_bot/data/pending_callbacks.json")
_CALLBACK_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)


def _store_callback_url(url: str) -> str:
    token = uuid.uuid4().hex[:8]
    try:
        if _CALLBACK_MAP_PATH.exists():
            with _CALLBACK_MAP_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}
    except Exception:
        data = {}
    data[token] = url
    try:
        with _CALLBACK_MAP_PATH.open("w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass
    return token


def _get_callback_url(token: str, pop: bool = True) -> Optional[str]:
    try:
        if not _CALLBACK_MAP_PATH.exists():
            return None
        with _CALLBACK_MAP_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    url = data.get(token)
    if pop and url:
        try:
            data.pop(token, None)
            with _CALLBACK_MAP_PATH.open("w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass
    return url


def _parse_youtube_id(url: str) -> str | None:
    try:
        p = urlparse(url)
        host = p.netloc.lower()
        if host.endswith("youtu.be"):
            return p.path.lstrip("/") or None
        if "youtube" in host:
            qs = parse_qs(p.query)
            if "v" in qs and qs["v"]:
                return qs["v"][0]
            parts = [seg for seg in p.path.split("/") if seg]
            for segname in ("embed", "v", "shorts"):
                if segname in parts:
                    idx = parts.index(segname)
                    if idx + 1 < len(parts):
                        return parts[idx + 1]
    except Exception:
        return None
    return None


async def _build_caption_from_metadata(url: str, video_id: str | None, quality: str) -> str:
    # try existing cached caption first
    if video_id:
        try:
            c = get_caption_for_cached(video_id, quality)
            if c:
                return c
        except Exception:
            pass

    # fallback: extract metadata with yt-dlp
    def _extract():
        ydl_opts = {"skip_download": True, "quiet": True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            try:
                info = ydl.extract_info(url, download=False)
            except Exception:
                return None
        title = info.get("title") or ""
        desc = info.get("description") or ""
        uploader = info.get("uploader") or ""
        lines = []
        if title:
            lines.append(title)
        if desc:
            # keep description reasonably short
            desc_short = desc.strip()
            if len(desc_short) > 1000:
                desc_short = desc_short[:1000] + "..."
            lines.append(desc_short)
        if uploader:
            lines.append(f"By: {uploader}")
        lines.append(f"Quality: {quality}")
        lines.append(f"Source: {url}")
        return "\n\n".join(lines)

    try:
        caption = await asyncio.to_thread(_extract)
    except Exception:
        caption = None
    if not caption:
        caption = f"Source: {url} \nQuality: {quality}"
    return caption


@router.message(Command("start"))
async def start_cmd(message: Message):
    await message.reply("سلام — لینک یوتیوب را بفرستید تا دانلود شود.")


@router.message()
async def catch_link(message: Message):
    m = YOUTUBE_RE.search(message.text or "")
    if not m:
        return
    url = m.group(1)

    try:
        if settings.is_admin(message.from_user.id):
            await message.reply("در صف قرار گرفتید — شما ادمین هستید، دکمه‌های کیفیت نمایش داده نمی‌شوند.")
            return
    except Exception:
        pass

    token = _store_callback_url(url)
    buttons = [
        InlineKeyboardButton(text="144", callback_data=f"dlk|{token}|144"),
        InlineKeyboardButton(text="240", callback_data=f"dlk|{token}|240"),
        InlineKeyboardButton(text="360", callback_data=f"dlk|{token}|360"),
    ]
    buttons2 = [
        InlineKeyboardButton(text="480", callback_data=f"dlk|{token}|480"),
        InlineKeyboardButton(text="720", callback_data=f"dlk|{token}|720"),
        InlineKeyboardButton(text="1080", callback_data=f"dlk|{token}|1080"),
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=[buttons, buttons2])
    try:
        await message.reply("لطفاً کیفیت موردنظر را انتخاب کنید:", reply_markup=kb)
    except Exception:
        try:
            await message.reply("در صف دانلود قرار گرفتید. کیفیت را انتخاب کنید.")
        except Exception:
            pass


@router.callback_query(lambda c: c.data and c.data.startswith("dlk|"))
async def on_dl_choice(query: CallbackQuery):
    try:
        _, token, quality = query.data.split("|", 2)
        url = _get_callback_url(token)
        if not url:
            await query.message.reply("لینک منقضی شده یا معتبر نیست. لطفاً دوباره ارسال کنید.")
            try:
                await query.answer("درخواست منقضی شد", show_alert=True)
            except Exception:
                pass
            return
        vid = _parse_youtube_id(url)
        cached_name = f"{vid}_{quality}.mp4" if vid else "(unknown id)"
        msg = (
            "در صف دانلود قرار گرفت.\n"
            f"آدرس: {url}\n"
            f"کیفیت: {quality}\n"
            f"شناسه ویدیو: {vid if vid else 'نامشخص'}\n"
            f"نام فایل کش (در صورت موجود بودن): {cached_name}"
        )
        await query.message.reply(msg)
    except Exception:
        try:
            await query.message.reply("Queued for download.")
        except Exception:
            pass

    asyncio.create_task(_background_download(query.from_user.id, url, quality, query))


async def _background_download(user_id: int, url: str, quality: str, query: CallbackQuery):
    try:
        video_id = _parse_youtube_id(url)
        koocheh_cache = Path("/home/salman/javidnaman_bot") / "data" / "koocheh_cache"

        # If cached file exists, prefer that
        if video_id:
            cached_path = koocheh_cache / f"{video_id}_{quality}.mp4"
            if cached_path.exists():
                caption = await _build_caption_from_metadata(url, video_id, quality)

                # try fast send by stored file_id
                try:
                    cached_file_id = get_cached_telegram_file_id_with_quality(video_id, quality)
                except Exception:
                    cached_file_id = None

                bot = query.message.bot

                if cached_file_id:
                    try:
                        sent_msg = await bot.send_document(
                            chat_id=settings.down_channel,
                            document=cached_file_id,
                            caption=caption if caption else None,
                        )
                        try:
                            await bot.send_document(
                                chat_id=query.from_user.id,
                                document=cached_file_id,
                                caption=caption if caption else None,
                            )
                        except Exception:
                            try:
                                    # Copy message instead of forwarding so source channel is not shown
                                    await bot.copy_message(
                                        chat_id=query.from_user.id,
                                        from_chat_id=settings.down_channel,
                                        message_id=sent_msg.message_id,
                                        caption=caption if caption else None,
                                    )
                            except Exception:
                                pass
                        try:
                            await query.message.reply("فایل از کش ارسال شد (سریع).")
                        except Exception:
                            pass
                        try:
                            log_download(query.from_user.id)
                        except Exception:
                            pass
                        return
                    except TelegramBadRequest:
                        logger.warning(
                            "fast send failed for cached file_id, falling back to userbot: %s",
                            str(cached_path),
                        )

                # fallback: upload cached file with userbot
                api_id = os.environ.get("TELETHON_API_ID")
                api_hash = os.environ.get("TELETHON_API_HASH")
                session_file = os.environ.get(
                    "TELETHON_SESSION_FILE",
                    "/home/salman/downyouter_bot/config/secrets/telethon.session",
                )
                if api_id and api_hash and Path(session_file).exists():
                    try:
                        await query.message.reply(
                            "فایل کش‌شده با userbot در حال ارسال به کانال است..."
                        )
                    except Exception:
                        pass

                    def _upload():
                        return upload_file(
                            session_file,
                            api_id,
                            api_hash,
                            settings.down_channel,
                            str(cached_path),
                            caption=caption if caption else None,
                        )

                    try:
                        channel_msg_id = await asyncio.to_thread(_upload)
                    except Exception as e:
                        logger.exception(
                            "خطا در ارسال userbot برای فایل کش %s", str(cached_path)
                        )
                        try:
                            await query.message.reply(f"خطا در ارسال با userbot: {e}")
                        except Exception:
                            pass
                        return

                    try:
                        # Copy the channel message to the user so the source channel isn't revealed
                        copied = await bot.copy_message(
                            chat_id=query.from_user.id,
                            from_chat_id=settings.down_channel,
                            message_id=channel_msg_id,
                            caption=caption if caption else None,
                        )

                        saved = None
                        if getattr(copied, "video", None):
                            saved = copied.video.file_id
                        elif getattr(copied, "document", None):
                            saved = copied.document.file_id

                        if saved:
                            try:
                                await store_telegram_file_id_with_quality(
                                    video_id, quality, saved, caption=caption if caption else None
                                )
                            except Exception:
                                pass

                        try:
                            await query.message.reply("با userbot ارسال شد و برای شما کپی شد.")
                        except Exception:
                            pass

                        try:
                            log_download(query.from_user.id)
                        except Exception:
                            pass

                        return
                    except Exception:
                        try:
                            await query.message.reply(
                                "فایل در کانال منتشر شد ولی نتوانستم آن را برای شما ارسال کنم."
                            )
                        except Exception:
                            pass
                        return

        # Not cached or cache missed; download
        try:
            if quality.isdigit():
                max_h = int(quality)
                if max_h < 144:
                    max_h = 144
                if max_h > 1048:
                    max_h = 1048
                path = await ensure_video_file_with_height(video_id, url, max_h)
            else:
                path = await ensure_video_file(video_id, url)
        except Exception as e:
            txt = str(e)
            if "Sign in to confirm" in txt or "cookies" in txt.lower():
                try:
                    await query.message.reply("خطای کوکی/احراز هویت یوتیوب. لطفاً فایل کوکی معتبر قرار دهید.")
                except Exception:
                    pass
            else:
                try:
                    await query.message.reply(f"خطا در دانلود: {e}")
                except Exception:
                    pass
            return

        # Build caption and upload new download via userbot
        try:
            caption = await _build_caption_from_metadata(url, video_id, quality)
        except Exception:
            caption = None

        api_id = os.environ.get("TELETHON_API_ID")
        api_hash = os.environ.get("TELETHON_API_HASH")
        session_file = os.environ.get(
            "TELETHON_SESSION_FILE",
            "/home/salman/downyouter_bot/config/secrets/telethon.session",
        )
        if api_id and api_hash and Path(session_file).exists():
            try:
                await query.message.reply("در حال آپلود به کانال با userbot...")
            except Exception:
                pass

            def _upload_new():
                return upload_file(
                    session_file, api_id, api_hash, settings.down_channel, str(path), caption=caption if caption else None
                )

            try:
                channel_msg_id = await asyncio.to_thread(_upload_new)
            except Exception as e:
                logger.exception("خطا در آپلود با userbot: %s", str(path))
                try:
                    await query.message.reply(f"خطا در آپلود با userbot: {e}")
                except Exception:
                    pass
                return

            try:
                bot = query.message.bot
                # Copy the uploaded channel message to the user so it doesn't show as forwarded
                try:
                    copied = await bot.copy_message(
                        chat_id=query.from_user.id,
                        from_chat_id=settings.down_channel,
                        message_id=channel_msg_id,
                        caption=caption if caption else None,
                    )

                    saved = None
                    if getattr(copied, "video", None):
                        saved = copied.video.file_id
                    elif getattr(copied, "document", None):
                        saved = copied.document.file_id

                    if saved:
                        try:
                            await store_telegram_file_id_with_quality(
                                video_id, quality, saved, caption=caption if caption else None
                            )
                        except Exception:
                            pass

                    try:
                        await query.message.reply("با موفقیت آپلود شد و برای شما کپی شد.")
                    except Exception:
                        pass

                    try:
                        log_download(query.from_user.id)
                    except Exception:
                        pass
                except Exception:
                    try:
                        await query.message.reply("فایل آپلود شد اما نتوانستم آن را برای شما ارسال کنم.")
                    except Exception:
                        pass
            except Exception:
                try:
                    await query.message.reply("فایل آپلود شد اما نتوانستم آن را برای شما فوروارد کنم.")
                except Exception:
                    pass
        else:
            try:
                await query.message.reply("userbot پیکربندی نشده است؛ نمی‌توانم فایل بزرگ را ارسال کنم.")
            except Exception:
                pass
    except Exception:
        logger.exception("خطا در پس‌زمینه دانلود")
        try:
            await query.message.reply("خطایی در پردازش دانلود رخ داد.")
        except Exception:
            pass
