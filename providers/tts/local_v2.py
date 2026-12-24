from __future__ import annotations

from providers.tts.local_server_base import LocalHybridTTSProvider


class LocalV2TTSProvider(LocalHybridTTSProvider):
    """Adapter TTS Cục bộ V2 — hỗ trợ thư mục model ONNX tùy chỉnh, Local TTS Server & Voice Cloning."""

    DEFAULT_BASE_URL = "http://127.0.0.1:8880/v1"
    DEFAULT_MODELS_REL = "models/local_v2"
    DEFAULT_MODEL_NAME = "local-v2"
    SUPPORTS_CLONE = True
    DISPLAY_LABEL = "Local V2 TTS"
