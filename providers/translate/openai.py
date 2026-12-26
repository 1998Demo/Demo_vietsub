from __future__ import annotations

from core.models import ModelInfo
from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class OpenAITranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter OpenAI API chính thức (https://api.openai.com/v1) với Structured Outputs & 6 nhóm model thực tế."""

    BASE_URL = "https://api.openai.com/v1"
    SUPPORTS_STRUCTURED_OUTPUTS = True

    def _filter_model_id(self, model_id: str) -> bool:
        low = model_id.lower()
        blocked = (
            "embedding",
            "whisper",
            "tts",
            "dall-e",
            "moderation",
            "audio",
            "realtime",
            "transcribe",
            "image",
            "sora",
            "babbage",
            "davinci",
        )
        return bool(model_id) and not any(b in low for b in blocked)

    def list_all_account_models_raw(self) -> list[str]:
        """Trả về toàn bộ danh sách model ID thật mà tài khoản OpenAI hiện tại được phép truy cập."""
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
        return sorted({str(it.get("id", "")).strip() for it in raw_list if str(it.get("id", "")).strip()})

    def list_models_by_role(self) -> dict[str, list[ModelInfo]]:
        """Phân loại model thật từ tài khoản OpenAI vào đúng 6 nhóm nhiệm vụ (không khai báo model giả)."""
        all_ids = self.list_all_account_models_raw()
        chat_ids = [m for m in all_ids if self._filter_model_id(m)]
        preferred_chat = (
            "gpt-4.1",
            "gpt-4o",
            "gpt-5.4",
            "gpt-5.2",
            "gpt-5.1",
            "gpt-4.1-mini",
            "gpt-4o-mini",
            "gpt-5.4-mini",
            "gpt-5-mini",
        )
        pref_rank = {m: i for i, m in enumerate(preferred_chat)}
        chat_ids.sort(key=lambda m: (0 if m in pref_rank else 1, pref_rank.get(m, 999), m))
        vision_ids = [m for m in chat_ids if any(m.lower().startswith(p) for p in ("gpt-4.1", "gpt-4o", "gpt-5"))]
        stt_ids = [m for m in all_ids if any(k in m.lower() for k in ("transcribe", "whisper")) and "realtime" not in m.lower()]
        tts_ids = [m for m in all_ids if any(k in m.lower() for k in ("tts",))]

        def _wrap(ids: list[str]) -> list[ModelInfo]:
            return [ModelInfo(id=m, name=m) for m in ids]

        return {
            "translation": _wrap(chat_ids),
            "context": _wrap(chat_ids),
            "review": _wrap(chat_ids),
            "vision": _wrap(vision_ids or chat_ids),
            "stt": _wrap(stt_ids),
            "tts": _wrap(tts_ids),
        }
