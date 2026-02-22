from pathlib import Path
from pydantic_settings import BaseSettings
from pydantic import Field

# Default to reuse existing project's sqlite and youtube cookies
JAVID_BASE = Path("/home/salman/javidnaman_bot")
JAVID_SECRETS = JAVID_BASE / "config" / "secrets"

# Base directory for this project (used by external koocheh_service imports)
BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    bot_token: str = Field(default_factory=lambda: (Path(__file__).parent.parent / "config" / "secrets" / "bot_token.secret").read_text(encoding="utf-8").strip() if (Path(__file__).parent.parent / "config" / "secrets" / "bot_token.secret").exists() else "")
    youtube_cookies_file: str = Field(default=str(JAVID_SECRETS / "yt_cookies.txt"))
    database_url: str = Field(default=f"sqlite+aiosqlite:///{JAVID_BASE}/javidnaman.db")
    down_channel: str = Field(default="@DownYouter")
    # Telethon userbot configuration (optional)
    # Prefer env/.env values; fall back to javidnaman_bot secrets if present.
    telethon_api_id: str | None = Field(default_factory=lambda: (str(JAVID_SECRETS / "telegram_api_id.secret"),) and (JAVID_SECRETS / "telegram_api_id.secret").read_text(encoding="utf-8").strip() if (JAVID_SECRETS / "telegram_api_id.secret").exists() else None)
    telethon_api_hash: str | None = Field(default_factory=lambda: (JAVID_SECRETS / "telegram_api_hash.secret").read_text(encoding="utf-8").strip() if (JAVID_SECRETS / "telegram_api_hash.secret").exists() else None)
    telethon_session_file: str = Field(default=str(Path(__file__).parent.parent / "config" / "secrets" / "telethon.session"))

    class Config:
        env_file = Path(__file__).parent.parent / ".env"

settings = Settings()
