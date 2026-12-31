"""yt-dlp download helpers."""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import yt_dlp

from config import Settings

# On this machine HTTPS goes through an egress proxy with its own CA, whose
# bundle is advertised via SSL_CERT_FILE. yt-dlp prefers certifi's bundle and
# would fail TLS verification, so point certifi at the system bundle.
_ssl_cert_file = os.environ.get("SSL_CERT_FILE")
if _ssl_cert_file and Path(_ssl_cert_file).exists():
    try:
        import certifi

        certifi.where = lambda: _ssl_cert_file  # type: ignore[misc]
    except ImportError:
        pass


# YouTube's bot check from this IP is intermittent: the same request can
# fail once and succeed on retry, sometimes with a different player client.
# Attempts: yt-dlp defaults first, then explicit fallbacks.
# Note: the "tv" client DRM-protects formats without cookies, which
# surfaced as "This video is DRM protected" for ordinary videos, so it
# is deliberately not used as a fallback.
_PLAYER_CLIENT_ATTEMPTS: list[list[str] | None] = [
    None,
    ["android_vr", "web_safari"],
    None,
    ["mweb", "web_safari"],
]


def _base_opts(settings: Settings, player_clients: list[str] | None = None) -> dict:
    opts: dict = {
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        # Node is installed on this machine; yt-dlp needs a JS runtime for
        # YouTube's n-challenge, otherwise some formats go missing.
        "js_runtimes": {"node": {}},
    }
    if settings.proxy_url:
        opts["proxy"] = settings.proxy_url
    if settings.youtube_cookies_file and Path(settings.youtube_cookies_file).exists():
        opts["cookiefile"] = settings.youtube_cookies_file
    # PO Token via bgutil script provider (plugin: bgutil-ytdlp-pot-provider).
    # Lets yt-dlp fetch formats without cookies from this machine's IP.
    # The provider script is a Node child process: it needs the egress
    # proxy CA to verify TLS, same bundle yt-dlp uses above.
    if settings.youtube_pot_enabled:
        server_home = Path(settings.youtube_pot_server_home)
        if (server_home / "build" / "generate_once.js").exists():
            if _ssl_cert_file:
                os.environ.setdefault("NODE_EXTRA_CA_CERTS", _ssl_cert_file)
            os.environ.setdefault("NODE_USE_ENV_PROXY", "1")
            opts.setdefault("extractor_args", {})["youtubepot-bgutilscript"] = {
                "server_home": [str(server_home)]
            }
    if player_clients:
        opts.setdefault("extractor_args", {})["youtube"] = {
            "player_client": player_clients
        }
    return opts


def _extract_metadata_sync(settings: Settings, url: str) -> dict | None:
    from links import detect_source

    # Player-client retries only make sense for YouTube; other sites
    # (Instagram/Facebook/generic) get a single attempt so failures are fast.
    attempts = _PLAYER_CLIENT_ATTEMPTS if detect_source(url) == "youtube" else [None]
    for attempt, clients in enumerate(attempts):
        if attempt:
            time.sleep(2 * attempt)
        opts = {**_base_opts(settings, clients), "skip_download": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=False)
            except Exception:
                continue
        if info and info.get("formats"):
            return info
    return None


async def extract_metadata(settings: Settings, url: str) -> dict | None:
    return await asyncio.to_thread(_extract_metadata_sync, settings, url)


def _extract_channel_sync(settings: Settings, url: str,
                          playlist_end: int = 15) -> dict | None:
    """Resolve a channel/video URL to channel info, without downloading.

    extract_flat keeps this light: a channel page yields its channel_id
    and title plus the newest video entries; a single video yields the
    channel it belongs to. Used for admin YouTube subscriptions.
    """
    for attempt, clients in enumerate(_PLAYER_CLIENT_ATTEMPTS):
        if attempt:
            time.sleep(2 * attempt)
        opts = {
            **_base_opts(settings, clients),
            "skip_download": True,
            "extract_flat": "in_playlist",
            "playlistend": playlist_end,
            "noplaylist": False,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=False)
            except Exception:
                continue
        if info and (info.get("channel_id")
                     or str(info.get("id") or "").startswith("UC")):
            return info
    return None


async def extract_channel_info(settings: Settings, url: str,
                               playlist_end: int = 15) -> dict | None:
    return await asyncio.to_thread(
        _extract_channel_sync, settings, url, playlist_end)


def build_caption(info: dict | None, url: str, quality: int) -> str:
    if not info:
        return f"Source: {url}\nQuality: {quality}"
    lines: list[str] = []
    if info.get("title"):
        lines.append(str(info["title"]))
    desc = (info.get("description") or "").strip()
    if desc:
        lines.append(desc[:200] + ("..." if len(desc) > 200 else ""))
    if info.get("uploader"):
        lines.append(f"By: {info['uploader']}")
    lines.append(f"Quality: {quality or 'best'}")
    lines.append(f"Source: {url}")
    return "\n\n".join(lines)[:1024]  # Telegram caption limit


def _download_once_sync(
    settings: Settings, url: str, video_id: str, quality: int,
    player_clients: list[str] | None,
    progress_cb=None,
) -> Path:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    target = settings.cache_dir / f"{video_id}_{quality}.mp4"
    if target.exists() and target.stat().st_size > 0:
        return target
    opts = {
        **_base_opts(settings, player_clients),
        # Sort by resolution (smaller dimension) so portrait videos get
        # the right size too (360 -> 360x640, not 144x256), and prefer
        # H.264/MP4: AV1/VP9 uploads do not play inline in Telegram.
        "format": "bv*+ba/b",
        # quality 0 means "best available" (generic sites).
        "format_sort": (
            [f"res:{quality}", "vcodec:h264", "ext:mp4:m4a"]
            if quality
            else ["vcodec:h264", "ext:mp4:m4a"]
        ),
        "merge_output_format": "mp4",
        "outtmpl": str(settings.cache_dir / f"{video_id}_{quality}.%(ext)s"),
        "max_filesize": settings.max_filesize,
    }
    if progress_cb is not None:
        def _hook(status: dict) -> None:
            try:
                if status.get("status") == "downloading":
                    total = status.get("total_bytes") or status.get("total_bytes_estimate")
                    downloaded = status.get("downloaded_bytes") or 0
                    progress_cb({
                        "stage": "download",
                        "percent": (downloaded / total * 100) if total else None,
                        "downloaded": downloaded,
                        "total": total,
                        "speed": status.get("speed"),
                        "eta": status.get("eta"),
                    })
                elif status.get("status") == "finished":
                    progress_cb({"stage": "prepare", "percent": 100})
            except Exception:
                pass

        opts["progress_hooks"] = [_hook]
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded = Path(ydl.prepare_filename(info))
    if downloaded != target and downloaded.exists():
        downloaded.replace(target)
    if target.exists():
        # Move the moov atom to the front so Telegram can stream the
        # video inline instead of requiring a full download first.
        import subprocess

        tmp = target.with_suffix(".faststart.mp4")
        result = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(target),
             "-c", "copy", "-movflags", "+faststart", str(tmp)],
            capture_output=True, timeout=300,
        )
        if result.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(target)
        elif tmp.exists():
            tmp.unlink()
    if not target.exists():
        # yt-dlp may have produced another extension despite merge settings.
        candidates = sorted(settings.cache_dir.glob(f"{video_id}_{quality}.*"))
        if candidates:
            return candidates[0]
        raise FileNotFoundError(f"download produced no file for {video_id}@{quality}")
    return target


def _download_sync(settings: Settings, url: str, video_id: str, quality: int,
                   progress_cb=None) -> Path:
    from links import detect_source

    attempts = _PLAYER_CLIENT_ATTEMPTS if detect_source(url) == "youtube" else [None, None]
    last_error: Exception | None = None
    for attempt, clients in enumerate(attempts):
        if attempt:
            time.sleep(2 * attempt)
        try:
            return _download_once_sync(settings, url, video_id, quality, clients, progress_cb)
        except Exception as exc:  # bot check / 403: retry with next client set
            last_error = exc
    assert last_error is not None
    raise last_error


async def download_video(settings: Settings, url: str, video_id: str, quality: int,
                         progress_cb=None) -> Path:
    return await asyncio.to_thread(_download_sync, settings, url, video_id, quality, progress_cb)


AUDIO_BITRATES = (64, 128, 192, 320)


def audio_cache_key(kbps: int) -> str:
    """Cache key suffix for audio, kept apart from video qualities."""
    return f"audio{kbps}"


def build_audio_caption(info: dict | None, url: str, kbps: int) -> str:
    if not info:
        return f"Source: {url}\nAudio: {kbps} kbps"
    lines: list[str] = []
    if info.get("title"):
        lines.append(str(info["title"]))
    desc = (info.get("description") or "").strip()
    if desc:
        lines.append(desc[:200] + ("..." if len(desc) > 200 else ""))
    if info.get("uploader"):
        lines.append(f"By: {info['uploader']}")
    lines.append(f"🎵 Audio: {kbps} kbps")
    lines.append(f"Source: {url}")
    return "\n\n".join(lines)[:1024]


def _audio_progress_hook(progress_cb):
    def _hook(status: dict) -> None:
        try:
            if status.get("status") == "downloading":
                total = status.get("total_bytes") or status.get("total_bytes_estimate")
                downloaded = status.get("downloaded_bytes") or 0
                progress_cb({
                    "stage": "download",
                    "percent": (downloaded / total * 100) if total else None,
                    "downloaded": downloaded,
                    "total": total,
                    "speed": status.get("speed"),
                    "eta": status.get("eta"),
                })
            elif status.get("status") == "finished":
                progress_cb({"stage": "convert", "percent": None})
        except Exception:
            pass

    return _hook


def _download_audio_once_sync(
    settings: Settings, url: str, media_id: str, kbps: int,
    player_clients: list[str] | None,
    progress_cb=None, convert: bool = True,
) -> Path:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{media_id}_{audio_cache_key(kbps)}"
    target = settings.cache_dir / f"{stem}.mp3"
    if target.exists() and target.stat().st_size > 0:
        return target
    opts = {
        **_base_opts(settings, player_clients),
        # Best available audio; if the source is weaker than the chosen
        # bitrate, ffmpeg simply encodes what exists (no fake upscale
        # beyond the requested cap).
        "format": "bestaudio/best",
        "outtmpl": str(settings.cache_dir / f"{stem}.%(ext)s"),
        "max_filesize": settings.max_filesize,
    }
    if convert:
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(kbps),
            },
            {"key": "FFmpegMetadata"},
        ]
        if progress_cb is not None:
            def _pp_hook(status: dict) -> None:
                try:
                    if status.get("status") == "started":
                        progress_cb({"stage": "convert", "percent": None})
                    elif status.get("status") == "finished":
                        progress_cb({"stage": "convert", "percent": 100})
                except Exception:
                    pass

            opts["postprocessor_hooks"] = [_pp_hook]
    if progress_cb is not None:
        opts["progress_hooks"] = [_audio_progress_hook(progress_cb)]
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded = Path(ydl.prepare_filename(info))
    if convert:
        # FFmpegExtractAudio replaces the extension with .mp3
        mp3 = downloaded.with_suffix(".mp3")
        if mp3.exists() and mp3.stat().st_size > 0:
            if mp3 != target:
                mp3.replace(target)
            return target
        if target.exists() and target.stat().st_size > 0:
            return target
        raise FileNotFoundError(f"audio conversion produced no mp3 for {media_id}@{kbps}")
    # No-conversion fallback (e.g. m4a): keep whatever yt-dlp produced.
    candidates = [c for c in sorted(settings.cache_dir.glob(f"{stem}.*"))
                  if c.suffix not in (".part", ".ytdl") and c.stat().st_size > 0]
    if candidates:
        return candidates[0]
    raise FileNotFoundError(f"audio download produced no file for {media_id}@{kbps}")


def _download_audio_sync(settings: Settings, url: str, media_id: str, kbps: int,
                         progress_cb=None) -> Path:
    from links import detect_source

    attempts = _PLAYER_CLIENT_ATTEMPTS if detect_source(url) == "youtube" else [None, None]
    last_error: Exception | None = None
    for attempt, clients in enumerate(attempts):
        if attempt:
            time.sleep(2 * attempt)
        try:
            return _download_audio_once_sync(
                settings, url, media_id, kbps, clients, progress_cb)
        except Exception as exc:  # bot check / 403 / conversion: retry
            last_error = exc
    # Last resort: keep the original audio container (usually m4a).
    try:
        return _download_audio_once_sync(
            settings, url, media_id, kbps, None, progress_cb, convert=False)
    except Exception:
        assert last_error is not None
        raise last_error


async def download_audio(settings: Settings, url: str, media_id: str, kbps: int,
                         progress_cb=None) -> Path:
    return await asyncio.to_thread(
        _download_audio_sync, settings, url, media_id, kbps, progress_cb)
