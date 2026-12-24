from __future__ import annotations

from providers.tts.local_server_base import LocalHybridTTSProvider


class VITSViTTSProvider(LocalHybridTTSProvider):
    """Adapter VITS Tiếng Việt chạy cục bộ (ONNX VITS / Piper models tại models/vits_vi hoặc models/piper)."""

    DEFAULT_BASE_URL = ""
    DEFAULT_MODELS_REL = "models/vits_vi"
    DEFAULT_MODEL_NAME = "vits-vi"
    SUPPORTS_CLONE = False
    DISPLAY_LABEL = "VITS Việt Offline"
