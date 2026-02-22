import asyncio
import os
import shutil
from typing import Optional

from telethon import TelegramClient


def copy_session(src_path: str, dst_path: str) -> str:
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    shutil.copy2(src_path, dst_path)
    return dst_path


async def _upload_file_async(session_path: str, api_id: int, api_hash: str, channel: str, file_path: str, caption: Optional[str] = None):
    client = TelegramClient(str(session_path), api_id, api_hash)
    await client.start()
    try:
        msg = await client.send_file(channel, file_path, caption=caption)
        # return the channel message id so callers can reference/forward it
        try:
            return getattr(msg, 'id', None)
        except Exception:
            return None
    finally:
        await client.disconnect()


def upload_file(session_path: str, api_id: int, api_hash: str, channel: str, file_path: str, caption: Optional[str] = None):
    """Synchronous wrapper that uploads `file_path` to `channel` using Telethon.

    session_path: path to the .session file (can be absolute)
    api_id / api_hash: Telegram API credentials (required)
    channel: username ("@channel") or id
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(file_path)

    # Telethon expects a session name; passing the full path works.
    return asyncio.run(_upload_file_async(session_path, int(api_id), api_hash, channel, file_path, caption))
