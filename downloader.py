"""yt-dlp download helpers."""
from __future__ import annotations

import asyncio
import multiprocessing
import os
import queue as queue_module
import ssl
import time
import urllib.request
import uuid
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

# Stall watchdog: a download that moves no bytes for this long is cut
# and retried once. The server link is only ~10 Mbps, so this must be
# about *no* progress, never about low speed: a slow but healthy
# download keeps producing bytes and is never interrupted.
DOWNLOAD_STALL_TIMEOUT_SECONDS = 180.0
# Merging/converting (ffmpeg) reports no byte progress; give it longer
# before assuming it is stuck.
PREPARE_STALL_TIMEOUT_SECONDS = 600.0


class DownloadStalledError(RuntimeError):
    """No download progress for too long (network timeout)."""

    def __init__(self, message: str = "download stalled: network timeout"):
        super().__init__(message)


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


# Metadata runs in a child process, like downloads: Instagram in
# particular can stall inside yt-dlp for many minutes (a chain of
# sequential requests, each with its own socket timeout and retries),
# and a worker *thread* stuck there cannot be killed -- timed-out
# threads piled up in the executor and the user was left staring at
# "🔎 fetching info…" with no error. A child process can simply be
# terminated. The cap is per attempt; one automatic retry follows.
# YouTube gets longer: its player-client fallback chain (plus the PO
# token provider) legitimately takes a while on this ~10 Mbps link,
# and a slow-but-healthy lookup must not be cut.
METADATA_TIMEOUT_SECONDS = 30.0
YOUTUBE_METADATA_TIMEOUT_SECONDS = 90.0


class MetadataTimeoutError(TimeoutError):
    """Metadata lookup produced no answer within the cap."""


_METADATA_ARGS: dict = {}

# Only the fields callers actually use cross back from the child;
# the full yt-dlp info dict is huge and not always picklable.
_METADATA_KEYS = (
    "title", "duration", "uploader", "channel", "artist", "track",
    "upload_date", "timestamp", "description",
)
_FORMAT_KEYS = ("width", "height", "filesize", "filesize_approx")


def _slim_metadata(info: dict | None) -> dict | None:
    if not info:
        return None
    slim = {key: info.get(key) for key in _METADATA_KEYS}
    slim["formats"] = [
        {key: fmt.get(key) for key in _FORMAT_KEYS}
        for fmt in (info.get("formats") or [])
        if isinstance(fmt, dict)
    ]
    return slim


def _metadata_worker(result_queue) -> None:
    args = _METADATA_ARGS
    try:
        # Facebook share-link resolution happens inside the child too,
        # so its HTTP request is covered by the same hard cap.
        resolved = _resolve_facebook_share_sync(args["settings"], args["url"])
        info = _slim_metadata(
            _extract_metadata_sync(args["settings"], resolved))
        if info is not None:
            info["_resolved_url"] = resolved
        result_queue.put(("done", info))
    except BaseException as exc:  # noqa: BLE001 - report to parent
        try:
            result_queue.put(("error", f"{type(exc).__name__}: {exc}"))
        except Exception:
            pass


async def _run_metadata_attempt(
    settings: Settings, url: str, timeout: float,
) -> dict | None:
    ctx = multiprocessing.get_context("fork")
    result_queue = ctx.Queue()
    # Set the globals and fork with no await in between: the child
    # inherits this exact snapshot (settings never leave memory).
    _METADATA_ARGS.clear()
    _METADATA_ARGS.update({"settings": settings, "url": url})
    process = ctx.Process(target=_metadata_worker, args=(result_queue,),
                          daemon=True)
    process.start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                tag, payload = result_queue.get_nowait()
            except queue_module.Empty:
                tag = payload = None
            if tag == "done":
                await asyncio.to_thread(process.join, 5)
                return payload
            if tag == "error":
                await asyncio.to_thread(process.join, 5)
                raise RuntimeError(payload)
            if not process.is_alive():
                # Died without reporting (killed, crash): drain once,
                # then fail instead of waiting for the full cap.
                try:
                    tag, payload = result_queue.get_nowait()
                except queue_module.Empty:
                    raise RuntimeError(
                        "metadata worker exited without a result "
                        f"(exit code {process.exitcode})")
                if tag == "done":
                    return payload
                raise RuntimeError(str(payload))
            if time.monotonic() >= deadline:
                process.terminate()
                await asyncio.to_thread(process.join, 5)
                if process.is_alive():
                    process.kill()
                    await asyncio.to_thread(process.join, 5)
                raise MetadataTimeoutError(
                    f"metadata timeout after {timeout:.0f}s")
            await asyncio.sleep(0.1)
    except BaseException:
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
            if process.is_alive():
                process.kill()
        raise
    finally:
        try:
            result_queue.close()
        except Exception:
            pass


async def extract_metadata(
    settings: Settings, url: str,
    timeout: float | None = None, retry_delay: float = 2.0,
) -> dict | None:
    """Metadata in a killable child process with a hard cap per attempt.

    Raises MetadataTimeoutError (a TimeoutError) after one automatic
    retry, so callers can edit the "fetching info" message into a
    clear error. An immediate failure (e.g. Instagram's login wall)
    returns None at once, without the retry. On success the dict may
    carry ``_resolved_url`` (Facebook share links resolved to the
    real reel/video URL).
    """
    if timeout is None:
        from links import detect_source

        timeout = (YOUTUBE_METADATA_TIMEOUT_SECONDS
                   if detect_source(url) == "youtube"
                   else METADATA_TIMEOUT_SECONDS)
    for attempt in range(2):
        try:
            return await _run_metadata_attempt(settings, url, timeout)
        except MetadataTimeoutError:
            if attempt == 1:
                raise
            await asyncio.sleep(retry_delay)
    raise AssertionError("unreachable")  # pragma: no cover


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
    progress_cb=None, stem_suffix: str = "",
) -> Path:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{video_id}_{quality}{stem_suffix}"
    target = settings.cache_dir / f"{stem}.mp4"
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
        "outtmpl": str(settings.cache_dir / f"{stem}.%(ext)s"),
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
        candidates = sorted(settings.cache_dir.glob(f"{stem}.*"))
        if candidates:
            return candidates[0]
        raise FileNotFoundError(f"download produced no file for {video_id}@{quality}")
    return target


def _download_sync(settings: Settings, url: str, video_id: str, quality: int,
                   progress_cb=None, stem_suffix: str = "") -> Path:
    from links import detect_source

    url = _resolve_facebook_share_sync(settings, url)

    attempts = _PLAYER_CLIENT_ATTEMPTS if detect_source(url) == "youtube" else [None, None]
    last_error: Exception | None = None
    for attempt, clients in enumerate(attempts):
        if attempt:
            time.sleep(2 * attempt)
        try:
            return _download_once_sync(settings, url, video_id, quality, clients, progress_cb, stem_suffix=stem_suffix)
        except Exception as exc:  # bot check / 403: retry with next client set
            last_error = exc
    assert last_error is not None
    raise last_error



# --- Stall watchdog -----------------------------------------------------
# Downloads run in a child process so a truly stuck download (dead
# connection, hung ffmpeg, or the parent having been restarted around
# it) can actually be terminated. A thread could not be killed and
# would keep the user's progress card frozen forever. The parent
# watches real byte progress (yt-dlp hooks + partial-file growth);
# only *zero* progress for the whole stall window counts as stuck, so
# a slow-but-healthy download on this ~10 Mbps link is never cut.
_WORKER_ARGS: dict = {}


def _download_worker(result_queue) -> None:
    args = _WORKER_ARGS

    def _progress(payload: dict) -> None:
        try:
            result_queue.put(("progress", payload))
        except Exception:
            pass

    try:
        if args["kind"] == "audio":
            path = _download_audio_sync(
                args["settings"], args["url"], args["media_id"],
                args["quality"], progress_cb=_progress,
                stem_suffix=args["stem_suffix"])
        else:
            path = _download_sync(
                args["settings"], args["url"], args["media_id"],
                args["quality"], progress_cb=_progress,
                stem_suffix=args["stem_suffix"])
        result_queue.put(("done", str(path)))
    except BaseException as exc:  # noqa: BLE001 - report to parent
        try:
            result_queue.put(("error", f"{type(exc).__name__}: {exc}"))
        except Exception:
            pass


def _cleanup_partial(settings: Settings, stem: str) -> None:
    """Remove every partial/orphan file of one download attempt."""
    try:
        candidates = list(settings.cache_dir.glob(f"{stem}*"))
    except OSError:
        return
    for candidate in candidates:
        try:
            if candidate.is_file():
                candidate.unlink()
        except OSError:
            pass


def _partial_bytes(settings: Settings, stem: str) -> int:
    total = 0
    try:
        for candidate in settings.cache_dir.glob(f"{stem}*"):
            try:
                if candidate.is_file():
                    total += candidate.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return total


async def _run_download_attempt(
    settings: Settings, kind: str, url: str, media_id: str, quality: int,
    progress_cb, stall_timeout: float, prepare_timeout: float,
) -> Path:
    stem_suffix = f".{uuid.uuid4().hex[:12]}"
    stem = (
        f"{media_id}_{audio_cache_key(quality)}{stem_suffix}"
        if kind == "audio" else f"{media_id}_{quality}{stem_suffix}"
    )
    ctx = multiprocessing.get_context("fork")
    result_queue = ctx.Queue()
    # Set the globals and fork with no await in between: the child
    # inherits this exact snapshot (settings never leave memory).
    _WORKER_ARGS.clear()
    _WORKER_ARGS.update({
        "kind": kind, "settings": settings, "url": url,
        "media_id": media_id, "quality": quality,
        "stem_suffix": stem_suffix,
    })
    process = ctx.Process(target=_download_worker, args=(result_queue,),
                          daemon=True)
    process.start()

    last_activity = time.monotonic()
    last_downloaded: float | None = None
    last_disk_bytes = 0
    stage = "download"
    try:
        while True:
            try:
                message = result_queue.get_nowait()
            except queue_module.Empty:
                message = None
            if message is not None:
                tag, payload = message
                if tag == "progress":
                    stage = payload.get("stage") or stage
                    downloaded = payload.get("downloaded")
                    if downloaded is not None:
                        # A decrease means a new stream (video -> audio)
                        # started: that is progress too.
                        if last_downloaded is None or downloaded != last_downloaded:
                            last_activity = time.monotonic()
                        last_downloaded = downloaded
                    elif stage in ("prepare", "convert"):
                        # Stage change itself is activity; the longer
                        # prepare window runs from here.
                        last_activity = time.monotonic()
                    if progress_cb is not None:
                        progress_cb(payload)
                    continue
                if tag == "done":
                    await asyncio.to_thread(process.join, 10)
                    return Path(payload)
                # tag == "error"
                await asyncio.to_thread(process.join, 10)
                _cleanup_partial(settings, stem)
                raise RuntimeError(payload)
            if not process.is_alive():
                # Died without reporting (killed, crash): drain once,
                # then fail instead of waiting forever.
                try:
                    tag, payload = result_queue.get_nowait()
                except queue_module.Empty:
                    _cleanup_partial(settings, stem)
                    raise RuntimeError(
                        "download worker exited without a result "
                        f"(exit code {process.exitcode})")
                if tag == "done":
                    return Path(payload)
                _cleanup_partial(settings, stem)
                raise RuntimeError(str(payload))
            disk_bytes = _partial_bytes(settings, stem)
            if disk_bytes != last_disk_bytes:
                last_disk_bytes = disk_bytes
                last_activity = time.monotonic()
            limit = (prepare_timeout if stage in ("prepare", "convert")
                     else stall_timeout)
            if time.monotonic() - last_activity > limit:
                process.terminate()
                await asyncio.to_thread(process.join, 5)
                if process.is_alive():
                    process.kill()
                    await asyncio.to_thread(process.join, 5)
                _cleanup_partial(settings, stem)
                raise DownloadStalledError()
            await asyncio.sleep(0.25)
    except BaseException:
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
            if process.is_alive():
                process.kill()
        raise
    finally:
        try:
            result_queue.close()
        except Exception:
            pass


async def _download_with_watchdog(
    settings: Settings, kind: str, url: str, media_id: str, quality: int,
    progress_cb=None,
    stall_timeout: float = DOWNLOAD_STALL_TIMEOUT_SECONDS,
    prepare_timeout: float = PREPARE_STALL_TIMEOUT_SECONDS,
    retry_delay: float = 2.0,
) -> Path:
    """Download with a stall watchdog and exactly one automatic retry."""
    for attempt in range(2):
        try:
            return await _run_download_attempt(
                settings, kind, url, media_id, quality, progress_cb,
                stall_timeout, prepare_timeout)
        except DownloadStalledError:
            if attempt == 1:
                raise
            # One automatic retry from scratch; partial files of the
            # stalled attempt were already cleaned up.
            if progress_cb is not None:
                progress_cb({"stage": "download", "percent": 0,
                             "downloaded": 0, "total": None,
                             "speed": None, "eta": None})
            await asyncio.sleep(retry_delay)
    raise AssertionError("unreachable")  # pragma: no cover


async def download_video(settings: Settings, url: str, video_id: str, quality: int,
                         progress_cb=None,
                         stall_timeout: float = DOWNLOAD_STALL_TIMEOUT_SECONDS,
                         prepare_timeout: float = PREPARE_STALL_TIMEOUT_SECONDS) -> Path:
    return await _download_with_watchdog(
        settings, "video", url, video_id, quality, progress_cb,
        stall_timeout=stall_timeout, prepare_timeout=prepare_timeout)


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
    progress_cb=None, convert: bool = True, stem_suffix: str = "",
) -> Path:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{media_id}_{audio_cache_key(kbps)}{stem_suffix}"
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
                         progress_cb=None, stem_suffix: str = "") -> Path:
    from links import detect_source

    url = _resolve_facebook_share_sync(settings, url)

    attempts = _PLAYER_CLIENT_ATTEMPTS if detect_source(url) == "youtube" else [None, None]
    last_error: Exception | None = None
    for attempt, clients in enumerate(attempts):
        if attempt:
            time.sleep(2 * attempt)
        try:
            return _download_audio_once_sync(
                settings, url, media_id, kbps, clients, progress_cb,
                stem_suffix=stem_suffix)
        except Exception as exc:  # bot check / 403 / conversion: retry
            last_error = exc
    # Last resort: keep the original audio container (usually m4a).
    try:
        return _download_audio_once_sync(
            settings, url, media_id, kbps, None, progress_cb, convert=False,
            stem_suffix=stem_suffix)
    except Exception:
        assert last_error is not None
        raise last_error


async def download_audio(settings: Settings, url: str, media_id: str, kbps: int,
                         progress_cb=None,
                         stall_timeout: float = DOWNLOAD_STALL_TIMEOUT_SECONDS,
                         prepare_timeout: float = PREPARE_STALL_TIMEOUT_SECONDS) -> Path:
    return await _download_with_watchdog(
        settings, "audio", url, media_id, kbps, progress_cb,
        stall_timeout=stall_timeout, prepare_timeout=prepare_timeout)
