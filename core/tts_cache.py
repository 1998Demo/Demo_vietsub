from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class TTSCache:
    """Cache âm thanh TTS theo sha256(provider_id + voice_id + text + tham số)."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def compute_key(provider_id: str, voice_id: str, text: str, options: dict[str, Any] | None = None) -> str:
        payload = {
            "provider_id": provider_id,
            "voice_id": voice_id,
            "text": text.strip(),
            "options": options or {},
        }
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get(self, key: str, ext: str = ".wav") -> Path | None:
        ext_norm = ext if ext.startswith(".") else f".{ext}"
        path = self.cache_dir / f"{key}{ext_norm}"
        if path.exists() and path.stat().st_size > 0:
            return path
        return None

    def put(self, key: str, audio_bytes: bytes, ext: str = ".wav") -> Path:
        ext_norm = ext if ext.startswith(".") else f".{ext}"
        path = self.cache_dir / f"{key}{ext_norm}"
        path.write_bytes(audio_bytes)
        return path

    def clear(self) -> int:
        count = 0
        if not self.cache_dir.exists():
            return 0
        for item in self.cache_dir.iterdir():
            if item.is_file():
                item.unlink(missing_ok=True)
                count += 1
        return count
