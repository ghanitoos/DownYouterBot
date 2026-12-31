"""YouTube channel subscriptions for admins.

An admin subscribes to a YouTube channel (from the admin panel) with a
chosen quality; every 15 minutes the bot checks each subscribed
channel and automatically downloads and delivers new uploads to that
admin only — no link needed. At subscribe time the channel's current
latest video is recorded, so only videos published after subscribing
are ever sent (no flood of old videos).

New videos are found through YouTube's official RSS feed
(https://www.youtube.com/feeds/videos.xml?channel_id=...), which is
cheap and includes Shorts; if RSS fails, the channel's video list is
read with yt-dlp (extract_flat) as a fallback. Requests for different
channels are spaced a couple of seconds apart so YouTube does not get
suspicious when there are many subscriptions.

Delivery itself (cache channels, copy_message, history) lives in
bot.py and is injected here as a callback; this module only decides
what is new, in which order, and what happens on failure:

- at most MAX_PER_CHECK (3) videos per subscription per check, oldest
  first; the rest wait for the next check;
- a failed delivery does not advance last_video_id, so the video is
  retried on the next check;
- after MAX_FAILURES (3) failed attempts for the same video the admin
  is notified and the video is skipped, so one broken video cannot
  block the channel forever.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import ssl
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger("downyouter.subscriptions")

CHECK_INTERVAL = timedelta(minutes=15)
MAX_PER_CHECK = 3
MAX_FAILURES = 3
# Pause between channel requests within one check round.
REQUEST_SPACING_SECONDS = 2.0
# The check loop wakes this often and checks whatever is due (>=15 min
# since its last check), so a bot restart neither skips a round for
# long nor re-checks everything immediately.
LOOP_WAKE_SECONDS = 60.0

_RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
_CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
_HANDLE_RE = re.compile(r"^@[\w.\-]{3,}$", re.UNICODE)

# Serializes check rounds (periodic loop vs. «بررسی الان») so the same
# subscription is never processed twice at the same time.
_check_lock = asyncio.Lock()


# -- input normalization / channel resolution -------------------------------

def normalize_channel_input(text: str | None) -> str | None:
    """Turn admin input into a YouTube URL yt-dlp can resolve.

    Accepts a channel link, an @handle (or bare handle), a UC... channel
    id, or a link to one video of the channel. Returns None when the
    input does not look like any of those.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    # First URL-looking token, if the admin pasted extra text around it.
    match = re.search(r"https?://[^\s<>()\[\]\"']+", raw)
    if match:
        url = match.group(0).rstrip(".,،؛)")
        host = re.sub(r"^https?://", "", url).split("/")[0].lower()
        if host == "youtu.be" or host.endswith("youtube.com"):
            return url
        return None
    if _CHANNEL_ID_RE.match(raw):
        return f"https://www.youtube.com/channel/{raw}"
    if _HANDLE_RE.match(raw):
        return f"https://www.youtube.com/{raw}"
    if re.fullmatch(r"[\w.\-]{3,}", raw, re.UNICODE):
        return f"https://www.youtube.com/@{raw}"
    # youtube.com/@handle without a scheme, etc.
    if raw.lower().startswith(("youtube.com/", "www.youtube.com/",
                                "m.youtube.com/", "youtu.be/")):
        return "https://" + raw
    return None


async def resolve_channel(settings, text: str) -> dict:
    """Resolve admin input to {channel_id, channel_title, channel_url,
    latest} where latest is the channel's newest video entry or None
    for a channel with no videos yet.

    Raises ValueError with a short reason when the input cannot be
    resolved or the current latest video cannot be determined (in that
    case subscribing is refused rather than risking a flood of old
    videos on the first check).
    """
    from downloader import extract_channel_info

    url = normalize_channel_input(text)
    if not url:
        raise ValueError("input is not a YouTube channel/handle/video link")
    info = await extract_channel_info(settings, url)
    if not info:
        raise ValueError("channel could not be resolved")
    channel_id = info.get("channel_id")
    if not channel_id and _CHANNEL_ID_RE.match(str(info.get("id") or "")):
        channel_id = info["id"]
    if not channel_id:
        raise ValueError("no channel_id in extracted info")
    title = (info.get("channel") or info.get("uploader")
             or info.get("title") or channel_id)
    # A channel page title comes back as "<name> - Videos".
    if isinstance(title, str) and title.endswith(" - Videos"):
        title = title[: -len(" - Videos")]
    entries = await fetch_channel_entries(settings, channel_id)
    return {
        "channel_id": channel_id,
        "channel_title": str(title),
        "channel_url": f"https://www.youtube.com/channel/{channel_id}",
        "latest": entries[0] if entries else None,
    }


# -- finding a channel's newest videos --------------------------------------

def parse_rss(xml_bytes: bytes | str) -> list[dict]:
    """Parse a YouTube channel RSS feed into newest-first entries."""
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom",
          "yt": "http://www.youtube.com/xml/schemas/2015"}
    entries = []
    for entry in root.findall("atom:entry", ns):
        video_id = (entry.findtext("yt:videoId", default="", namespaces=ns)
                    or "").strip()
        if not video_id:
            continue
        link_el = entry.find("atom:link", ns)
        entries.append({
            "video_id": video_id,
            "title": (entry.findtext("atom:title", default="",
                                     namespaces=ns) or "").strip(),
            "published": (entry.findtext("atom:published", default="",
                                         namespaces=ns) or "").strip()
                         or None,
            "url": (link_el.get("href") if link_el is not None else None)
                   or f"https://www.youtube.com/watch?v={video_id}",
        })
    return entries


def _fetch_rss_sync(settings, channel_id: str) -> list[dict]:
    handlers = []
    proxy_url = getattr(settings, "proxy_url", None)
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler(
            {"http": proxy_url, "https": proxy_url}))
    cert_file = os.environ.get("SSL_CERT_FILE")
    context = ssl.create_default_context(
        cafile=cert_file if cert_file and Path(cert_file).exists() else None)
    handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        _RSS_URL.format(channel_id=channel_id),
        headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(request, timeout=20) as response:
        return parse_rss(response.read())


async def _fetch_flat(settings, channel_id: str) -> list[dict]:
    """Fallback: newest videos via yt-dlp's flat channel listing."""
    from downloader import extract_channel_info

    info = await extract_channel_info(
        settings, f"https://www.youtube.com/channel/{channel_id}/videos",
        playlist_end=15)
    if not info:
        raise RuntimeError("yt-dlp channel listing failed")
    entries = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not video_id or len(str(video_id)) != 11:
            continue
        published = None
        if entry.get("timestamp"):
            published = datetime.fromtimestamp(
                int(entry["timestamp"]), tz=timezone.utc).isoformat()
        elif entry.get("upload_date"):
            published = str(entry["upload_date"])
        entries.append({
            "video_id": str(video_id),
            "title": entry.get("title") or "",
            "published": published,
            "url": entry.get("url")
                   or f"https://www.youtube.com/watch?v={video_id}",
        })
    return entries


async def fetch_channel_entries(settings, channel_id: str) -> list[dict]:
    """Newest-first videos of a channel: RSS first, yt-dlp fallback.

    Raises when both fail, so the caller can retry on the next check
    instead of mistaking an outage for "no new videos".
    """
    try:
        return await asyncio.to_thread(_fetch_rss_sync, settings, channel_id)
    except Exception:
        logger.warning("RSS fetch failed for channel %s; "
                       "falling back to yt-dlp listing", channel_id)
    return await _fetch_flat(settings, channel_id)


# -- what counts as new -------------------------------------------------------

def _published_ts(raw: str | None) -> float | None:
    if not raw:
        return None
    text = str(raw).strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    except ValueError:
        pass
    if re.fullmatch(r"\d{8}", text):  # yt-dlp upload_date YYYYMMDD
        try:
            return datetime.strptime(text, "%Y%m%d").replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            return None
    return None


def select_new_videos(entries: list[dict], last_video_id: str | None,
                      last_published: str | None = None,
                      limit: int = MAX_PER_CHECK) -> list[dict]:
    """Videos newer than the last accounted one, oldest first, capped.

    ``entries`` is newest-first (RSS order). When last_video_id is in
    the feed, everything above it is new. When it has aged out of the
    feed (or was deleted), publication time decides. A subscription
    whose channel had no videos at subscribe time has no last video,
    so everything in the feed is new.
    """
    seen: set[str] = set()
    unique = []
    for entry in entries:
        video_id = entry.get("video_id")
        if video_id and video_id not in seen:
            seen.add(video_id)
            unique.append(entry)
    if last_video_id:
        ids = [e["video_id"] for e in unique]
        if last_video_id in ids:
            newer = unique[: ids.index(last_video_id)]
        else:
            last_ts = _published_ts(last_published)
            if last_ts is not None:
                newer = [e for e in unique
                         if (_published_ts(e.get("published")) or 0) > last_ts]
            else:
                newer = unique
    else:
        newer = unique
    oldest_first = list(reversed(newer))
    return oldest_first[:limit] if limit and limit > 0 else oldest_first


def subscription_due(sub: dict, now: datetime | None = None,
                     interval: timedelta = CHECK_INTERVAL) -> bool:
    """True when this subscription's 15 minutes are up."""
    moment = now or datetime.now(timezone.utc)
    raw = sub.get("last_checked_at")
    if not raw:
        return True
    try:
        last = datetime.fromisoformat(str(raw))
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return moment - last >= interval


# -- checking -----------------------------------------------------------------

async def check_subscription(db, sub: dict, *, fetch_entries, deliver,
                             notify=None) -> dict:
    """Check one subscription and deliver its new videos.

    ``fetch_entries(channel_id)`` returns newest-first entries (or
    raises); ``deliver(sub, entry)`` downloads and sends one video (or
    raises); ``notify(admin_id, text)`` is used for the skip notice.
    Returns a summary dict. Fetch failure propagates to the caller and
    does not touch last_checked_at, so the next round retries soon.
    """
    summary = {"subscription_id": sub["id"], "channel_id": sub["channel_id"],
               "new_found": 0, "sent": 0, "failed": 0, "skipped": 0}
    entries = await fetch_entries(sub["channel_id"])
    db.subscription_touch_checked(sub["id"])
    new_videos = select_new_videos(
        entries, sub.get("last_video_id"), sub.get("last_video_published"))
    summary["new_found"] = len(new_videos)
    for entry in new_videos:
        try:
            await deliver(sub, entry)
        except Exception:
            logger.exception(
                "subscription delivery failed: sub %s video %s",
                sub["id"], entry["video_id"])
            summary["failed"] += 1
            failures = db.subscription_record_failure(
                sub["id"], entry["video_id"])
            if failures >= MAX_FAILURES:
                # Give up on this one video so the channel is not
                # blocked forever; tell the admin and move past it.
                db.subscription_advance(
                    sub["id"], entry["video_id"], entry.get("title"),
                    entry.get("published"))
                summary["skipped"] += 1
                if notify is not None:
                    try:
                        await notify(
                            sub["admin_id"],
                            "⚠️ ویدیوی «{title}» از کانال {channel} بعد از "
                            "{n} تلاش ارسال نشد و رد شد.\n{url}".format(
                                title=entry.get("title") or entry["video_id"],
                                channel=sub.get("channel_title")
                                        or sub["channel_id"],
                                n=MAX_FAILURES,
                                url=entry.get("url") or ""))
                    except Exception:
                        logger.exception("skip notice failed")
                continue
            break  # keep order: retry this video next check
        db.subscription_advance(
            sub["id"], entry["video_id"], entry.get("title"),
            entry.get("published"))
        summary["sent"] += 1
    return summary


async def check_subscriptions(db, settings, *, deliver, is_admin,
                              notify=None, only_admin_id: int | None = None,
                              force: bool = False, fetch_entries=None,
                              spacing: float = REQUEST_SPACING_SECONDS,
                              now: datetime | None = None) -> dict:
    """One check round over subscriptions (all, or one admin's).

    Unless ``force`` (the panel's «بررسی الان»), only subscriptions
    whose 15 minutes are up are checked. Subscriptions of someone who
    is no longer an admin are skipped entirely. Channel requests are
    spaced ``spacing`` seconds apart.
    """
    if fetch_entries is None:
        async def fetch_entries(channel_id: str) -> list[dict]:
            return await fetch_channel_entries(settings, channel_id)
    summary = {"checked": 0, "sent": 0, "failed": 0, "skipped": 0,
               "errors": 0, "not_due": 0, "not_admin": 0}
    async with _check_lock:
        subs = (db.list_subscriptions(only_admin_id)
                if only_admin_id is not None
                else db.list_all_subscriptions())
        first = True
        for sub in subs:
            if not is_admin(sub["admin_id"]):
                summary["not_admin"] += 1
                continue
            if not force and not subscription_due(sub, now=now):
                summary["not_due"] += 1
                continue
            if not first and spacing > 0:
                await asyncio.sleep(spacing)
            first = False
            summary["checked"] += 1
            try:
                result = await check_subscription(
                    db, sub, fetch_entries=fetch_entries,
                    deliver=deliver, notify=notify)
            except Exception:
                logger.exception("subscription check failed: sub %s",
                                 sub["id"])
                summary["errors"] += 1
                continue
            summary["sent"] += result["sent"]
            summary["failed"] += result["failed"]
            summary["skipped"] += result["skipped"]
    return summary


async def subscriptions_loop(db, settings, *, deliver, is_admin,
                             notify=None,
                             wake_interval: float = LOOP_WAKE_SECONDS) -> None:
    """Check due subscriptions every 15 minutes, forever.

    Wakes every minute and checks whatever is due, so restarts do not
    reset the 15-minute rhythm. Never raises: a subscription problem
    must not take the bot down.
    """
    while True:
        try:
            await check_subscriptions(
                db, settings, deliver=deliver, is_admin=is_admin,
                notify=notify)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("subscription check round failed")
        await asyncio.sleep(wake_interval)
