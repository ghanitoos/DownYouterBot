"""Configuration from environment variables only. No hardcoded server paths."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass
class Settings:
    # Required. May be a real BotFather token or Muse's dynamic-credential
    # surrogate (hsurr:...) which the egress proxy substitutes in the
    # api.telegram.org URL path segment /bot<token>/.
    bot_token: str = field(default_factory=lambda: _env("BOT_TOKEN", "") or "")
    down_channel: str = field(default_factory=lambda: _env("DOWN_CHANNEL", "@DownYouter") or "@DownYouter")
    telethon_api_id: str | None = field(default_factory=lambda: _env("TELETHON_API_ID"))
    telethon_api_hash: str | None = field(default_factory=lambda: _env("TELETHON_API_HASH"))
    telethon_session: str = field(
        default_factory=lambda: _env("TELETHON_SESSION", str(BASE_DIR / "data" / "telethon.session"))
        or str(BASE_DIR / "data" / "telethon.session")
    )
    youtube_cookies_file: str | None = field(default_factory=lambda: _env("YOUTUBE_COOKIES_FILE"))
    # PO Token provider (bgutil, script mode) so downloads work without
    # cookies. Set YOUTUBE_POT_ENABLED=0 to disable.
    youtube_pot_enabled: bool = field(
        default_factory=lambda: (_env("YOUTUBE_POT_ENABLED", "1") or "1").lower()
        not in ("0", "false", "no", "off")
    )
    youtube_pot_server_home: str = field(
        default_factory=lambda: _env(
            "YOUTUBE_POT_SERVER_HOME", str(BASE_DIR / "bgutil-provider" / "server")
        )
        or str(BASE_DIR / "bgutil-provider" / "server")
    )
    cache_dir: Path = field(
        default_factory=lambda: Path(_env("CACHE_DIR", str(BASE_DIR / "cache")) or BASE_DIR / "cache")
    )
    data_dir: Path = field(
        default_factory=lambda: Path(_env("DATA_DIR", str(BASE_DIR / "data")) or BASE_DIR / "data")
    )
    # Admins: ADMIN_IDS env (comma-separated) and/or data/admins.json
    # (a JSON list of numeric Telegram ids). Empty = no admins yet.
    admin_ids: set[int] = field(
        default_factory=lambda: {
            int(part) for part in (_env("ADMIN_IDS", "") or "").split(",") if part.strip().isdigit()
        }
    )
    # Daily limits per user (Europe/Berlin): at most this many files
    # and this many megabytes per day, whichever is reached first.
    # Admins are exempt. Admins can override both in the /admin panel
    # (stored in the settings table of data/bot.db).
    daily_file_limit: int = field(
        default_factory=lambda: int(_env("DAILY_FILE_LIMIT", "4") or "4")
        if (_env("DAILY_FILE_LIMIT", "4") or "4").isdigit() else 4
    )
    daily_size_limit_mb: int = field(
        default_factory=lambda: int(_env("DAILY_SIZE_LIMIT_MB", "500") or "500")
        if (_env("DAILY_SIZE_LIMIT_MB", "500") or "500").isdigit() else 500
    )
    max_filesize: int = 49_000_000  # stay under Telegram bot upload limit (~50MB)

    @property
    def userbot_configured(self) -> bool:
        if not (self.telethon_api_id and self.telethon_api_hash):
            return False
        session = Path(self.telethon_session)
        return session.exists() or Path(str(session) + ".session").exists()

    @property
    def proxy_url(self) -> str | None:
        return _env("HTTPS_PROXY") or _env("https_proxy") or _env("ALL_PROXY") or _env("all_proxy")

    def ensure_dirs(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)


def _load_admins_file(settings: Settings) -> None:
    """Merge data/admins.json (JSON list of numeric ids) into admin_ids."""
    import json

    path = settings.data_dir / "admins.json"
    try:
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                settings.admin_ids |= {
                    int(item) for item in loaded
                    if isinstance(item, int) or str(item).isdigit()
                }
    except Exception:
        pass  # a broken admins.json must not stop the bot


def load_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    _load_admins_file(settings)
    if settings.userbot_configured:
        # Userbot upload to the channel allows files up to ~2GB.
        settings.max_filesize = 1_900_000_000
    return settings
