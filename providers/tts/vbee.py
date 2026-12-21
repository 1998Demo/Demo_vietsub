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


class VbeeTTSProvider(TTSProvider):
    """Adapter Vbee AI Voice REST API v1 chính thức (Bearer JWT Token + App-ID).

    Hỗ trợ nhập API key theo định dạng 'APP_ID|JWT_TOKEN' (hoặc đặt app_id trong config/providers.json).
    """

    BASE_URL = "https://vbee.vn/api/public/v1"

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

    def _get_credentials(self) -> tuple[str, str]:
        raw = (self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None) or ""
        raw = raw.strip()
        if "|" in raw:
            app_id, token = raw.split("|", 1)
            return app_id.strip(), token.strip()
        app_id = str(self.spec.default_options.get("app_id", "")).strip()
        return app_id, raw

    def _headers(self, app_id: str, token: str) -> dict[str, str]:
        h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if app_id:
            h["App-ID"] = app_id
        return h

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=45.0), True

    def check_connection(self) -> ConnectionCheckResult:
        app_id, token = self._get_credentials()
        if not token:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập Vbee API key (định dạng APP_ID|JWT_TOKEN) trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Vbee thành công ({len(voices)} giọng khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Vbee API: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        app_id, token = self._get_credentials()
        if not token:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(
                f"{self.BASE_URL}/voices",
                headers=self._headers(app_id, token),
                params={"limit": 100},
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        items = (data.get("result") or {}).get("voices", []) if isinstance(data, dict) else []
        voices: list[VoiceInfo] = []
        for item in items:
            code = str(item.get("code", "")).strip()
            if not code:
                continue
            voices.append(
                VoiceInfo(
                    id=code,
                    name=str(item.get("name") or code),
                    language=str(item.get("language_code") or "vi-VN"),
                    gender=str(item.get("gender") or "không rõ"),
                    supports_clone=True,
                )
            )
        return voices

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        app_id, token = self._get_credentials()
        if not token:
            raise RuntimeError("Chưa cấu hình Vbee API key (APP_ID|JWT_TOKEN).")
        body = {
            "app_id": app_id,
            "response_type": "indirect",
            "input_text": text.strip(),
            "voice_code": voice_id,
            "audio_type": "mp3",
            "speed_rate": max(0.5, min(2.0, float(options.speed or 1.0))),
        }
        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                f"{self.BASE_URL}/tts",
                headers=self._headers(app_id, token),
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            result = data.get("result") or {}
            audio_link = str(result.get("audio_link") or "").strip()
            request_id = str(result.get("request_id") or "").strip()
            if not audio_link and request_id:
                for _ in range(10):
                    st = client.get(f"{self.BASE_URL}/tts/{request_id}", headers=self._headers(app_id, token))
                    st.raise_for_status()
                    st_res = (st.json() or {}).get("result") or {}
                    audio_link = str(st_res.get("audio_link") or "").strip()
                    if audio_link:
                        break
                    time.sleep(0.5)
            if not audio_link:
                raise RuntimeError("Vbee API không trả về đường dẫn tệp âm thanh.")
            dl = client.get(audio_link)
            dl.raise_for_status()
            return dl.content, ".mp3"
        finally:
            if should_close:
                client.close()
