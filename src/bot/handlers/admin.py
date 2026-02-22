from aiogram import Router
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.filters import Command
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from src.services.wrapper_db import get_db, crud
from pathlib import Path
from src.config import settings
import re

YOUTUBE_RE = re.compile(r"(https?://(?:www\.)?youtu(?:\.be|be\.com)/\S+)")

router = Router()

@router.message(Command('start'))
async def start_cmd(message: Message):
    # Ensure user exists and possibly promote to initial admin
    async with get_db() as session:
        user = await crud.get_or_create_user(
            session,
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            last_name=message.from_user.last_name,
        )
        admins = await crud.get_admin_users(session)
        if not admins:
            # First user becomes admin and cannot be removed
            await crud.set_user_admin_status(session, message.from_user.id, is_admin=True)
            await message.reply("شما اولین ادمین ربات شدید. این وضعیت قابل حذف نیست.")
            return

    # If the user is an admin, show the admin keyboard automatically
    if user and getattr(user, 'is_admin', False):
        kb = ReplyKeyboardMarkup(keyboard=[
            [KeyboardButton(text='/whoami'), KeyboardButton(text='/admins'), KeyboardButton(text='/show_quality')],
            [KeyboardButton(text='/view_cookies'), KeyboardButton(text='/set_cookies')],
            [KeyboardButton(text='/disable_service'), KeyboardButton(text='/enable_service')],
            [KeyboardButton(text='/list_users'), KeyboardButton(text='/user_stats')],
            [KeyboardButton(text='/addadmin'), KeyboardButton(text='/removeadmin')],
            [KeyboardButton(text='/list_blocked'), KeyboardButton(text='/block'), KeyboardButton(text='/unblock')],
            [KeyboardButton(text='/set_limits'), KeyboardButton(text='/hide_menu')],
        ], resize_keyboard=True)

        await message.reply('خوش آمدید ادمین — منوی مدیریتی باز شد.', reply_markup=kb)
        return

    await message.reply("خوش آمدید — لینک یوتیوب را بفرستید تا دانلود شود.")


@router.message(Command('whoami'))
async def whoami_cmd(message: Message):
    """Utility to tell the user their Telegram numeric id (helpful for admin setup)."""
    await message.reply(f"Your Telegram id: {message.from_user.id}")


def _is_admin_sync(user_id: int) -> bool:
    # helper not used for async checks; keep simple
    return False


@router.message(Command('admins'))
async def list_admins(message: Message):
    async with get_db() as session:
        admins = await crud.get_admin_users(session)
        if not admins:
            await message.reply("هیچ ادمینی ثبت نشده است.")
            return
        lines = [f"{a.telegram_id} — @{a.username or '—'} ({a.first_name or ''} {a.last_name or ''})" for a in admins]
        await message.reply("ادمین‌ها:\n" + "\n".join(lines))


@router.message(Command('addadmin'))
async def add_admin(message: Message):
    # Usage: /addadmin <telegram_id>
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("استفاده: /addadmin <telegram_id>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.reply("آیدی صحیح نیست")
        return

    # Only existing admins may add
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند ادمین جدید اضافه کنند.")
            return
        await crud.set_user_admin_status(session, target_id, is_admin=True)
        await message.reply(f"کاربر {target_id} به عنوان ادمین اضافه شد.")


@router.message(Command('removeadmin'))
async def remove_admin(message: Message):
    # Usage: /removeadmin <telegram_id>
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("استفاده: /removeadmin <telegram_id>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.reply("آیدی صحیح نیست")
        return

    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند ادمین‌ها را حذف کنند.")
            return

        admins = await crud.get_admin_users(session)
        if not admins:
            await message.reply("هیچ ادمینی وجود ندارد")
            return
        # First admin (created earliest) must not be removed
        first_admin = admins[0]
        if first_admin.telegram_id == target_id:
            await message.reply("این ادمین اولیه قابل حذف نیست.")
            return

        # proceed to remove
        await crud.set_user_admin_status(session, target_id, is_admin=False)
        await message.reply(f"کاربر {target_id} از لیست ادمین‌ها حذف شد.")


@router.message(Command('view_cookies'))
async def view_cookies(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return

    cookie_path = Path('/home/salman/javidnaman_bot/config/secrets/yt_cookies.txt')
    if not cookie_path.exists():
        await message.reply("فایل کوکی پیدا نشد.")
        return
    content = cookie_path.read_text(encoding='utf-8')
    # send as file if large
    if len(content) > 4000:
        await message.reply_document(document=cookie_path.open('rb'))
    else:
        await message.reply(f"کوکی‌ها:\n{content}")


@router.message(Command('set_cookies'))
async def set_cookies(message: Message):
    # Usage: reply to this command with cookie text or use /set_cookies <content>
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return

    cookie_path = Path('/home/salman/javidnaman_bot/config/secrets/yt_cookies.txt')
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1:
        new_content = parts[1]
    elif message.reply_to_message and message.reply_to_message.text:
        new_content = message.reply_to_message.text
    else:
        await message.reply("لطفاً محتوای کوکی را پس از دستور وارد کنید یا به پیام حاوی کوکی ریپلای کنید.")
        return

    cookie_path.write_text(new_content, encoding='utf-8')
    await message.reply("فایل کوکی‌ها به‌روزرسانی شد.")


@router.message(Command('show_quality'))
async def show_quality(message: Message):
    """Admin-only: show the quality selection inline keyboard for a URL.

    Usage:
      /show_quality <url>
    or reply to a message that contains the YouTube link and run /show_quality
    """
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return

    # extract URL from command arg or from replied message
    parts = message.text.split(maxsplit=1)
    url = None
    if len(parts) > 1:
        url = parts[1].strip()
    elif message.reply_to_message and message.reply_to_message.text:
        m = YOUTUBE_RE.search(message.reply_to_message.text)
        if m:
            url = m.group(1)

    if not url:
        await message.reply("لطفاً لینک را به عنوان پارامتر بدهید یا به پیام حاوی لینک ریپلای کنید.")
        return

    buttons = [
        InlineKeyboardButton(text="144", callback_data=f"dl|{url}|144"),
        InlineKeyboardButton(text="240", callback_data=f"dl|{url}|240"),
        InlineKeyboardButton(text="360", callback_data=f"dl|{url}|360"),
    ]
    buttons2 = [
        InlineKeyboardButton(text="480", callback_data=f"dl|{url}|480"),
        InlineKeyboardButton(text="720", callback_data=f"dl|{url}|720"),
        InlineKeyboardButton(text="1080", callback_data=f"dl|{url}|1080"),
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=[buttons, buttons2])
    await message.reply("کیفیت را انتخاب کنید (پیشنهاد: بین 144 تا 1048).", reply_markup=kb)


@router.message(Command('disable_service'))
async def disable_service(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
    flag = Path(__file__).resolve().parents[3] / "config" / "secrets" / "downyouter_disabled.flag"
    flag.write_text("disabled\n", encoding='utf-8')
    await message.reply("سرویس دانلود غیرفعال شد.")


@router.message(Command('enable_service'))
async def enable_service(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
    flag = Path(__file__).resolve().parents[3] / "config" / "secrets" / "downyouter_disabled.flag"
    if flag.exists():
        flag.unlink()
    await message.reply("سرویس دانلود فعال شد.")


@router.message(Command('user_stats'))
async def user_stats(message: Message):
    # Usage: /user_stats <telegram_id>
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("استفاده: /user_stats <telegram_id>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.reply("آیدی صحیح نیست")
        return

    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
        user = await crud.get_user_by_telegram_id(session, target_id)
        if not user:
            await message.reply("کاربر یافت نشد.")
            return
        await message.reply(f"کاربر {target_id} - تعداد دانلودها: {user.memories_posts_count}")


@router.message(Command('list_users'))
async def list_users(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
        users = await crud.get_users_list_for_god(session, skip=0, limit=50)
        if not users:
            await message.reply("هیچ کاربری یافت نشد.")
            return
        lines = [f"{u.telegram_id} — @{u.username or '—'} — blocked={u.is_blocked} — downloads={u.memories_posts_count}" for u in users]
        await message.reply("کاربران (آخرین‌ها):\n" + "\n".join(lines))


@router.message(Command('block'))
async def block_user(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("استفاده: /block <telegram_id>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.reply("آیدی صحیح نیست")
        return
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
        user = await crud.set_user_is_blocked(session, target_id, is_blocked=True)
        if user:
            await message.reply(f"کاربر {target_id} بلاک شد.")
        else:
            await message.reply("کاربر یافت نشد.")


@router.message(Command('unblock'))
async def unblock_user(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("استفاده: /unblock <telegram_id>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.reply("آیدی صحیح نیست")
        return
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
        user = await crud.set_user_is_blocked(session, target_id, is_blocked=False)
        if user:
            await message.reply(f"کاربر {target_id} آنبلاک شد.")
        else:
            await message.reply("کاربر یافت نشد.")


@router.message(Command('list_blocked'))
async def list_blocked(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
        users = await crud.get_users_list_for_god(session, skip=0, limit=1000)
        blocked = [u for u in users if u.is_blocked]
        if not blocked:
            await message.reply("هیچ کاربری بلاک نشده است.")
            return
        lines = [f"{u.telegram_id} — @{u.username or '—'}" for u in blocked]
        await message.reply("کاربران بلاک شده:\n" + "\n".join(lines))

@router.message(Command('admin_menu'))
async def admin_menu(message: Message):
    """Show a reply-keyboard menu with admin actions (admin-only)."""
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این منو را ببینند.")
            return

    kb = ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text='/whoami'), KeyboardButton(text='/admins'), KeyboardButton(text='/show_quality')],
        [KeyboardButton(text='/view_cookies'), KeyboardButton(text='/set_cookies')],
        [KeyboardButton(text='/disable_service'), KeyboardButton(text='/enable_service')],
        [KeyboardButton(text='/list_users'), KeyboardButton(text='/user_stats')],
        [KeyboardButton(text='/addadmin'), KeyboardButton(text='/removeadmin')],
        [KeyboardButton(text='/list_blocked'), KeyboardButton(text='/block'), KeyboardButton(text='/unblock')],
        [KeyboardButton(text='/set_limits'), KeyboardButton(text='/hide_menu')],
    ], resize_keyboard=True)

    await message.reply('منوی مدیریتی باز شد — برای اجرای هر آیتم، دکمه مربوطه را فشار دهید (بعضی دستورها پارامتر می‌طلبند).', reply_markup=kb)

@router.message(Command('hide_menu'))
async def hide_menu(message: Message):
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return
    await message.reply('منو پنهان شد.', reply_markup=ReplyKeyboardRemove())


@router.message(Command('set_limits'))
async def set_limits_cmd(message: Message):
    # Usage: /set_limits per_user_hour=1 per_user_day=5 global_day=50
    async with get_db() as session:
        requester = await crud.get_user_by_telegram_id(session, message.from_user.id)
        if not requester or not requester.is_admin:
            await message.reply("فقط ادمین‌ها می‌توانند این دستور را اجرا کنند.")
            return

    parts = message.text.split()[1:]
    if not parts:
        await message.reply("استفاده: /set_limits key=value ...\nکلیدها: per_user_hour, per_user_day, per_user_month, global_hour, global_day, global_month (0 برای نامحدود)")
        return
    new = {}
    for p in parts:
        if '=' not in p:
            continue
        k, v = p.split('=', 1)
        try:
            new[k] = int(v)
        except ValueError:
            await message.reply(f"مقدار نامعتبر برای {k}")
            return

    from src.services.limits import set_limits
    set_limits(new)
    await message.reply("محدودیت‌ها به‌روز شد.")
