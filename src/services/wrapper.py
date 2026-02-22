"""Wrapper that reuses `javidnaman_bot`'s koocheh_service.

This module loads the original project's `koocheh_service.py` (without
modifying that repo) and exposes the helper functions we need:
`ensure_video_file`, `get_cached_telegram_file_id`, `store_telegram_file_id`.
"""
from pathlib import Path
import sys
import importlib.util
import types
from loguru import logger

JAVID_PATH = Path('/home/salman/javidnaman_bot')

# Load koocheh_service.py directly from the javidnaman_bot repo under a
# unique module name so it doesn't collide with local modules.
koocheh_file = JAVID_PATH / 'src' / 'services' / 'koocheh_service.py'
if not koocheh_file.exists():
    raise ImportError(f"koocheh_service.py not found at {koocheh_file}")

spec = importlib.util.spec_from_file_location('javidnaman_koocheh_service', str(koocheh_file))
koocheh_mod = importlib.util.module_from_spec(spec)

# Temporarily prioritize javidnaman_bot/src on sys.path so filesystem imports
# inside koocheh_service (like `from src.config import ...`) resolve to the
# original repo's package instead of this project's `src` package.
javid_src = str(JAVID_PATH / 'src')
# Temporarily ensure the javid repo `src` is first on sys.path so imports
# inside the loaded module (e.g. `from src.config import ...`) resolve to the
# original project's package.
_inserted_javid_src = False
if javid_src not in sys.path:
    sys.path.insert(0, javid_src)
    _inserted_javid_src = True
# Create a temporary package module for 'src' that points at javidnaman_bot/src.
# This forces imports like `from src.config import ...` to resolve to that path.
backup_src = sys.modules.get('src')
backup_submods = {k: v for k, v in sys.modules.items() if k.startswith('src.')}
temp_src = types.ModuleType('src')
temp_src.__path__ = [javid_src]
sys.modules['src'] = temp_src
try:
    # If local project already imported `src.config`, override it temporarily
    # with the javidnaman_bot version so `from src.config import BASE_DIR` in
    # koocheh_service resolves correctly.
    javid_config_path = str(JAVID_PATH / 'src' / 'config.py')
    backup_config = sys.modules.get('src.config')
    try:
        if javid_config_path and Path(javid_config_path).exists():
            cfg_spec = importlib.util.spec_from_file_location('src.config', javid_config_path)
            cfg_mod = importlib.util.module_from_spec(cfg_spec)
            cfg_spec.loader.exec_module(cfg_mod)  # type: ignore
            sys.modules['src.config'] = cfg_mod
    except Exception:
        # fall back to letting import system resolve it
        pass

    spec.loader.exec_module(koocheh_mod)  # type: ignore
    # Ensure the koocheh_service's settings points to the javid repo cookie file
    try:
        javid_cookie = str(JAVID_PATH / 'config' / 'secrets' / 'yt_cookies.txt')
        if hasattr(koocheh_mod, 'settings') and not getattr(koocheh_mod.settings, 'youtube_cookies_file', None):
            koocheh_mod.settings.youtube_cookies_file = javid_cookie
        # Log what we set for easier debugging
        try:
            logger.info(
                f"koocheh_service settings.youtube_cookies_file={koocheh_mod.settings.youtube_cookies_file} (exists={Path(koocheh_mod.settings.youtube_cookies_file).exists()})"
            )
        except Exception:
            pass
    except Exception:
        pass
    # Monkey-patch YoutubeDL in the loaded module to enable remote-components
    try:
        import importlib as _importlib
        _yt = _importlib.import_module('yt_dlp')
        _OrigYTDL = _yt.YoutubeDL

        def _YTDL_wrapper(opts=None, *a, **kw):
            # ensure we pass remote-components so JS challenges are solvable
            if isinstance(opts, dict):
                opts = dict(opts)
                if 'remote_components' not in opts:
                    opts['remote_components'] = 'ejs:github'
            return _OrigYTDL(opts, *a, **kw)

        koocheh_mod.YoutubeDL = _YTDL_wrapper
        try:
            logger.info("koocheh_service YoutubeDL monkeypatched to add remote_components=ejs:github")
        except Exception:
            pass
    except Exception:
        pass
finally:
    # Restore backed-up modules. Keep any pre-existing non-src modules untouched.
    # Remove any src.* entries that were created during the load.
    for k in list(sys.modules.keys()):
        if k.startswith('src.') and k not in backup_submods:
            del sys.modules[k]
    if backup_src is None:
        # remove our temporary package
        if 'src' in sys.modules:
            del sys.modules['src']
    else:
        sys.modules['src'] = backup_src
    # restore original src.config if we replaced it
    if 'backup_config' in locals():
        if backup_config is None:
            if 'src.config' in sys.modules:
                del sys.modules['src.config']
        else:
            sys.modules['src.config'] = backup_config
    # restore sys.path if we inserted the javid src path
    try:
        if '_inserted_javid_src' in globals() and _inserted_javid_src:
            if sys.path and sys.path[0] == javid_src:
                sys.path.pop(0)
    except Exception:
        pass

try:
    ensure_video_file = koocheh_mod.ensure_video_file
    get_cached_telegram_file_id = koocheh_mod.get_cached_telegram_file_id
    store_telegram_file_id = koocheh_mod.store_telegram_file_id
except AttributeError as e:
    raise ImportError("koocheh_service does not expose expected functions") from e

__all__ = [
    "ensure_video_file",
    "get_cached_telegram_file_id",
    "store_telegram_file_id",
]

from pathlib import Path
import json
_META_PATH = Path(__file__).resolve().parents[2] / 'data' / 'downyouter_meta.json'
_META_PATH.parent.mkdir(parents=True, exist_ok=True)


def _read_meta():
    try:
        if _META_PATH.exists():
            return json.loads(_META_PATH.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return {}


def _write_meta(d: dict):
    try:
        _META_PATH.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass


def get_cached_telegram_file_id_with_quality(video_id: str, quality: str) -> str | None:
    """Return cached Telegram file_id for a given video_id and quality tag.

    This composes a key as "{video_id}:{quality}" and queries the upstream
    koocheh cache. It also allows callers to request a more precise cache
    entry so different qualities do not collide.
    """
    composite = f"{video_id}:{quality}"
    try:
        return get_cached_telegram_file_id(composite)
    except Exception:
        return None


def store_telegram_file_id_with_quality(video_id: str, quality: str, file_id: str, caption: str | None = None) -> None:
    """Store mapping for (video_id, quality) -> file_id and persist caption metadata."""
    composite = f"{video_id}:{quality}"
    try:
        store_telegram_file_id(composite, file_id)
    except Exception:
        # best-effort: ignore
        pass
    if caption:
        m = _read_meta()
        m[composite] = caption
        _write_meta(m)


def get_caption_for_cached(video_id: str, quality: str) -> str | None:
    composite = f"{video_id}:{quality}"
    m = _read_meta()
    return m.get(composite)

from pathlib import Path
import asyncio
from yt_dlp import YoutubeDL

# Helper: download with a numeric max height (in pixels). This allows the
# downyouter bot to request specific heights (e.g., 144, 240, 360, 480, 720,
# 1080, up to ~1048) without modifying the original koocheh_service.
JAVID_BASE = Path('/home/salman/javidnaman_bot')
KOOCHEH_CACHE_DIR = JAVID_BASE / 'data' / 'koocheh_cache'


async def ensure_video_file_with_height(video_id: str, url: str, max_height: int) -> Path:
    """Download video into koocheh cache using yt-dlp with height<=max_height.

    Returns Path to cached file (video_id.mp4).
    """
    KOOCHEH_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def _run() -> str:
        fmt = f"best[ext=mp4][height<={max_height}]/best[ext=mp4]"
        # include max_height in output filename so different qualities do not collide
        outtmpl = str(KOOCHEH_CACHE_DIR / f"%(id)s_{max_height}.%(ext)s")
        ydl_opts = {
            "format": fmt,
            "outtmpl": outtmpl,
            "max_filesize": 49000000,
            "quiet": True,
            "noprogress": True,
            "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        }
        # Try to reuse cookie path from javid config if available in module
        try:
            javid_cookie = str(JAVID_BASE / 'config' / 'secrets' / 'yt_cookies.txt')
            if Path(javid_cookie).exists():
                ydl_opts["cookiefile"] = javid_cookie
        except Exception:
            pass

        # ensure remote_components is enabled for JS challenges
        ydl_opts["remote_components"] = "ejs:github"

        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            return ydl.prepare_filename(info)

    loop = asyncio.get_running_loop()
    downloaded_path = await loop.run_in_executor(None, _run)
    downloaded = Path(downloaded_path)
    target = KOOCHEH_CACHE_DIR / f"{video_id}_{max_height}.mp4"
    try:
        if downloaded.exists() and downloaded != target:
            downloaded.rename(target)
    except Exception:
        pass
    return target
