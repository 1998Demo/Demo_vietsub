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


class FptAiTTSProvider(TTSProvider):
    """Adapter FPT.AI Text-to-Speech REST API v5 chính thức (https://api.fpt.ai/hmi/tts/v5)."""

    ENDPOINT = "https://api.fpt.ai/hmi/tts/v5"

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

    @staticmethod
    def _map_speed(speed: float) -> str:
        # FPT.AI nhận chuỗi số nguyên từ -3 đến +3
        val = int(round((float(speed or 1.0) - 1.0) * 6))
        val = max(-3, min(3, val))
        return str(val)

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập FPT.AI API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            client, should_close = self._client_ctx()
            try:
                resp = client.post(
                    self.ENDPOINT,
                    headers={"api_key": api_key, "voice": "banmai", "speed": "0", "format": "mp3"},
                    content="Xin chào".encode("utf-8"),
                )
                resp.raise_for_status()
                data = resp.json()
            finally:
                if should_close:
                    client.close()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            ok = int(data.get("error", 1)) == 0
            return ConnectionCheckResult(
                ok=ok,
                status=ConnectionStatus.CONNECTED if ok else ConnectionStatus.ERROR,
                message=f"Kết nối FPT.AI TTS thành công ({latency} ms)." if ok else str(data.get("message", "Lỗi FPT.AI")),
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối FPT.AI TTS: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        configured = self.spec.default_options.get("voices")
        if isinstance(configured, list) and configured:
            return [VoiceInfo(id=str(v["id"]), name=str(v["name"]), language="vi-VN") for v in configured]
        return [
            VoiceInfo(id="banmai", name="Ban Mai (Nữ Miền Bắc)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="lannhi", name="Lan Nhi (Nữ Miền Nam)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="leminh", name="Lê Minh (Nam Miền Bắc)", language="vi-VN", gender="Nam"),
            VoiceInfo(id="myan", name="Mỹ An (Nữ Miền Trung)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="thuminh", name="Thu Minh (Nữ Miền Bắc)", language="vi-VN", gender="Nữ"),
            VoiceInfo(id="giahuy", name="Gia Huy (Nam Miền Trung)", language="vi-VN", gender="Nam"),
            VoiceInfo(id="linhsan", name="Linh San (Nữ Miền Nam)", language="vi-VN", gender="Nữ"),
        ]

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình FPT.AI API key.")
        body_text = text.strip()
        if len(body_text) < 3:
            body_text = body_text + "..."

        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                self.ENDPOINT,
                headers={
                    "api_key": api_key,
                    "voice": voice_id or "banmai",
                    "speed": self._map_speed(options.speed),
                    "format": "mp3",
                    "Cache-Control": "no-cache",
                },
                content=body_text.encode("utf-8"),
            )
            resp.raise_for_status()
            data = resp.json()
            if int(data.get("error", 1)) != 0:
                raise RuntimeError(f"FPT.AI báo lỗi: {data.get('message', data)}")

            async_url = str(data.get("async") or data.get("async_link") or "").strip()
            if not async_url:
                raise RuntimeError("FPT.AI không trả về liên kết tải âm thanh (async).")

            # Poll tối đa 8 lần đợi FPT.AI render xong tệp mp3
            for attempt in range(8):
                dl = client.get(async_url)
                if dl.status_code == 200 and dl.content:
                    return dl.content, ".mp3"
                if attempt < 7:
                    time.sleep(0.5)
            raise RuntimeError("Hết thời gian chờ tải tệp âm thanh từ FPT.AI.")
        finally:
            if should_close:
                client.close()
