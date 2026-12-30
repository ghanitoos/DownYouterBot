"""Admin notifications: new user, blocked the bot, came back.

Pure text builders plus a best-effort sender. A failure to reach one
admin (e.g. that admin blocked the bot themselves) must never break
the user's flow or stop the remaining admins from being notified.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

logger = logging.getLogger("downyouter.notify")

BERLIN = ZoneInfo("Europe/Berlin")

_HEADERS = {
    "new": "🆕 کاربر جدید ربات را استارت کرد",
    "blocked": "🚫 کاربر ربات را بلاک کرد",
    "returned": "✅ کاربر دوباره برگشت (آنبلاک کرد)",
}


def _format_when(when: datetime | None) -> str:
    moment = when or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BERLIN).strftime("%Y-%m-%d %H:%M")


def admin_user_notice(kind: str, *, user_id: int,
                      first_name: str | None = None,
                      last_name: str | None = None,
                      username: str | None = None,
                      language: str | None = None,
                      when: datetime | None = None) -> str:
    """Persian admin message about a user lifecycle event."""
    name = " ".join(part for part in (first_name, last_name) if part).strip()
    lines = [
        _HEADERS.get(kind, _HEADERS["new"]),
        "",
        f"👤 نام: {name or '—'}",
        f"🆔 آیدی عددی: {user_id}",
        f"🔗 یوزرنیم: @{username}" if username else "🔗 یوزرنیم: —",
    ]
    if language:
        lines.append(f"🌐 زبان: {language}")
    lines.append(f"🕐 تاریخ: {_format_when(when)} (برلین)")
    return "\n".join(lines)


async def notify_admins(bot, admin_ids, text: str,
                        exclude_id: int | None = None) -> int:
    """Send text to every admin; returns how many were reached.

    The user the notice is about is skipped (an admin who just started
    or blocked the bot does not need a message about themselves).
    """
    sent = 0
    for admin_id in sorted(set(admin_ids)):
        if exclude_id is not None and admin_id == exclude_id:
            continue
        try:
            await bot.send_message(admin_id, text)
            sent += 1
        except Exception:
            logger.exception("admin notification to %s failed", admin_id)
    return sent
