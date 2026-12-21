from __future__ import annotations

import time
from typing import Any

import httpx

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    ProviderSpec,
    SynthesisOptions,
    VoiceInfo,
)
from providers.tts.base import TTSProvider


class GoogleTTSProvider(TTSProvider):
    """Adapter Google TTS (không cần API key, hỗ trợ tiếng Việt và nhiều ngôn ngữ)."""

    ENDPOINT = "https://translate.google.com/translate_tts"

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config
        self._client = http_client

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=30.0, headers={"User-Agent": "Mozilla/5.0"}), True

    @staticmethod
    def _split_chunks(text: str, max_len: int = 180) -> list[str]:
        words = text.strip().split()
        chunks: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for w in words:
            if cur and cur_len + 1 + len(w) > max_len:
                chunks.append(" ".join(cur))
                cur = [w]
                cur_len = len(w)
            else:
                cur.append(w)
                cur_len += (1 if cur_len else 0) + len(w)
        if cur:
            chunks.append(" ".join(cur))
        return chunks or [text.strip()]

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            data, _ = self.synthesize("Xin chào", "vi", SynthesisOptions())
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=len(data) > 0,
                status=ConnectionStatus.CONNECTED,
                message=f"Google TTS sẵn sàng ({len(data)} bytes, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Google TTS: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        configured = self.spec.default_options.get("voices")
        if isinstance(configured, list) and configured:
            return [
                VoiceInfo(id=str(v["id"]), name=str(v["name"]), language=str(v.get("language", v["id"])))
                for v in configured
            ]
        return [
            VoiceInfo(id="vi", name="Google TTS — Tiếng Việt", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="en", name="Google TTS — English", language="en-US", gender="Nữ"),
            VoiceInfo(id="ja", name="Google TTS — 日本語", language="ja-JP", gender="Nữ"),
            VoiceInfo(id="ko", name="Google TTS — 한국어", language="ko-KR", gender="Nữ"),
            VoiceInfo(id="zh-CN", name="Google TTS — 中文", language="zh-CN", gender="Nữ"),
        ]

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        lang = (voice_id or "vi").strip()
        slow = "1" if float(options.speed or 1.0) < 0.85 else "0"
        chunks = self._split_chunks(text)
        audio_parts: list[bytes] = []

        client, should_close = self._client_ctx()
        try:
            for chunk in chunks:
                resp = client.get(
                    self.ENDPOINT,
                    params={
                        "ie": "UTF-8",
                        "client": "tw-ob",
                        "tl": lang,
                        "ttsspeed": "0.24" if slow == "1" else "1",
                        "q": chunk,
                    },
                )
                resp.raise_for_status()
                audio_parts.append(resp.content)
        finally:
            if should_close:
                client.close()

        audio_bytes = b"".join(audio_parts)
        if not audio_bytes:
            raise RuntimeError("Google TTS không trả về dữ liệu âm thanh.")
        return audio_bytes, ".mp3"
