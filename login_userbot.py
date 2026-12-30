#!/usr/bin/env python3
"""One-time interactive Telethon login to create the userbot session.

Reads TELETHON_API_ID / TELETHON_API_HASH from data/telethon.env (mode 600,
never printed), then prompts on stdin for phone number, the login code
Telegram sends, and the two-step-verification password if the account has
one. The resulting session file lives in data/ and is treated like a
password.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from userbot import _telethon_proxy  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


async def main() -> None:
    _load_env_file(BASE_DIR / "data" / "telethon.env")
    api_id = os.environ.get("TELETHON_API_ID")
    api_hash = os.environ.get("TELETHON_API_HASH")
    if not api_id or not api_hash:
        print("MISSING_API_CREDENTIALS", flush=True)
        return

    from telethon import TelegramClient
    from telethon.errors import SessionPasswordNeededError

    session_path = BASE_DIR / "data" / "telethon.session"
    client = TelegramClient(
        str(session_path), int(api_id), api_hash, proxy=_telethon_proxy()
    )
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"ALREADY_AUTHORIZED @{me.username}", flush=True)
            return
        print("PHONE?", flush=True)
        phone = sys.stdin.readline().strip()
        await client.send_code_request(phone)
        print("CODE?", flush=True)
        code = sys.stdin.readline().strip()
        try:
            await client.sign_in(phone, code)
        except SessionPasswordNeededError:
            print("PASSWORD?", flush=True)
            password = sys.stdin.readline().strip()
            await client.sign_in(password=password)
        me = await client.get_me()
        print(f"LOGGED_IN @{me.username} id={me.id}", flush=True)
        # Verify channel access for uploads.
        try:
            entity = await client.get_entity("@DownYouter")
            print(f"CHANNEL_OK {entity.title}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"CHANNEL_ERROR {type(exc).__name__}: {exc}", flush=True)
    finally:
        await client.disconnect()
        for candidate in (session_path, Path(str(session_path) + ".session")):
            if candidate.exists():
                candidate.chmod(0o600)


if __name__ == "__main__":
    asyncio.run(main())
