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
from providers.tts.base import TTSProvider


def _import_piper_voice() -> tuple[Any, Any]:
    try:
        from piper_tts import PiperVoice, SynthesisConfig  # type: ignore

        return PiperVoice, SynthesisConfig
    except Exception:
        from piper import PiperVoice, SynthesisConfig  # type: ignore

        return PiperVoice, SynthesisConfig


class PiperTTSProvider(TTSProvider):
    """Adapter Piper TTS cục bộ (ONNX siêu nhẹ, hỗ trợ CPU & GPU qua GPUManager).

    - Quét động các tệp *.onnx trong thư mục models/piper/ (không hardcode danh sách giọng).
    - Nếu chưa có tệp model .onnx, báo rõ đường dẫn thư mục để người dùng đặt model vào.
    """

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
        models_dir: Path | None = None,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config
        if models_dir is not None:
            self._models_dir = Path(models_dir)
        else:
            root = config.root_dir if config is not None else Path(__file__).resolve().parent.parent.parent
            rel = str(spec.default_options.get("models_dir", "models/piper"))
            self._models_dir = Path(rel) if Path(rel).is_absolute() else root / rel

    @property
    def models_dir(self) -> Path:
        return self._models_dir

    def _scan_onnx_files(self) -> list[Path]:
        if not self._models_dir.exists():
            return []
        return sorted(self._models_dir.rglob("*.onnx"))

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            _import_piper_voice()
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Chưa cài gói piper-tts trong môi trường Python: {exc}",
            )

        models = self._scan_onnx_files()
        latency = round((time.perf_counter() - t0) * 1000, 1)
        if not models:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message=(
                    f"Piper TTS đã cài nhưng chưa có model giọng .onnx nào trong '{self._models_dir}'. "
                    "Hãy chép cặp tệp .onnx và .onnx.json vào thư mục này."
                ),
                latency_ms=latency,
            )
        return ConnectionCheckResult(
            ok=True,
            status=ConnectionStatus.CONNECTED,
            message=f"Piper TTS sẵn sàng ({len(models)} model .onnx tại {self._models_dir}).",
            latency_ms=latency,
        )

    def list_voices(self) -> list[VoiceInfo]:
        voices: list[VoiceInfo] = []
        for onnx_path in self._scan_onnx_files():
            stem = onnx_path.stem
            lang = stem.split("-")[0].replace("_", "-") if "-" in stem else "local"
            voices.append(
                VoiceInfo(
                    id=str(onnx_path),
                    name=f"{stem} (Piper ONNX)",
                    language=lang,
                    gender="Local",
                    description=str(onnx_path),
                    supports_clone=False,
                )
            )
        return voices

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        PiperVoice, SynthesisConfig = _import_piper_voice()
        model_path = Path(voice_id)
        if not model_path.is_file():
            avail = self._scan_onnx_files()
            if not avail:
                raise FileNotFoundError(
                    f"Chưa có model Piper .onnx trong '{self._models_dir}'. "
                    "Vui lòng tải model giọng Piper (.onnx + .onnx.json) đặt vào thư mục này."
                )
            model_path = avail[0]

        def _load(device: str) -> Any:
            use_cuda = device == "gpu"
            try:
                return PiperVoice.load(str(model_path), use_cuda=use_cuda)
            except TypeError:
                return PiperVoice.load(str(model_path))

        if self.gpu_manager is not None:
            force_cpu = options.compute_mode == "cpu"
            voice = self.gpu_manager.acquire(f"piper:{model_path.stem}", loader=_load, force_cpu=force_cpu)
        else:
            voice = _load("cpu")

        speed = max(0.5, min(2.0, float(options.speed or 1.0)))
        length_scale = 1.0 / speed
        syn_cfg = SynthesisConfig(length_scale=length_scale) if SynthesisConfig is not None else None

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            if hasattr(voice, "synthesize_wav"):
                if syn_cfg is not None:
                    voice.synthesize_wav(text, wf, syn_config=syn_cfg)
                else:
                    voice.synthesize_wav(text, wf)
            else:
                voice.synthesize(text, wf, length_scale=length_scale)
        return buf.getvalue(), ".wav"
