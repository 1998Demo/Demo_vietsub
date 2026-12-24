from __future__ import annotations

from providers.tts.local_server_base import LocalHybridTTSProvider


class VieNeuV3TTSProvider(LocalHybridTTSProvider):
    """Adapter VieNeu v3 — TTS tiếng Việt thế hệ mới (hỗ trợ VieNeu server/ONNX cục bộ + fallback offline)."""

    DEFAULT_BASE_URL = "http://127.0.0.1:8881/v1"
    DEFAULT_MODELS_REL = "models/vieneu_v3"
    DEFAULT_MODEL_NAME = "vieneu-v3"
    SUPPORTS_CLONE = True
    DISPLAY_LABEL = "VieNeu v3"
