from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class OpenAITranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter OpenAI API chính thức (https://api.openai.com/v1)."""

    BASE_URL = "https://api.openai.com/v1"

    def _filter_model_id(self, model_id: str) -> bool:
        low = model_id.lower()
        blocked = ("embedding", "whisper", "tts", "dall-e", "moderation", "audio", "realtime", "transcribe", "image")
        return bool(model_id) and not any(b in low for b in blocked)
