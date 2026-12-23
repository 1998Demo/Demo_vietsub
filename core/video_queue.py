from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import subprocess
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs

logger = logging.getLogger(__name__)

# 8 trạng thái chuẩn với nhãn tiếng Việt và mã màu Badge
STATUS_META: dict[str, tuple[str, str, str]] = {
    # code: (label_vi, text_color, bg_color)
    "unconfigured": ("Chưa cấu hình", "#9ca3af", "rgba(156, 163, 175, 0.16)"),
    "saved": ("Đã lưu cấu hình", "#22d3ee", "rgba(34, 211, 238, 0.16)"),
    "ready": ("Sẵn sàng xử lý", "#38bdf8", "rgba(56, 189, 248, 0.16)"),
    "waiting": ("Đang chờ", "#facc15", "rgba(250, 204, 21, 0.16)"),
    "processing": ("Đang xử lý", "#fb923c", "rgba(251, 146, 60, 0.18)"),
    "done": ("Hoàn thành", "#4ade80", "rgba(74, 222, 128, 0.16)"),
    "paused": ("Tạm dừng", "#facc15", "rgba(250, 204, 21, 0.16)"),
    "error": ("Lỗi", "#ff1744", "rgba(255, 23, 68, 0.20)"),
}


def natural_sort_key(text: str) -> list[int | str]:
    parts = re.split(r"(\d+)", text.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def format_short_duration(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


@dataclass
class VideoItemConfig:
    """Cấu hình độc lập cho từng video trong Hàng đợi."""

    last_position_ms: int = 0
    video_speed: float = 1.0
    voice_speed_pct: int = 120
    voice_muted: bool = False
    orig_audio_pct: int = 20
    orig_audio_muted: bool = False
    auto_ducking: bool = False
    ducking_reduction_pct: int = 70
    ducking_attack_ms: int = 150
    ducking_release_ms: int = 500
    bgm_path: str = ""
    bgm_volume: float = 0.30
    aspect_ratio: str = "original"
    resolution: str = "1080p"
    fps: int = 60
    chunk_minutes: int = 10
    flip_h: bool = False
    flip_v: bool = False
    fx_filter: bool = False
    fx_sub: bool = False
    fx_chesub: bool = False
    fx_overlay: bool = False
    watermark_text: str = ""
    overlay_text: str = ""
    text_layers: list[dict[str, Any]] = field(default_factory=list)
    sub_masks: list[dict[str, Any]] = field(default_factory=list)
    color_grade: dict[str, Any] = field(default_factory=dict)
    cfg_provider_id: str = "gemini"
    cfg_model_id: str = ""
    cfg_style: str = "youtube_hook"
    cfg_minutes: int = 3
    cfg_notes: str = ""

    def clone(self) -> VideoItemConfig:
        return copy.deepcopy(self)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoItemConfig:
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in (data or {}).items() if k in valid}
        return cls(**filtered)


@dataclass
class VideoQueueItem:
    item_id: str = field(default_factory=lambda: f"vq_{uuid.uuid4().hex[:8]}")
    video_path: str = ""
    display_name: str = ""
    duration_ms: int = 0
    thumb_path: str = ""
    config_saved: bool = False
    status: str = "ready"  # unconfigured | saved | ready | waiting | processing | done | paused | error
    progress_pct: int = 0
    error_message: str = ""
    config: VideoItemConfig = field(default_factory=VideoItemConfig)

    @property
    def path_obj(self) -> Path:
        return Path(self.video_path)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["config"] = self.config.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoQueueItem:
        d = dict(data)
        d["config"] = VideoItemConfig.from_dict(d.get("config") or {})
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in valid})


def _thumb_cache_key(video_path: Path) -> str:
    st = video_path.stat()
    raw = f"{video_path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")
    return hashlib.md5(raw).hexdigest()[:16]


def _probe_video_duration_ms(ffmpeg: Path, video_path: Path) -> int:
    ffprobe = ffmpeg.with_name("ffprobe.exe" if ffmpeg.suffix.lower() == ".exe" else "ffprobe")
    if ffprobe.exists():
        res = subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            **no_window_kwargs(),
        )
        try:
            sec = float((res.stdout or "").strip().splitlines()[0])
            if sec > 0:
                return int(round(sec * 1000.0))
        except Exception:
            pass
    return 0


def extract_smart_thumbnail(
    video_path: Path,
    cache_root: Path | None = None,
    audio_engine: AudioEngine | None = None,
) -> tuple[Path | None, int]:
    """Trích xuất thumbnail 96×128 (hiển thị 48×64 @2x) bằng FFmpeg, tự bỏ qua khung đen đầu video
    bằng bộ lọc `thumbnail=24`, đồng thời lấy thời lượng thực tế và lưu cache đĩa."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return None, 0

    eng = audio_engine or AudioEngine()
    ffmpeg = Path(eng._resolve_ffmpeg()) if hasattr(eng, "_resolve_ffmpeg") else Path(eng.ffmpeg_path)
    dur_ms = _probe_video_duration_ms(ffmpeg, vpath)
    if dur_ms <= 0 and hasattr(eng, "probe_duration_ms"):
        dur_ms = int(eng.probe_duration_ms(vpath))

    root = Path(cache_root) if cache_root else (Path(__file__).resolve().parent.parent / "data" / "cache" / "queue_thumbs")
    root.mkdir(parents=True, exist_ok=True)
    key = _thumb_cache_key(vpath)
    out_jpg = root / f"{key}.jpg"
    meta_json = root / f"{key}.json"

    if out_jpg.exists() and out_jpg.stat().st_size > 200:
        if dur_ms <= 0 and meta_json.exists():
            try:
                dur_ms = int(json.loads(meta_json.read_text(encoding="utf-8")).get("duration_ms", 0))
            except Exception:
                pass
        return out_jpg, dur_ms

    # Nhảy qua 1.5s đầu (nếu video đủ dài) + bộ lọc thumbnail=24 chọn khung hình rõ nét nhất, tránh khung đen
    seek_sec = min(2.0, max(0.0, (dur_ms / 1000.0) * 0.12)) if dur_ms > 2000 else 0.0
    vf = "thumbnail=24,scale=96:128:force_original_aspect_ratio=increase,crop=96:128"
    cmd = [
        str(ffmpeg),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{seek_sec:.2f}",
        "-i",
        str(vpath),
        "-vf",
        vf,
        "-frames:v",
        "1",
        "-q:v",
        "4",
        str(out_jpg),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, timeout=25, **no_window_kwargs())
    if res.returncode != 0 or not out_jpg.exists() or out_jpg.stat().st_size < 100:
        # Dự phòng nếu video rất ngắn (< 24 frames): lấy ngay frame đầu không dùng thumbnail=24
        cmd_fb = [
            str(ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(vpath),
            "-vf",
            "scale=96:128:force_original_aspect_ratio=increase,crop=96:128",
            "-frames:v",
            "1",
            "-q:v",
            "4",
            str(out_jpg),
        ]
        subprocess.run(cmd_fb, capture_output=True, check=False, timeout=25, **no_window_kwargs())

    if out_jpg.exists() and out_jpg.stat().st_size > 100:
        try:
            meta_json.write_text(json.dumps({"duration_ms": dur_ms}), encoding="utf-8")
        except Exception:
            pass
        return out_jpg, dur_ms
    return None, dur_ms


class _ThumbSignals(QObject):
    ready = Signal(str, str, int)  # (item_id, thumb_path, duration_ms)


class _ThumbWorker(QRunnable):
    def __init__(self, item_id: str, video_path: Path, cache_root: Path | None, signals: _ThumbSignals) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.item_id = item_id
        self.video_path = video_path
        self.cache_root = cache_root
        self.signals = signals

    def run(self) -> None:
        try:
            thumb, dur_ms = extract_smart_thumbnail(self.video_path, cache_root=self.cache_root)
            try:
                self.signals.ready.emit(self.item_id, str(thumb) if thumb else "", dur_ms)
            except RuntimeError:
                pass
        except Exception as exc:
            logger.debug("Trích xuất thumbnail hàng đợi lỗi (%s): %s", self.video_path, exc)


class QueueThumbnailLoader(QObject):
    """Nạp thumbnail & thời lượng bất đồng bộ cho hàng trăm video mà không đơ UI."""

    thumbnail_ready = Signal(str, str, int)  # (item_id, thumb_path, duration_ms)

    def __init__(self, cache_root: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cache_root = cache_root
        self._pool = QThreadPool.globalInstance()
        self._active: list[tuple[_ThumbWorker, _ThumbSignals]] = []

    def request(self, item_id: str, video_path: Path) -> None:
        sig = _ThumbSignals()
        worker = _ThumbWorker(item_id, Path(video_path), self.cache_root, sig)
        self._active.append((worker, sig))
        sig.ready.connect(self._on_ready, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)

    @Slot(str, str, int)
    def _on_ready(self, item_id: str, thumb_path: str, duration_ms: int) -> None:
        self.thumbnail_ready.emit(item_id, thumb_path, duration_ms)
        if len(self._active) > 32:
            self._active = self._active[-16:]


class VideoQueueStore:
    """Quản lý danh sách hàng đợi video, cấu hình độc lập từng video, sắp xếp và lưu/khôi phục JSON."""

    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = Path(storage_path) if storage_path else None
        self.items: list[VideoQueueItem] = []
        self.copied_config: VideoItemConfig | None = None

    def add_videos(self, paths: list[Path]) -> list[VideoQueueItem]:
        existing = {str(it.path_obj.resolve()).lower() for it in self.items if it.video_path}
        added: list[VideoQueueItem] = []
        for p in paths:
            pobj = Path(p)
            key = str(pobj.resolve()).lower()
            if key in existing:
                continue
            item = VideoQueueItem(
                video_path=str(pobj),
                display_name=pobj.name,
                config_saved=False,
                status="ready",
            )
            self.items.append(item)
            existing.add(key)
            added.append(item)
        if added:
            self.save()
        return added

    def remove_item(self, item_id: str) -> bool:
        before = len(self.items)
        self.items = [it for it in self.items if it.item_id != item_id]
        if len(self.items) != before:
            self.save()
            return True
        return False

    def clear(self) -> None:
        self.items.clear()
        self.save()

    def get(self, item_id: str) -> VideoQueueItem | None:
        for it in self.items:
            if it.item_id == item_id:
                return it
        return None

    def index_of(self, item_id: str) -> int:
        for i, it in enumerate(self.items):
            if it.item_id == item_id:
                return i
        return -1

    def move_up(self, item_id: str) -> bool:
        idx = self.index_of(item_id)
        if idx > 0:
            self.items[idx - 1], self.items[idx] = self.items[idx], self.items[idx - 1]
            self.save()
            return True
        return False

    def move_down(self, item_id: str) -> bool:
        idx = self.index_of(item_id)
        if 0 <= idx < len(self.items) - 1:
            self.items[idx + 1], self.items[idx] = self.items[idx], self.items[idx + 1]
            self.save()
            return True
        return False

    def move_top(self, item_id: str) -> bool:
        idx = self.index_of(item_id)
        if idx > 0:
            self.items.insert(0, self.items.pop(idx))
            self.save()
            return True
        return False

    def move_bottom(self, item_id: str) -> bool:
        idx = self.index_of(item_id)
        if 0 <= idx < len(self.items) - 1:
            self.items.append(self.items.pop(idx))
            self.save()
            return True
        return False

    def reorder_by_ids(self, ordered_ids: list[str]) -> None:
        by_id = {it.item_id: it for it in self.items}
        new_list = [by_id[i] for i in ordered_ids if i in by_id]
        if len(new_list) == len(self.items):
            self.items = new_list
            self.save()

    def sort_natural(self) -> None:
        self.items.sort(key=lambda it: natural_sort_key(it.display_name or it.path_obj.name))
        self.save()

    def copy_config(self, item_id: str) -> bool:
        it = self.get(item_id)
        if not it:
            return False
        self.copied_config = it.config.clone()
        return True

    def paste_config(self, item_id: str) -> bool:
        it = self.get(item_id)
        if not it or self.copied_config is None:
            return False
        it.config = self.copied_config.clone()
        it.config_saved = True
        self.save()
        return True

    def apply_config_to_all(self, source_item_id: str) -> int:
        src = self.get(source_item_id)
        if not src:
            return 0
        count = 0
        for it in self.items:
            if it.item_id != source_item_id:
                it.config = src.config.clone()
                it.config_saved = True
                count += 1
        self.save()
        return count

    def save(self) -> None:
        if not self.storage_path:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = [it.to_dict() for it in self.items]
            self.storage_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.debug("Lưu hàng đợi thất bại: %s", exc)

    def load(self) -> list[VideoQueueItem]:
        if not self.storage_path or not self.storage_path.exists():
            return []
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            self.items = [VideoQueueItem.from_dict(x) for x in raw if isinstance(x, dict)]
            # Đặt lại trạng thái "processing" cũ thành "paused" nếu app bị đóng giữa chừng
            for it in self.items:
                if it.status == "processing":
                    it.status = "paused"
            return list(self.items)
        except Exception as exc:
            logger.debug("Khôi phục hàng đợi thất bại: %s", exc)
            return []
