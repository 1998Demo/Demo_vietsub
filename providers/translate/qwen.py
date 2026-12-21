from __future__ import annotations

from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


class QwenTranslateProvider(OpenAICompatibleTranslateProvider):
    """Adapter Alibaba Qwen (DashScope OpenAI-compatible mode).

    Mặc định dùng endpoint quốc tế Singapore; có thể đổi base_url trong config/providers.json.
    """

    BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
