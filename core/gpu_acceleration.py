from __future__ import annotations

import importlib.util
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from typing import Any

from core.subprocess_utils import no_window_kwargs

GPU_PERF_MODES: list[tuple[str, str]] = [
    ("auto_perf", "Tự động (Tối ưu theo phần cứng)"),
    ("balanced", "Cân bằng (Balanced)"),
    ("high_perf", "Hiệu suất cao (High Performance)"),
    ("low_vram", "Tiết kiệm tài nguyên / Low VRAM"),
    ("cpu_only", "Chỉ dùng CPU (CPU Only)"),
]

_NVENC_CHECK_CACHE: dict[str, tuple[bool, bool, bool]] = {}


@dataclass
class GPUAccelerationConfig:
    """Cấu hình 9 công tắc + 5 chế độ hiệu năng GPU trong Settings."""

    perf_mode: str = "auto_perf"
    hw_accel_enabled: bool = True
    prefer_nvidia: bool = True
    gpu_gui_accel: bool = True
    gpu_splash_accel: bool = True
    gpu_ai_accel: bool = True
    gpu_nvenc_render: bool = True
    gpu_auto_vram_opt: bool = True
    gpu_auto_cpu_fallback: bool = True
    gpu_auto_unload: bool = True

    @classmethod
    def from_config(cls, config: Any) -> GPUAccelerationConfig:
        if config is None:
            return cls()
        return cls(
            perf_mode=str(config.get("gpu_perf_mode", "auto_perf") or "auto_perf"),
            hw_accel_enabled=bool(config.get("gpu_hw_accel_enabled", True)),
            prefer_nvidia=bool(config.get("gpu_prefer_nvidia", True)),
            gpu_gui_accel=bool(config.get("gpu_gui_accel", True)),
            gpu_splash_accel=bool(config.get("gpu_splash_accel", True)),
            gpu_ai_accel=bool(config.get("gpu_ai_accel", True)),
            gpu_nvenc_render=bool(config.get("gpu_nvenc_render", True)),
            gpu_auto_vram_opt=bool(config.get("gpu_auto_vram_opt", True)),
            gpu_auto_cpu_fallback=bool(config.get("gpu_auto_cpu_fallback", True)),
            gpu_auto_unload=bool(config.get("gpu_auto_unload", True)),
        )

    def save_to_config(self, config: Any, save: bool = True) -> None:
        if config is None:
            return
        config.set("gpu_perf_mode", self.perf_mode, save=False)
        config.set("gpu_hw_accel_enabled", self.hw_accel_enabled, save=False)
        config.set("gpu_prefer_nvidia", self.prefer_nvidia, save=False)
        config.set("gpu_gui_accel", self.gpu_gui_accel, save=False)
        config.set("gpu_splash_accel", self.gpu_splash_accel, save=False)
        config.set("gpu_ai_accel", self.gpu_ai_accel, save=False)
        config.set("gpu_nvenc_render", self.gpu_nvenc_render, save=False)
        config.set("gpu_auto_vram_opt", self.gpu_auto_vram_opt, save=False)
        config.set("gpu_auto_cpu_fallback", self.gpu_auto_cpu_fallback, save=False)
        config.set("gpu_auto_unload", self.gpu_auto_unload, save=save)


@dataclass
class NvidiaTelemetry:
    """Thông số GPU NVIDIA & tăng tốc phần cứng đo thực tế (KHÔNG thông tin giả)."""

    has_nvidia: bool = False
    gpu_name: str = "Không phát hiện NVIDIA GPU"
    driver_version: str = "—"
    vram_total_mb: int = 0
    vram_free_mb: int = 0
    vram_used_mb: int = 0
    gpu_util_pct: int = 0
    temperature_c: int | None = None
    nvenc_h264: bool = False
    nvenc_hevc: bool = False
    nvdec_cuda: bool = False
    ct2_cuda_available: bool = False
    onnx_cuda_available: bool = False
    onnx_directml_available: bool = False
    torch_cuda_available: bool = False
    compute_capability: str = ""
    gui_render_backend: str = "Qt6 RHI / Direct3D 11 (Windows)"
    cpu_util_pct: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0

    @property
    def vram_total_gb(self) -> float:
        return round(self.vram_total_mb / 1024.0, 2)

    @property
    def vram_free_gb(self) -> float:
        return round(self.vram_free_mb / 1024.0, 2)

    @property
    def cuda_runtime_ready(self) -> bool:
        return self.ct2_cuda_available or self.onnx_cuda_available or self.torch_cuda_available or self.nvenc_h264


@dataclass
class VRAMOptimizationProfile:
    """Cấu hình tối ưu bộ nhớ GPU theo đúng VRAM khả dụng (hỗ trợ chuyên biệt RTX 3050 4GB & RTX 5060 8GB)."""

    profile_name: str
    safe_vram_budget_mb: int
    whisper_device: str  # cuda | cpu
    whisper_compute_type: str  # float16 | int8_float16 | int8
    llm_context_length: int
    batch_size: int
    use_nvenc: bool
    auto_unload_between_stages: bool
    note: str


def _probe_nvenc_real(ffmpeg_path: str = "ffmpeg") -> tuple[bool, bool, bool]:
    """Kiểm tra thực tế khả năng encode H.264 NVENC, HEVC NVENC và NVDEC CUDA (cache 1 lần)."""
    if ffmpeg_path in _NVENC_CHECK_CACHE:
        return _NVENC_CHECK_CACHE[ffmpeg_path]

    h264_ok = False
    hevc_ok = False
    nvdec_ok = False
    if shutil.which(ffmpeg_path) or (ffmpeg_path != "ffmpeg"):
        for enc_name in ("h264_nvenc", "hevc_nvenc"):
            cmd = [
                ffmpeg_path, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:r=24:d=0.05",
                "-c:v", enc_name, "-pix_fmt", "yuv420p", "-f", "null", "-",
            ]
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=5, **no_window_kwargs())
                if r.returncode == 0:
                    if enc_name == "h264_nvenc":
                        h264_ok = True
                    else:
                        hevc_ok = True
            except Exception:
                pass
        try:
            r_hw = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-hwaccels"],
                capture_output=True, text=True, timeout=5, **no_window_kwargs(),
            )
            nvdec_ok = "cuda" in (r_hw.stdout or "").lower()
        except Exception:
            nvdec_ok = False

    _NVENC_CHECK_CACHE[ffmpeg_path] = (h264_ok, hevc_ok, nvdec_ok)
    return h264_ok, hevc_ok, nvdec_ok


def probe_nvidia_gpu_telemetry(ffmpeg_path: str = "ffmpeg", check_nvenc: bool = True) -> NvidiaTelemetry:
    """Đọc đầy đủ thông số NVIDIA GPU, NVENC/NVDEC, ONNX CUDA, PyTorch CUDA & CPU/RAM thực tế."""
    tel = NvidiaTelemetry(
        gui_render_backend="Qt6 RHI / Direct3D 11 (Windows)" if platform.system() == "Windows" else "Qt6 OpenGL",
    )

    # 1. Đọc nvidia-smi thật (kèm Compute Capability để nhận diện chuẩn RTX 5060 sm_120)
    if shutil.which("nvidia-smi"):
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,driver_version,memory.total,memory.free,memory.used,utilization.gpu,temperature.gpu,compute_cap",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in first.split(",")]
                if len(parts) >= 7:
                    tel.has_nvidia = True
                    tel.gpu_name = parts[0]
                    tel.driver_version = parts[1]
                    tel.vram_total_mb = int(float(parts[2]))
                    tel.vram_free_mb = int(float(parts[3]))
                    tel.vram_used_mb = int(float(parts[4]))
                    tel.gpu_util_pct = int(float(parts[5]))
                    try:
                        tel.temperature_c = int(float(parts[6]))
                    except ValueError:
                        tel.temperature_c = None
                    if len(parts) >= 8:
                        tel.compute_capability = parts[7]
        except Exception:
            pass

    # 2. Kiểm tra NVENC / NVDEC thật
    if check_nvenc and tel.has_nvidia:
        tel.nvenc_h264, tel.nvenc_hevc, tel.nvdec_cuda = _probe_nvenc_real(ffmpeg_path)

    # 3. Kiểm tra CTranslate2 CUDA (Faster-Whisper), ONNX Runtime CUDA/DirectML & PyTorch CUDA thực tế
    if importlib.util.find_spec("ctranslate2") is not None:
        try:
            import ctranslate2

            tel.ct2_cuda_available = int(ctranslate2.get_cuda_device_count()) > 0
        except Exception:
            tel.ct2_cuda_available = False

    if importlib.util.find_spec("onnxruntime") is not None:
        try:
            import onnxruntime as ort

            provs = set(ort.get_available_providers())
            tel.onnx_cuda_available = "CUDAExecutionProvider" in provs
            tel.onnx_directml_available = "DmlExecutionProvider" in provs
        except Exception:
            pass
    # Chỉ kiểm tra torch.cuda nếu torch đã được nạp sẵn (không nạp DLL PyTorch nặng trên luồng giao diện)
    import sys as _sys

    loaded_torch = _sys.modules.get("torch")
    if loaded_torch is not None:
        try:
            tel.torch_cuda_available = bool(loaded_torch.cuda.is_available())
        except Exception:
            pass

    # 4. Đọc CPU & RAM thực tế (ưu tiên Win32 native trong core.perf_profiler, không phụ thuộc psutil)
    try:
        from core.perf_profiler import get_perf_profiler, read_memory_stats

        mem = read_memory_stats()
        if mem.get("ram_total_gb") is not None:
            tel.ram_total_gb = round(float(mem["ram_total_gb"]), 1)
        if mem.get("ram_used_gb") is not None:
            tel.ram_used_gb = round(float(mem["ram_used_gb"]), 1)
        snap = get_perf_profiler().snapshot(poll_gpu=False)
        if snap.cpu_pct is not None:
            tel.cpu_util_pct = round(float(snap.cpu_pct), 1)
    except Exception:
        pass
    try:
        from core.resource_manager.resource_governor import get_resource_governor

        get_resource_governor().update_hardware_capabilities(
            vram_total_mb=tel.vram_total_mb,
            cuda_ct2_ready=tel.ct2_cuda_available,
            nvenc_ready=tel.nvenc_h264,
        )
    except Exception:
        pass
    return tel


def build_vram_optimized_profile(
    telemetry: NvidiaTelemetry,
    cfg: GPUAccelerationConfig | None = None,
) -> VRAMOptimizationProfile:
    """Tự động tính cấu hình tối ưu VRAM theo phần cứng thực tế (hỗ trợ chuyên biệt RTX 3050 4GB)."""
    c = cfg or GPUAccelerationConfig()
    mode = c.perf_mode

    if (not c.hw_accel_enabled) or mode == "cpu_only" or (not telemetry.has_nvidia):
        return VRAMOptimizationProfile(
            profile_name="CPU Only (Ổn định mọi máy)",
            safe_vram_budget_mb=0,
            whisper_device="cpu",
            whisper_compute_type="int8",
            llm_context_length=2048,
            batch_size=8,
            use_nvenc=False,
            auto_unload_between_stages=True,
            note="Chạy trên CPU (không chiếm VRAM).",
        )

    # Dành 750MB VRAM cho Windows DWM & giao diện Demo98 VietSub
    usable_mb = max(0, telemetry.vram_free_mb - 750)
    total_gb = telemetry.vram_total_gb
    whisper_gpu_ok = bool(c.gpu_ai_accel and (telemetry.ct2_cuda_available or telemetry.torch_cuda_available))

    if mode == "low_vram" or total_gb <= 4.5:
        return VRAMOptimizationProfile(
            profile_name=f"Tiết kiệm VRAM ({telemetry.gpu_name})",
            safe_vram_budget_mb=min(usable_mb, 3200),
            whisper_device="cuda" if whisper_gpu_ok else "cpu",
            whisper_compute_type="int8_float16",
            llm_context_length=2048,
            batch_size=10,
            use_nvenc=telemetry.nvenc_h264 and c.gpu_nvenc_render,
            auto_unload_between_stages=True,
            note="Giới hạn 1 model AI/lần, tự giải phóng VRAM giữa các công đoạn.",
        )

    if mode == "high_perf" and total_gb >= 7.5:
        return VRAMOptimizationProfile(
            profile_name=f"Hiệu suất cao ({telemetry.gpu_name})",
            safe_vram_budget_mb=usable_mb,
            whisper_device="cuda" if whisper_gpu_ok else "cpu",
            whisper_compute_type="float16",
            llm_context_length=4096,
            batch_size=20,
            use_nvenc=telemetry.nvenc_h264 and c.gpu_nvenc_render,
            auto_unload_between_stages=c.gpu_auto_unload,
            note="Tận dụng tối đa CTranslate2 CUDA FP16 + NVENC trên GPU >= 8GB VRAM.",
        )

    return VRAMOptimizationProfile(
        profile_name=f"Tự động / Cân bằng ({telemetry.gpu_name})",
        safe_vram_budget_mb=usable_mb,
        whisper_device="cuda" if whisper_gpu_ok else "cpu",
        whisper_compute_type="float16" if total_gb >= 6.0 else "int8_float16",
        llm_context_length=4096 if total_gb >= 6.0 else 2048,
        batch_size=15,
        use_nvenc=telemetry.nvenc_h264 and c.gpu_nvenc_render,
        auto_unload_between_stages=True,
        note="Tự động cân bằng VRAM & giải phóng model giữa các công đoạn.",
    )
