from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class DeepSeekTranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter DeepSeek API chính thức (https://api.deepseek.com)."""

    BASE_URL = "https://api.deepseek.com"
