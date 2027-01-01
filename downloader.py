"""yt-dlp download helpers."""
from __future__ import annotations

import asyncio
import os
import ssl
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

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
        # Never hang forever on a stalled connection: without a socket
        # timeout a single dead request left users stuck on the
        # "fetching info" message indefinitely.
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 1,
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


# Facebook share links (facebook.com/share/r/…, share/v/…, fb.watch/…)
# are not understood by yt-dlp ("Unsupported URL: …/share/r/…"), so they
# must be resolved to the real reel/video URL first by following the
# redirect with a light HTTP request.
_FACEBOOK_TRACKING_PARAMS = {
    "mibextid", "rdid", "share_url", "ref", "refsrc", "_rdr", "sfnsn",
    "mibextid", "extid", "paipv", "eav", "fs", "s", "wtsid",
}


def is_facebook_share_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in ("fb.watch", "fb.com") or host.endswith(".fb.watch"):
        return True
    if host.endswith("facebook.com"):
        return parsed.path.startswith(("/share/", "/share"))
    return False


def clean_facebook_url(url: str) -> str:
    """Drop tracking parameters (mibextid & co.) from a Facebook URL."""
    parsed = urlparse(url)
    if not (parsed.hostname or "").lower().endswith("facebook.com"):
        return url
    query = [
        (key, value) for key, value in parse_qsl(parsed.query)
        if key not in _FACEBOOK_TRACKING_PARAMS
    ]
    # Reel/video paths need no query at all; /watch needs only v=.
    if "/reel/" in parsed.path or "/videos/" in parsed.path:
        query = []
    elif parsed.path.startswith("/watch"):
        query = [(k, v) for k, v in query if k == "v"]
    return urlunparse(parsed._replace(query=urlencode(query), fragment=""))


def _resolve_facebook_share_sync(settings: Settings, url: str) -> str:
    """Follow the share-link redirect; return the real URL.

    Falls back to the original URL on any failure so the caller can
    still try yt-dlp (and report a friendly error) instead of hanging.
    """
    if not is_facebook_share_url(url):
        return clean_facebook_url(url)
    handlers: list = []
    if settings.proxy_url:
        handlers.append(urllib.request.ProxyHandler(
            {"http": settings.proxy_url, "https": settings.proxy_url}))
    if _ssl_cert_file and Path(_ssl_cert_file).exists():
        handlers.append(urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile=_ssl_cert_file)))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        url, method="GET",
        headers={"User-Agent": "Mozilla/5.0 (compatible; LoadingDownBot/1.0)"})
    try:
        with opener.open(request, timeout=15) as response:
            final_url = response.geturl()
            # Some share links answer 200 with the real URL only in the
            # page metadata (og:url / canonical / reel id), no redirect.
            body = response.read(512_000).decode("utf-8", "ignore")
    except Exception:
        return url
    if final_url and not is_facebook_share_url(final_url):
        return clean_facebook_url(final_url)
    import re

    for pattern in (
        r'property="og:url" content="([^"]+)"',
        r'rel="canonical" href="([^"]+)"',
        r'"video_id":"(\d+)"',
    ):
        match = re.search(pattern, body)
        if not match:
            continue
        found = match.group(1).replace("&amp;", "&")
        if found.isdigit():
            return f"https://www.facebook.com/reel/{found}"
        if "facebook.com" in found and not is_facebook_share_url(found):
            return clean_facebook_url(found)
    return url


async def resolve_url(settings: Settings, url: str) -> str:
    """Resolve Facebook share links; pass everything else through."""
    from links import detect_source

    if detect_source(url) != "facebook":
        return url
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_resolve_facebook_share_sync, settings, url),
            timeout=20,
        )
    except Exception:
        return url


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


METADATA_TIMEOUT_SECONDS = 60


async def extract_metadata(settings: Settings, url: str) -> dict | None:
    """Metadata with a hard timeout.

    Raises TimeoutError after METADATA_TIMEOUT_SECONDS so callers can
    show a friendly error instead of leaving the user staring at the
    "fetching info" message forever. (The worker thread may finish in
    the background; its result is simply discarded.)
    """
    url = await resolve_url(settings, url)
    return await asyncio.wait_for(
        asyncio.to_thread(_extract_metadata_sync, settings, url),
        timeout=METADATA_TIMEOUT_SECONDS,
    )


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

    url = _resolve_facebook_share_sync(settings, url)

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

    url = _resolve_facebook_share_sync(settings, url)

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
