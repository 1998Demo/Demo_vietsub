from __future__ import annotations

import ctypes
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from core.subprocess_utils import no_window_kwargs


# ---------------------------------------------------------------------------
# Native Windows System Telemetry (không phụ thuộc psutil, <0.2ms mỗi lần đọc)
# ---------------------------------------------------------------------------

class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def _ft_to_int(ft: _FILETIME) -> int:
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def read_memory_stats() -> dict[str, float | None]:
    """Đọc RAM hệ thống & RAM tiến trình hiện tại bằng Win32 API thật (trả None nếu không đọc được)."""
    out: dict[str, float | None] = {
        "ram_total_gb": None,
        "ram_avail_gb": None,
        "ram_used_gb": None,
        "ram_used_pct": None,
        "process_rss_mb": None,
        "process_private_mb": None,
    }
    if sys.platform == "win32":
        try:
            ms = _MEMORYSTATUSEX()
            ms.dwLength = ctypes.sizeof(ms)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                tot = ms.ullTotalPhys / (1024 ** 3)
                avail = ms.ullAvailPhys / (1024 ** 3)
                out["ram_total_gb"] = round(tot, 2)
                out["ram_avail_gb"] = round(avail, 2)
                out["ram_used_gb"] = round(max(0.0, tot - avail), 2)
                out["ram_used_pct"] = float(ms.dwMemoryLoad)
        except Exception:
            pass
        try:
            pmc = _PROCESS_MEMORY_COUNTERS_EX()
            pmc.cb = ctypes.sizeof(pmc)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            h = k32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                out["process_rss_mb"] = round(pmc.WorkingSetSize / (1024 * 1024), 2)
                out["process_private_mb"] = round(pmc.PrivateUsage / (1024 * 1024), 2)
        except Exception:
            pass
        return out
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        out["ram_total_gb"] = round(vm.total / (1024 ** 3), 2)
        out["ram_avail_gb"] = round(vm.available / (1024 ** 3), 2)
        out["ram_used_gb"] = round((vm.total - vm.available) / (1024 ** 3), 2)
        out["ram_used_pct"] = round(float(vm.percent), 1)
        mi = psutil.Process().memory_info()
        out["process_rss_mb"] = round(mi.rss / (1024 * 1024), 2)
    except Exception:
        pass
    return out


class _SystemCPUSampler:
    """Đo % CPU hệ thống bằng GetSystemTimes (delta chuẩn, không block sleep)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev: tuple[int, int, int] | None = None
        self._last_pct: float | None = None

    def sample(self) -> float | None:
        if sys.platform != "win32":
            return None
        with self._lock:
            try:
                idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
                if not ctypes.windll.kernel32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
                ):
                    return self._last_pct
                cur = (_ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user))
                if self._prev is None:
                    self._prev = cur
                    return self._last_pct
                d_idle = cur[0] - self._prev[0]
                d_kernel = cur[1] - self._prev[1]
                d_user = cur[2] - self._prev[2]
                self._prev = cur
                total = d_kernel + d_user
                if total <= 0:
                    return self._last_pct
                busy = max(0, total - d_idle)
                pct = max(0.0, min(100.0, (busy / total) * 100.0))
                self._last_pct = round(pct, 1)
                return self._last_pct
            except Exception:
                return self._last_pct


@dataclass
class GPULiveStats:
    available: bool = False
    name: str = "Không khả dụng"
    driver: str = "Không khả dụng"
    gpu_util_pct: float | None = None
    enc_util_pct: float | None = None
    dec_util_pct: float | None = None
    vram_used_mb: int | None = None
    vram_free_mb: int | None = None
    vram_total_mb: int | None = None
    temp_c: int | None = None
    compute_cap: str = ""
    sampled_at: float = 0.0


def query_nvidia_live_stats(timeout_sec: float = 2.0) -> GPULiveStats:
    """Đọc số liệu GPU NVIDIA thật bằng nvidia-smi (chỉ gọi ở luồng nền, không bao giờ trên UI thread)."""
    stats = GPULiveStats(sampled_at=time.monotonic())
    if not shutil.which("nvidia-smi"):
        return stats
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.free,memory.total,temperature.gpu,compute_cap",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            **no_window_kwargs(),
        )
        if r.returncode != 0 or not r.stdout.strip():
            return stats
        parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 9:
            return stats

        def _f(v: str) -> float | None:
            try:
                return float(v)
            except Exception:
                return None

        def _i(v: str) -> int | None:
            try:
                return int(round(float(v)))
            except Exception:
                return None

        stats.available = True
        stats.name = parts[0]
        stats.driver = parts[1]
        stats.gpu_util_pct = _f(parts[2])
        stats.enc_util_pct = _f(parts[3])
        stats.dec_util_pct = _f(parts[4])
        stats.vram_used_mb = _i(parts[5])
        stats.vram_free_mb = _i(parts[6])
        stats.vram_total_mb = _i(parts[7])
        stats.temp_c = _i(parts[8])
        stats.compute_cap = parts[9] if len(parts) > 9 else ""
    except Exception:
        pass
    return stats


# ---------------------------------------------------------------------------
# Metric Window (Avg / P95 / P99 / Max)
# ---------------------------------------------------------------------------

def compute_latency_summary(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"count": 0, "avg_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
    s = sorted(samples)
    n = len(s)
    return {
        "count": n,
        "avg_ms": round(statistics.mean(s), 2),
        "p95_ms": round(s[min(n - 1, int(n * 0.95))], 2),
        "p99_ms": round(s[min(n - 1, int(n * 0.99))], 2),
        "max_ms": round(s[-1], 2),
    }


@dataclass
class PerfSnapshot:
    cpu_pct: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    ram_used_pct: float | None = None
    process_rss_mb: float | None = None
    gpu_name: str = "Không khả dụng"
    gpu_util_pct: float | None = None
    vram_used_mb: int | None = None
    vram_total_mb: int | None = None
    preview_fps: float | None = None
    dropped_frames: int = 0
    ui_latency_ms: float | None = None
    ui_latency_p95_ms: float | None = None
    ui_latency_p99_ms: float | None = None
    ai_engine: str = "Chờ tác vụ"
    active_device: str = "Tự động"
    active_workers: int = 0
    queued_tasks: int = 0
    active_subprocesses: int = 0
    cache_size_mb: float | None = None
    processing_speed: str = "Chờ tác vụ"
    eta_text: str = "—"
    freeze_count: int = 0
    max_freeze_ms: float = 0.0
    health_level: str = "green"  # green | yellow | red
    health_reason: str = "Hoạt động ổn định"
    api_last_latency_ms: float | None = None
    module_stats: dict[str, dict[str, float]] = field(default_factory=dict)


class PerformanceProfiler:
    """Hệ thống Performance Profiler tập trung toàn ứng dụng DM Tool (§03 & §16).

    - Thu thập độ trễ theo module (avg, P95, P99, max).
    - Theo dõi Preview FPS, dropped frames, UI latency, API latency, AI engine, active device.
    - Đọc CPU/RAM/GPU/VRAM thật (GPU chạy ở thread nền throttled >= 2s, KHÔNG bao giờ chặn UI).
    """

    def __init__(self, max_samples_per_metric: int = 240) -> None:
        self._lock = threading.RLock()
        self._max_samples = max_samples_per_metric
        self._metrics: dict[str, deque[float]] = {}
        self._cpu_sampler = _SystemCPUSampler()
        self._gpu_stats = GPULiveStats()
        self._gpu_polling = False
        self._gpu_last_poll_mono = 0.0

        # Live operational telemetry
        self._preview_frame_times: deque[float] = deque(maxlen=90)
        self._dropped_frames: int = 0
        self._ai_engine: str = "Chờ tác vụ"
        self._active_device: str = "Tự động"
        self._active_workers: int = 0
        self._queued_tasks: int = 0
        self._processing_speed: str = "Chờ tác vụ"
        self._eta_text: str = "—"
        self._active_module: str = "Idle"
        self._freeze_count: int = 0
        self._max_freeze_ms: float = 0.0
        self._api_last_latency_ms: float | None = None
        self._cache_dirs: list[Path] = []
        self._cached_cache_mb: float | None = None
        self._cache_last_scan_mono: float = 0.0

    def register_cache_dir(self, path: Path) -> None:
        p = Path(path)
        with self._lock:
            if p not in self._cache_dirs:
                self._cache_dirs.append(p)

    def record_ms(self, metric_name: str, elapsed_ms: float) -> None:
        val = max(0.0, float(elapsed_ms))
        with self._lock:
            buf = self._metrics.get(metric_name)
            if buf is None:
                buf = deque(maxlen=self._max_samples)
                self._metrics[metric_name] = buf
            buf.append(val)

    @contextmanager
    def measure(self, metric_name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.record_ms(metric_name, (time.perf_counter() - t0) * 1000.0)

    def record_ui_lag(self, lag_ms: float, *, is_freeze: bool = False) -> None:
        self.record_ms("ui_event_loop_lag", lag_ms)
        if is_freeze:
            with self._lock:
                self._freeze_count += 1
                if lag_ms > self._max_freeze_ms:
                    self._max_freeze_ms = round(float(lag_ms), 1)

    def record_preview_frame(self, dropped: int = 0) -> None:
        now = time.monotonic()
        with self._lock:
            self._preview_frame_times.append(now)
            if dropped > 0:
                self._dropped_frames += int(dropped)

    def reset_preview_counters(self) -> None:
        with self._lock:
            self._preview_frame_times.clear()
            self._dropped_frames = 0

    def record_api_latency(self, latency_ms: float, stage: str = "openai_api") -> None:
        self.record_ms(stage, latency_ms)
        with self._lock:
            self._api_last_latency_ms = round(float(latency_ms), 1)

    def set_runtime_state(
        self,
        *,
        ai_engine: str | None = None,
        active_device: str | None = None,
        active_workers: int | None = None,
        queued_tasks: int | None = None,
        processing_speed: str | None = None,
        eta_text: str | None = None,
        active_module: str | None = None,
    ) -> None:
        with self._lock:
            if ai_engine is not None:
                self._ai_engine = str(ai_engine)
            if active_device is not None:
                self._active_device = str(active_device)
            if active_workers is not None:
                self._active_workers = max(0, int(active_workers))
            if queued_tasks is not None:
                self._queued_tasks = max(0, int(queued_tasks))
            if processing_speed is not None:
                self._processing_speed = str(processing_speed)
            if eta_text is not None:
                self._eta_text = str(eta_text)
            if active_module is not None:
                self._active_module = str(active_module)

    def active_module(self) -> str:
        with self._lock:
            return self._active_module

    def _trigger_gpu_poll_async(self, min_interval_sec: float = 2.0) -> None:
        now = time.monotonic()
        with self._lock:
            if self._gpu_polling or (now - self._gpu_last_poll_mono) < min_interval_sec:
                return
            self._gpu_polling = True
            self._gpu_last_poll_mono = now

        def _bg() -> None:
            try:
                gs = query_nvidia_live_stats(timeout_sec=2.0)
                with self._lock:
                    self._gpu_stats = gs
            finally:
                with self._lock:
                    self._gpu_polling = False

        threading.Thread(target=_bg, name="dm-gpu-telemetry", daemon=True).start()

    def _trigger_cache_scan_async(self, min_interval_sec: float = 10.0) -> None:
        now = time.monotonic()
        with self._lock:
            if (now - self._cache_last_scan_mono) < min_interval_sec or not self._cache_dirs:
                return
            self._cache_last_scan_mono = now
            dirs = list(self._cache_dirs)

        def _bg() -> None:
            total = 0
            for d in dirs:
                if not d.exists():
                    continue
                try:
                    for p in d.rglob("*"):
                        if p.is_file():
                            try:
                                total += p.stat().st_size
                            except OSError:
                                pass
                except Exception:
                    pass
            with self._lock:
                self._cached_cache_mb = round(total / (1024 * 1024), 2)

        threading.Thread(target=_bg, name="dm-cache-scan", daemon=True).start()

    def get_preview_fps(self) -> float | None:
        now = time.monotonic()
        with self._lock:
            # Chỉ giữ frame trong 2.5 giây gần nhất
            recent = [t for t in self._preview_frame_times if (now - t) <= 2.5]
            if len(recent) < 2:
                return None
            span = recent[-1] - recent[0]
            if span <= 0.05:
                return None
            return round((len(recent) - 1) / span, 1)

    def snapshot(self, *, poll_gpu: bool = True) -> PerfSnapshot:
        if poll_gpu:
            self._trigger_gpu_poll_async()
            self._trigger_cache_scan_async()

        cpu_pct = self._cpu_sampler.sample()
        mem = read_memory_stats()

        try:
            from core.subprocess_utils import count_active_subprocesses

            sub_cnt = count_active_subprocesses()
        except Exception:
            sub_cnt = 0

        with self._lock:
            gs = self._gpu_stats
            mod_stats = {k: compute_latency_summary(list(v)) for k, v in self._metrics.items()}
            ui_lag = mod_stats.get("ui_event_loop_lag")
            ui_avg = ui_lag["avg_ms"] if ui_lag and ui_lag["count"] > 0 else None
            ui_p95 = ui_lag["p95_ms"] if ui_lag and ui_lag["count"] > 0 else None
            ui_p99 = ui_lag["p99_ms"] if ui_lag and ui_lag["count"] > 0 else None

            snap = PerfSnapshot(
                cpu_pct=cpu_pct,
                ram_used_gb=mem.get("ram_used_gb"),
                ram_total_gb=mem.get("ram_total_gb"),
                ram_used_pct=mem.get("ram_used_pct"),
                process_rss_mb=mem.get("process_rss_mb"),
                gpu_name=gs.name if gs.available else "Không khả dụng",
                gpu_util_pct=gs.gpu_util_pct if gs.available else None,
                vram_used_mb=gs.vram_used_mb if gs.available else None,
                vram_total_mb=gs.vram_total_mb if gs.available else None,
                preview_fps=self.get_preview_fps(),
                dropped_frames=self._dropped_frames,
                ui_latency_ms=ui_avg,
                ui_latency_p95_ms=ui_p95,
                ui_latency_p99_ms=ui_p99,
                ai_engine=self._ai_engine,
                active_device=self._active_device,
                active_workers=self._active_workers,
                queued_tasks=self._queued_tasks,
                active_subprocesses=sub_cnt,
                cache_size_mb=self._cached_cache_mb,
                processing_speed=self._processing_speed,
                eta_text=self._eta_text,
                freeze_count=self._freeze_count,
                max_freeze_ms=self._max_freeze_ms,
                api_last_latency_ms=self._api_last_latency_ms,
                module_stats=mod_stats,
            )

        # Đánh giá màu sức khỏe: Xanh / Vàng / Đỏ
        reasons: list[str] = []
        level = "green"
        if snap.max_freeze_ms >= 2000 or (snap.ram_used_pct is not None and snap.ram_used_pct >= 92.0):
            level = "red"
            if snap.max_freeze_ms >= 2000:
                reasons.append(f"Đứng hình {snap.max_freeze_ms:.0f} ms")
            if snap.ram_used_pct is not None and snap.ram_used_pct >= 92.0:
                reasons.append(f"RAM rất cao ({snap.ram_used_pct:.0f}%)")
        elif (
            (snap.ui_latency_p95_ms is not None and snap.ui_latency_p95_ms >= 100.0)
            or (snap.cpu_pct is not None and snap.cpu_pct >= 85.0)
            or (snap.ram_used_pct is not None and snap.ram_used_pct >= 82.0)
            or (
                snap.vram_used_mb is not None
                and snap.vram_total_mb
                and (snap.vram_used_mb / max(1, snap.vram_total_mb)) >= 0.88
            )
        ):
            level = "yellow"
            if snap.ui_latency_p95_ms is not None and snap.ui_latency_p95_ms >= 100.0:
                reasons.append(f"Độ trễ UI P95 {snap.ui_latency_p95_ms:.0f} ms")
            if snap.cpu_pct is not None and snap.cpu_pct >= 85.0:
                reasons.append(f"CPU cao ({snap.cpu_pct:.0f}%)")
            if snap.ram_used_pct is not None and snap.ram_used_pct >= 82.0:
                reasons.append(f"RAM cao ({snap.ram_used_pct:.0f}%)")
            if snap.vram_used_mb is not None and snap.vram_total_mb and (snap.vram_used_mb / max(1, snap.vram_total_mb)) >= 0.88:
                reasons.append("VRAM gần đầy")

        snap.health_level = level
        snap.health_reason = " · ".join(reasons) if reasons else "Hoạt động ổn định"
        return snap

    def export_diagnostic_report(self, target_path: Path) -> Path:
        """Xuất báo cáo chẩn đoán hiệu năng đầy đủ dạng JSON (không chứa API key/mật khẩu/token)."""
        snap = self.snapshot(poll_gpu=True)
        payload = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "threads_active": threading.active_count(),
            "health": {"level": snap.health_level, "reason": snap.health_reason},
            "system": {
                "cpu_pct": snap.cpu_pct,
                "ram_used_gb": snap.ram_used_gb,
                "ram_total_gb": snap.ram_total_gb,
                "ram_used_pct": snap.ram_used_pct,
                "process_rss_mb": snap.process_rss_mb,
                "gpu_name": snap.gpu_name,
                "gpu_util_pct": snap.gpu_util_pct,
                "vram_used_mb": snap.vram_used_mb,
                "vram_total_mb": snap.vram_total_mb,
            },
            "runtime": {
                "preview_fps": snap.preview_fps,
                "dropped_frames": snap.dropped_frames,
                "ui_latency_ms": snap.ui_latency_ms,
                "ui_latency_p95_ms": snap.ui_latency_p95_ms,
                "ui_latency_p99_ms": snap.ui_latency_p99_ms,
                "ai_engine": snap.ai_engine,
                "active_device": snap.active_device,
                "active_workers": snap.active_workers,
                "queued_tasks": snap.queued_tasks,
                "active_subprocesses": snap.active_subprocesses,
                "cache_size_mb": snap.cache_size_mb,
                "freeze_count": snap.freeze_count,
                "max_freeze_ms": snap.max_freeze_ms,
                "api_last_latency_ms": snap.api_last_latency_ms,
            },
            "modules": snap.module_stats,
        }
        p = Path(target_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p


_GLOBAL_PROFILER: PerformanceProfiler | None = None
_GLOBAL_PROFILER_LOCK = threading.Lock()


def get_perf_profiler() -> PerformanceProfiler:
    global _GLOBAL_PROFILER
    with _GLOBAL_PROFILER_LOCK:
        if _GLOBAL_PROFILER is None:
            _GLOBAL_PROFILER = PerformanceProfiler()
        return _GLOBAL_PROFILER


class LRUMemoryCache:
    """Bộ nhớ đệm LRU có giới hạn dung lượng thích ứng theo RAM (§12)."""

    def __init__(self, max_entries: int = 16, max_bytes: int = 128 * 1024 * 1024) -> None:
        self._lock = threading.RLock()
        self._max_entries = max(1, int(max_entries))
        self._max_bytes = max(4 * 1024 * 1024, int(max_bytes))
        self._items: OrderedDict[str, tuple[Any, int]] = OrderedDict()
        self._total_bytes: int = 0
        self._hits: int = 0
        self._misses: int = 0

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                self._misses += 1
                return None
            self._items.move_to_end(key)
            self._hits += 1
            return entry[0]

    def put(self, key: str, value: Any, est_bytes: int = 1024) -> None:
        sz = max(64, int(est_bytes))
        with self._lock:
            if key in self._items:
                _, old_sz = self._items.pop(key)
                self._total_bytes = max(0, self._total_bytes - old_sz)
            self._items[key] = (value, sz)
            self._total_bytes += sz
            while len(self._items) > self._max_entries or (self._total_bytes > self._max_bytes and len(self._items) > 1):
                _, (_, ev_sz) = self._items.popitem(last=False)
                self._total_bytes = max(0, self._total_bytes - ev_sz)

    def remove(self, key: str) -> None:
        with self._lock:
            entry = self._items.pop(key, None)
            if entry is not None:
                self._total_bytes = max(0, self._total_bytes - entry[1])

    def clear(self) -> int:
        with self._lock:
            n = len(self._items)
            self._items.clear()
            self._total_bytes = 0
            return n

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "entries": len(self._items),
                "total_mb": round(self._total_bytes / (1024 * 1024), 2),
                "hits": self._hits,
                "misses": self._misses,
            }
