"""Weekly database backup, sent to the admins through the bot itself.

Once a week (tracked by the ``last_weekly_backup_at`` setting in the
database) a consistent snapshot of ``data/bot.db`` is taken with the
SQLite backup API, kept in ``data/backups/`` (last 4 copies), and sent
as a document to every admin. That way a copy of the database lives
outside this machine, in the admin's Telegram chat.

The first backup goes out immediately after the bot starts with this
feature (no timestamp recorded yet); after that, every 7 days. A manual
backup from the admin panel does not reset the weekly schedule.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger("downyouter.backup")

BERLIN = ZoneInfo("Europe/Berlin")
WEEKLY_INTERVAL = timedelta(days=7)
KEEP_BACKUPS = 4
SETTING_KEY = "last_weekly_backup_at"
CHECK_INTERVAL_SECONDS = 3600  # hourly check; the backup itself is weekly

# Serializes manual and weekly backups so they never run at the same time.
_lock = asyncio.Lock()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def backup_due(db, now: datetime | None = None) -> bool:
    """True when no weekly backup is recorded yet, or 7 days have passed."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    last = _parse_iso(db.get_setting(SETTING_KEY))
    if last is None:
        return True
    return moment - last >= WEEKLY_INTERVAL


def backups_dir(db) -> Path:
    return db.data_dir / "backups"


def create_backup(db, now: datetime | None = None) -> Path:
    """Take a consistent snapshot into data/backups/ and rotate old ones.

    Uses the SQLite backup API (via Database.backup_to), so the copy is
    valid even while the bot is writing. Keeps the newest KEEP_BACKUPS
    files. Synchronous; call via asyncio.to_thread from async code.
    """
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(BERLIN)
    folder = backups_dir(db)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"bot-backup-{local:%Y-%m-%d}.db"
    if path.exists():
        # Second backup on the same day (e.g. manual after weekly).
        path = folder / f"bot-backup-{local:%Y-%m-%d-%H%M%S}.db"
    db.backup_to(path)
    rotate_backups(folder)
    return path


def rotate_backups(folder: Path, keep: int = KEEP_BACKUPS) -> list[Path]:
    """Delete all but the newest ``keep`` backup files; returns deleted."""
    files = sorted(folder.glob("bot-backup-*.db"),
                   key=lambda p: (p.stat().st_mtime, p.name))
    deleted = []
    for old in files[:-keep] if keep > 0 else files:
        try:
            old.unlink()
            deleted.append(old)
        except OSError:
            logger.exception("could not delete old backup %s", old)
    return deleted


def backup_caption(db, *, manual: bool = False,
                   now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(BERLIN)
    title = ("🗄️ پشتیبان دستی دیتابیس ربات" if manual
             else "🗄️ پشتیبان هفتگی دیتابیس ربات")
    lines = [title, f"📅 تاریخ: {local:%Y-%m-%d %H:%M} (برلین)"]
    try:
        stats = db.stats()
        lines.append(f"👥 کاربران: {stats['users']}")
        lines.append(f"📦 دانلودها: {stats['downloads_total']}")
    except Exception:
        logger.exception("backup caption stats failed")
    return "\n".join(lines)


async def send_backup(bot, db, admin_ids, *, manual: bool = False,
                      now: datetime | None = None) -> tuple[Path, int]:
    """Create a backup and send it as a document to each admin.

    A failure to reach one admin is logged and skipped; the rest still
    get the file. Returns (backup path, number of admins reached).
    Does not touch the weekly schedule; the caller decides that.
    """
    from aiogram.types import FSInputFile

    async with _lock:
        path = await asyncio.to_thread(create_backup, db, now)
        caption = backup_caption(db, manual=manual, now=now)
        sent = 0
        for admin_id in sorted(set(admin_ids)):
            try:
                await bot.send_document(
                    admin_id, FSInputFile(path), caption=caption)
                sent += 1
            except Exception:
                logger.exception("backup send to admin %s failed", admin_id)
        return path, sent


async def maybe_weekly_backup(bot, db, admin_ids,
                              now: datetime | None = None) -> bool:
    """Send the weekly backup if it is due; True when one was sent.

    The schedule timestamp is recorded only after at least one admin
    actually received the file, so a failed first attempt is retried
    on the next hourly check instead of being lost for a week.
    """
    if not backup_due(db, now):
        return False
    admins = sorted(set(admin_ids))
    if not admins:
        logger.warning("weekly backup due but no admins configured")
        return False
    moment = now or datetime.now(timezone.utc)
    _, sent = await send_backup(bot, db, admins, now=moment)
    if sent == 0:
        logger.error("weekly backup reached no admin; will retry")
        return False
    db.set_setting(SETTING_KEY, moment.astimezone(timezone.utc).isoformat())
    logger.info("weekly database backup sent to %d admin(s)", sent)
    return True


async def backup_loop(bot, db, admin_ids_fn,
                      interval: float = CHECK_INTERVAL_SECONDS) -> None:
    """Check at startup, then hourly, whether the weekly backup is due.

    The startup check is what sends the very first backup right after
    the bot starts with this feature. Never raises: a backup problem
    must not take the bot down.
    """
    while True:
        try:
            await maybe_weekly_backup(bot, db, admin_ids_fn())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("weekly backup check failed")
        await asyncio.sleep(interval)
