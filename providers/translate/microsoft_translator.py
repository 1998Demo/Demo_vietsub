from __future__ import annotations

import time
import uuid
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


class MicrosoftTranslatorProvider(TranslateProvider):
    """Adapter chính thức cho Microsoft / Azure AI Translator Text API v3.0."""

    ENDPOINT = "https://api.cognitive.microsofttranslator.com"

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
            reg = self.config.get("providers.microsoft_translator.region")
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
            return ConnectionCheckResult(False, ConnectionStatus.DISCONNECTED, "Chưa nhập Microsoft Translator API Key.")
        t0 = time.perf_counter()
        client, owned = self._client_ctx()
        try:
            resp = client.post(
                f"{self.ENDPOINT}/translate",
                params={"api-version": "3.0", "to": "vi"},
                headers={
                    "Ocp-Apim-Subscription-Key": api_key,
                    "Ocp-Apim-Subscription-Region": self._get_region(),
                    "Content-Type": "application/json",
                    "X-ClientTraceId": str(uuid.uuid4()),
                },
                json=[{"text": "Hello"}],
            )
            resp.raise_for_status()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(True, ConnectionStatus.CONNECTED, f"Kết nối Microsoft Translator thành công ({latency} ms).", latency_ms=latency)
        except httpx.HTTPStatusError as exc:
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Lỗi Microsoft Translator (HTTP {exc.response.status_code}).")
        except Exception as exc:
            return ConnectionCheckResult(False, ConnectionStatus.ERROR, f"Không thể kết nối Microsoft Translator: {exc}")
        finally:
            if owned:
                client.close()

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id="azure-translator-v3", name="Azure Translator Text v3.0", description="Dịch thuật đa ngôn ngữ chính thức của Microsoft.")]

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        del glossary
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Microsoft Translator API Key.")
        tgt = (context.target_lang or "vi").lower()
        client, owned = self._client_ctx()
        try:
            resp = client.post(
                f"{self.ENDPOINT}/translate",
                params={"api-version": "3.0", "to": tgt},
                headers={
                    "Ocp-Apim-Subscription-Key": api_key,
                    "Ocp-Apim-Subscription-Region": self._get_region(),
                    "Content-Type": "application/json",
                    "X-ClientTraceId": str(uuid.uuid4()),
                },
                json=[{"text": s.source_text} for s in segments],
            )
            resp.raise_for_status()
            data = resp.json()
            out: list[str] = []
            for item in data:
                trs = item.get("translations") or []
                out.append(str(trs[0].get("text", "")).strip() if trs else "")
            return out
        finally:
            if owned:
                client.close()
