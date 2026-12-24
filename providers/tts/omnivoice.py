from __future__ import annotations

from providers.tts.local_server_base import LocalHybridTTSProvider


class OmniVoiceTTSProvider(LocalHybridTTSProvider):
    """Adapter OmniVoice — TTS đa giọng & clone giọng (hỗ trợ local server + ONNX/Edge fallback)."""

    DEFAULT_BASE_URL = "http://127.0.0.1:8882/v1"
    DEFAULT_MODELS_REL = "models/omnivoice"
    DEFAULT_MODEL_NAME = "omnivoice"
    SUPPORTS_CLONE = True
    DISPLAY_LABEL = "OmniVoice"
