"""Optional Telethon userbot upload to the download channel.

Used so large files can be uploaded once to the channel and then forwarded
to users (and cached by telegram file_id). Requires a pre-authorized
Telethon session file; this module never prompts interactively.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from config import Settings


def _telethon_proxy():
    """Convert the environment HTTP proxy to Telethon's proxy tuple."""
    proxy_url = (
        os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy")
    )
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url)
    if not parsed.hostname:
        return None
    scheme = (parsed.scheme or "http").lower()
    proxy_type = "socks5" if scheme.startswith("socks") else "http"
    return (
        proxy_type,
        parsed.hostname,
        parsed.port or 3128,
        True,
        unquote(parsed.username) if parsed.username else None,
        unquote(parsed.password) if parsed.password else None,
    )


def _pick_channel(settings: Settings) -> tuple[int, Path | None, list]:
    """Pick a cache channel at random.

    Condition: the last video sent to that channel must be older than a
    random threshold between 5 and 10 minutes. Channels are shuffled and
    the first eligible one wins; if none is eligible (all used very
    recently), the channel idle the longest is used.
    """
    import json
    import random
    import time

    channels_file = settings.data_dir / "channels.json"
    if channels_file.exists():
        channels = json.loads(channels_file.read_text())
    else:
        channels = []
    if not channels:
        channel: str | int = settings.down_channel
        if isinstance(channel, str) and channel.lstrip("-").isdigit():
            channel = int(channel)
        return int(channel), None, []  # type: ignore[arg-type]

    now = time.time()
    threshold = random.uniform(5 * 60, 10 * 60)
    shuffled = channels[:]
    random.shuffle(shuffled)
    for entry in shuffled:
        if now - float(entry.get("last_upload") or 0) > threshold:
            return int(entry["id"]), channels_file, channels
    oldest = min(channels, key=lambda e: float(e.get("last_upload") or 0))
    return int(oldest["id"]), channels_file, channels


async def upload_to_channel(
    settings: Settings, file_path: Path, caption: str | None,
    progress_cb=None, title: str | None = None, performer: str | None = None,
) -> tuple[int, int]:
    """Upload file to a randomly picked cache channel.

    Returns (channel_id, message_id).
    """
    from telethon import TelegramClient
    from telethon.tl.types import DocumentAttributeAudio, DocumentAttributeVideo

    # Probe video metadata so Telegram treats the upload as a streamable
    # video (inline play) instead of a generic document that must be
    # downloaded first.
    attributes = None
    try:
        import json
        import subprocess

        probe = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "stream=codec_type,width,height",
                "-show_entries", "format=duration",
                "-of", "json", str(file_path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        info = json.loads(probe.stdout or "{}")
        streams = info.get("streams") or []
        duration = float((info.get("format") or {}).get("duration") or 0)
        video_stream = next(
            (s for s in streams if s.get("codec_type") == "video"
             and s.get("width") and s.get("height")), None)
        audio_stream = next(
            (s for s in streams if s.get("codec_type") == "audio"), None)
        if video_stream:
            attributes = [
                DocumentAttributeVideo(
                    duration=int(duration),
                    w=int(video_stream["width"]),
                    h=int(video_stream["height"]),
                    supports_streaming=True,
                )
            ]
        elif audio_stream:
            # Audio-only file: mark it so Telegram shows it in the
            # music player with title/performer instead of a document.
            attributes = [
                DocumentAttributeAudio(
                    duration=int(duration),
                    title=(title or file_path.stem)[:64],
                    performer=(performer or None),
                )
            ]
    except Exception:
        attributes = None

    if not settings.userbot_configured:
        raise RuntimeError("Telethon userbot is not configured")
    session_path = Path(settings.telethon_session)
    if not session_path.exists() and not Path(str(session_path) + ".session").exists():
        raise RuntimeError(f"Telethon session file not found: {session_path}")

    client = TelegramClient(
        str(session_path),
        int(settings.telethon_api_id),  # type: ignore[arg-type]
        settings.telethon_api_hash,  # type: ignore[arg-type]
        proxy=_telethon_proxy(),
    )
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telethon session is not authorized; log in once to create it")
        channel, channels_file, channels = _pick_channel(settings)
        msg = await client.send_file(
            channel, str(file_path), caption=caption,
            attributes=attributes, supports_streaming=True,
            progress_callback=progress_cb,
        )
        if channels_file is not None:
            import json
            import time

            for entry in channels:
                if int(entry["id"]) == channel:
                    entry["last_upload"] = time.time()
            channels_file.write_text(json.dumps(channels, ensure_ascii=False, indent=1))
        return channel, int(msg.id)
    finally:
        await client.disconnect()
