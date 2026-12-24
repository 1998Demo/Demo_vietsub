from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class GroqTranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter chính thức cho Groq API (OpenAI-compatible, tốc độ phản hồi cực nhanh)."""

    BASE_URL = "https://api.groq.com/openai/v1"

    def _filter_model_id(self, model_id: str) -> bool:
        low = model_id.lower()
        return bool(model_id) and "whisper" not in low and "guard" not in low
