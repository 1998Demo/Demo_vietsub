from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core.subprocess_utils import no_window_kwargs


PERFORMANCE_PROFILES: list[tuple[str, str]] = [
    ("eco", "Tiết kiệm tài nguyên (ưu tiên nhẹ, CPU/RAM thấp)"),
    ("balanced", "Cân bằng (khuyên dùng cho RTX 3050 4 GB VRAM)"),
    ("performance", "Hiệu năng cao (tận dụng tối đa GPU/VRAM)"),
    ("custom", "Tùy chỉnh (người dùng tự chọn mọi model)"),
]


@dataclass
class HardwareProfile:
    os_name: str
    cpu_name: str
    cpu_cores: int
    ram_total_gb: float
    ram_available_gb: float
    gpu_name: str
    gpu_vendor: str  # "NVIDIA" | "AMD" | "Intel" | "CPU-only"
    vram_total_gb: float
    driver_version: str
    cuda_available: bool
    cuda_version: str
    torch_version: str
    onnxruntime_version: str
    onnx_providers: list[str]
    disk_free_gb: float
    disk_total_gb: float


def _windows_ram_gb() -> tuple[float, float]:
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
            gb = 1024.0 ** 3
            return (round(st.ullTotalPhys / gb, 2), round(st.ullAvailPhys / gb, 2))
    except Exception:
        pass
    return (0.0, 0.0)


def _detect_nvidia_smi() -> tuple[str, float, str, str]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return ("", 0.0, "", "")
    try:
        proc = subprocess.run(
            [
                smi,
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 3:
                name = parts[0]
                vram_gb = round(float(parts[1]) / 1024.0, 2)
                driver = parts[2]
                return (name, vram_gb, driver, "NVIDIA")
    except Exception:
        pass
    return ("", 0.0, "", "")


def _pkg_version(dist_name: str) -> str:
    try:
        import importlib.metadata as meta

        return meta.version(dist_name)
    except Exception:
        return ""


def detect_hardware_profile(storage_path: Path | None = None) -> HardwareProfile:
    """Tự động nhận diện cấu hình máy thật (CPU, RAM, GPU, VRAM, Driver, CUDA, Disk, Windows)."""
    os_name = f"{platform.system()} {platform.release()} ({platform.version().split('.')[0]})"
    cpu_name = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER", "Unknown CPU")
    cpu_cores = os.cpu_count() or 1
    ram_total, ram_avail = _windows_ram_gb()

    gpu_name, vram_gb, driver, vendor = _detect_nvidia_smi()
    if not gpu_name:
        gpu_name = "Không phát hiện GPU rời NVIDIA (chế độ CPU / iGPU)"
        vendor = "CPU-only"

    torch_ver = _pkg_version("torch")
    cuda_ok = False
    cuda_ver = ""
    if torch_ver and importlib.util.find_spec("torch") is not None:
        try:
            import torch  # type: ignore

            cuda_ok = bool(torch.cuda.is_available())
            cuda_ver = str(getattr(torch.version, "cuda", "") or "")
        except Exception:
            pass
    elif vendor == "NVIDIA" and vram_gb > 0:
        cuda_ok = True
        cuda_ver = "Driver CUDA sẵn sàng"

    ort_ver = _pkg_version("onnxruntime-gpu") or _pkg_version("onnxruntime")
    ort_eps: list[str] = []
    if ort_ver and importlib.util.find_spec("onnxruntime") is not None:
        try:
            import onnxruntime as ort  # type: ignore

            ort_eps = list(ort.get_available_providers())
        except Exception:
            pass

    disk_target = Path(storage_path) if storage_path else Path.cwd()
    try:
        usage = shutil.disk_usage(str(disk_target))
        gb = 1024.0 ** 3
        disk_total = round(usage.total / gb, 1)
        disk_free = round(usage.free / gb, 1)
    except Exception:
        disk_total, disk_free = 0.0, 0.0

    return HardwareProfile(
        os_name=os_name,
        cpu_name=cpu_name,
        cpu_cores=cpu_cores,
        ram_total_gb=ram_total,
        ram_available_gb=ram_avail,
        gpu_name=gpu_name,
        gpu_vendor=vendor,
        vram_total_gb=vram_gb,
        driver_version=driver or "—",
        cuda_available=cuda_ok,
        cuda_version=cuda_ver or "—",
        torch_version=torch_ver or "Chưa cài",
        onnxruntime_version=ort_ver or "Chưa cài",
        onnx_providers=ort_eps,
        disk_free_gb=disk_free,
        disk_total_gb=disk_total,
    )


def recommend_for_hardware(
    hw: HardwareProfile,
    min_ram_gb: float,
    min_vram_gb: float,
    est_size_mb: float,
    profile_mode: str = "balanced",
) -> tuple[str, str]:
    """Đánh giá mức độ phù hợp của model với cấu hình máy; luôn cảnh báo nếu vượt RAM/VRAM/ổ đĩa."""
    warnings: list[str] = []
    if hw.disk_free_gb > 0 and (est_size_mb / 1024.0) * 1.5 > hw.disk_free_gb:
        warnings.append(f"Thiếu dung lượng ổ đĩa (còn {hw.disk_free_gb:.1f} GB)")
    if min_vram_gb > 0 and hw.vram_total_gb > 0 and min_vram_gb > hw.vram_total_gb:
        warnings.append(f"Cần ~{min_vram_gb:.1f} GB VRAM > GPU {hw.vram_total_gb:.1f} GB (sẽ chạy chậm / offload RAM)")
    elif min_vram_gb > 0 and hw.vram_total_gb <= 0:
        warnings.append(f"Cần ~{min_vram_gb:.1f} GB VRAM (máy không có GPU NVIDIA -> chạy CPU)")
    if min_ram_gb > 0 and hw.ram_total_gb > 0 and min_ram_gb > hw.ram_total_gb:
        warnings.append(f"Cần {min_ram_gb:.0f} GB RAM > máy {hw.ram_total_gb:.0f} GB")

    if warnings:
        return ("warning", "⚠ " + "; ".join(warnings))

    if profile_mode == "eco" and (min_vram_gb > 2.5 or est_size_mb > 2200):
        return ("warning", "Chế độ Tiết kiệm: model hơi nặng, ưu tiên bản <= 3B / ONNX nhẹ")
    if profile_mode == "balanced" and min_vram_gb <= max(4.0, hw.vram_total_gb):
        return ("recommended", "✔ Khuyên dùng cho máy hiện tại")
    return ("recommended", "✔ Tương thích tốt")
