from __future__ import annotations

import importlib.util
import json
import re
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.task_queue import TaskCancelledError, TaskControl

# 10 phong cách dịch phim chuyên biệt
TRANSLATION_STYLES: list[tuple[str, str]] = [
    ("natural", "Dịch tự nhiên"),
    ("literal", "Dịch sát nghĩa"),
    ("cinema", "Dịch phim điện ảnh"),
    ("historical", "Dịch phim cổ trang"),
    ("romance", "Dịch phim tình cảm"),
    ("action", "Dịch phim hành động"),
    ("narration", "Dịch thuyết minh"),
    ("review", "Dịch review phim"),
    ("tiktok", "Dịch video TikTok"),
    ("dubbing", "Dịch tối ưu lồng tiếng"),
]

# Các cặp ngôn ngữ đã xác minh tồn tại thật trên Helsinki-NLP MarianMT
VERIFIED_MARIAN_PAIRS: dict[tuple[str, str], str] = {
    ("en", "vi"): "Helsinki-NLP/opus-mt-en-vi",
    ("vi", "en"): "Helsinki-NLP/opus-mt-vi-en",
    ("zh", "en"): "Helsinki-NLP/opus-mt-zh-en",
    ("en", "zh"): "Helsinki-NLP/opus-mt-en-zh",
    ("fr", "vi"): "Helsinki-NLP/opus-mt-fr-vi",
}

# Mã ngôn ngữ Flores-200 chuẩn cho NLLB-200
NLLB_LANG_CODES: dict[str, str] = {
    "vi": "vie_Latn",
    "en": "eng_Latn",
    "zh": "zho_Hans",
    "ja": "jpn_Jpan",
    "ko": "kor_Hang",
    "th": "tha_Thai",
    "fr": "fra_Latn",
}

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_OPEN_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)


def strip_reasoning_tags(text: str) -> str:
    """Loại bỏ hoàn toàn thẻ <think>...</think> và lời giải thích thừa của DeepSeek-R1 / LLM trước khi xuất phụ đề."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _THINK_OPEN_RE.sub("", cleaned)
    cleaned = cleaned.replace("</think>", "").strip()
    # Bỏ dấu ``` hoặc nhãn thừa nếu LLM vô tình bọc code block
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2:
            cleaned = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
    return cleaned


@dataclass
class OfflineTranslationModelSpec:
    """Thông số đầy đủ của 1 trong 8 model dịch thuật AI Offline."""

    id: str
    name: str
    developer: str
    backend: str  # ollama | huggingface | gguf
    tag_or_repo: str
    version: str
    quantization: str
    size_mb: float
    min_ram_gb: float
    min_vram_gb: float
    kv_cache_gb: float
    description: str
    license_name: str
    source_verified: bool = True
    strip_think: bool = False
    use_llm_prompt: bool = True


OFFLINE_TRANSLATION_MODELS: list[OfflineTranslationModelSpec] = [
    OfflineTranslationModelSpec(
        id="hy-mt3-7b",
        name="Hy-MT3 7B – Tencent Hunyuan",
        developer="Tencent Hunyuan",
        backend="gguf",
        tag_or_repo="Tencent-Hunyuan/Hy-MT3",
        version="3.0-7B",
        quantization="Q4_K_M (GGUF)",
        size_mb=0.0,  # Không dùng 250MB giả khi chưa xác minh nguồn tải
        min_ram_gb=12.0,
        min_vram_gb=6.0,
        kv_cache_gb=1.2,
        description="Ưu tiên dịch Trung → Việt. Hỗ trợ nhập file .gguf thủ công từ máy tính (nguồn tải tự động chưa xác minh).",
        license_name="Tencent Hunyuan License",
        source_verified=False,
    ),
    OfflineTranslationModelSpec(
        id="qwen2.5-3b-q4",
        name="Qwen 2.5 3B – Q4_K_M",
        developer="Alibaba Qwen",
        backend="ollama",
        tag_or_repo="qwen2.5:3b",
        version="2.5-3B",
        quantization="Q4_K_M",
        size_mb=1950.0,
        min_ram_gb=6.0,
        min_vram_gb=2.6,
        kv_cache_gb=0.6,
        description="Ưu tiên dịch Trung–Việt, Anh–Việt; tối ưu rất tốt cho RTX 3050 4GB VRAM và CPU.",
        license_name="Apache-2.0",
    ),
    OfflineTranslationModelSpec(
        id="qwen2.5-7b-q4",
        name="Qwen 2.5 7B – Q4_K_M",
        developer="Alibaba Qwen",
        backend="ollama",
        tag_or_repo="qwen2.5:7b",
        version="2.5-7B",
        quantization="Q4_K_M",
        size_mb=4700.0,
        min_ram_gb=12.0,
        min_vram_gb=5.4,
        kv_cache_gb=1.2,
        description="Dịch phim theo ngữ cảnh sâu; hỗ trợ phân bổ Hybrid GPU + RAM, tự giảm Context Length khi thiếu VRAM.",
        license_name="Apache-2.0",
    ),
    OfflineTranslationModelSpec(
        id="gemma2-2b-q4",
        name="Gemma 2 2B – Q4_K_M",
        developer="Google",
        backend="ollama",
        tag_or_repo="gemma2:2b",
        version="2-2B",
        quantization="Q4_K_M",
        size_mb=1650.0,
        min_ram_gb=4.0,
        min_vram_gb=2.1,
        kv_cache_gb=0.5,
        description="Model nhẹ nhất cho cấu hình thấp, CPU hoặc GPU 4GB VRAM.",
        license_name="Gemma Terms of Use",
    ),
    OfflineTranslationModelSpec(
        id="llama3.2-3b-q4",
        name="Llama 3.2 3B – Q4_K_M",
        developer="Meta AI",
        backend="ollama",
        tag_or_repo="llama3.2:3b",
        version="3.2-3B",
        quantization="Q4_K_M",
        size_mb=2050.0,
        min_ram_gb=6.0,
        min_vram_gb=2.7,
        kv_cache_gb=0.6,
        description="Xử lý nội dung, tóm tắt & dịch Anh–Việt mượt trên GPU 4GB VRAM.",
        license_name="Llama 3.2 Community",
    ),
    OfflineTranslationModelSpec(
        id="deepseek-r1-7b-q4",
        name="DeepSeek-R1 7B – Q4_K_M",
        developer="DeepSeek",
        backend="ollama",
        tag_or_repo="deepseek-r1:7b",
        version="R1-7B",
        quantization="Q4_K_M",
        size_mb=4700.0,
        min_ram_gb=12.0,
        min_vram_gb=5.4,
        kv_cache_gb=1.2,
        description="Dịch thuật, phân tích nội dung & viết kịch bản review; tự động lọc sạch thẻ <think> khỏi phụ đề.",
        license_name="MIT",
        strip_think=True,
    ),
    OfflineTranslationModelSpec(
        id="nllb-200-600m",
        name="NLLB-200 Distilled 600M – Meta",
        developer="Meta AI",
        backend="huggingface",
        tag_or_repo="facebook/nllb-200-distilled-600M",
        version="600M",
        quantization="FP16 / FP32",
        size_mb=2400.0,
        min_ram_gb=6.0,
        min_vram_gb=2.8,
        kv_cache_gb=0.4,
        description="Dịch máy thuần 200 ngôn ngữ (Flores-200, không dùng system prompt LLM). Giấy phép CC-BY-NC-4.0.",
        license_name="CC-BY-NC-4.0 (Phi thương mại)",
        use_llm_prompt=False,
    ),
    OfflineTranslationModelSpec(
        id="marianmt-helsinki",
        name="MarianMT – Helsinki-NLP",
        developer="Helsinki-NLP",
        backend="huggingface",
        tag_or_repo="Helsinki-NLP/opus-mt-en-vi",
        version="1.0",
        quantization="FP32",
        size_mb=320.0,
        min_ram_gb=4.0,
        min_vram_gb=1.0,
        kv_cache_gb=0.2,
        description="Dịch máy siêu nhẹ trên CPU theo từng cặp ngôn ngữ đã xác minh (en↔vi, zh↔en, fr→vi).",
        license_name="Apache-2.0",
        use_llm_prompt=False,
    ),
]


@dataclass
class OfflineModelEvaluation:
    spec: OfflineTranslationModelSpec
    installed: bool
    status_dot: str  # gray | blue | yellow | green | orange | red
    status_label: str
    compat_label: str  # ✓ Khuyến dùng | ✓ Có thể sử dụng | ⚠ Chậm | ⚠ Cần thêm RAM | ✕ Không đủ tài nguyên | ✕ Chưa có backend
    suggested_ctx: int
    local_path: str = ""
    note: str = ""


@dataclass
class ModelBenchmarkResult:
    model_id: str
    model_name: str
    ok: bool
    init_sec: float = 0.0
    translate_sec: float = 0.0
    lines_per_min: float = 0.0
    success_rate_pct: float = 0.0
    sample_output: str = ""
    error: str = ""


def evaluate_hardware_compatibility(
    spec: OfflineTranslationModelSpec,
    vram_gb: float,
    ram_gb: float,
    backend_available: bool,
) -> tuple[str, int]:
    """Đánh giá tương thích thực tế có tính KV Cache & bộ nhớ backend (đặc biệt tối ưu cho RTX 3050 4GB)."""
    if not spec.source_verified:
        return "? Chưa xác minh nguồn tải", 2048
    if not backend_available:
        return "✕ Chưa có backend tương thích", 2048

    total_vram_need = spec.min_vram_gb + spec.kv_cache_gb
    if vram_gb >= total_vram_need and ram_gb >= spec.min_ram_gb:
        return "✓ Khuyến dùng cho máy hiện tại", 4096
    if vram_gb >= spec.min_vram_gb * 0.8 and ram_gb >= spec.min_ram_gb:
        return "✓ Có thể sử dụng", 3072
    if ram_gb >= spec.min_ram_gb:
        # 7B trên GPU 4GB (như RTX 3050): chạy Hybrid GPU + RAM, tự đề xuất giảm Context Length xuống 2048
        if spec.min_vram_gb >= 5.0 and vram_gb >= 3.5:
            return "⚠ Cần sử dụng thêm RAM (Hybrid GPU+RAM)", 2048
        return "⚠ Có thể chạy nhưng tốc độ chậm", 2048
    return "✕ Không đủ tài nguyên", 1024


class OfflineTranslationManager:
    """Quản lý 8 model dịch thuật AI Offline (Ollama, Hugging Face, GGUF), kiểm tra thực tế & Benchmark."""

    def __init__(self, models_root: Path | None = None, ollama_base_url: str = "http://127.0.0.1:11434") -> None:
        self.models_root = Path(models_root or Path("models"))
        self.gguf_dir = self.models_root / "translation" / "gguf"
        self.hf_dir = self.models_root / "translation" / "huggingface"
        self.gguf_dir.mkdir(parents=True, exist_ok=True)
        self.hf_dir.mkdir(parents=True, exist_ok=True)
        self.ollama_base_url = ollama_base_url.rstrip("/")

    def check_ollama_status(self) -> tuple[bool, bool, list[str]]:
        """Trả về (cli_installed, api_running, list_installed_model_names)."""
        cli_ok = shutil.which("ollama") is not None
        try:
            req = urllib.request.Request(f"{self.ollama_base_url}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            names = [str(m.get("name") or "") for m in (data.get("models") or []) if isinstance(m, dict)]
            return True, True, names
        except Exception:
            return cli_ok, False, []

    def pull_ollama_model(
        self,
        tag: str,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[bool, str]:
        """Tải model trực tiếp qua Ollama API (/api/pull stream) có tiến trình MB thật, không mở cửa sổ CMD."""
        payload = json.dumps({"name": tag, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.ollama_base_url}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                for raw_line in resp:
                    if control is not None:
                        control.check_point()
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("error"):
                        return False, str(obj["error"])
                    status = str(obj.get("status") or "")
                    tot = int(obj.get("total") or 0)
                    comp = int(obj.get("completed") or 0)
                    if tot > 0 and on_progress:
                        pct = min(99, int(round((comp / tot) * 100)))
                        spd = (comp / (1024 * 1024)) / max(0.2, time.monotonic() - t0)
                        on_progress(
                            pct,
                            100,
                            f"Đang tải {tag}: {comp / (1024*1024):.1f}/{tot / (1024*1024):.1f} MB · {spd:.1f} MB/s ({status})",
                        )
                    elif status and on_progress:
                        on_progress(5, 100, f"{tag}: {status}")
            if on_progress:
                on_progress(100, 100, f"Đã tải xong {tag}.")
            return True, f"Đã tải và cài đặt thành công {tag} trên Ollama."
        except TaskCancelledError:
            raise
        except Exception as exc:
            return False, f"Không thể tải '{tag}' qua Ollama API: {exc}"

    def import_gguf_file(self, src_gguf: Path, model_id: str = "hy-mt3-7b") -> Path:
        """Nhập file .gguf từ máy tính vào models/translation/gguf/{model_id}/."""
        src = Path(src_gguf)
        if not src.is_file() or src.suffix.lower() != ".gguf":
            raise ValueError("Vui lòng chọn đúng file trọng số định dạng .gguf.")
        dest_dir = self.gguf_dir / model_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        return dest

    def list_evaluations(self, vram_gb: float, ram_gb: float) -> list[OfflineModelEvaluation]:
        ollama_cli, ollama_api, ollama_models = self.check_ollama_status()
        has_transformers = (
            importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("transformers") is not None
        )
        ollama_low = {m.lower() for m in ollama_models}

        out: list[OfflineModelEvaluation] = []
        for spec in OFFLINE_TRANSLATION_MODELS:
            installed = False
            local_p = ""
            backend_ok = False

            if spec.backend == "ollama":
                backend_ok = ollama_cli or ollama_api
                tag_l = spec.tag_or_repo.lower()
                installed = any(m == tag_l or m.startswith(tag_l + ":") or m.startswith(tag_l + "-") for m in ollama_low)
                if installed:
                    local_p = f"Ollama ({spec.tag_or_repo})"
            elif spec.backend == "gguf":
                backend_ok = ollama_cli or ollama_api or (importlib.util.find_spec("llama_cpp") is not None)
                d = self.gguf_dir / spec.id
                ggufs = list(d.glob("*.gguf")) if d.exists() else []
                if ggufs:
                    installed = True
                    local_p = str(ggufs[0])
            else:  # huggingface
                backend_ok = has_transformers
                d = self.models_root / "translate" / spec.tag_or_repo.split("/")[-1]
                if d.is_dir() and any(d.iterdir()):
                    installed = True
                    local_p = str(d)

            compat_lbl, ctx_sug = evaluate_hardware_compatibility(spec, vram_gb, ram_gb, backend_ok)

            if not spec.source_verified and not installed:
                dot, st_lbl = "red", "Chưa xác minh nguồn tải"
            elif installed and backend_ok:
                dot, st_lbl = "green", "Sẵn sàng"
            elif not backend_ok:
                dot, st_lbl = "red", f"Thiếu backend ({spec.backend})"
            else:
                dot, st_lbl = "gray", "Chưa cài đặt"

            out.append(
                OfflineModelEvaluation(
                    spec=spec,
                    installed=installed,
                    status_dot=dot,
                    status_label=st_lbl,
                    compat_label=compat_lbl,
                    suggested_ctx=ctx_sug,
                    local_path=local_p,
                    note=f"KV Cache ~{spec.kv_cache_gb}GB · Context đề xuất: {ctx_sug}",
                )
            )
        return out

    def benchmark_ollama_model(self, tag: str, strip_think: bool = False) -> ModelBenchmarkResult:
        """Chạy dịch thử 2 câu mẫu (Trung→Việt & Anh→Việt) đo tốc độ thực tế (câu/phút)."""
        samples = [
            "你好，欢迎使用Demo98字幕翻译系统。",
            "Hello, welcome to Demo98 VietSub offline translation.",
        ]
        prompt = (
            "Bạn là chuyên gia dịch phụ đề phim sang tiếng Việt tự nhiên, ngắn gọn. "
            "Chỉ trả về đúng 2 dòng bản dịch tiếng Việt, không giải thích:\n"
            + "\n".join(f"{i+1}. {s}" for i, s in enumerate(samples))
        )
        t0 = time.monotonic()
        payload = json.dumps({"model": tag, "prompt": prompt, "stream": False, "options": {"temperature": 0.2}}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.ollama_base_url}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            elapsed = max(0.05, time.monotonic() - t0)
            raw_out = str(data.get("response") or "")
            cleaned = strip_reasoning_tags(raw_out) if strip_think else raw_out.strip()
            lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
            ok = len(lines) >= 1
            lpm = round((len(samples) / elapsed) * 60.0, 1)
            return ModelBenchmarkResult(
                model_id=tag,
                model_name=tag,
                ok=ok,
                init_sec=round(float(data.get("load_duration") or 0) / 1e9, 2),
                translate_sec=round(elapsed, 2),
                lines_per_min=lpm,
                success_rate_pct=100.0 if len(lines) >= len(samples) else 50.0,
                sample_output=cleaned,
            )
        except Exception as exc:
            return ModelBenchmarkResult(model_id=tag, model_name=tag, ok=False, error=str(exc))
