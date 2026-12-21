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


class ZaloAiTTSProvider(TTSProvider):
    """Adapter Zalo AI Text-to-Speech REST API v1 chính thức (https://api.zalo.ai/v1/tts/synthesize)."""

    ENDPOINT = "https://api.zalo.ai/v1/tts/synthesize"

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

    def _get_api_key(self) -> str:
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        return (key or "").strip()

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=45.0), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập Zalo AI API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            audio, _ = self.synthesize("Xin chào", "1", SynthesisOptions())
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=len(audio) > 0,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Zalo AI TTS thành công ({latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Zalo AI TTS: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        return [
            VoiceInfo(id="1", name="Nữ Miền Nam 1 (speaker_id=1)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="2", name="Nữ Miền Bắc 1 (speaker_id=2)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="3", name="Nam Miền Nam (speaker_id=3)", language="vi-VN", gender="Nam"),
            VoiceInfo(id="4", name="Nam Miền Bắc (speaker_id=4)", language="vi-VN", gender="Nam"),
            VoiceInfo(id="5", name="Nữ Miền Bắc 2 (speaker_id=5)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="6", name="Nữ Miền Nam 2 (speaker_id=6)", language="vi-VN", gender="Nữ"),
        ]

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Zalo AI API key.")
        speed = max(0.8, min(1.2, float(options.speed or 1.0)))

        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                self.ENDPOINT,
                headers={"apikey": api_key},
                data={
                    "input": text.strip(),
                    "speaker_id": voice_id or "1",
                    "speed": f"{speed:.2f}",
                    "encode_type": "1",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if int(payload.get("error_code", 1)) != 0:
                raise RuntimeError(f"Zalo AI báo lỗi: {payload.get('error_message', payload)}")
            url = str((payload.get("data") or {}).get("url") or "").strip()
            if not url:
                raise RuntimeError("Zalo AI không trả về đường dẫn âm thanh.")
            dl = client.get(url)
            dl.raise_for_status()
            return dl.content, ".mp3"
        finally:
            if should_close:
                client.close()
