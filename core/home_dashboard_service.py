from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.models import Project
from core.subprocess_utils import no_window_kwargs

# ==============================================================================
# 01. DESIGN SYSTEM TẬP TRUNG CHO TRANG CHỦ DEMO98 VIETSUB
# ==============================================================================
HOME_DESIGN_TOKENS: dict[str, Any] = {
    "main_bg": "#09090D",
    "bg_secondary": "#101017",
    "sidebar_bg": "#0E0E14",
    "card_bg": "#17171F",
    "card_hover": "#22222D",
    "glass_surface": "#1B1B26",
    "border": "#2C2C38",
    "border_active": "#FF174D",
    "brand_red": "#FF003C",
    "red_highlight": "#FF315F",
    "deep_red": "#8B0026",
    "pink_accent": "#FF3975",
    "purple_accent": "#955CFF",
    "blue_accent": "#438BFF",
    "cyan_accent": "#22D3EE",
    "green_accent": "#2DD4BF",
    "orange_accent": "#FFAA45",
    "text_primary": "#FFFFFF",
    "text_secondary": "#A8A8BA",
    "text_muted": "#818199",
    "radius_banner": 20,
    "radius_card": 16,
    "radius_button": 10,
    "grid_gap": 16,
    "font_family": "'Be Vietnam Pro', 'Inter', 'Segoe UI', sans-serif",
}

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".flv"})
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".wav", ".mp3", ".flac", ".aac", ".m4a", ".ogg", ".opus"})
SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({".srt", ".ass", ".ssa", ".vtt", ".txt"})


# ==============================================================================
# 02. QUẢN LÝ TRẠNG THÁI DỰ ÁN GẦN ĐÂY (GHIM · YÊU THÍCH · ẨN · THUMBNAIL RIÊNG)
# ==============================================================================
class HomeProjectPrefsStore:
    """Lưu trạng thái hiển thị dự án trên Trang chủ (KHÔNG xóa dự án hay video gốc khi ẩn)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or (Path("data") / "home_project_prefs.json"))
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
                        return
                except Exception:
                    pass
            self._data = {}

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, project_key: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._data.get(str(project_key), {}))

    def update(self, project_key: str, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            entry = dict(self._data.get(str(project_key), {}))
            entry.update(kwargs)
            self._data[str(project_key)] = entry
        self.save()
        return entry

    def toggle_flag(self, project_key: str, flag: str) -> bool:
        cur = bool(self.get(project_key).get(flag, False))
        self.update(project_key, **{flag: not cur})
        return not cur


# ==============================================================================
# 03. DỊCH VỤ METADATA & THUMBNAIL VIDEO TỰ ĐỘNG (FFPROBE + FFMPEG + CACHE)
# ==============================================================================
@dataclass
class MediaMetadata:
    source_path: str = ""
    exists: bool = False
    media_type: str = "srt"  # "video" | "srt_with_video" | "srt" | "audio" | "edit"
    linked_video_path: str = ""
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    rotation: int = 0
    format_label: str = ""
    resolution_label: str = ""
    is_vertical: bool = False
    thumbnail_path: str = ""
    hover_frames: list[str] = field(default_factory=list)


def format_duration_hms(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_relative_time_vi(iso_str: str) -> str:
    """Chuyển timestamp ISO sang chuỗi tương đối thân thiện (VD: '15 phút trước')."""
    s = (iso_str or "").strip()
    if not s:
        return "Vừa xong"
    try:
        from datetime import datetime, timezone

        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta = max(0, int((now - dt).total_seconds()))
        if delta < 60:
            return "Vừa xong"
        if delta < 3600:
            return f"{delta // 60} phút trước"
        if delta < 86400:
            return f"{delta // 3600} giờ trước"
        if delta < 86400 * 7:
            return f"{delta // 86400} ngày trước"
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return s[:10]


def classify_project_media(project: Project) -> tuple[str, Path | None, Path | None]:
    """
    Phân loại chính xác loại dự án:
    - Trả về (media_type, source_path_or_none, linked_video_path_or_none)
    - KHÔNG gán nhầm thumbnail chỉ vì trùng tên; chỉ liên kết video cùng thư mục khi cùng stem chính xác.
    """
    raw_src = (project.source_path or "").strip()
    src = Path(raw_src) if raw_src else None
    fmt = (project.source_format or "").lower().strip().lstrip(".")
    ext = src.suffix.lower() if src is not None else ""

    if ext in VIDEO_EXTENSIONS or fmt in {"mp4", "mkv", "mov", "avi", "webm"}:
        return "video", src, src
    if ext in AUDIO_EXTENSIONS or fmt in {"wav", "mp3", "flac", "aac", "m4a", "ogg"}:
        return "audio", src, None
    if fmt in {"edit", "timeline", "project"}:
        return "edit", src, (src if (src and ext in VIDEO_EXTENSIONS) else None)

    # Dự án SRT/ASS/VTT: kiểm tra xem có video nguồn cùng thư mục và cùng tên gốc (exact stem) không
    if src is not None and src.parent.is_dir():
        for vext in (".mp4", ".mkv", ".mov", ".webm", ".avi"):
            cand = src.with_suffix(vext)
            if cand.is_file():
                return "srt_with_video", src, cand
    return "srt", src, None


class HomeThumbnailService:
    """
    Thumbnail & Metadata Service dùng chung cho Trang chủ:
    - Đọc metadata bằng FFprobe (thời lượng, độ phân giải, chiều xoay).
    - Chọn khung hình rõ nét nhất trong các mốc 10%, 25%, 50%, 75% (tránh khung đen/trắng).
    - Video dọc tự giữ tỷ lệ gốc + nền mờ hai bên chuẩn 16:9 (không kéo méo).
    - Giới hạn tối đa 2 tiến trình FFmpeg song song + cache bền vững theo (path, mtime, size).
    """

    def __init__(
        self,
        cache_dir: Path | None = None,
        audio_engine: AudioEngine | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir or (Path("data") / "cache" / "thumbnails"))
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.audio_engine = audio_engine or AudioEngine()
        self._ff_sem = threading.Semaphore(2)
        self._meta_cache: dict[str, MediaMetadata] = {}
        self._meta_lock = threading.Lock()

    def _ffmpeg(self) -> str:
        return str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")

    def _ffprobe(self) -> str:
        ff = Path(self._ffmpeg())
        cand = ff.with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if cand.is_file():
            return str(cand)
        return shutil.which("ffprobe") or "ffprobe"

    def _fingerprint(self, path: Path) -> str:
        try:
            st = path.stat()
            raw = f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}"
        except OSError:
            raw = str(path)
        return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]

    def probe_media(self, media_path: Path) -> MediaMetadata:
        p = Path(media_path)
        meta = MediaMetadata(source_path=str(p), exists=p.is_file(), format_label=p.suffix.lstrip(".").upper())
        if not p.is_file():
            return meta
        fp = self._fingerprint(p)
        with self._meta_lock:
            cached = self._meta_cache.get(fp)
            if cached is not None:
                return cached

        cmd = [
            self._ffprobe(),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8, check=False, **no_window_kwargs())
            if proc.returncode == 0 and proc.stdout.strip():
                info = json.loads(proc.stdout)
                fmt_info = info.get("format", {}) or {}
                meta.duration_sec = float(fmt_info.get("duration") or 0.0)
                for st in info.get("streams", []) or []:
                    if st.get("codec_type") == "video" and meta.width == 0:
                        w = int(st.get("width") or 0)
                        h = int(st.get("height") or 0)
                        rot = 0
                        tags = st.get("tags") or {}
                        if "rotate" in tags:
                            try:
                                rot = int(tags["rotate"])
                            except Exception:
                                rot = 0
                        for sd in st.get("side_data_list") or []:
                            if "rotation" in sd:
                                try:
                                    rot = int(sd["rotation"])
                                except Exception:
                                    pass
                        if abs(rot) in (90, 270):
                            w, h = h, w
                        meta.width = w
                        meta.height = h
                        meta.rotation = rot
                        meta.is_vertical = (h > w > 0)
                        if h >= 2160 or w >= 3840:
                            meta.resolution_label = "4K"
                        elif h >= 1440 or w >= 2560:
                            meta.resolution_label = "2K"
                        elif h >= 1080 or w >= 1920:
                            meta.resolution_label = "1080p"
                        elif h >= 720 or w >= 1280:
                            meta.resolution_label = "720p"
                        elif h > 0:
                            meta.resolution_label = f"{h}p"
        except Exception:
            pass

        with self._meta_lock:
            if len(self._meta_cache) > 512:
                self._meta_cache.clear()
            self._meta_cache[fp] = meta
        return meta

    @staticmethod
    def _frame_visual_score(img_path: Path) -> float:
        """Chấm điểm độ rõ & tránh khung hình đen/trắng hoàn toàn bằng QImage (không cần numpy/cv2)."""
        try:
            from PySide6.QtGui import QImage

            im = QImage(str(img_path))
            if im.isNull():
                return -1.0
            small = im.scaled(64, 36)
            vals: list[float] = []
            for y in range(0, small.height(), 2):
                for x in range(0, small.width(), 2):
                    c = small.pixelColor(x, y)
                    luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
                    vals.append(luma)
            if not vals:
                return -1.0
            mean = sum(vals) / len(vals)
            var = sum((v - mean) ** 2 for v in vals) / len(vals)
            # Phạt nặng khung hình gần như đen (<18) hoặc trắng tinh (>240)
            if mean < 18.0 or mean > 240.0:
                return var * 0.1
            return var + min(mean, 255.0 - mean) * 1.5
        except Exception:
            return 1.0

    def extract_thumbnail_at_sec(
        self,
        video_path: Path,
        sec: float,
        *,
        out_path: Path | None = None,
        width: int = 480,
        height: int = 270,
        is_vertical: bool = False,
    ) -> Path | None:
        src = Path(video_path)
        if not src.is_file():
            return None
        fp = self._fingerprint(src)
        dst = out_path or (self.cache_dir / f"{fp}_at_{int(sec * 10)}.jpg")
        dst.parent.mkdir(parents=True, exist_ok=True)

        # Video dọc: tạo nền mờ 16:9 hai bên + đặt khung dọc nguyên tỷ lệ ở giữa (KHÔNG kéo méo!)
        if is_vertical:
            vf = (
                f"split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},boxblur=18:4[bg2];"
                f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2"
            )
            vf_args = ["-filter_complex", vf]
        else:
            vf_args = [
                "-vf",
                f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
            ]

        cmd = [
            self._ffmpeg(),
            "-y",
            "-ss",
            f"{max(0.0, sec):.2f}",
            "-i",
            str(src),
            "-frames:v",
            "1",
            *vf_args,
            "-q:v",
            "3",
            str(dst),
        ]
        with self._ff_sem:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12, check=False, **no_window_kwargs())
        if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 256:
            return dst
        return None

    def get_or_create_video_thumbnail(self, video_path: Path, *, width: int = 480, height: int = 270) -> tuple[Path | None, MediaMetadata]:
        """Lấy thumbnail từ cache hoặc tự phân tích 10% / 25% / 50% / 75% chọn khung hình đẹp nhất."""
        src = Path(video_path)
        meta = self.probe_media(src)
        if not src.is_file():
            return None, meta
        fp = self._fingerprint(src)
        final_thumb = self.cache_dir / f"{fp}_{width}x{height}.jpg"
        if final_thumb.is_file() and final_thumb.stat().st_size > 256:
            meta.thumbnail_path = str(final_thumb)
            return final_thumb, meta

        dur = meta.duration_sec
        ratios = (0.10, 0.25, 0.50, 0.75) if dur >= 4.0 else (0.25,)
        best_path: Path | None = None
        best_score = -999.0
        tmp_cands: list[Path] = []
        for idx, r in enumerate(ratios):
            ts = max(0.2, dur * r) if dur > 0.5 else 0.0
            cand = self.cache_dir / f"{fp}_cand{idx}.jpg"
            res = self.extract_thumbnail_at_sec(src, ts, out_path=cand, width=width, height=height, is_vertical=meta.is_vertical)
            if res is not None:
                tmp_cands.append(res)
                sc = self._frame_visual_score(res)
                if sc > best_score:
                    best_score = sc
                    best_path = res

        if best_path is not None and best_path.is_file():
            shutil.copy2(best_path, final_thumb)
            meta.thumbnail_path = str(final_thumb)
        for c in tmp_cands:
            try:
                if c.is_file():
                    c.unlink()
            except OSError:
                pass
        return (final_thumb if final_thumb.is_file() else None), meta

    def get_or_create_hover_preview_frames(self, video_path: Path, count: int = 5) -> list[Path]:
        """Tạo 5 khung hình nhẹ (320x180) rải đều video để xem trước Hover 3-5s mượt mà không tốn decoder."""
        src = Path(video_path)
        if not src.is_file():
            return []
        meta = self.probe_media(src)
        fp = self._fingerprint(src)
        out: list[Path] = []
        dur = max(1.0, meta.duration_sec)
        for i in range(count):
            dst = self.cache_dir / f"{fp}_hp{i}.jpg"
            if not (dst.is_file() and dst.stat().st_size > 256):
                ts = dur * (0.12 + 0.72 * (i / max(1, count - 1)))
                self.extract_thumbnail_at_sec(src, ts, out_path=dst, width=320, height=180, is_vertical=meta.is_vertical)
            if dst.is_file() and dst.stat().st_size > 256:
                out.append(dst)
        return out


# ==============================================================================
# 04. SYSTEM MONITOR THỰC TẾ (CPU · RAM · GPU/VRAM · Ổ ĐĨA · 5 TRẠNG THÁI AI)
# ==============================================================================
@dataclass
class SystemMetricsSnapshot:
    cpu_name: str = "CPU"
    cpu_cores: int = 0
    cpu_threads: int = 0
    cpu_percent: float = 0.0
    ram_used_gb: float = 0.0
    ram_free_gb: float = 0.0
    ram_total_gb: float = 0.0
    ram_percent: float = 0.0
    gpu_name: str = "Chưa phát hiện GPU rời"
    gpu_percent: float | None = None
    vram_used_gb: float = 0.0
    vram_total_gb: float = 0.0
    gpu_accel_ready: bool = False
    disk_used_gb: float = 0.0
    disk_free_gb: float = 0.0
    disk_total_gb: float = 0.0
    disk_percent: float = 0.0
    # Trạng thái 5 thành phần AI: tuple(status_code, label) với status_code in ("ok", "warn", "error", "none")
    ai_statuses: dict[str, tuple[str, str]] = field(default_factory=dict)


class _WinCpuSampler:
    """Đo % CPU thực tế qua Win32 GetSystemTimes (không cần psutil, ~0.05ms mỗi lần gọi)."""

    def __init__(self) -> None:
        self._prev: tuple[int, int, int] | None = None
        self._cpu_name: str | None = None

    def get_cpu_name(self) -> str:
        if self._cpu_name:
            return self._cpu_name
        if sys.platform == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                    val, _ = winreg.QueryValueEx(k, "ProcessorNameString")
                    if val:
                        self._cpu_name = " ".join(str(val).split())
                        return self._cpu_name
            except Exception:
                pass
        self._cpu_name = platform.processor() or "CPU"
        return self._cpu_name

    def sample_percent(self) -> float:
        if sys.platform != "win32":
            return 0.0
        try:
            class _FILETIME(ctypes.Structure):
                _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return 0.0
            i_val = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
            k_val = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
            u_val = (user.dwHighDateTime << 32) | user.dwLowDateTime
            if self._prev is None:
                self._prev = (i_val, k_val, u_val)
                return 0.0
            di = i_val - self._prev[0]
            dk = k_val - self._prev[1]
            du = u_val - self._prev[2]
            self._prev = (i_val, k_val, u_val)
            total = dk + du
            if total <= 0:
                return 0.0
            busy = max(0, total - di)
            return round(min(100.0, max(0.0, busy * 100.0 / total)), 1)
        except Exception:
            return 0.0


_CPU_SAMPLER = _WinCpuSampler()
_GPU_CACHE: tuple[float, dict[str, Any]] = (0.0, {})


def _probe_nvidia_smi_cached() -> dict[str, Any]:
    """Đọc GPU thực tế từ nvidia-smi (cache 4s, không load model AI hay torch)."""
    global _GPU_CACHE
    now = time.monotonic()
    if now - _GPU_CACHE[0] < 3.5 and _GPU_CACHE[1]:
        return _GPU_CACHE[1]
    res: dict[str, Any] = {}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            p = subprocess.run(
                [smi, "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=1.8,
                check=False,
                **no_window_kwargs(),
            )
            if p.returncode == 0 and p.stdout.strip():
                parts = [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]
                if len(parts) >= 4:
                    res = {
                        "name": parts[0],
                        "util": float(parts[1]) if parts[1].replace(".", "", 1).isdigit() else None,
                        "used_gb": round(float(parts[2]) / 1024.0, 2),
                        "total_gb": round(float(parts[3]) / 1024.0, 2),
                        "ready": True,
                    }
        except Exception:
            pass
    _GPU_CACHE = (now, res)
    return res


def collect_system_metrics(
    root_dir: Path | None = None,
    *,
    audio_engine: AudioEngine | None = None,
    has_api_key: bool | None = None,
) -> SystemMetricsSnapshot:
    """Thu thập toàn bộ thông số phần cứng & trạng thái 5 thành phần AI thực tế (KHÔNG load model AI)."""
    base = Path(root_dir or Path.cwd())
    snap = SystemMetricsSnapshot()
    snap.cpu_name = _CPU_SAMPLER.get_cpu_name()
    threads = os.cpu_count() or 1
    snap.cpu_threads = threads
    snap.cpu_cores = max(1, threads // 2)
    snap.cpu_percent = _CPU_SAMPLER.sample_percent()

    # RAM
    if sys.platform == "win32":
        try:
            class _MS(ctypes.Structure):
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

            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                tot = ms.ullTotalPhys / (1024**3)
                avail = ms.ullAvailPhys / (1024**3)
                used = max(0.0, tot - avail)
                snap.ram_total_gb = round(tot, 1)
                snap.ram_free_gb = round(avail, 1)
                snap.ram_used_gb = round(used, 1)
                snap.ram_percent = float(ms.dwMemoryLoad)
        except Exception:
            pass

    # GPU & VRAM
    g = _probe_nvidia_smi_cached()
    if g:
        snap.gpu_name = str(g["name"])
        snap.gpu_percent = g.get("util")
        snap.vram_used_gb = float(g.get("used_gb", 0.0))
        snap.vram_total_gb = float(g.get("total_gb", 0.0))
        snap.gpu_accel_ready = bool(g.get("ready", False))

    # Disk
    try:
        du = shutil.disk_usage(str(base))
        snap.disk_total_gb = round(du.total / (1024**3), 1)
        snap.disk_free_gb = round(du.free / (1024**3), 1)
        snap.disk_used_gb = round((du.total - du.free) / (1024**3), 1)
        snap.disk_percent = round((du.total - du.free) * 100.0 / max(1, du.total), 1)
    except Exception:
        pass

    # 5 trạng thái AI thực tế (KHÔNG load model vào RAM/VRAM)
    ae = audio_engine or AudioEngine()
    ff_ok = bool(ae._resolve_ffmpeg())
    whisper_dir = base / "models" / "stt_whisper"
    has_whisper = whisper_dir.is_dir() and any(whisper_dir.iterdir())
    tts_dir = base / "models" / "tts"
    has_tts_models = tts_dir.is_dir() and any(tts_dir.iterdir())

    snap.ai_statuses = {
        "FFmpeg": ("ok", "Hoạt động") if ff_ok else ("error", "Thiếu FFmpeg"),
        "Whisper": ("ok", "Đã cài sẵn") if has_whisper else ("warn", "Chưa tải model"),
        "Translation API": (
            ("ok", "Đã cấu hình")
            if has_api_key is True
            else ("warn", "Cần kiểm tra API")
        ),
        "TTS Engine": ("ok", "Sẵn sàng") if (has_tts_models or ff_ok) else ("warn", "Cần thiết lập"),
        "GPU Acceleration": (
            ("ok", f"CUDA · {snap.vram_total_gb:.0f}GB")
            if snap.gpu_accel_ready
            else ("none", "Chế độ CPU")
        ),
    }
    return snap
