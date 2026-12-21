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


class OpenAICompatibleTranslateProvider(TranslateProvider):
    """Lớp nền dùng chung cho các API chuẩn OpenAI (/models và /chat/completions).

    Mỗi nhà cung cấp kế thừa chỉ cần khai báo BASE_URL chính thức, header bổ sung (nếu có),
    và bộ lọc model (nếu cần). Không hardcode danh sách model.
    """

    BASE_URL: str = "https://api.openai.com/v1"
    SUPPORTS_JSON_OBJECT_MODE: bool = True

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

    @property
    def base_url(self) -> str:
        raw = str(self.spec.default_options.get("base_url") or self.BASE_URL)
        return raw.rstrip("/")

    def _get_api_key(self) -> str:
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        return (key or "").strip()

    def _extra_headers(self) -> dict[str, str]:
        return {}

    def _headers(self, api_key: str) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        h.update(self._extra_headers())
        return h

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=90.0), True

    def _filter_model_id(self, model_id: str) -> bool:
        return bool(model_id)

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message=f"Chưa nhập API key cho {self.spec.name}. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối {self.spec.name} thành công ({len(models)} model khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = ConnectionStatus.EXPIRED if code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"{self.spec.name} trả mã lỗi HTTP {code}. Vui lòng kiểm tra lại API key.",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối {self.spec.name}: {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.base_url}/models", headers=self._headers(api_key))
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        raw_list = data.get("data", []) if isinstance(data, dict) else []
        models: list[ModelInfo] = []
        for item in raw_list:
            mid = str(item.get("id", "")).strip()
            if not self._filter_model_id(mid):
                continue
            name = str(item.get("name") or mid)
            desc = str(item.get("description") or "")
            models.append(ModelInfo(id=mid, name=name if name == mid else f"{name} ({mid})", description=desc))
        models.sort(key=lambda m: m.id)
        return models

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError(f"Chưa cấu hình API key cho {self.spec.name}.")
        model_id = context.model.strip()
        if not model_id:
            avail = self.list_models()
            if not avail:
                raise RuntimeError(f"Không tìm thấy model khả dụng từ {self.spec.name}.")
            model_id = avail[0].id

        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        body: dict[str, Any] = {
            "model": model_id,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.SUPPORTS_JSON_OBJECT_MODE:
            body["response_format"] = {"type": "json_object"}

        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(api_key),
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError(f"{self.spec.name} không trả về nội dung dịch.")
        content = str(choices[0].get("message", {}).get("content", ""))
        return parse_translations_json(content)
