#!/usr/bin/env python3
"""Add a bot as admin to all cache channels (data/channels.json)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
from userbot import _telethon_proxy  # noqa: E402


async def main() -> None:
    username = sys.argv[1] if len(sys.argv) > 1 else "@LoadingDownBot"
    for line in (BASE_DIR / "data" / "telethon.env").read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
    from telethon import TelegramClient

    client = TelegramClient(
        str(BASE_DIR / "data" / "telethon.session"),
        int(os.environ["TELETHON_API_ID"]),
        os.environ["TELETHON_API_HASH"],
        proxy=_telethon_proxy(),
    )
    await client.connect()
    bot = await client.get_entity(username)
    channels = json.loads((BASE_DIR / "data" / "channels.json").read_text())
    for entry in channels:
        await client.edit_admin(
            int(entry["id"]), bot,
            post_messages=True, edit_messages=True, delete_messages=True,
        )
        print("ADMIN_OK", entry.get("title"))
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
