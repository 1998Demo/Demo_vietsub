from __future__ import annotations

import copy
import json
import math
import shutil
import struct
import subprocess
import threading
import uuid
import wave
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.subprocess_utils import no_window_kwargs

StatusCallback = Callable[[str], None]

_ANALYZE_CACHE_LOCK = threading.Lock()
_ANALYZE_CACHE: OrderedDict[tuple[str, int, int, bool], DeepVideoAnalysis] = OrderedDict()
_ANALYZE_CACHE_MAX = 24


@dataclass
class DeepVideoAnalysis:
    """Kết quả phân tích chi tiết Công đoạn 01 — Đọc video (§3)."""

    video_path: str
    filename: str
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    session_version: int = 1

    # Thông số hình ảnh & thời lượng
    duration_ms: int = 0
    duration_sec: float = 0.0
    total_frames: int = 0
    width: int = 0
    height: int = 0
    aspect_ratio: str = "Chưa xác định"
    fps: float = 0.0
    r_fps: float = 0.0
    is_vfr: bool = False
    video_codec: str = "Chưa xác định"
    time_base: str = ""
    video_start_time_sec: float = 0.0
    rotation_deg: int = 0

    # Thông số âm thanh & luồng
    has_audio: bool = False
    audio_codec: str = "Chưa xác định"
    bitrate_bps: int = 0
    sample_rate: int = 0
    channels: int = 0
    audio_stream_index: int | None = None
    audio_start_time_sec: float = 0.0

    # Luồng phụ đề & nhận diện
    has_embedded_sub: bool = False
    subtitle_stream_index: int | None = None
    subtitle_stream_codec: str = ""
    has_hardsub_hint: bool = False
    source_language_hint: str = "auto"

    # Hệ thống & kiểm tra toàn vẹn
    file_size_bytes: int = 0
    readable: bool = False
    corrupted: bool = False
    error: str = ""
    decode_device: str = "CPU"
    free_temp_disk_bytes: int = 0

    # Dữ liệu chuẩn bị sẵn cho Preview/Timeline
    thumbnail_path: str = ""
    waveform_peaks: list[float] = field(default_factory=list)

    @property
    def duration_mmss(self) -> str:
        tot = max(0, int(round(self.duration_sec)))
        mm, ss = divmod(tot, 60)
        return f"{mm:02d}:{ss:02d}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_path": self.video_path,
            "filename": self.filename,
            "session_id": self.session_id,
            "session_version": self.session_version,
            "duration_ms": self.duration_ms,
            "duration_sec": round(self.duration_sec, 3),
            "total_frames": self.total_frames,
            "width": self.width,
            "height": self.height,
            "aspect_ratio": self.aspect_ratio,
            "fps": round(self.fps, 3),
            "r_fps": round(self.r_fps, 3),
            "is_vfr": self.is_vfr,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "bitrate_bps": self.bitrate_bps,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "audio_stream_index": self.audio_stream_index,
            "subtitle_stream_index": self.subtitle_stream_index,
            "subtitle_stream_codec": self.subtitle_stream_codec,
            "time_base": self.time_base,
            "video_start_time_sec": round(self.video_start_time_sec, 4),
            "audio_start_time_sec": round(self.audio_start_time_sec, 4),
            "rotation_deg": self.rotation_deg,
            "file_size_bytes": self.file_size_bytes,
            "readable": self.readable,
            "corrupted": self.corrupted,
            "error": self.error,
            "has_audio": self.has_audio,
            "has_embedded_sub": self.has_embedded_sub,
            "has_hardsub_hint": self.has_hardsub_hint,
            "source_language_hint": self.source_language_hint,
            "decode_device": self.decode_device,
            "free_temp_disk_bytes": self.free_temp_disk_bytes,
            "thumbnail_path": self.thumbnail_path,
            "waveform_bins": len(self.waveform_peaks),
        }


def _parse_ratio(raw: str | None) -> float:
    txt = str(raw or "").strip()
    if not txt or txt in ("0/0", "N/A"):
        return 0.0
    if "/" in txt:
        a, b = txt.split("/", 1)
        try:
            fa, fb = float(a), float(b)
            return fa / fb if fb != 0 else 0.0
        except Exception:
            return 0.0
    try:
        return float(txt)
    except Exception:
        return 0.0


def _compute_aspect_ratio(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return "Chưa xác định"
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    r = w / float(h)
    known = [
        (16 / 9, "16:9"),
        (9 / 16, "9:16"),
        (4 / 3, "4:3"),
        (3 / 4, "3:4"),
        (1.0, "1:1"),
        (4 / 5, "4:5"),
        (21 / 9, "21:9"),
    ]
    for kr, lbl in known:
        if abs(r - kr) <= 0.03:
            return lbl
    return f"{rw}:{rh}"


def _extract_rotation(v_stream: dict[str, Any]) -> int:
    tags = v_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(round(float(tags["rotate"]))) % 360
        except Exception:
            pass
    for sd in v_stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                return int(round(float(sd["rotation"]))) % 360
            except Exception:
                pass
    return 0


def _infer_language_hint(video_path: Path, streams: list[dict[str, Any]]) -> str:
    for st in streams:
        tags = st.get("tags") or {}
        lang = str(tags.get("language") or "").strip().lower()
        if lang and lang not in ("und", "unknown", "none"):
            if lang.startswith(("zh", "chi", "zho", "cmn")):
                return "zh"
            if lang.startswith(("vi", "vie")):
                return "vi"
            if lang.startswith(("en", "eng")):
                return "en"
            if lang.startswith(("ja", "jpn")):
                return "ja"
            if lang.startswith(("ko", "kor")):
                return "ko"
            return lang[:2]
    # Kiểm tra tên tệp / thư mục có ký tự Hán
    full_str = str(video_path)
    if any("\u4e00" <= ch <= "\u9fff" for ch in full_str):
        return "zh"
    return "auto"


def _resolve_ffprobe(ffmpeg_path: str) -> str:
    ff = Path(ffmpeg_path)
    if ff.is_file():
        cand = ff.with_name("ffprobe.exe" if ff.suffix.lower() == ".exe" else "ffprobe")
        if cand.is_file():
            return str(cand)
    return shutil.which("ffprobe") or "ffprobe"


def _compute_waveform_peaks_from_wav(wav_path: Path, bins: int = 120) -> list[float]:
    if not wav_path.is_file() or wav_path.stat().st_size <= 64:
        return []
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_frames = wf.getnframes()
            sw = wf.getsampwidth()
            ch = wf.getnchannels()
            if n_frames <= 0 or sw != 2:
                return []
            raw = wf.readframes(n_frames)
        samples = struct.unpack(f"<{len(raw) // 2}h", raw)
        if ch > 1:
            samples = samples[::ch]
        step = max(1, len(samples) // max(1, bins))
        peaks: list[float] = []
        for i in range(0, len(samples), step):
            chunk = samples[i : i + step]
            if not chunk:
                continue
            pk = max(abs(x) for x in chunk) / 32768.0
            peaks.append(round(min(1.0, pk), 4))
            if len(peaks) >= bins:
                break
        return peaks
    except Exception:
        return []


def analyze_video_deep(
    video_path: Path,
    *,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "",
    workspace_dir: Path | None = None,
    gpu_available: bool = False,
    session_id: str | None = None,
    session_version: int = 1,
    generate_assets: bool = True,
    on_status: StatusCallback | None = None,
) -> DeepVideoAnalysis:
    """Công đoạn 01 — Đọc video chi tiết bằng FFprobe/FFmpeg, phát ra đúng 5 trạng thái thực tế (§3)."""
    p = Path(video_path)
    res = DeepVideoAnalysis(
        video_path=str(p),
        filename=p.name,
        session_id=session_id or uuid.uuid4().hex[:16],
        session_version=int(session_version),
        decode_device="GPU" if gpu_available else "CPU",
    )

    def _emit(msg: str) -> None:
        if on_status is not None:
            on_status(msg)

    _emit("Đang đọc video...")
    if not p.is_file():
        res.corrupted = True
        res.error = f"Không tìm thấy tệp video: {p}"
        return res

    try:
        st = p.stat()
        res.file_size_bytes = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)
    except Exception:
        res.file_size_bytes = 0
        mtime_ns = 0

    if res.file_size_bytes < 512:
        res.corrupted = True
        res.error = "Tệp video quá nhỏ hoặc rỗng."
        return res

    # Cache metadata FFprobe theo (đường dẫn, dung lượng, mtime, generate_assets) (§11 Công đoạn 01)
    cache_key = (str(p.resolve()), res.file_size_bytes, mtime_ns, bool(generate_assets))
    with _ANALYZE_CACHE_LOCK:
        cached = _ANALYZE_CACHE.get(cache_key)
        if cached is not None:
            _ANALYZE_CACHE.move_to_end(cache_key)
            cloned = copy.deepcopy(cached)
            cloned.session_id = session_id or uuid.uuid4().hex[:16]
            cloned.session_version = int(session_version)
            _emit("Đã nạp nhanh thông số video từ bộ nhớ đệm...")
            return cloned

    # Kiểm tra dung lượng ổ đĩa tạm
    try:
        check_dir = workspace_dir if (workspace_dir and workspace_dir.exists()) else p.parent
        res.free_temp_disk_bytes = int(shutil.disk_usage(str(check_dir)).free)
    except Exception:
        res.free_temp_disk_bytes = 0

    probe_bin = ffprobe_path or _resolve_ffprobe(ffmpeg_path)
    try:
        proc = subprocess.run(
            [
                probe_bin,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(p),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            **no_window_kwargs(),
        )
    except Exception as exc:
        res.corrupted = True
        res.error = f"Không thể gọi FFprobe để đọc video: {exc}"
        return res

    if proc.returncode != 0 or not (proc.stdout or "").strip():
        res.corrupted = True
        err_tail = (proc.stderr or "").strip().splitlines()[-1:]
        res.error = f"Video bị hỏng hoặc không giải mã được ({err_tail[0] if err_tail else f'code={proc.returncode}'})."
        return res

    try:
        data = json.loads(proc.stdout)
    except Exception as exc:
        res.corrupted = True
        res.error = f"Dữ liệu FFprobe không hợp lệ: {exc}"
        return res

    fmt = data.get("format") or {}
    streams = data.get("streams") or []

    _emit("Đang kiểm tra luồng âm thanh...")
    v_stream = next((s for s in streams if str(s.get("codec_type", "")).lower() == "video"), None)
    a_stream = next((s for s in streams if str(s.get("codec_type", "")).lower() == "audio"), None)
    text_sub_codecs = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
    s_stream = next(
        (
            s
            for s in streams
            if str(s.get("codec_type", "")).lower() == "subtitle"
            and str(s.get("codec_name", "")).lower() in text_sub_codecs
        ),
        None,
    )

    if v_stream is None:
        res.corrupted = True
        res.error = "Video không có luồng hình ảnh (video stream) hợp lệ."
        return res

    _emit("Đang phân tích thông số video...")
    dur_s = 0.0
    for cand in (fmt.get("duration"), v_stream.get("duration"), a_stream.get("duration") if a_stream else None):
        try:
            v = float(cand)
            if v > 0:
                dur_s = v
                break
        except Exception:
            pass
    res.duration_sec = max(0.0, dur_s)
    res.duration_ms = int(round(res.duration_sec * 1000.0))

    raw_w = int(v_stream.get("width") or 0)
    raw_h = int(v_stream.get("height") or 0)
    rot = _extract_rotation(v_stream)
    res.rotation_deg = rot
    if rot in (90, 270):
        res.width, res.height = raw_h, raw_w
    else:
        res.width, res.height = raw_w, raw_h
    res.aspect_ratio = _compute_aspect_ratio(res.width, res.height)

    avg_fps = _parse_ratio(v_stream.get("avg_frame_rate"))
    r_fps = _parse_ratio(v_stream.get("r_frame_rate"))
    res.fps = avg_fps if avg_fps > 0 else r_fps
    res.r_fps = r_fps if r_fps > 0 else avg_fps
    if avg_fps > 0 and r_fps > 0:
        res.is_vfr = abs(avg_fps - r_fps) / max(avg_fps, r_fps) > 0.03

    nb_frames_raw = v_stream.get("nb_frames")
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        res.total_frames = int(nb_frames_raw)
    elif res.duration_sec > 0 and res.fps > 0:
        res.total_frames = int(round(res.duration_sec * res.fps))

    res.video_codec = str(v_stream.get("codec_name") or "Chưa xác định").upper()
    res.time_base = str(v_stream.get("time_base") or "")
    try:
        res.video_start_time_sec = float(v_stream.get("start_time") or 0.0)
    except Exception:
        res.video_start_time_sec = 0.0
    try:
        res.bitrate_bps = int(float(fmt.get("bit_rate") or v_stream.get("bit_rate") or 0))
    except Exception:
        res.bitrate_bps = 0

    if a_stream is not None:
        res.has_audio = True
        res.audio_stream_index = int(a_stream.get("index", 1))
        res.audio_codec = str(a_stream.get("codec_name") or "Chưa xác định").upper()
        try:
            res.sample_rate = int(a_stream.get("sample_rate") or 0)
        except Exception:
            res.sample_rate = 0
        try:
            res.channels = int(a_stream.get("channels") or 0)
        except Exception:
            res.channels = 0
        try:
            res.audio_start_time_sec = float(a_stream.get("start_time") or 0.0)
        except Exception:
            res.audio_start_time_sec = 0.0

    if s_stream is not None:
        res.has_embedded_sub = True
        res.subtitle_stream_index = int(s_stream.get("index", 2))
        res.subtitle_stream_codec = str(s_stream.get("codec_name") or "")

    _emit("Đang nhận diện ngôn ngữ...")
    res.source_language_hint = _infer_language_hint(p, streams)

    _emit("Đang chuẩn bị dữ liệu AI...")
    res.readable = res.duration_ms > 50 and res.width > 0 and res.height > 0
    if not res.readable:
        res.corrupted = True
        res.error = "Thời lượng hoặc kích thước khung hình video không hợp lệ."
        return res

    # Tự động tạo thumbnail & waveform xem trước (khi có workspace_dir và không gây trễ)
    if generate_assets and workspace_dir is not None:
        try:
            workspace_dir.mkdir(parents=True, exist_ok=True)
            thumb_out = workspace_dir / f"thumb_{res.session_id}.jpg"
            seek_sec = min(1.5, max(0.0, res.duration_sec * 0.15))
            subprocess.run(
                [
                    ffmpeg_path,
                    "-y",
                    "-ss",
                    f"{seek_sec:.2f}",
                    "-i",
                    str(p),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=320:-2",
                    "-q:v",
                    "5",
                    str(thumb_out),
                ],
                capture_output=True,
                timeout=12,
                **no_window_kwargs(),
            )
            if thumb_out.is_file() and thumb_out.stat().st_size > 200:
                res.thumbnail_path = str(thumb_out)
        except Exception:
            pass

        if res.has_audio:
            try:
                wf_wav = workspace_dir / f"wf_{res.session_id}_8k.wav"
                subprocess.run(
                    [
                        ffmpeg_path,
                        "-y",
                        "-i",
                        str(p),
                        "-vn",
                        "-ac",
                        "1",
                        "-ar",
                        "8000",
                        "-c:a",
                        "pcm_s16le",
                        str(wf_wav),
                    ],
                    capture_output=True,
                    timeout=18,
                    **no_window_kwargs(),
                )
                if wf_wav.is_file():
                    res.waveform_peaks = _compute_waveform_peaks_from_wav(wf_wav, bins=120)
                    try:
                        wf_wav.unlink()
                    except Exception:
                        pass
            except Exception:
                pass

    if res.readable and not res.corrupted:
        with _ANALYZE_CACHE_LOCK:
            _ANALYZE_CACHE[cache_key] = copy.deepcopy(res)
            _ANALYZE_CACHE.move_to_end(cache_key)
            while len(_ANALYZE_CACHE) > _ANALYZE_CACHE_MAX:
                _ANALYZE_CACHE.popitem(last=False)

    return res
