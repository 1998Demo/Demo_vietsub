from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any

from core.perf_profiler import read_memory_stats


# 4 chế độ phân bổ tài nguyên chuẩn (§13) — KHÔNG bao giờ hạ chất lượng dịch/lồng tiếng/render!
RESOURCE_MODES: tuple[tuple[str, str], ...] = (
    ("auto", "Tự động (Tối ưu theo phần cứng)"),
    ("eco", "Tiết kiệm tài nguyên"),
    ("balanced", "Cân bằng"),
    ("high_performance", "Hiệu suất cao"),
)

# 5 mức chất lượng Preview (§08) — KHÔNG đổi video gốc hay chất lượng Render cuối!
PREVIEW_QUALITY_MODES: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Thích ứng tải máy)"),
    ("full", "Full (100%)"),
    ("half", "1/2 (Nhanh hơn 4x)"),
    ("quarter", "1/4 (Siêu nhẹ)"),
    ("proxy", "Proxy (Mượt tuyệt đối)"),
)


@dataclass(frozen=True)
class ResourceAllocationPolicy:
    mode: str
    cpu_ai_threads: int
    max_bg_workers: int
    max_api_concurrency: int
    frame_cache_mb: int
    timeline_media_cache_entries: int
    auto_preview_scale: float  # 1.0 | 0.5 | 0.25
    prefer_hw_decode: bool
    prefer_gpu_asr: bool
    prefer_nvenc: bool
    note: str


class ResourceGovernor:
    """Bộ điều phối tài nguyên CPU/GPU/RAM/VRAM tập trung (§13).

    Thứ tự ưu tiên cứng:
    1. Giao diện, chuột & bàn phím (UI Thread)
    2. Preview video & phát âm thanh
    3. Tác vụ AI người dùng yêu cầu (ASR / Dịch / Review / TTS / Render)
    4. Thumbnail, waveform & cache nền
    """

    PRIORITY_UI = 1
    PRIORITY_PREVIEW = 2
    PRIORITY_AI = 3
    PRIORITY_BACKGROUND = 4

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._mode: str = "auto"
        self._preview_quality: str = "auto"
        self._logical_cpus = max(2, os.cpu_count() or 4)
        self._vram_total_mb: int = 0
        self._cuda_ct2_ready: bool = False
        self._nvenc_ready: bool = False

    def update_hardware_capabilities(
        self,
        *,
        vram_total_mb: int = 0,
        cuda_ct2_ready: bool = False,
        nvenc_ready: bool = False,
    ) -> None:
        with self._lock:
            self._vram_total_mb = max(0, int(vram_total_mb))
            self._cuda_ct2_ready = bool(cuda_ct2_ready)
            self._nvenc_ready = bool(nvenc_ready)

    def set_mode(self, mode: str) -> str:
        valid = {k for k, _ in RESOURCE_MODES}
        m = mode if mode in valid else "auto"
        with self._lock:
            self._mode = m
        self._apply_thread_env()
        return m

    def get_mode(self) -> str:
        with self._lock:
            return self._mode

    def set_preview_quality(self, quality: str) -> str:
        valid = {k for k, _ in PREVIEW_QUALITY_MODES}
        q = quality if quality in valid else "auto"
        with self._lock:
            self._preview_quality = q
        return q

    def get_preview_quality(self) -> str:
        with self._lock:
            return self._preview_quality

    def preview_scale_factor(self, *, system_under_load: bool = False) -> float:
        """Trả hệ số thu nhỏ khung hiển thị Preview (1.0 / 0.5 / 0.25) — KHÔNG tác động Render."""
        with self._lock:
            q = self._preview_quality
            m = self._mode
        if q == "full":
            return 1.0
        if q == "half":
            return 0.5
        if q in ("quarter", "proxy"):
            return 0.25
        # Chế độ Auto: tự thích ứng theo tải hệ thống & chế độ tài nguyên
        if system_under_load or m == "eco":
            return 0.5
        return 1.0

    def current_policy(self) -> ResourceAllocationPolicy:
        mem = read_memory_stats()
        ram_gb = float(mem.get("ram_total_gb") or 16.0)
        ram_avail_gb = float(mem.get("ram_avail_gb") or 4.0)
        with self._lock:
            mode = self._mode
            cpus = self._logical_cpus
            vram_mb = self._vram_total_mb
            ct2_gpu = self._cuda_ct2_ready
            nvenc = self._nvenc_ready

        # Giữ tối thiểu 2-4 luồng CPU trống cho UI Thread + Preview Decoder + Windows DWM
        if mode == "eco":
            ai_th = max(2, min(4, cpus // 4))
            bg_w = 1
            api_c = 2
            cache_mb = 64
            tl_entries = 3
            pv_scale = 0.5
            note = "Tiết kiệm tài nguyên: ưu tiên độ mát & RAM trống, giữ nguyên chất lượng dịch/render."
        elif mode == "high_performance":
            ai_th = max(4, min(10, cpus - 3))
            bg_w = 3
            api_c = 4
            cache_mb = 256 if ram_gb >= 15.0 else 128
            tl_entries = 6
            pv_scale = 1.0
            note = "Hiệu suất cao: tận dụng tối đa CPU/GPU/NVENC trong khi vẫn giữ UI mượt."
        elif mode == "balanced":
            ai_th = max(2, min(6, cpus // 2))
            bg_w = 2
            api_c = 3
            cache_mb = 128 if ram_avail_gb >= 3.0 else 64
            tl_entries = 4
            pv_scale = 1.0
            note = "Cân bằng giữa tốc độ AI và độ mượt Preview/Timeline."
        else:
            # Auto: tự co giãn theo RAM trống & VRAM thật
            if ram_avail_gb < 2.5:
                ai_th = max(2, min(4, cpus // 3))
                cache_mb = 64
                tl_entries = 3
                pv_scale = 0.5
            elif vram_mb >= 7000 and ram_gb >= 15.0:
                ai_th = max(4, min(8, cpus // 2))
                cache_mb = 192
                tl_entries = 5
                pv_scale = 1.0
            else:
                ai_th = max(2, min(6, cpus // 2))
                cache_mb = 128
                tl_entries = 4
                pv_scale = 1.0
            bg_w = 2
            api_c = 3
            note = f"Tự động tối ưu ({cpus} luồng CPU, {ram_gb:.0f} GB RAM, {vram_mb} MB VRAM)."

        return ResourceAllocationPolicy(
            mode=mode,
            cpu_ai_threads=ai_th,
            max_bg_workers=bg_w,
            max_api_concurrency=api_c,
            frame_cache_mb=cache_mb,
            timeline_media_cache_entries=tl_entries,
            auto_preview_scale=pv_scale,
            prefer_hw_decode=True,
            prefer_gpu_asr=ct2_gpu,
            prefer_nvenc=nvenc,
            note=note,
        )

    def _apply_thread_env(self) -> None:
        pol = self.current_policy()
        th = str(pol.cpu_ai_threads)
        for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "CT2_INTRA_THREADS"):
            os.environ[k] = th

    def to_dict(self) -> dict[str, Any]:
        pol = self.current_policy()
        return {
            "mode": pol.mode,
            "preview_quality": self.get_preview_quality(),
            "cpu_ai_threads": pol.cpu_ai_threads,
            "max_bg_workers": pol.max_bg_workers,
            "max_api_concurrency": pol.max_api_concurrency,
            "frame_cache_mb": pol.frame_cache_mb,
            "timeline_media_cache_entries": pol.timeline_media_cache_entries,
            "prefer_gpu_asr": pol.prefer_gpu_asr,
            "prefer_nvenc": pol.prefer_nvenc,
            "note": pol.note,
        }


_GLOBAL_GOVERNOR: ResourceGovernor | None = None
_GLOBAL_GOVERNOR_LOCK = threading.Lock()


def get_resource_governor() -> ResourceGovernor:
    global _GLOBAL_GOVERNOR
    with _GLOBAL_GOVERNOR_LOCK:
        if _GLOBAL_GOVERNOR is None:
            _GLOBAL_GOVERNOR = ResourceGovernor()
        return _GLOBAL_GOVERNOR
