from __future__ import annotations

import array
import hashlib
import json
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs

logger = logging.getLogger(__name__)


@dataclass
class TimelineMediaData:
    """Dữ liệu Filmstrip Thumbnail & Sóng âm thanh thật đã được cache cho một tệp video."""

    video_path: Path
    duration_ms: int
    thumb_interval_ms: float
    thumbnails: list[tuple[int, QImage]] = field(default_factory=list)
    waveform_peaks: list[float] = field(default_factory=list)

    def thumbnail_at(self, time_ms: int) -> QImage | None:
        """Lấy khung hình gần nhất tại mốc time_ms trong O(1) — không giải mã lại khi Zoom hay cắt ghép."""
        if not self.thumbnails:
            return None
        t = max(0, int(time_ms))
        if self.thumb_interval_ms <= 0:
            return self.thumbnails[0][1]
        idx = int(round(t / self.thumb_interval_ms))
        idx = max(0, min(len(self.thumbnails) - 1, idx))
        return self.thumbnails[idx][1]

    def waveform_slice(self, start_ms: int, end_ms: int, num_bars: int) -> list[float]:
        """Trích biên độ sóng âm thật cho đoạn [start_ms, end_ms] khớp tuyệt đối với vị trí clip."""
        if not self.waveform_peaks or num_bars <= 0 or self.duration_ms <= 0:
            return [0.0] * max(0, num_bars)
        n = len(self.waveform_peaks)
        s_idx = max(0.0, min(float(n - 1), (start_ms / self.duration_ms) * n))
        e_idx = max(s_idx + 0.001, min(float(n), (end_ms / self.duration_ms) * n))
        span = e_idx - s_idx
        out: list[float] = []
        for i in range(num_bars):
            b0 = int(s_idx + (i / num_bars) * span)
            b1 = max(b0 + 1, int(s_idx + ((i + 1) / num_bars) * span))
            b0 = max(0, min(n - 1, b0))
            b1 = max(b0 + 1, min(n, b1))
            out.append(max(self.waveform_peaks[b0:b1]))
        return out


def _file_cache_key(video_path: Path) -> str:
    st = video_path.stat()
    raw = f"{video_path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")
    return hashlib.md5(raw).hexdigest()[:16]


def _resolve_ffmpeg(audio_engine: AudioEngine | None = None) -> Path:
    eng = audio_engine or AudioEngine()
    if hasattr(eng, "_resolve_ffmpeg"):
        return Path(eng._resolve_ffmpeg())
    return Path(eng.ffmpeg_path)


def _probe_duration_ms(video_path: Path, audio_engine: AudioEngine | None = None) -> int:
    eng = audio_engine or AudioEngine()
    if hasattr(eng, "probe_duration_ms"):
        dur = eng.probe_duration_ms(video_path)
        if dur > 0:
            return int(dur)
    return 10_000


def _extract_waveform_peaks(ffmpeg_exe: Path, video_path: Path, target_bins: int = 2000) -> list[float]:
    """Giải mã luồng âm thanh gốc sang PCM 16-bit mono 4kHz và tính biên độ đỉnh thực tế."""
    cmd = [
        str(ffmpeg_exe),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "4000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, timeout=90, **no_window_kwargs())
    pcm_bytes = res.stdout or b""
    if len(pcm_bytes) < 4:
        return []

    # Cắt cho chẵn 2 byte (int16)
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    total = len(samples)
    if total == 0:
        return []

    bins = min(target_bins, max(64, total // 4))
    step = max(1, total / bins)
    raw_peaks: list[float] = []
    max_val = 1.0
    for i in range(bins):
        i0 = int(i * step)
        i1 = max(i0 + 1, min(total, int((i + 1) * step)))
        chunk = samples[i0:i1]
        # Đỉnh biên độ trong đoạn (dùng abs max để sóng rõ nhịp giọng nói)
        pk = float(max(abs(min(chunk)), abs(max(chunk))))
        if pk > max_val:
            max_val = pk
        raw_peaks.append(pk)

    norm = max(1.0, max_val)
    return [round(min(1.0, v / norm), 4) for v in raw_peaks]


def _extract_filmstrip_thumbs(
    ffmpeg_exe: Path,
    video_path: Path,
    thumbs_dir: Path,
    duration_ms: int,
    max_thumbs: int = 120,
    thumb_height: int = 96,
) -> tuple[float, list[Path]]:
    """Trích xuất chuỗi khung hình thực tế liên tục bằng FFmpeg (ưu tiên tăng tốc phần cứng -hwaccel auto)."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    dur_sec = max(0.5, duration_ms / 1000.0)
    # Tần suất hợp lý: video ngắn ~2fps, video dài tự giãn để giữ <= max_thumbs khung
    target_count = min(max_thumbs, max(8, int(round(dur_sec * 1.5))))
    fps = target_count / dur_sec
    interval_ms = 1000.0 / max(0.01, fps)
    out_pattern = str(thumbs_dir / "f_%04d.jpg")

    for use_hw in (True, False):
        cmd = [str(ffmpeg_exe), "-y", "-hide_banner", "-loglevel", "error"]
        if use_hw:
            cmd.extend(["-hwaccel", "auto"])
        cmd.extend(
            [
                "-i",
                str(video_path),
                "-vf",
                f"fps={fps:.4f},scale=-2:{thumb_height}",
                "-q:v",
                "5",
                out_pattern,
            ]
        )
        res = subprocess.run(cmd, capture_output=True, check=False, timeout=120, **no_window_kwargs())
        files = sorted(thumbs_dir.glob("f_*.jpg"))
        if res.returncode == 0 and files:
            return interval_ms, files
        # Nếu hwaccel lỗi, xóa file dở rồi thử software decode
        for f in files:
            try:
                f.unlink()
            except Exception:
                pass
    return interval_ms, []


def extract_timeline_media(
    video_path: Path,
    cache_root: Path | None = None,
    audio_engine: AudioEngine | None = None,
    max_thumbs: int = 120,
) -> TimelineMediaData:
    """Trích xuất hoặc đọc từ cache đĩa toàn bộ Filmstrip Thumbnails & Waveform thật của video."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return TimelineMediaData(video_path=vpath, duration_ms=0, thumb_interval_ms=1000.0)

    root = Path(cache_root) if cache_root else (Path(__file__).resolve().parent.parent / "data" / "cache" / "timeline")
    entry_dir = root / _file_cache_key(vpath)
    meta_file = entry_dir / "meta.json"
    thumbs_dir = entry_dir / "thumbs"

    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            dur_ms = int(meta.get("duration_ms", 0))
            interval_ms = float(meta.get("thumb_interval_ms", 1000.0))
            peaks = [float(x) for x in meta.get("waveform_peaks", [])]
            files = sorted(thumbs_dir.glob("f_*.jpg"))
            if dur_ms > 0 and files:
                thumbs: list[tuple[int, QImage]] = []
                for idx, fp in enumerate(files):
                    img = QImage(str(fp))
                    if not img.isNull():
                        thumbs.append((int(round(idx * interval_ms)), img))
                if thumbs:
                    return TimelineMediaData(
                        video_path=vpath,
                        duration_ms=dur_ms,
                        thumb_interval_ms=interval_ms,
                        thumbnails=thumbs,
                        waveform_peaks=peaks,
                    )
        except Exception as exc:
            logger.debug("Đọc cache timeline thất bại (%s), trích xuất lại...", exc)

    ffmpeg_exe = _resolve_ffmpeg(audio_engine)
    dur_ms = _probe_duration_ms(vpath, audio_engine)
    interval_ms, files = _extract_filmstrip_thumbs(ffmpeg_exe, vpath, thumbs_dir, dur_ms, max_thumbs=max_thumbs)
    peaks = _extract_waveform_peaks(ffmpeg_exe, vpath)

    thumbs_out: list[tuple[int, QImage]] = []
    for idx, fp in enumerate(files):
        img = QImage(str(fp))
        if not img.isNull():
            thumbs_out.append((int(round(idx * interval_ms)), img))

    try:
        entry_dir.mkdir(parents=True, exist_ok=True)
        meta_file.write_text(
            json.dumps(
                {
                    "video_path": str(vpath),
                    "duration_ms": dur_ms,
                    "thumb_interval_ms": interval_ms,
                    "waveform_peaks": peaks,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass

    return TimelineMediaData(
        video_path=vpath,
        duration_ms=dur_ms,
        thumb_interval_ms=interval_ms,
        thumbnails=thumbs_out,
        waveform_peaks=peaks,
    )


class _MediaWorkerSignals(QObject):
    finished = Signal(str, object)
    failed = Signal(str, str)


class _MediaExtractWorker(QRunnable):
    def __init__(self, video_path: Path, cache_root: Path | None, signals: _MediaWorkerSignals) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.video_path = video_path
        self.cache_root = cache_root
        self.signals = signals

    def run(self) -> None:
        try:
            data = extract_timeline_media(self.video_path, cache_root=self.cache_root)
            try:
                self.signals.finished.emit(str(self.video_path), data)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                self.signals.failed.emit(str(self.video_path), str(exc))
            except RuntimeError:
                pass


class TimelineMediaLoader(QObject):
    """Trình nạp bất đồng bộ (Background Worker) cho Filmstrip & Waveform — không làm đơ UI."""

    media_ready = Signal(str, object)  # (video_path_str, TimelineMediaData)

    def __init__(self, cache_root: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cache_root = cache_root
        self._pool = QThreadPool.globalInstance()
        self._mem_cache: dict[str, TimelineMediaData] = {}
        self._in_flight: set[str] = set()
        self._active: list[tuple[_MediaExtractWorker, _MediaWorkerSignals]] = []

    def request_media(self, video_path: Path) -> None:
        key = str(Path(video_path).resolve())
        if key in self._mem_cache:
            self.media_ready.emit(key, self._mem_cache[key])
            return
        if key in self._in_flight:
            return
        self._in_flight.add(key)
        sig = _MediaWorkerSignals()
        worker = _MediaExtractWorker(Path(video_path), self.cache_root, sig)
        self._active.append((worker, sig))
        sig.finished.connect(self._on_worker_done, Qt.ConnectionType.QueuedConnection)
        sig.failed.connect(self._on_worker_fail, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)

    @Slot(str, object)
    def _on_worker_done(self, path_str: str, data: object) -> None:
        key = str(Path(path_str).resolve())
        self._in_flight.discard(key)
        if isinstance(data, TimelineMediaData):
            self._mem_cache[key] = data
            self.media_ready.emit(key, data)
        self._cleanup_finished()

    @Slot(str, str)
    def _on_worker_fail(self, path_str: str, err: str) -> None:
        try:
            self._in_flight.discard(str(Path(path_str).resolve()))
        except Exception:
            pass
        logger.warning("Trích xuất Filmstrip/Waveform lỗi (%s): %s", path_str, err)
        self._cleanup_finished()

    def _cleanup_finished(self) -> None:
        if len(self._active) > 16:
            self._active = self._active[-8:]
