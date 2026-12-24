from __future__ import annotations

from providers.tts.local_server_base import LocalHybridTTSProvider


class ZeroTTSProvider(LocalHybridTTSProvider):
    """Adapter ZeroTTS — Zero-shot voice cloning qua local server (XTTS/F5-TTS/ZeroTTS) + ONNX fallback."""

    DEFAULT_BASE_URL = "http://127.0.0.1:8883/v1"
    DEFAULT_MODELS_REL = "models/zerotts"
    DEFAULT_MODEL_NAME = "zerotts"
    SUPPORTS_CLONE = True
    DISPLAY_LABEL = "ZeroTTS"
