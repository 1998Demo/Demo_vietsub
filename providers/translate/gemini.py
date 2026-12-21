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


class GeminiTranslateProvider(TranslateProvider):
    """Adapter Google Gemini API chính thức (REST v1beta).

    - Lấy API key từ Windows Credential Manager (keyring).
    - Không hardcode tên model: gọi GET /v1beta/models để lấy danh sách model hỗ trợ generateContent.
    - Dùng Structured Outputs (responseMimeType + responseSchema) để đảm bảo trả về JSON chuẩn.
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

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
        return httpx.Client(timeout=60.0), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa nhập Gemini API key. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Gemini API thành công ({len(models)} model khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = ConnectionStatus.EXPIRED if code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"Gemini API trả mã lỗi HTTP {code}. Vui lòng kiểm tra lại API key.",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Gemini API: {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(
                f"{self.BASE_URL}/models",
                headers={"x-goog-api-key": api_key},
                params={"pageSize": 100},
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        models: list[ModelInfo] = []
        for item in data.get("models", []):
            methods = item.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            raw_name = str(item.get("name", ""))
            model_id = raw_name.removeprefix("models/")
            display_name = str(item.get("displayName") or model_id)
            desc = str(item.get("description") or "")
            models.append(ModelInfo(id=model_id, name=f"{display_name} ({model_id})", description=desc))
        return models

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Gemini API key.")
        model_id = context.model.strip()
        if not model_id:
            avail = self.list_models()
            if not avail:
                raise RuntimeError("Không tìm thấy model Gemini nào khả dụng từ API.")
            model_id = avail[0].id

        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        body = {
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "translations": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                        }
                    },
                    "required": ["translations"],
                },
            },
        }

        client, should_close = self._client_ctx()
        try:
            resp = client.post(
                f"{self.BASE_URL}/models/{model_id}:generateContent",
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError("Gemini API không trả về nội dung dịch.")
        parts = candidates[0].get("content", {}).get("parts", [])
        raw_text = "".join(str(p.get("text", "")) for p in parts)
        return parse_translations_json(raw_text)
