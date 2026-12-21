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


class MiniMaxTTSProvider(TTSProvider):
    """Adapter MiniMax Speech REST API chính thức (https://api.minimax.io/v1/t2a_v2).

    - Không hardcode tên model: đọc từ cấu hình default_options.model (hoặc options.extra['model']).
    - Giải mã chuỗi hex trong data.audio thành tệp MP3.
    """

    BASE_URL = "https://api.minimax.io/v1"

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

    def _headers(self, api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=60.0), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập MiniMax API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối MiniMax thành công ({len(voices)} giọng khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối MiniMax API: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        api_key = self._get_api_key()
        if api_key:
            client, should_close = self._client_ctx()
            try:
                resp = client.post(
                    f"{self.BASE_URL}/get_voice",
                    headers=self._headers(api_key),
                    json={"voice_type": "all"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    voices: list[VoiceInfo] = []
                    for group_key in ("system_voice", "voice_cloning", "voice_generation"):
                        for item in data.get(group_key) or []:
                            vid = str(item.get("voice_id", "")).strip()
                            if vid:
                                voices.append(
                                    VoiceInfo(
                                        id=vid,
                                        name=str(item.get("voice_name") or vid),
                                        language="multilingual",
                                        supports_clone=True,
                                    )
                                )
                    if voices:
                        return voices
            finally:
                if should_close:
                    client.close()

        configured = self.spec.default_options.get("voices")
        if isinstance(configured, list):
            return [VoiceInfo(id=str(v["id"]), name=str(v["name"]), language="multilingual") for v in configured]
        return []

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình MiniMax API key.")
        model_id = str(options.extra.get("model") or self.spec.default_options.get("model") or "").strip()
        if not model_id:
            raise RuntimeError("Chưa cấu hình 'model' cho MiniMax trong config/providers.json (default_options.model).")

        body = {
            "model": model_id,
            "text": text.strip(),
            "stream": False,
            "output_format": "hex",
            "voice_setting": {
                "voice_id": voice_id,
                "speed": max(0.5, min(2.0, float(options.speed or 1.0))),
                "vol": 1.0,
                "pitch": int(round(max(-12, min(12, float(options.pitch or 0.0))))),
            },
            "audio_setting": {
                "sample_rate": 32000,
                "bitrate": 128000,
                "format": "mp3",
                "channel": 1,
            },
        }
        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                f"{self.BASE_URL}/t2a_v2",
                headers=self._headers(api_key),
                json=body,
            )
            resp.raise_for_status()
            payload = resp.json()
        finally:
            if should_close:
                client.close()

        base_resp = payload.get("base_resp") or {}
        if int(base_resp.get("status_code", 0)) != 0:
            raise RuntimeError(f"MiniMax báo lỗi: {base_resp.get('status_msg', payload)}")
        hex_audio = str((payload.get("data") or {}).get("audio") or "").strip()
        if not hex_audio:
            raise RuntimeError("MiniMax không trả về dữ liệu âm thanh hex.")
        return bytes.fromhex(hex_audio), ".mp3"
