from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class GrokTranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter xAI Grok API chính thức (https://api.x.ai/v1)."""

    BASE_URL = "https://api.x.ai/v1"
