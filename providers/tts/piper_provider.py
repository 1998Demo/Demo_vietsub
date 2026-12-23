from __future__ import annotations

import io
import re
import time
import unicodedata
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


_VI_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _vi_read_under_1000(n: int, full_hundred: bool = False) -> str:
    h, rem = divmod(n, 100)
    t, u = divmod(rem, 10)
    parts: list[str] = []
    if h > 0 or full_hundred:
        parts.append(f"{_VI_DIGITS[h]} trăm")
        if t == 0 and u > 0:
            parts.append("lẻ")
    if t > 1:
        parts.append(f"{_VI_DIGITS[t]} mươi")
        if u == 1:
            parts.append("mốt")
        elif u == 4:
            parts.append("tư")
        elif u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_VI_DIGITS[u])
    elif t == 1:
        parts.append("mười")
        if u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_VI_DIGITS[u])
    elif u > 0:
        parts.append(_VI_DIGITS[u])
    return " ".join(parts)


def _vi_number_to_words(num_str: str) -> str:
    try:
        n = int(num_str)
    except ValueError:
        return num_str
    if n == 0:
        return "không"
    if n < 0:
        return "âm " + _vi_number_to_words(str(-n))
    if n >= 1_000_000_000_000:
        return " ".join(_VI_DIGITS[int(ch)] for ch in num_str if ch.isdigit())

    units = [(1_000_000_000, "tỷ"), (1_000_000, "triệu"), (1_000, "nghìn"), (1, "")]
    parts: list[str] = []
    started = False
    for div, label in units:
        chunk, n = divmod(n, div)
        if chunk > 0:
            words = _vi_read_under_1000(chunk, full_hundred=started and chunk < 100)
            parts.append(f"{words} {label}".strip())
            started = True
    return " ".join(parts)


_VI_VOWELS_RE = re.compile(r"[aăâeêioôơuưyàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.IGNORECASE)
_ABBR_MAP = {
    "OK": "ô kê",
    "AI": "ây ai",
    "VIP": "víp",
    "CEO": "xi i ô",
    "MC": "em xi",
    "TV": "ti vi",
    "SRT": "ét a ti",
    "VS": "với",
}


def normalize_vietnamese_for_tts(text: str) -> str:
    """Chuẩn hóa văn bản tiếng Việt trước khi đưa vào Piper/espeak-ng để tránh đọc sai số, chữ hoa, ký hiệu."""
    t = unicodedata.normalize("NFC", text or "")
    # Bỏ ký tự CJK/dấu ngoặc đặc biệt còn sót
    t = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", " ", t)
    # Chuẩn hóa dấu câu thông minh
    t = t.replace("…", ". ").replace("...", ". ")
    t = t.replace("—", ", ").replace("–", ", ").replace("\n", ", ")
    t = re.sub(r'["""\'\'«»\(\)\[\]\{\}\*_#<>|~`]', " ", t)
    t = t.replace("&", " và ").replace("+", " cộng ")

    # Số phần trăm và đơn vị (kể cả số thập phân như 3.5km, 100%)
    t = re.sub(r"(\d+)[,.](\d+)\s*%", lambda m: f"{_vi_number_to_words(m.group(1))} phẩy {_vi_number_to_words(m.group(2))} phần trăm", t)
    t = re.sub(r"(\d+)\s*%", lambda m: f"{_vi_number_to_words(m.group(1))} phần trăm", t)
    t = re.sub(r"(\d+)[,.](\d+)\s*km\b", lambda m: f"{_vi_number_to_words(m.group(1))} phẩy {_vi_number_to_words(m.group(2))} ki lô mét", t, flags=re.IGNORECASE)
    t = re.sub(r"(\d+)[,.](\d+)\s*kg\b", lambda m: f"{_vi_number_to_words(m.group(1))} phẩy {_vi_number_to_words(m.group(2))} ki lô gam", t, flags=re.IGNORECASE)
    t = re.sub(r"(\d+)[,.](\d+)\s*cm\b", lambda m: f"{_vi_number_to_words(m.group(1))} phẩy {_vi_number_to_words(m.group(2))} xen ti mét", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+)\s*km\b", lambda m: f"{_vi_number_to_words(m.group(1))} ki lô mét", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+)\s*kg\b", lambda m: f"{_vi_number_to_words(m.group(1))} ki lô gam", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+)\s*cm\b", lambda m: f"{_vi_number_to_words(m.group(1))} xen ti mét", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+)\s*h\b", lambda m: f"{_vi_number_to_words(m.group(1))} giờ", t, flags=re.IGNORECASE)
    t = re.sub(r"(\d+)[,.](\d+)", lambda m: f"{_vi_number_to_words(m.group(1))} phẩy {_vi_number_to_words(m.group(2))}", t)

    # Số nguyên thông thường
    t = re.sub(r"\b\d+\b", lambda m: _vi_number_to_words(m.group(0)), t)

    # Từ viết tắt & chuyển từ VIẾT HOA TOÀN BỘ sang chữ thường (tránh espeak đánh vần từng chữ cái)
    def _fix_word(m: re.Match[str]) -> str:
        w = m.group(0)
        up = w.upper()
        if up in _ABBR_MAP and w.isupper():
            return _ABBR_MAP[up]
        if len(w) >= 2 and w.isupper() and _VI_VOWELS_RE.search(w):
            return w.lower()
        return w

    t = re.sub(r"\b[^\W\d_]{2,}\b", _fix_word, t, flags=re.UNICODE)
    t = re.sub(r"\s*([,\.!?;:])\s*", r"\1 ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t or text.strip()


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
        clean_text = normalize_vietnamese_for_tts(text)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            if hasattr(voice, "synthesize_wav"):
                if syn_cfg is not None:
                    voice.synthesize_wav(clean_text, wf, syn_config=syn_cfg)
                else:
                    voice.synthesize_wav(clean_text, wf)
            else:
                voice.synthesize(clean_text, wf, length_scale=length_scale)
        return buf.getvalue(), ".wav"
