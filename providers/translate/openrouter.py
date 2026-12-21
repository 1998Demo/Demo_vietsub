from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class OpenRouterTranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter OpenRouter API chính thức (https://openrouter.ai/api/v1)."""

    BASE_URL = "https://openrouter.ai/api/v1"
    SUPPORTS_JSON_OBJECT_MODE = False  # Không phải mọi model trên OpenRouter đều hỗ trợ response_format json_object

    def _extra_headers(self) -> dict[str, str]:
        return {
            "HTTP-Referer": "https://github.com/1998Demo/Demo_vietsub",
            "X-Title": "Hikari Studio",
        }
