#!/usr/bin/env python3
"""Launcher: inject BOT_TOKEN from Muse's secure credential flow, then run.

The bot identity is the existing custom.telegram credential — bot هم‌قدم
(@GhadamAiBot), the token the user already provided earlier. No new token
is needed and nothing secret is written to disk: at start we obtain the
dynamic-credential surrogate (same mechanism as
~/workspace/custom-connectors/custom.telegram/bin/telegram.py), pass it as
BOT_TOKEN in this process's environment, and exec the bot. The egress
proxy substitutes the real token in the /bot<token>/ URL path segment, so
the surrogate must be passed unquoted and requests must go through the
environment HTTP(S) proxy.

Note: polling with this identity consumes @GhadamAiBot's updates, so the
Telegram-bridge helper will no longer see new messages while this service
runs.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import dynamic_credential_entry  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent


def _load_telethon_env() -> None:
    """Load TELETHON_API_ID/HASH from data/telethon.env (mode 600) if present."""
    env_file = BASE_DIR / "data" / "telethon.env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() in ("TELETHON_API_ID", "TELETHON_API_HASH", "DOWN_CHANNEL"):
            os.environ.setdefault(key.strip(), value.strip())


def main() -> None:
    _load_telethon_env()
    token_file = BASE_DIR / "data" / "bot_token.txt"
    if token_file.exists() and token_file.read_text().strip():
        # Dedicated downloader bot (e.g. @LoadingDownBot) replaces هم‌قدم.
        os.environ["BOT_TOKEN"] = token_file.read_text().strip()
    if not os.environ.get("BOT_TOKEN"):
        surrogate = str(dynamic_credential_entry("custom.telegram")["surrogate"]).strip()
        os.environ["BOT_TOKEN"] = surrogate
    os.chdir(BASE_DIR)
    python = BASE_DIR / ".venv" / "bin" / "python"
    os.execv(str(python), [str(python), str(BASE_DIR / "bot.py")])


if __name__ == "__main__":
    main()
