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


class ElevenLabsTTSProvider(TTSProvider):
    """Adapter ElevenLabs REST API v1 chính thức.

    - Xác thực qua header 'xi-api-key' lấy từ Windows Credential Manager (keyring).
    - Không hardcode danh sách giọng hay model: lấy động từ GET /v1/voices và GET /v1/models.
    """

    BASE_URL = "https://api.elevenlabs.io/v1"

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
        self._cached_model_id: str | None = None

    def _get_api_key(self) -> str:
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        return (key or "").strip()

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
                message="Chưa nhập ElevenLabs API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối ElevenLabs thành công ({len(voices)} giọng khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = ConnectionStatus.EXPIRED if code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"ElevenLabs trả mã lỗi HTTP {code}. Vui lòng kiểm tra lại API key.",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối ElevenLabs: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.BASE_URL}/voices", headers={"xi-api-key": api_key})
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        voices: list[VoiceInfo] = []
        for item in data.get("voices", []):
            labels = item.get("labels") or {}
            voices.append(
                VoiceInfo(
                    id=str(item.get("voice_id", "")),
                    name=str(item.get("name", "")),
                    language=str(labels.get("language") or labels.get("accent") or "multilingual"),
                    gender=str(labels.get("gender") or "không rõ"),
                    description=str(item.get("description") or ""),
                    supports_clone=True,
                )
            )
        return voices

    def _resolve_model_id(self, api_key: str, options: SynthesisOptions) -> str:
        explicit = str(options.extra.get("model_id") or self.spec.default_options.get("model_id") or "").strip()
        if explicit:
            return explicit
        if self._cached_model_id:
            return self._cached_model_id

        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.BASE_URL}/models", headers={"xi-api-key": api_key})
            resp.raise_for_status()
            models = resp.json()
        finally:
            if should_close:
                client.close()

        if isinstance(models, list):
            # Ưu tiên model hỗ trợ TTS đa ngôn ngữ (có tiếng Việt)
            tts_models = [m for m in models if m.get("can_do_text_to_speech")]
            for m in tts_models:
                langs = [str(l.get("language_id", "")).lower() for l in (m.get("languages") or [])]
                if "vi" in langs:
                    self._cached_model_id = str(m["model_id"])
                    return self._cached_model_id
            if tts_models:
                self._cached_model_id = str(tts_models[0]["model_id"])
                return self._cached_model_id
        raise RuntimeError("Không tìm thấy model TTS nào từ ElevenLabs API (/v1/models).")

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình ElevenLabs API key.")
        vid = voice_id.strip()
        if not vid:
            avail = self.list_voices()
            if not avail:
                raise RuntimeError("Không có giọng ElevenLabs nào khả dụng.")
            vid = avail[0].id

        model_id = self._resolve_model_id(api_key, options)
        body = {
            "text": text,
            "model_id": model_id,
            "voice_settings": {
                "stability": float(options.extra.get("stability", 0.5)),
                "similarity_boost": float(options.extra.get("similarity_boost", 0.75)),
                "speed": max(0.7, min(1.2, float(options.speed or 1.0))),
            },
        }
        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                f"{self.BASE_URL}/text-to-speech/{vid}",
                headers={
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                    "Accept": "audio/mpeg",
                },
                json=body,
            )
            resp.raise_for_status()
            audio_bytes = resp.content
        finally:
            if should_close:
                client.close()

        if not audio_bytes:
            raise RuntimeError("ElevenLabs API không trả về dữ liệu âm thanh.")
        return audio_bytes, ".mp3"
