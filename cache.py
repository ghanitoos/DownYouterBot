"""Cache metadata (JSON) and a simple download log (JSON lines)."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()


class Cache:
    def __init__(self, data_dir: Path):
        self.meta_path = data_dir / "cache_meta.json"
        self.log_path = data_dir / "downloads_log.jsonl"
        data_dir.mkdir(parents=True, exist_ok=True)

    def _read_meta(self) -> dict:
        try:
            if self.meta_path.exists():
                return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    def _write_meta(self, meta: dict) -> None:
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.meta_path)

    @staticmethod
    def key(video_id: str, quality: int | str) -> str:
        return f"{video_id}:{quality}"

    def get(self, video_id: str, quality: int | str) -> dict | None:
        return self._read_meta().get(self.key(video_id, quality))

    def store(self, video_id: str, quality: int | str, *, file_id: str | None = None,
              caption: str | None = None, path: str | None = None,
              channel_msg_id: int | None = None, channel_id: int | None = None,
              title: str | None = None, performer: str | None = None) -> None:
        with _lock:
            meta = self._read_meta()
            entry = meta.get(self.key(video_id, quality), {})
            if file_id:
                entry["file_id"] = file_id
            if caption:
                entry["caption"] = caption
            if path:
                entry["path"] = path
            if channel_msg_id:
                entry["channel_msg_id"] = channel_msg_id
            if channel_id:
                entry["channel_id"] = channel_id
            if title:
                entry["title"] = title
            if performer:
                entry["performer"] = performer
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            meta[self.key(video_id, quality)] = entry
            self._write_meta(meta)

    def log_download(self, telegram_id: int, video_id: str, quality: int | str) -> None:
        record = {
            "telegram_id": telegram_id,
            "video_id": video_id,
            "quality": quality,
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        with _lock:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
