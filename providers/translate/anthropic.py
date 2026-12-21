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
from providers.translate.prompt_utils import (
    build_translation_system_prompt,
    build_translation_user_prompt,
    parse_translations_json,
)


class AnthropicTranslateProvider(TranslateProvider):
    """Adapter Anthropic Claude REST API chính thức (/v1/models & /v1/messages)."""

    BASE_URL = "https://api.anthropic.com/v1"
    ANTHROPIC_VERSION = "2023-06-01"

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
            "x-api-key": api_key,
            "anthropic-version": self.ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=90.0), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập Anthropic API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Anthropic thành công ({len(models)} model khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = ConnectionStatus.EXPIRED if code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"Anthropic API trả mã lỗi HTTP {code}. Vui lòng kiểm tra lại API key.",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Anthropic API: {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.BASE_URL}/models", headers=self._headers(api_key))
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        models: list[ModelInfo] = []
        for item in data.get("data", []):
            mid = str(item.get("id", "")).strip()
            if not mid:
                continue
            display = str(item.get("display_name") or mid)
            models.append(ModelInfo(id=mid, name=f"{display} ({mid})" if display != mid else mid))
        return models

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Anthropic API key.")
        model_id = context.model.strip()
        if not model_id:
            avail = self.list_models()
            if not avail:
                raise RuntimeError("Không tìm thấy model Claude nào khả dụng từ API.")
            model_id = avail[0].id

        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        body = {
            "model": model_id,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": sys_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        client, should_close = self._client_ctx()
        try:
            resp = client.post(f"{self.BASE_URL}/messages", headers=self._headers(api_key), json=body)
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        blocks = data.get("content", [])
        raw_text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
        return parse_translations_json(raw_text)
