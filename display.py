"""Human-readable names for the download history list.

Raw titles from YouTube/Instagram/Facebook are often stuffed with
hashtags, links and emoji, or missing entirely (a random-looking id).
These helpers turn stored metadata into a clean display name plus a
short meta line, in the user's language.
"""
from __future__ import annotations

import re
from datetime import datetime

from i18n import source_label, t
from progress import format_duration, local_number

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"#\S+")
# Emoji / pictographs / dingbats / variation selectors / ZWJ.
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2B00-\u2BFF]"
)
_SPACE_RE = re.compile(r"\s+")
# A bare id / hash: no spaces, only word chars and dashes, fairly long.
_ID_LIKE_RE = re.compile(r"^[A-Za-z0-9_-]{8,}$")
_EDGE_JUNK = " \t|•·-–—_~*«»\"'()[]{}<>"

MONTHS: dict[str, list[str]] = {
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
           "August", "September", "Oktober", "November", "Dezember"],
    "en": ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"],
    "fa": ["ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن", "ژوئیه",
           "اوت", "سپتامبر", "اکتبر", "نوامبر", "دسامبر"],
    "ru": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
           "августа", "сентября", "октября", "ноября", "декабря"],
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
           "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
}


def clean_title(raw: str | None) -> str:
    """Strip hashtags, links, emoji clutter and repeated spaces.

    Returns "" when nothing meaningful remains (empty title, or a
    random-looking id), so callers can build a fallback name.
    """
    if not raw:
        return ""
    text = _URL_RE.sub(" ", str(raw))
    text = _HASHTAG_RE.sub(" ", text)
    text = _EMOJI_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip(_EDGE_JUNK)
    # Drop dangling separators left between removed chunks.
    text = re.sub(r"\s*[|•·]\s*(?=[|•·])", " ", text)
    text = _SPACE_RE.sub(" ", text).strip(_EDGE_JUNK)
    if len(text) < 3 or _ID_LIKE_RE.match(text):
        return ""
    return text


def truncate_words(text: str, limit: int = 38) -> str:
    """Cut at a word boundary, never mid-word, with an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(_EDGE_JUNK)
    return (cut or text[:limit]) + "…"


def format_local_date(iso: str | None, lang: str = "en") -> str:
    """'2026-12-30T…' -> '30 December' / '۳۰ دسامبر' / '30. Dezember'."""
    if not iso:
        return ""
    try:
        parsed = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)[:10]
    months = MONTHS.get(lang, MONTHS["en"])
    day = local_number(lang, parsed.day)
    if lang == "de":
        return f"{day}. {months[parsed.month - 1]}"
    return f"{day} {months[parsed.month - 1]}"


def _quality_label(row: dict) -> str:
    quality = str(row.get("quality") or "")
    if row.get("kind") == "audio" or quality.startswith("audio"):
        return f"{quality[5:]} kbps" if quality.startswith("audio") else quality
    return f"{quality}p" if quality.isdigit() else quality


def display_name(row: dict, lang: str = "en") -> str:
    """Best readable name for a download row, from its metadata."""
    title = clean_title(row.get("title"))
    if title:
        return title
    uploader = clean_title(row.get("uploader") or row.get("performer"))
    date = format_local_date(row.get("created_at"), lang)
    source = row.get("source")
    kind_word = t(lang, "audio" if row.get("kind") == "audio" else "video")
    if uploader and date:
        return f"{kind_word} — {uploader} • {date}"
    if uploader:
        return f"{kind_word} — {uploader}"
    if source:
        label = source_label(lang, source)
        return f"{kind_word} • {label}" + (f" • {date}" if date else "")
    return f"{kind_word} • {date}" if date else kind_word


def meta_line(row: dict, lang: str = "en") -> str:
    """'👤 Channel • ⏱ 12:34 • 720p • ۳۰ دسامبر' (parts omitted if unknown)."""
    parts: list[str] = []
    uploader = clean_title(row.get("uploader") or row.get("performer"))
    if uploader:
        parts.append(f"👤 {truncate_words(uploader, 24)}")
    duration = row.get("duration")
    if duration:
        try:
            parts.append(f"⏱ {format_duration(int(duration))}")
        except (TypeError, ValueError):
            pass
    quality = _quality_label(row)
    if quality:
        parts.append(quality)
    date = format_local_date(row.get("created_at"), lang)
    if date:
        parts.append(date)
    return " • ".join(parts)


def list_item_text(row: dict, lang: str = "en") -> str:
    """Two-line readable entry for the history message body."""
    icon = "🎵" if row.get("kind") == "audio" else "🎬"
    lines = [f"{icon} {truncate_words(display_name(row, lang), 60)}"]
    meta = meta_line(row, lang)
    if meta:
        lines.append(f"   {meta}")
    return "\n".join(lines)


def button_text(row: dict, lang: str = "en") -> str:
    """Short clean label for the resend button."""
    icon = "🎵" if row.get("kind") == "audio" else "🎬"
    return f"{icon} {truncate_words(display_name(row, lang), 34)}"
