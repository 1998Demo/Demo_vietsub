from __future__ import annotations

import io
import time
import wave
from pathlib import Path
from typing import Any

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    ProviderSpec,
    SynthesisOptions,
    VoiceInfo,
)
from providers.tts.local_server_base import LocalHybridTTSProvider


class KokoroTTSProvider(LocalHybridTTSProvider):
    """Adapter Kokoro TTS cục bộ (ưu tiên kokoro-onnx -> Kokoro-FastAPI server -> ONNX/Edge fallback)."""

    DEFAULT_BASE_URL = "http://127.0.0.1:8880/v1"
    DEFAULT_MODELS_REL = "models/kokoro"
    DEFAULT_MODEL_NAME = "kokoro"
    SUPPORTS_CLONE = False
    DISPLAY_LABEL = "Kokoro TTS"

    def _find_kokoro_onnx(self) -> tuple[Path, Path] | None:
        if not self._models_dir.exists():
            return None
        onnx_files = sorted(self._models_dir.rglob("*.onnx"))
        voice_files = sorted(
            list(self._models_dir.rglob("voices*.bin"))
            + list(self._models_dir.rglob("voices*.json"))
        )
        if onnx_files and voice_files:
            return onnx_files[0], voice_files[0]
        return None

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        pair = self._find_kokoro_onnx()
        if pair is not None:
            try:
                from kokoro_onnx import Kokoro  # type: ignore

                _ = Kokoro
                latency = round((time.perf_counter() - t0) * 1000, 1)
                return ConnectionCheckResult(
                    ok=True,
                    status=ConnectionStatus.CONNECTED,
                    message=f"Kokoro ONNX sẵn sàng ({pair[0].name}, {latency} ms).",
                    latency_ms=latency,
                )
            except Exception:
                pass
        return super().check_connection()

    def list_voices(self) -> list[VoiceInfo]:
        pair = self._find_kokoro_onnx()
        if pair is not None:
            try:
                from kokoro_onnx import Kokoro  # type: ignore

                kokoro = Kokoro(str(pair[0]), str(pair[1]))
                raw_voices = list(kokoro.get_voices())
                if raw_voices:
                    return [
                        VoiceInfo(
                            id=str(v),
                            name=f"Kokoro — {v}",
                            language="en-US" if str(v).startswith(("af_", "am_")) else "multilingual",
                            gender="Nữ" if "_f" in str(v) or str(v).startswith(("af_", "bf_", "jf_", "zf_")) else "Nam",
                            supports_clone=False,
                        )
                        for v in raw_voices
                    ]
            except Exception:
                pass
        return super().list_voices()

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        pair = self._find_kokoro_onnx()
        if pair is not None:
            try:
                import numpy as np
                from kokoro_onnx import Kokoro  # type: ignore

                kokoro = Kokoro(str(pair[0]), str(pair[1]))
                vid = voice_id.strip() or (kokoro.get_voices()[0] if kokoro.get_voices() else "af_sarah")
                samples, sr = kokoro.create(text, voice=vid, speed=float(options.speed or 1.0))
                pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(int(sr))
                    wf.writeframes(pcm.tobytes())
                return buf.getvalue(), "wav"
            except Exception:
                pass
        return super().synthesize(text, voice_id, options)
