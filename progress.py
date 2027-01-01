"""Pure formatting helpers for the download progress UI (localized)."""
from __future__ import annotations

from i18n import t

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_number(value: int | float) -> str:
    return str(value).translate(_FA_DIGITS)


def local_number(lang: str, value: int | float | str) -> str:
    """Persian digits for fa; Latin digits for every other language."""
    return fa_number(value) if lang == "fa" else str(value)  # type: ignore[arg-type]


def progress_bar(percent: float, width: int = 14) -> str:
    percent = max(0.0, min(100.0, percent))
    filled = round(percent / 100 * width)
    return "█" * filled + "░" * (width - filled)


def format_bytes(num: float | int | None, lang: str = "fa") -> str:
    if not num:
        return t(lang, "unknown_size")
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def format_speed(bytes_per_sec: float | int | None, lang: str = "fa") -> str:
    if not bytes_per_sec:
        return ""
    return f"{format_bytes(bytes_per_sec, lang)}/s"


def format_duration(seconds: float | int | None) -> str:
    if not seconds:
        return ""
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_eta(seconds: float | int | None, lang: str = "fa") -> str:
    if seconds is None or seconds < 0:
        return ""
    total = int(seconds)
    if total < 60:
        return t(lang, "eta_seconds", s=local_number(lang, total))
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return t(lang, "eta_minutes_seconds",
                 m=local_number(lang, minutes), s=local_number(lang, secs))
    hours, minutes = divmod(minutes, 60)
    return t(lang, "eta_hours_minutes",
             h=local_number(lang, hours), m=local_number(lang, minutes))


def render_fetching_info(lang: str, source: str,
                         elapsed: float | int | None = None) -> str:
    """The "🔎 fetching info from X…" message, with elapsed time.

    The heartbeat re-edits it every 30 s so a slow source (Instagram
    above all) never looks frozen: the user sees the bot is alive and
    how long it has been waiting.
    """
    lines = [t(lang, "fetching_info", source=source)]
    if elapsed is not None:
        elapsed_text = format_duration(max(1, int(elapsed))) or "0:01"
        lines.append("🕐 " + t(
            lang, "elapsed_label",
            elapsed=local_number(lang, elapsed_text)))
    return "\n".join(lines)


STAGE_KEYS = ("info", "download", "prepare", "upload", "send")


def render_status(
    title: str,
    stage: str,
    percent: float | None = None,
    downloaded: float | int | None = None,
    total: float | int | None = None,
    speed: float | int | None = None,
    eta: float | int | None = None,
    lang: str = "fa",
    stages: tuple[str, ...] | None = None,
    elapsed: float | int | None = None,
) -> str:
    # Modern card layout: title, divider, one stage per line (no RTL wrap
    # mess), a clean block bar, then stats each on its own line.
    lines = [f"🎬 {title}" if title else t(lang, "processing"), "─" * 18]
    stage_keys = stages or STAGE_KEYS
    current = stage_keys.index(stage) if stage in stage_keys else 0
    for idx, key in enumerate(stage_keys):
        label = t(lang, f"stage_{key}")
        if idx < current:
            lines.append(f"✅ {label}")
        elif idx == current:
            lines.append(f"🔄 {label} …")
        else:
            lines.append(f"⚪ {label}")
    if percent is not None:
        sign = "٪" if lang in ("fa", "ar") else "%"
        lines.append("")
        lines.append(
            f"{progress_bar(percent)}  {local_number(lang, int(round(percent)))}{sign}"
        )
    if downloaded is not None and total:
        lines.append("📦 " + t(lang, "of", done=format_bytes(downloaded, lang),
                                total=format_bytes(total, lang)))
    elif downloaded is not None:
        lines.append(f"📦 {format_bytes(downloaded, lang)}")
    stats = []
    if speed:
        stats.append("⚡ " + t(lang, "speed_label", speed=format_speed(speed, lang)))
    if eta is not None and percent is not None and percent < 100:
        eta_text = format_eta(eta, lang)
        if eta_text:
            stats.append("⏱ " + t(lang, "eta_label", eta=eta_text))
    if stats:
        lines.append("   ".join(stats))
    if elapsed is not None:
        elapsed_text = format_duration(max(1, int(elapsed))) or "0:01"
        lines.append("🕐 " + t(
            lang, "elapsed_label",
            elapsed=local_number(lang, elapsed_text)))
    return "\n".join(lines)
