"""Link detection for YouTube, Instagram, Facebook and generic sites."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qs, urlparse

URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")

SOURCE_LABELS = {
    "youtube": "یوتیوب",
    "instagram": "اینستاگرام",
    "facebook": "فیس‌بوک",
    "tiktok": "تیک‌تاک",
    "generic": "اینترنت",
}


def extract_url(text: str | None) -> str | None:
    if not text:
        return None
    match = URL_RE.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,،؛)")


def detect_source(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host == "youtu.be" or host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        return "youtube"
    if host.endswith("instagram.com"):
        return "instagram"
    if host.endswith("tiktok.com"):
        return "tiktok"
    if host.endswith("facebook.com") or host in ("fb.watch", "fb.com") or host.endswith("fb.watch"):
        return "facebook"
    return "generic"


def parse_youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        return parsed.path.lstrip("/").split("/")[0] or None
    if "youtube" in host:
        qs = parse_qs(parsed.query)
        if qs.get("v"):
            return qs["v"][0]
        parts = [seg for seg in parsed.path.split("/") if seg]
        for segname in ("embed", "v", "shorts", "live"):
            if segname in parts:
                idx = parts.index(segname)
                if idx + 1 < len(parts):
                    return parts[idx + 1]
    return None


def make_media_id(url: str, source: str) -> str:
    """Stable cache id: YouTube id, otherwise a short hash of the URL."""
    if source == "youtube":
        video_id = parse_youtube_id(url)
        if video_id:
            return video_id
    digest = hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:16]
    return f"{source[:2]}_{digest}"
