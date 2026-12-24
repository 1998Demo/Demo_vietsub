from __future__ import annotations

import time
from typing import Any

import httpx

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    GlossaryEntry,
    ModelInfo,
    ProviderSpec,
    Segment,
    TranslateContext,
)
from providers.translate.base import TranslateProvider

_DEEPL_LANG_MAP = {
    "vi": "VI",
    "en": "EN-US",
    "zh": "ZH",
    "ja": "JA",
    "ko": "KO",
    "fr": "FR",
    "de": "DE",
    "es": "ES",
}


class DeepLTranslateProvider(TranslateProvider):
    """Adapter chính thức cho DeepL REST API v2 (tự nhận diện Free :fx vs Pro + đọc /v2/usage thật)."""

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

    def _base_url(self, api_key: str) -> str:
        return "https://api-free.deepl.com/v2" if api_key.endswith(":fx") else "https://api.deepl.com/v2"

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)), True

    def get_usage(self) -> dict[str, Any]:
        api_key = self._get_api_key()
        if not api_key:
            return {}
        client, owned = self._client_ctx()
        try:
            resp = client.get(
                f"{self._base_url(api_key)}/usage",
                headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
            )
            resp.raise_for_status()
            return dict(resp.json())
        finally:
            if owned:
                client.close()

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(False, ConnectionStatus.DISCONNECTED, "Chưa nhập DeepL API Key.")
        t0 = time.perf_counter()
        try:
            usage = self.get_usage()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            used = int(usage.get("character_count", 0))
            limit = int(usage.get("character_limit", 0))
            return ConnectionCheckResult(
                True,
                ConnectionStatus.CONNECTED,
                f"Kết nối DeepL API thành công ({used:,}/{limit:,} ký tự, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 403):
                return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"DeepL API Key không hợp lệ hoặc bị từ chối (HTTP {code}).")
            if code == 456:
                return ConnectionCheckResult(False, ConnectionStatus.ERROR, "DeepL đã hết hạn mức ký tự (HTTP 456).")
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Lỗi DeepL API (HTTP {code}).")
        except Exception as exc:
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Không thể kết nối DeepL API: {exc}")

    def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="deepl-quality-optimized", name="DeepL Quality Optimized", description="Ưu tiên độ tự nhiên và độ chính xác cao."),
            ModelInfo(id="deepl-latency-optimized", name="DeepL Latency Optimized", description="Ưu tiên tốc độ phản hồi nhanh."),
        ]

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        del glossary
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình DeepL API Key.")
        tgt = _DEEPL_LANG_MAP.get((context.target_lang or "vi").lower(), "VI")
        client, owned = self._client_ctx()
        try:
            payload: dict[str, Any] = {
                "text": [s.source_text for s in segments],
                "target_lang": tgt,
            }
            resp = client.post(
                f"{self._base_url(api_key)}/translate",
                headers={"Authorization": f"DeepL-Auth-Key {api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            items = resp.json().get("translations", [])
            return [str(it.get("text", "")).strip() for it in items]
        finally:
            if owned:
                client.close()
