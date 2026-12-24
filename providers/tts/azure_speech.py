from __future__ import annotations

import html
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


class AzureSpeechTTSProvider(TTSProvider):
    """Adapter chính thức cho Azure AI Speech Text-to-Speech (SSML REST API)."""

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

    def _get_region(self) -> str:
        if self.config is not None:
            reg = self.config.get("providers.azure_speech.region")
            if reg:
                return str(reg).strip()
        return str(self.spec.default_options.get("region") or "southeastasia")

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(False, ConnectionStatus.DISCONNECTED, "Chưa nhập Azure AI Speech API Key.")
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                True,
                ConnectionStatus.CONNECTED,
                f"Kết nối Azure AI Speech thành công ({len(voices)} giọng khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Lỗi Azure AI Speech (HTTP {exc.response.status_code}).")
        except Exception as exc:
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Không thể kết nối Azure AI Speech: {exc}")

    def list_voices(self) -> list[VoiceInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        region = self._get_region()
        client, owned = self._client_ctx()
        try:
            resp = client.get(
                f"https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list",
                headers={"Ocp-Apim-Subscription-Key": api_key},
            )
            resp.raise_for_status()
            rows = resp.json()
            out: list[VoiceInfo] = []
            for row in rows:
                loc = str(row.get("Locale", ""))
                if not loc.lower().startswith(("vi-", "en-", "zh-")):
                    continue
                out.append(
                    VoiceInfo(
                        id=str(row.get("ShortName", "")),
                        name=f"{row.get('LocalName') or row.get('DisplayName')} ({loc})",
                        language=loc,
                        gender=str(row.get("Gender", "không rõ")),
                        description=str(row.get("VoiceType", "Neural")),
                    )
                )
            return out
        finally:
            if owned:
                client.close()

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Azure AI Speech API Key.")
        region = self._get_region()
        rate_pct = int(round((max(0.5, min(2.0, options.speed)) - 1.0) * 100))
        pitch_st = round(max(-6.0, min(6.0, options.pitch)), 1)
        ssml = (
            f"<speak version='1.0' xml:lang='vi-VN'>"
            f"<voice name='{html.escape(voice_id or 'vi-VN-HoaiMyNeural')}'>"
            f"<prosody rate='{rate_pct:+d}%' pitch='{pitch_st:+.1f}st'>{html.escape(text)}</prosody>"
            f"</voice></speak>"
        )
        client, owned = self._client_ctx()
        try:
            resp = client.post(
                f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
                headers={
                    "Ocp-Apim-Subscription-Key": api_key,
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": "riff-48khz-16bit-mono-pcm",
                    "User-Agent": "Demo98VietSub",
                },
                content=ssml.encode("utf-8"),
            )
            resp.raise_for_status()
            return resp.content, ".wav"
        finally:
            if owned:
                client.close()
