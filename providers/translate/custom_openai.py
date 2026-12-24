from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class CustomOpenAITranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter cho API tùy chỉnh chuẩn OpenAI-Compatible hoặc máy chủ llama.cpp cục bộ."""

    BASE_URL = "http://127.0.0.1:8080/v1"

    @property
    def base_url(self) -> str:
        if self.config is not None:
            custom = self.config.get(f"providers.{self.provider_id}.base_url")
            if custom:
                return str(custom).strip().rstrip("/")
        return super().base_url

    def _get_api_key(self) -> str:
        key = super()._get_api_key()
        if not key and self.spec.auth_type == "local":
            return "local-no-key"
        return key
