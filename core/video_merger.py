from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl

_logger = logging.getLogger("demo98.video_merge")

# Cache kết quả kiểm tra GPU encoder theo đường dẫn ffmpeg
_HW_ENCODER_CACHE: dict[str, tuple[str, str]] = {}


def _write_merge_log(text: str) -> None:
    try:
        log_dir = Path("logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "video_merge.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass


@dataclass
class MergeClipItem:
    """Thông tin chi tiết một tập video sau khi phân tích sâu bằng FFprobe."""

    path: Path
    duration_sec: float = 0.0
    video_duration_sec: float = 0.0
    audio_duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    avg_frame_rate: str = "0/1"
    r_frame_rate: str = "0/1"
    is_vfr: bool = False
    video_codec: str = ""
    video_profile: str = ""
    pix_fmt: str = ""
    sar: str = "1:1"
    dar: str = ""
    rotation: int = 0
    video_timebase: str = ""
    video_start_time: float = 0.0
    has_audio: bool = False
    audio_codec: str = ""
    audio_sample_rate: int = 0
    audio_channels: int = 0
    audio_channel_layout: str = ""
    audio_timebase: str = ""
    audio_start_time: float = 0.0
    size_bytes: int = 0
    video_bitrate_bps: int = 0  # Chỉ lấy bitrate riêng của luồng video (0 = Chưa xác định)
    container_format: str = ""
    color_space: str = ""
    subtitle_streams: list[dict[str, str]] = field(default_factory=list)
    probe_ok: bool = False
    probe_error: str = ""
    thumbnail_path: Path | None = None
    filmstrip_thumbs: list[Path] = field(default_factory=list)
    waveform_peaks: list[float] = field(default_factory=list)
    clip_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "pending"  # loading | pending | warning | processing | done | error

    @property
    def display_width(self) -> int:
        return self.height if self.rotation in (90, 270) else self.width

    @property
    def display_height(self) -> int:
        return self.width if self.rotation in (90, 270) else self.height


@dataclass
class MergeOutputSettings:
    """Cấu hình đầu ra đầy đủ cho Ghép video (Mục 12.3 & 12.5)."""

    resolution: str = "source"  # source | 480p | 720p | 1080p | 1440p | 2160p
    aspect_ratio: str = "source"  # source | 16:9 | 9:16 | 1:1 | 4:5 | 4:3
    fit_mode: str = "fit"  # fit (vừa khung) | crop (cắt đầy khung)
    fps: str = "source"  # source | 24 | 25 | 30 | 50 | 60
    video_codec: str = "h264"  # h264 | h265
    audio_bitrate: str = "192k"  # 128k | 192k | 256k | 320k
    container: str = "mp4"  # mp4 | mkv | mov
    keep_subtitles: bool = False
    target_bitrate_bps: int = 0  # 0 = chế độ chất lượng tự động (CQ/CRF)


@dataclass
class TimelineClipSegment:
    """Mốc thời gian chính xác của từng tập sau khi ghép (đồng bộ Dịch & Lồng tiếng)."""

    index: int
    source_path: str
    start_sec: float
    end_sec: float
    duration_sec: float


@dataclass
class MergeVerificationReport:
    """Kết quả kiểm tra tự động file thành phẩm sau khi ghép."""

    passed: bool
    expected_duration_sec: float
    actual_duration_sec: float
    duration_diff_sec: float
    has_video: bool
    has_audio: bool
    expected_audio: bool
    decode_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class MergeProgressInfo:
    """Trạng thái tiến trình ghép thực tế đọc từ FFmpeg."""

    percent: float
    current_index: int
    total_clips: int
    current_name: str
    speed_x: float
    eta_seconds: float
    out_time_sec: float
    total_duration_sec: float
    phase: str = "merging"  # probing | merging | verifying | done
    active_mode_label: str = ""
    bytes_written: int = 0
    elapsed_sec: float = 0.0
    encoder_label: str = ""


@dataclass
class MergeResult:
    """Kết quả đầy đủ sau khi ghép và hậu kiểm video."""

    output_path: Path
    total_duration_sec: float
    output_size_bytes: int
    clip_count: int
    elapsed_sec: float
    mode_requested: str
    mode_used: str  # "fast" | "safe"
    encoder_used: str  # "stream_copy" | "h264_nvenc" | "h264_qsv" | "h264_amf" | "libx264"
    verification: MergeVerificationReport
    timeline_segments: list[TimelineClipSegment] = field(default_factory=list)
    fallback_reason: str = ""


def _resolve_ffprobe(ffmpeg_path: str) -> str:
    p = Path(ffmpeg_path)
    if p.name.lower() == "ffmpeg.exe":
        cand = p.with_name("ffprobe.exe")
        if cand.exists():
            return str(cand)
    elif p.name.lower() == "ffmpeg":
        cand = p.with_name("ffprobe")
        if cand.exists():
            return str(cand)
    return "ffprobe"


def _parse_frac(val: str) -> float:
    if not val:
        return 0.0
    if "/" in val:
        a, b = val.split("/", 1)
        try:
            den = float(b)
            return float(a) / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def probe_video_clip(path: Path, ffmpeg_path: str = "ffmpeg") -> MergeClipItem:
    """Phân tích sâu thông số video/audio/FPS/VFR/Timebase/Rotation bằng FFprobe."""
    item = MergeClipItem(path=path)
    if not path.exists():
        item.probe_error = f"Không tìm thấy file: {path}"
        return item

    try:
        item.size_bytes = path.stat().st_size
    except OSError:
        item.size_bytes = 0

    ffprobe = _resolve_ffprobe(ffmpeg_path)
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            item.probe_error = f"FFprobe không đọc được file (mã {proc.returncode})"
            return item

        data: dict[str, Any] = json.loads(proc.stdout)
        fmt = data.get("format") or {}
        fmt_dur = float(fmt.get("duration") or 0.0)
        item.container_format = str(fmt.get("format_name") or "").split(",")[0].upper()
        streams = data.get("streams") or []

        has_video = False
        for s in streams:
            ctype = s.get("codec_type")
            if ctype == "video" and not has_video:
                has_video = True
                item.video_codec = str(s.get("codec_name") or "").lower()
                item.video_profile = str(s.get("profile") or "")
                item.pix_fmt = str(s.get("pix_fmt") or "")
                item.color_space = str(s.get("color_space") or s.get("color_primaries") or "")
                # Chỉ lấy bitrate riêng của luồng video (không thay bằng tổng bitrate container)
                raw_vbr = s.get("bit_rate")
                if raw_vbr is not None:
                    try:
                        vbr_int = int(float(raw_vbr))
                        if vbr_int > 0:
                            item.video_bitrate_bps = vbr_int
                    except (ValueError, TypeError):
                        pass
                item.width = int(s.get("width") or 0)
                item.height = int(s.get("height") or 0)
                item.sar = str(s.get("sample_aspect_ratio") or "1:1")
                item.dar = str(s.get("display_aspect_ratio") or "")
                item.video_timebase = str(s.get("time_base") or "")
                item.video_start_time = float(s.get("start_time") or 0.0)
                item.avg_frame_rate = str(s.get("avg_frame_rate") or "0/1")
                item.r_frame_rate = str(s.get("r_frame_rate") or "0/1")

                avg_f = _parse_frac(item.avg_frame_rate)
                r_f = _parse_frac(item.r_frame_rate)
                item.fps = round(avg_f if avg_f > 0 else r_f, 3)
                if avg_f > 0 and r_f > 0:
                    rel_diff = abs(avg_f - r_f) / max(avg_f, r_f)
                    item.is_vfr = rel_diff > 0.025

                # Rotation metadata (tags hoặc side_data_list)
                tags = s.get("tags") or {}
                rot = tags.get("rotate")
                if rot is not None:
                    try:
                        item.rotation = int(float(rot)) % 360
                    except ValueError:
                        item.rotation = 0
                for sd in s.get("side_data_list") or []:
                    if "rotation" in sd:
                        try:
                            item.rotation = int(float(sd["rotation"])) % 360
                        except ValueError:
                            pass

                if s.get("duration"):
                    try:
                        item.video_duration_sec = max(0.0, float(s["duration"]))
                    except ValueError:
                        pass

            elif ctype == "audio" and not item.has_audio:
                item.has_audio = True
                item.audio_codec = str(s.get("codec_name") or "").lower()
                item.audio_sample_rate = int(s.get("sample_rate") or 0)
                item.audio_channels = int(s.get("channels") or 0)
                item.audio_channel_layout = str(s.get("channel_layout") or "")
                item.audio_timebase = str(s.get("time_base") or "")
                item.audio_start_time = float(s.get("start_time") or 0.0)
                if s.get("duration"):
                    try:
                        item.audio_duration_sec = max(0.0, float(s["duration"]))
                    except ValueError:
                        pass
            elif ctype == "subtitle":
                st_tags = s.get("tags") or {}
                item.subtitle_streams.append(
                    {
                        "codec": str(s.get("codec_name") or "unknown").lower(),
                        "language": str(st_tags.get("language") or "und"),
                        "index": str(s.get("index") or ""),
                    }
                )

        # Thời lượng thực tế ưu tiên video_duration_sec -> format duration
        if item.video_duration_sec <= 0:
            item.video_duration_sec = fmt_dur
        item.duration_sec = item.video_duration_sec if item.video_duration_sec > 0 else fmt_dur
        if item.has_audio and item.audio_duration_sec <= 0:
            item.audio_duration_sec = item.duration_sec

        item.probe_ok = has_video and item.width > 0 and item.height > 0 and item.duration_sec > 0
        if not item.probe_ok:
            item.probe_error = "File không có video stream hợp lệ hoặc thời lượng = 0."
    except Exception as exc:
        item.probe_error = f"Lỗi phân tích FFprobe: {exc}"
    return item


def check_stream_copy_compatibility(clips: list[MergeClipItem]) -> tuple[bool, str]:
    """Kiểm tra nghiêm ngặt điều kiện tương thích trước khi cho phép Ghép Nhanh (Stream Copy)."""
    if len(clips) < 2:
        return False, "Cần ít nhất 2 video."
    for c in clips:
        if not c.probe_ok:
            return False, f"Tập '{c.path.name}' chưa đọc được thông số hợp lệ ({c.probe_error})."
        if c.is_vfr:
            return False, f"Tập '{c.path.name}' có FPS biến đổi (VFR: avg={c.avg_frame_rate}, r={c.r_frame_rate})."
        if c.rotation != 0:
            return False, f"Tập '{c.path.name}' có metadata xoay ({c.rotation}°)."
        if c.has_audio and abs(c.video_duration_sec - c.audio_duration_sec) > 0.35:
            return False, f"Tập '{c.path.name}' lệch thời lượng hình/tiếng ({c.video_duration_sec:.2f}s vs {c.audio_duration_sec:.2f}s)."

    ref = clips[0]
    for c in clips[1:]:
        if c.video_codec != ref.video_codec:
            return False, f"Khác Video Codec ({ref.video_codec} vs {c.video_codec})."
        if c.video_profile and ref.video_profile and c.video_profile != ref.video_profile:
            return False, f"Khác Video Profile ({ref.video_profile} vs {c.video_profile})."
        if c.pix_fmt != ref.pix_fmt:
            return False, f"Khác Pixel Format ({ref.pix_fmt} vs {c.pix_fmt})."
        if (c.width, c.height) != (ref.width, ref.height):
            return False, f"Khác độ phân giải ({ref.width}x{ref.height} vs {c.width}x{c.height})."
        if abs(c.fps - ref.fps) > 0.05:
            return False, f"Khác FPS ({ref.fps}fps vs {c.fps}fps)."
        if c.video_timebase != ref.video_timebase:
            return False, f"Khác Timebase ({ref.video_timebase} vs {c.video_timebase}) — Stream Copy sẽ gây tua nhanh/đứng hình."
        if c.has_audio != ref.has_audio:
            return False, "Có tập thiếu âm thanh — cần chế độ An toàn để chèn audio im lặng đồng bộ."
        if c.has_audio:
            if c.audio_codec != ref.audio_codec:
                return False, f"Khác Audio Codec ({ref.audio_codec} vs {c.audio_codec})."
            if c.audio_sample_rate != ref.audio_sample_rate:
                return False, f"Khác Sample Rate ({ref.audio_sample_rate}Hz vs {c.audio_sample_rate}Hz)."
            if c.audio_channels != ref.audio_channels:
                return False, f"Khác số kênh âm thanh ({ref.audio_channels} vs {c.audio_channels})."

    return True, "Tất cả tập hoàn toàn đồng nhất (Codec, FPS, Timebase, Độ phân giải, Âm thanh)."


def analyze_merge_compatibility(clips: list[MergeClipItem]) -> dict[str, Any]:
    """Phân tích chi tiết các khác biệt giữa các đoạn đầu vào (hình, hướng dọc/ngang, FPS, âm thanh, phụ đề)."""
    diffs: list[str] = []
    valid_clips = [c for c in clips if c.probe_ok]
    if len(valid_clips) < 2:
        return {"compatible_fast": False, "reason": "Cần ít nhất 2 video hợp lệ.", "diffs": [], "has_mixed_orientation": False}

    compat_ok, compat_reason = check_stream_copy_compatibility(valid_clips)
    dims = {(c.display_width, c.display_height) for c in valid_clips}
    if len(dims) > 1:
        diffs.append("Khác độ phân giải (" + ", ".join(f"{w}×{h}" for w, h in sorted(dims)[:4]) + ")")
    has_portrait = any(c.display_height > c.display_width for c in valid_clips)
    has_landscape = any(c.display_width > c.display_height for c in valid_clips)
    mixed_orient = has_portrait and has_landscape
    if mixed_orient:
        diffs.append("Có cả video dọc và ngang — mặc định Vừa khung (giữ toàn ảnh, thêm đệm đen)")
    fps_vals = {round(c.fps, 1) for c in valid_clips if c.fps > 0}
    if len(fps_vals) > 1 or any(c.is_vfr for c in valid_clips):
        diffs.append("Khác tốc độ khung hình / VFR (" + ", ".join(f"{f:g} FPS" for f in sorted(fps_vals)[:4]) + ")")
    codecs = {c.video_codec.upper() for c in valid_clips if c.video_codec}
    if len(codecs) > 1:
        diffs.append("Khác codec hình (" + ", ".join(sorted(codecs)) + ")")
    has_a = any(c.has_audio for c in valid_clips)
    no_a = any(not c.has_audio for c in valid_clips)
    if has_a and no_a:
        diffs.append("Có đoạn thiếu âm thanh — sẽ bù khoảng lặng đúng thời lượng để không lệch mốc")
    sub_codecs = {s.get("codec", "") for c in valid_clips for s in c.subtitle_streams}
    if sub_codecs:
        diffs.append("Có luồng phụ đề nhúng (" + ", ".join(sorted(sub_codecs)) + ")")

    return {
        "compatible_fast": compat_ok,
        "reason": compat_reason,
        "diffs": diffs,
        "has_mixed_orientation": mixed_orient,
        "has_subtitles": bool(sub_codecs),
    }


_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def validate_merge_output_path(
    output_dir: Path,
    raw_name: str,
    container: str,
    input_paths: list[Path],
    min_free_bytes: int = 20 * 1024 * 1024,
) -> tuple[bool, Path | None, str, Path | None]:
    """Kiểm tra tên tệp xuất (tách đuôi, chống lặp đuôi, chống ghi đè đầu vào, kiểm tra quyền ghi & dung lượng đĩa).

    Trả về: (ok, target_path, error_or_warning_msg, suggested_alt_path)
    """
    ext = "." + container.strip().lstrip(".").lower()
    if ext not in (".mp4", ".mkv", ".mov"):
        ext = ".mp4"
    name = (raw_name or "").strip()
    if not name:
        return False, None, "Tên video không được để trống.", None
    if any(sep in name for sep in ("/", "\\", ":")):
        return False, None, "Tên video không được chứa ký tự đường dẫn (/ \\ :).", None
    if re.search(r'[<>"|?*\x00-\x1f]', name):
        return False, None, 'Tên video chứa ký tự không hợp lệ (< > " | ? *).', None
    # Loại bỏ đuôi lặp nếu người dùng gõ sẵn .mp4 / .mkv / .mov
    lower_name = name.lower()
    for known_ext in (".mp4", ".mkv", ".mov"):
        if lower_name.endswith(known_ext):
            name = name[: -len(known_ext)].strip()
            break
    if not name:
        return False, None, "Tên video không được chỉ chứa phần mở rộng.", None
    if name.upper().rstrip(". ") in _WIN_RESERVED_NAMES:
        return False, None, f"'{name}' là tên dành riêng của Windows, hãy chọn tên khác.", None

    out_dir = Path(output_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, None, f"Không thể tạo thư mục xuất: {exc}", None

    # Kiểm tra quyền ghi vào thư mục
    probe_tmp = out_dir / f".d98_wtest_{uuid.uuid4().hex[:6]}"
    try:
        probe_tmp.write_bytes(b"ok")
        probe_tmp.unlink(missing_ok=True)
    except OSError:
        return False, None, f"Không có quyền ghi vào thư mục '{out_dir}'.", None

    # Kiểm tra dung lượng trống trên đĩa
    try:
        usage = shutil.disk_usage(out_dir)
        if usage.free < min_free_bytes:
            free_mb = usage.free / (1024 * 1024)
            return False, None, f"Ổ đĩa gần đầy (chỉ còn {free_mb:.1f} MB trống).", None
    except OSError:
        pass

    target = out_dir / f"{name}{ext}"
    resolved_target = target.resolve()
    for inp in input_paths:
        try:
            if Path(inp).resolve() == resolved_target:
                return False, target, "Không được ghi đè lên chính tệp video đầu vào. Hãy đổi tên khác.", None
        except OSError:
            pass

    if target.exists():
        idx = 1
        while True:
            cand = out_dir / f"{name}_{idx}{ext}"
            if not cand.exists():
                return True, target, f"Tệp '{target.name}' đã tồn tại (gợi ý: '{cand.name}').", cand
            idx += 1

    return True, target, "", None


def extract_filmstrip_frames(
    path: Path,
    out_dir: Path,
    ffmpeg_path: str = "ffmpeg",
    duration_sec: float = 0.0,
    count: int = 4,
) -> list[Path]:
    """Trích xuất nhiều khung hình thật phân bố đều dọc theo clip cho Filmstrip Timeline."""
    if not path.exists() or count <= 0:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        sz = path.stat().st_size
    except OSError:
        sz = 0
    safe_key = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{path.stem}_{sz}")[:56]
    dur = max(0.5, float(duration_sec or 0.0))
    thumbs: list[Path] = []
    for i in range(count):
        out_jpg = out_dir / f"{safe_key}_fs{i}.jpg"
        if out_jpg.exists() and out_jpg.stat().st_size > 150:
            thumbs.append(out_jpg)
            continue
        ts = min(max(0.05, dur * ((i + 0.5) / count)), max(0.05, dur - 0.1))
        cmd = [
            ffmpeg_path,
            "-y",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(path),
            "-vframes",
            "1",
            "-vf",
            "scale=160:-1:flags=fast_bilinear",
            "-q:v",
            "6",
            str(out_jpg),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=8, **no_window_kwargs())
            if proc.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 100:
                thumbs.append(out_jpg)
        except Exception:
            pass
    return thumbs


def extract_audio_waveform_bars(
    path: Path,
    ffmpeg_path: str = "ffmpeg",
    num_bars: int = 48,
) -> list[float]:
    """Đọc dữ liệu PCM thực tế từ tệp video bằng FFmpeg để vẽ waveform thật trên Timeline."""
    if not path.exists() or num_bars <= 0:
        return []
    cmd = [
        ffmpeg_path,
        "-v",
        "error",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "4000",
        "-f",
        "s16le",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=15, **no_window_kwargs())
        raw = proc.stdout or b""
        if proc.returncode != 0 or len(raw) < 64:
            return []
        total_samples = len(raw) // 2
        step = max(1, total_samples // num_bars)
        peaks: list[float] = []
        for b in range(num_bars):
            start_s = b * step
            end_s = min(total_samples, start_s + step)
            if start_s >= total_samples:
                peaks.append(0.05)
                continue
            # Lấy mẫu tối đa 256 điểm trong mỗi bin để siêu nhanh
            sub_step = max(1, (end_s - start_s) // 256)
            mx = 0
            for idx in range(start_s, end_s, sub_step):
                val = abs(struct.unpack_from("<h", raw, idx * 2)[0])
                if val > mx:
                    mx = val
            peaks.append(round(min(1.0, max(0.04, mx / 32768.0)), 3))
        return peaks
    except Exception:
        return []


def detect_hardware_h264_encoder(ffmpeg_path: str = "ffmpeg") -> tuple[str, str]:
    """Tự nhận diện GPU tăng tốc phần cứng khả dụng (NVENC / QSV / AMF), fallback CPU libx264."""
    if ffmpeg_path in _HW_ENCODER_CACHE:
        return _HW_ENCODER_CACHE[ffmpeg_path]

    candidates = [
        ("h264_nvenc", "NVIDIA NVENC"),
        ("h264_qsv", "Intel QSV"),
        ("h264_amf", "AMD AMF"),
    ]
    for enc, label in candidates:
        cmd = [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=256x256:r=24:d=0.05",
            "-c:v",
            enc,
            "-pix_fmt",
            "yuv420p",
            "-f",
            "null",
            "-",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=6, **no_window_kwargs())
            if proc.returncode == 0:
                _HW_ENCODER_CACHE[ffmpeg_path] = (enc, label)
                _write_merge_log(f"Phát hiện GPU tăng tốc phần cứng: {label} ({enc})")
                return enc, label
        except Exception:
            continue

    _HW_ENCODER_CACHE[ffmpeg_path] = ("libx264", "CPU libx264")
    _write_merge_log("Không phát hiện GPU encoder tương thích — dùng CPU libx264 ổn định.")
    return "libx264", "CPU libx264"


def _encoder_args(encoder: str, video_codec: str = "h264", target_bitrate_bps: int = 0) -> list[str]:
    is_h265 = video_codec.lower() in ("h265", "hevc")
    if is_h265:
        if encoder == "h264_nvenc":
            args = ["-c:v", "hevc_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-pix_fmt", "yuv420p"]
        elif encoder == "h264_qsv":
            args = ["-c:v", "hevc_qsv", "-preset", "medium", "-global_quality", "23", "-pix_fmt", "yuv420p"]
        elif encoder == "h264_amf":
            args = ["-c:v", "hevc_amf", "-quality", "balanced", "-pix_fmt", "yuv420p"]
        else:
            args = ["-c:v", "libx265", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p"]
        if target_bitrate_bps > 0:
            args.extend(["-b:v", str(target_bitrate_bps)])
        return args

    if encoder == "h264_nvenc":
        args = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "20", "-pix_fmt", "yuv420p"]
        args.extend(["-b:v", str(target_bitrate_bps) if target_bitrate_bps > 0 else "0"])
        return args
    if encoder == "h264_qsv":
        args = ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "20", "-pix_fmt", "yuv420p"]
        if target_bitrate_bps > 0:
            args.extend(["-b:v", str(target_bitrate_bps)])
        return args
    if encoder == "h264_amf":
        args = ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "yuv420p"]
        if target_bitrate_bps > 0:
            args.extend(["-b:v", str(target_bitrate_bps)])
        return args
    args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p"]
    if target_bitrate_bps > 0:
        args.extend(["-b:v", str(target_bitrate_bps)])
    return args


def extract_clip_thumbnail(
    path: Path,
    out_dir: Path,
    ffmpeg_path: str = "ffmpeg",
    seek_sec: float = 0.5,
) -> Path | None:
    """Trích xuất 1 khung hình đại diện nhẹ (160px) cho Filmstrip Preview."""
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_key = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{path.stem}_{path.stat().st_size if path.exists() else 0}")[:64]
    out_png = out_dir / f"{safe_key}.jpg"
    if out_png.exists() and out_png.stat().st_size > 200:
        return out_png

    cmd = [
        ffmpeg_path,
        "-y",
        "-ss",
        f"{max(0.0, seek_sec):.2f}",
        "-i",
        str(path),
        "-vframes",
        "1",
        "-vf",
        "scale=160:-1:flags=fast_bilinear",
        "-q:v",
        "5",
        str(out_png),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=10, **no_window_kwargs())
        if proc.returncode == 0 and out_png.exists() and out_png.stat().st_size > 100:
            return out_png
    except Exception:
        pass
    return None


def _parse_ffmpeg_time_sec(text: str) -> float | None:
    m = re.search(r"out_time_us=(\d+)", text)
    if m:
        return int(m.group(1)) / 1_000_000.0
    m2 = re.search(r"out_time_ms=(\d+)", text)
    if m2:
        return int(m2.group(1)) / 1_000_000.0
    m3 = re.search(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m3:
        return int(m3.group(1)) * 3600 + int(m3.group(2)) * 60 + float(m3.group(3))
    return None


def _parse_ffmpeg_speed(text: str) -> float | None:
    m = re.search(r"speed=\s*([\d.]+)x", text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def verify_merged_output(
    output_path: Path,
    expected_duration_sec: float,
    expected_audio: bool,
    ffmpeg_path: str = "ffmpeg",
) -> MergeVerificationReport:
    """Hậu kiểm tự động file thành phẩm: thời lượng, stream, giải mã lỗi & timestamp."""
    if not output_path.exists() or output_path.stat().st_size < 512:
        return MergeVerificationReport(
            passed=False,
            expected_duration_sec=expected_duration_sec,
            actual_duration_sec=0.0,
            duration_diff_sec=expected_duration_sec,
            has_video=False,
            has_audio=False,
            expected_audio=expected_audio,
            decode_errors=["File thành phẩm không tồn tại hoặc rỗng."],
            summary="Hậu kiểm thất bại: file đầu ra rỗng.",
        )

    out_info = probe_video_clip(output_path, ffmpeg_path=ffmpeg_path)
    actual_dur = out_info.duration_sec
    diff = abs(actual_dur - expected_duration_sec)
    tol = max(0.8, expected_duration_sec * 0.03)

    errors: list[str] = []
    warnings: list[str] = []

    if not out_info.probe_ok:
        errors.append(f"Không đọc được video stream đầu ra: {out_info.probe_error}")
    if expected_audio and not out_info.has_audio:
        errors.append("Mất âm thanh: video nguồn có tiếng nhưng file sau khi ghép không có audio stream.")
    if actual_dur <= 0:
        errors.append("Thời lượng đầu ra = 0s.")
    elif diff > tol:
        errors.append(
            f"Sai lệch thời lượng bất thường: nguồn {expected_duration_sec:.2f}s nhưng đầu ra {actual_dur:.2f}s (lệch {diff:.2f}s)."
        )
    if expected_audio and out_info.has_audio and abs(out_info.video_duration_sec - out_info.audio_duration_sec) > max(1.0, tol):
        warnings.append(
            f"Chênh lệch thời lượng hình/tiếng đầu ra ({out_info.video_duration_sec:.2f}s vs {out_info.audio_duration_sec:.2f}s)."
        )

    # Kiểm tra giải mã & lỗi timestamp/DTS bằng FFmpeg null muxer
    # Video <= 180s kiểm tra toàn bộ; video dài hơn lấy mẫu đầu + giữa + cuối để tối ưu tốc độ
    decode_cmds: list[list[str]] = []
    if actual_dur <= 180.0:
        decode_cmds.append([ffmpeg_path, "-v", "error", "-i", str(output_path), "-f", "null", "-"])
    else:
        mid = max(0.0, actual_dur / 2.0 - 5.0)
        end = max(0.0, actual_dur - 10.0)
        for ss in (0.0, mid, end):
            decode_cmds.append(
                [ffmpeg_path, "-v", "error", "-ss", f"{ss:.2f}", "-t", "10", "-i", str(output_path), "-f", "null", "-"]
            )

    for dcmd in decode_cmds:
        try:
            dp = subprocess.run(
                dcmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                **no_window_kwargs(),
            )
            err_lines = [ln.strip() for ln in (dp.stderr or "").splitlines() if ln.strip()]
            severe = [
                ln for ln in err_lines
                if any(k in ln.lower() for k in ("non-monotonous", "corrupt", "invalid data", "error", "moov atom"))
            ]
            if severe:
                errors.extend(severe[:5])
        except Exception as exc:
            warnings.append(f"Không hoàn tất quét giải mã: {exc}")

    passed = len(errors) == 0
    if passed:
        summary = (
            f"Đạt hậu kiểm · Thời lượng {actual_dur:.2f}s / {expected_duration_sec:.2f}s · "
            f"{out_info.width}x{out_info.height} · {out_info.fps:.2f}fps · "
            f"{'Có âm thanh (' + out_info.audio_codec.upper() + ' ' + str(out_info.audio_sample_rate) + 'Hz)' if out_info.has_audio else 'Không âm thanh'}"
        )
    else:
        summary = "Hậu kiểm phát hiện lỗi: " + " | ".join(errors[:2])

    return MergeVerificationReport(
        passed=passed,
        expected_duration_sec=expected_duration_sec,
        actual_duration_sec=actual_dur,
        duration_diff_sec=diff,
        has_video=out_info.probe_ok,
        has_audio=out_info.has_audio,
        expected_audio=expected_audio,
        decode_errors=errors,
        warnings=warnings,
        summary=summary,
    )


def _run_ffmpeg_monitored(
    cmd: list[str],
    total_dur: float,
    probed: list[MergeClipItem],
    cumulative: list[float],
    mode_label: str,
    control: TaskControl | None,
    on_progress: Callable[[MergeProgressInfo], None] | None,
    base_pct: float = 0.0,
    pct_span: float = 95.0,
    output_path: Path | None = None,
    encoder_label: str = "",
) -> tuple[int, str]:
    _write_merge_log("CMD: " + " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **no_window_kwargs(),
    )

    def _clip_index_at(sec: float) -> int:
        for i, end_s in enumerate(cumulative):
            if sec <= end_s:
                return i
        return max(0, len(probed) - 1)

    t_start = time.monotonic()
    paused_total = 0.0
    smoothed_speed = 0.0
    last_sec = 0.0
    tail_lines: list[str] = []
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        if control is not None:
            if control.is_cancelled:
                proc.kill()
                raise TaskCancelledError("Đã hủy ghép video theo yêu cầu người dùng.")
            if control.is_paused:
                t_p0 = time.monotonic()
                while control.is_paused:
                    time.sleep(0.12)
                    if control.is_cancelled:
                        proc.kill()
                        raise TaskCancelledError("Đã hủy ghép video khi đang tạm dừng.")
                paused_total += time.monotonic() - t_p0

        line = raw_line.strip()
        if line:
            tail_lines.append(line)
            if len(tail_lines) > 40:
                tail_lines.pop(0)
        spd = _parse_ffmpeg_speed(line)
        if spd is not None and spd > 0:
            smoothed_speed = spd if smoothed_speed <= 0 else (smoothed_speed * 0.65 + spd * 0.35)

        sec = _parse_ffmpeg_time_sec(line)
        if sec is not None:
            last_sec = max(last_sec, sec)
            active_elapsed = max(0.05, (time.monotonic() - t_start) - paused_total)
            # Tốc độ thực tế = giây nội dung đã xử lý / giây chạy thật (không tính tạm dừng)
            wall_speed = last_sec / active_elapsed if active_elapsed >= 0.4 else 0.0
            eff_speed = smoothed_speed if smoothed_speed > 0.05 else wall_speed
            rel = min(1.0, last_sec / total_dur) if total_dur > 0 else 0.0
            pct = min(99.0, base_pct + rel * pct_span)
            idx = _clip_index_at(last_sec)
            rem_media = max(0.0, total_dur - last_sec)
            eta = (rem_media / eff_speed) if (eff_speed > 0.05 and active_elapsed >= 0.8) else 0.0
            written = 0
            if output_path is not None:
                try:
                    if output_path.exists():
                        written = output_path.stat().st_size
                except OSError:
                    written = 0
            if on_progress is not None:
                on_progress(
                    MergeProgressInfo(
                        percent=pct,
                        current_index=idx,
                        total_clips=len(probed),
                        current_name=probed[idx].path.name,
                        speed_x=round(eff_speed, 2),
                        eta_seconds=eta,
                        out_time_sec=last_sec,
                        total_duration_sec=total_dur,
                        phase="merging",
                        active_mode_label=mode_label,
                        bytes_written=written,
                        elapsed_sec=active_elapsed,
                        encoder_label=encoder_label,
                    )
                )

    proc.wait(timeout=30)
    tail_txt = "\n".join(tail_lines)
    if proc.returncode != 0:
        _write_merge_log(f"FFmpeg EXIT={proc.returncode}\n{tail_txt}")
    return proc.returncode, tail_txt


def _choose_target_video_params(
    probed: list[MergeClipItem],
    settings: MergeOutputSettings | None = None,
) -> tuple[int, int, float]:
    """Tính độ phân giải & FPS đích theo cài đặt người dùng hoặc nguồn chính."""
    ref = probed[0]
    src_w = ref.display_width if ref.display_width > 0 else 1920
    src_h = ref.display_height if ref.display_height > 0 else 1080
    is_portrait = src_h > src_w

    ar = (settings.aspect_ratio if settings else "source") or "source"
    res = (settings.resolution if settings else "source") or "source"

    res_map = {"480p": 480, "720p": 720, "1080p": 1080, "1440p": 1440, "2160p": 2160}
    ar_map = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5), "4:3": (4, 3)}

    if res == "source" and ar == "source":
        w, h = src_w, src_h
    else:
        short_side = res_map.get(res, min(src_w, src_h))
        if ar in ar_map:
            rw, rh = ar_map[ar]
            if rw >= rh:
                h = short_side
                w = int(round(h * rw / rh))
            else:
                w = short_side
                h = int(round(w * rh / rw))
        else:
            if is_portrait:
                w = short_side
                h = int(round(w * (src_h / max(1, src_w))))
            else:
                h = short_side
                w = int(round(h * (src_w / max(1, src_h))))

    w = max(16, w + (w % 2))
    h = max(16, h + (h % 2))

    fps_str = (settings.fps if settings else "source") or "source"
    if fps_str != "source":
        try:
            fps = float(fps_str)
        except ValueError:
            fps = ref.fps if 12.0 <= ref.fps <= 120.0 else 30.0
    else:
        fps = ref.fps if 12.0 <= ref.fps <= 120.0 else 30.0
    return w, h, round(fps, 3)


def _merge_fast_copy(
    probed: list[MergeClipItem],
    output_path: Path,
    ffmpeg_path: str,
    total_dur: float,
    cumulative: list[float],
    control: TaskControl | None,
    on_progress: Callable[[MergeProgressInfo], None] | None,
) -> tuple[bool, str]:
    fd, tmp_name = tempfile.mkstemp(prefix="d98_concat_", suffix=".txt")
    os.close(fd)
    tmp_list = Path(tmp_name)
    try:
        lines = []
        for c in probed:
            escaped = str(c.path.resolve()).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        tmp_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

        cmd = [
            ffmpeg_path,
            "-y",
            "-fflags",
            "+genpts",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(tmp_list),
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(output_path),
        ]
        rc, tail = _run_ffmpeg_monitored(
            cmd,
            total_dur=total_dur,
            probed=probed,
            cumulative=cumulative,
            mode_label="Ghép Nhanh (Stream Copy)",
            control=control,
            on_progress=on_progress,
            output_path=output_path,
            encoder_label="Stream Copy",
        )
        return rc == 0, tail
    finally:
        if tmp_list.exists():
            try:
                tmp_list.unlink()
            except OSError:
                pass


def _merge_safe_normalized(
    probed: list[MergeClipItem],
    output_path: Path,
    ffmpeg_path: str,
    total_dur: float,
    cumulative: list[float],
    control: TaskControl | None,
    on_progress: Callable[[MergeProgressInfo], None] | None,
    output_settings: MergeOutputSettings | None = None,
) -> tuple[bool, str, str]:
    """Ghép An Toàn: chuẩn hóa CFR/PTS/Audio/Resolution, chèn im lặng cho tập thiếu tiếng.

    - <= 8 tập: dùng FFmpeg Concat Filter 1 lượt (chất lượng tối đa).
    - > 8 tập (10, 50, 100 tập): chuẩn hóa từng tập sang MP4 đồng chuẩn (chung H.264/AAC/timebase 90k/FPS CFR)
      rồi ghép bằng Concat Demuxer -c copy để không bao giờ tràn RAM hay vượt giới hạn lệnh Windows.
    """
    cfg = output_settings or MergeOutputSettings()
    ref_w, ref_h, target_fps = _choose_target_video_params(probed, cfg)
    any_audio = any(c.has_audio for c in probed)
    encoder, enc_label = detect_hardware_h264_encoder(ffmpeg_path)
    codec_tag = "H.265" if cfg.video_codec.lower() in ("h265", "hevc") else "H.264"
    enc_display = f"{codec_tag} ({enc_label})" if encoder != "libx264" else codec_tag
    audio_br = cfg.audio_bitrate if cfg.audio_bitrate in ("128k", "192k", "256k", "320k") else "192k"
    mode_label = f"Ghép An Toàn ({enc_display} · {ref_w}×{ref_h} · {target_fps:g} FPS)"

    def _scale_filter() -> str:
        if cfg.fit_mode == "crop":
            return (
                f"scale={ref_w}:{ref_h}:force_original_aspect_ratio=increase,"
                f"crop={ref_w}:{ref_h}"
            )
        return (
            f"scale={ref_w}:{ref_h}:force_original_aspect_ratio=decrease,"
            f"pad={ref_w}:{ref_h}:(ow-iw)/2:(oh-ih)/2:black"
        )

    sf = _scale_filter()
    v_enc_args = _encoder_args(encoder, cfg.video_codec, cfg.target_bitrate_bps)

    # Nhánh 1: <= 8 tập -> FFmpeg concat filter 1-pass
    if len(probed) <= 8:
        cmd = [ffmpeg_path, "-y"]
        for c in probed:
            cmd.extend(["-i", str(c.path)])

        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for i, c in enumerate(probed):
            dur = max(0.05, c.duration_sec)
            filter_parts.append(
                f"[{i}:v]setpts=PTS-STARTPTS,"
                f"fps=fps={target_fps}:round=near,"
                f"{sf},"
                f"setsar=1,format=yuv420p[v{i}]"
            )
            if any_audio:
                if c.has_audio:
                    filter_parts.append(
                        f"[{i}:a]aresample=48000:async=1:first_pts=0,"
                        f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"apad,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS[a{i}]"
                    )
                else:
                    # Tạo âm thanh im lặng đúng thời lượng cho tập không có tiếng
                    filter_parts.append(
                        f"anullsrc=channel_layout=stereo:sample_rate=48000:d={dur:.6f},"
                        f"atrim=0:{dur:.6f},asetpts=PTS-STARTPTS[a{i}]"
                    )
                concat_inputs.append(f"[v{i}][a{i}]")
            else:
                concat_inputs.append(f"[v{i}]")

        if any_audio:
            filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(probed)}:v=1:a=1[vout][aout]"
            map_args = ["-map", "[vout]", "-map", "[aout]", *v_enc_args, "-c:a", "aac", "-b:a", audio_br, "-ar", "48000", "-ac", "2"]
        else:
            filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(probed)}:v=1:a=0[vout]"
            map_args = ["-map", "[vout]", *v_enc_args]

        extra_mux = ["-movflags", "+faststart"] if output_path.suffix.lower() in (".mp4", ".mov") else []
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                *map_args,
                "-video_track_timescale",
                "90000",
                *extra_mux,
                "-progress",
                "pipe:1",
                "-nostats",
                str(output_path),
            ]
        )

        rc, tail = _run_ffmpeg_monitored(
            cmd,
            total_dur=total_dur,
            probed=probed,
            cumulative=cumulative,
            mode_label=mode_label,
            control=control,
            on_progress=on_progress,
            output_path=output_path,
            encoder_label=enc_display,
        )
        # Nếu GPU encoder lỗi đột ngột -> tự động thử lại bằng CPU libx264
        if rc != 0 and encoder != "libx264":
            _write_merge_log(f"GPU encoder {encoder} lỗi, tự động chuyển sang CPU libx264.")
            _HW_ENCODER_CACHE[ffmpeg_path] = ("libx264", "CPU libx264")
            return _merge_safe_normalized(probed, output_path, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=cfg)
        return rc == 0, tail, encoder

    # Nhánh 2: > 8 tập (10, 50, 100 tập) -> chuẩn hóa từng tập về chung thông số rồi concat -c copy
    with tempfile.TemporaryDirectory(prefix="d98_safe_batch_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        norm_files: list[Path] = []
        n = len(probed)
        for i, c in enumerate(probed):
            if control is not None and control.is_cancelled:
                raise TaskCancelledError("Đã hủy ghép video theo yêu cầu người dùng.")
            dur = max(0.05, c.duration_sec)
            seg_out = tmp_root / f"seg_{i:04d}.mp4"
            vf = (
                f"setpts=PTS-STARTPTS,fps=fps={target_fps}:round=near,"
                f"{sf},setsar=1,format=yuv420p"
            )
            seg_cmd = [ffmpeg_path, "-y", "-i", str(c.path)]
            if any_audio and not c.has_audio:
                seg_cmd.extend(["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=48000:d={dur:.6f}"])
                seg_cmd.extend([
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-vf", vf,
                    "-af", f"atrim=0:{dur:.6f},asetpts=PTS-STARTPTS",
                    *v_enc_args,
                    "-c:a", "aac", "-b:a", audio_br, "-ar", "48000", "-ac", "2",
                    "-video_track_timescale", "90000",
                    "-progress", "pipe:1", "-nostats",
                    str(seg_out),
                ])
            elif any_audio:
                seg_cmd.extend([
                    "-map", "0:v:0", "-map", "0:a:0",
                    "-vf", vf,
                    "-af", f"aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS",
                    *v_enc_args,
                    "-c:a", "aac", "-b:a", audio_br, "-ar", "48000", "-ac", "2",
                    "-video_track_timescale", "90000",
                    "-progress", "pipe:1", "-nostats",
                    str(seg_out),
                ])
            else:
                seg_cmd.extend([
                    "-map", "0:v:0",
                    "-vf", vf,
                    *v_enc_args,
                    "-video_track_timescale", "90000",
                    "-progress", "pipe:1", "-nostats",
                    str(seg_out),
                ])

            rc, tail = _run_ffmpeg_monitored(
                seg_cmd,
                total_dur=dur,
                probed=[c],
                cumulative=[dur],
                mode_label=f"{mode_label} · Chuẩn hóa {i + 1}/{n}",
                control=control,
                on_progress=on_progress,
                base_pct=(i / n) * 88.0,
                pct_span=(1.0 / n) * 88.0,
                output_path=seg_out,
                encoder_label=enc_display,
            )
            if rc != 0:
                if encoder != "libx264":
                    _HW_ENCODER_CACHE[ffmpeg_path] = ("libx264", "CPU libx264")
                    return _merge_safe_normalized(probed, output_path, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=cfg)
                return False, tail, encoder
            norm_files.append(seg_out)

        list_file = tmp_root / "batch_concat.txt"
        list_file.write_text(
            "\n".join(f"file '{str(p.resolve()).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in norm_files) + "\n",
            encoding="utf-8",
        )
        extra_mux = ["-movflags", "+faststart"] if output_path.suffix.lower() in (".mp4", ".mov") else []
        final_cmd = [
            ffmpeg_path, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c", "copy", *extra_mux, "-progress", "pipe:1", "-nostats", str(output_path),
        ]
        rc, tail = _run_ffmpeg_monitored(
            final_cmd,
            total_dur=total_dur,
            probed=probed,
            cumulative=cumulative,
            mode_label=f"{mode_label} · Hợp nhất {n} tập",
            control=control,
            on_progress=on_progress,
            base_pct=88.0,
            pct_span=8.0,
            output_path=output_path,
            encoder_label=enc_display,
        )
        return rc == 0, tail, encoder


def _export_shifted_subtitles_sidecar(
    probed: list[MergeClipItem],
    timeline_segments: list[TimelineClipSegment],
    output_path: Path,
    ffmpeg_path: str,
) -> Path | None:
    """Trích xuất luồng phụ đề chữ từ các đoạn có phụ đề, dịch mốc theo vị trí ghép và xuất tệp .srt kèm theo."""
    from core.models import Segment, SubtitleDocument
    from core.subtitle_io import export_subtitle, load_subtitle

    merged_segs: list[Segment] = []
    idx_counter = 1
    with tempfile.TemporaryDirectory(prefix="d98_sub_merge_") as td:
        for clip, tseg in zip(probed, timeline_segments):
            if not clip.subtitle_streams:
                continue
            tmp_srt = Path(td) / f"sub_{tseg.index}.srt"
            cmd = [ffmpeg_path, "-y", "-v", "error", "-i", str(clip.path), "-map", "0:s:0", str(tmp_srt)]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
                if proc.returncode == 0 and tmp_srt.is_file() and tmp_srt.stat().st_size > 8:
                    doc = load_subtitle(tmp_srt)
                    offset_ms = int(round(tseg.start_sec * 1000.0))
                    for seg in doc.segments:
                        merged_segs.append(
                            Segment(
                                index=idx_counter,
                                start_ms=seg.start_ms + offset_ms,
                                end_ms=seg.end_ms + offset_ms,
                                source_text=seg.source_text,
                                translated_text=seg.translated_text,
                            )
                        )
                        idx_counter += 1
            except Exception:
                continue
    if not merged_segs:
        return None
    out_srt = output_path.with_suffix(".srt")
    export_subtitle(SubtitleDocument(format="srt", source_path=str(out_srt), segments=merged_segs), out_srt, use_translated=False)
    return out_srt


def merge_videos_ffmpeg(
    clips: list[MergeClipItem],
    output_path: Path,
    ffmpeg_path: str = "ffmpeg",
    mode: str = "safe",  # "safe" (mặc định) | "auto" | "fast" (alias "copy"/"normalize")
    control: TaskControl | None = None,
    on_progress: Callable[[MergeProgressInfo], None] | None = None,
    output_settings: MergeOutputSettings | None = None,
) -> MergeResult:
    """Ghép video chuẩn điện ảnh với 3 chế độ (An toàn · Tự động · Nhanh), tự nhận diện GPU và hậu kiểm bắt buộc."""
    if len(clips) < 2:
        raise ValueError("Cần ít nhất 2 video để ghép.")

    # Tương thích tên mode cũ
    mode_norm = {"copy": "fast", "normalize": "safe"}.get(mode, mode)
    if mode_norm not in ("safe", "auto", "fast"):
        mode_norm = "safe"

    t_start = time.monotonic()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Phân tích sâu từng tập bằng FFprobe & ghi log thông số
    probed: list[MergeClipItem] = []
    _write_merge_log(f"=== BẮT ĐẦU GHÉP {len(clips)} TẬP (mode={mode_norm}) -> {output_path} ===")
    for idx, c in enumerate(clips):
        pc = probe_video_clip(c.path, ffmpeg_path=ffmpeg_path)
        if not pc.probe_ok:
            raise RuntimeError(f"Tập #{idx + 1} '{c.path.name}' bị lỗi hoặc không đọc được: {pc.probe_error}")
        pc.thumbnail_path = c.thumbnail_path
        probed.append(pc)
        _write_merge_log(
            f"  Tập {idx + 1:02d}: {pc.path.name} | {pc.video_codec}({pc.video_profile}) {pc.pix_fmt} "
            f"{pc.width}x{pc.height} fps={pc.fps} (avg={pc.avg_frame_rate}, r={pc.r_frame_rate}, vfr={pc.is_vfr}) "
            f"tb={pc.video_timebase} rot={pc.rotation} dur={pc.duration_sec:.3f}s | "
            f"audio={'YES ' + pc.audio_codec + ' ' + str(pc.audio_sample_rate) + 'Hz/' + str(pc.audio_channels) + 'ch' if pc.has_audio else 'NO'}"
        )

    total_dur = sum(max(0.05, c.duration_sec) for c in probed)
    cumulative: list[float] = []
    timeline_segments: list[TimelineClipSegment] = []
    acc = 0.0
    for idx, c in enumerate(probed):
        dur = max(0.05, c.duration_sec)
        timeline_segments.append(
            TimelineClipSegment(
                index=idx,
                source_path=str(c.path),
                start_sec=round(acc, 4),
                end_sec=round(acc + dur, 4),
                duration_sec=round(dur, 4),
            )
        )
        acc += dur
        cumulative.append(acc)

    expected_audio = any(c.has_audio for c in probed)
    compat_ok, compat_reason = check_stream_copy_compatibility(probed)
    _write_merge_log(f"Kiểm tra tương thích Stream Copy: {compat_ok} — {compat_reason}")

    mode_used = "safe"
    encoder_used = "libx264"
    fallback_reason = ""
    tmp_out = output_path.with_name(f".{output_path.stem}_tmp_{uuid.uuid4().hex[:6]}{output_path.suffix}")

    try:
        if mode_norm == "fast":
            if not compat_ok:
                raise RuntimeError(
                    f"Không thể dùng Ghép Nhanh (Stream Copy) vì nguồn không tương thích: {compat_reason}\n"
                    "Hãy chọn 'Ghép An Toàn (Mặc định)' hoặc 'Ghép Tự Động'."
                )
            ok_fast, tail_fast = _merge_fast_copy(probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress)
            if not ok_fast:
                raise RuntimeError(f"FFmpeg Ghép Nhanh thất bại: {tail_fast[-350:]}")
            mode_used = "fast"
            encoder_used = "stream_copy"

        elif mode_norm == "auto":
            if compat_ok:
                ok_fast, tail_fast = _merge_fast_copy(probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress)
                if ok_fast:
                    ver_fast = verify_merged_output(tmp_out, total_dur, expected_audio, ffmpeg_path)
                    if ver_fast.passed:
                        mode_used = "fast"
                        encoder_used = "stream_copy"
                    else:
                        fallback_reason = f"Ghép nhanh không đạt hậu kiểm ({ver_fast.summary}) → tự động chuyển sang Ghép An Toàn."
                        _write_merge_log(fallback_reason)
                        ok_safe, tail_safe, encoder_used = _merge_safe_normalized(
                            probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=output_settings
                        )
                        if not ok_safe:
                            raise RuntimeError(f"FFmpeg Ghép An Toàn thất bại: {tail_safe[-350:]}")
                        mode_used = "safe"
                else:
                    fallback_reason = "Ghép nhanh lỗi FFmpeg → tự động chuyển sang Ghép An Toàn."
                    _write_merge_log(fallback_reason)
                    ok_safe, tail_safe, encoder_used = _merge_safe_normalized(
                        probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=output_settings
                    )
                    if not ok_safe:
                        raise RuntimeError(f"FFmpeg Ghép An Toàn thất bại: {tail_safe[-350:]}")
                    mode_used = "safe"
            else:
                fallback_reason = f"Tự động chọn Ghép An Toàn do: {compat_reason}"
                _write_merge_log(fallback_reason)
                ok_safe, tail_safe, encoder_used = _merge_safe_normalized(
                    probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=output_settings
                )
                if not ok_safe:
                    raise RuntimeError(f"FFmpeg Ghép An Toàn thất bại: {tail_safe[-350:]}")
                mode_used = "safe"

        else:  # mode_norm == "safe" (Mặc định)
            ok_safe, tail_safe, encoder_used = _merge_safe_normalized(
                probed, tmp_out, ffmpeg_path, total_dur, cumulative, control, on_progress, output_settings=output_settings
            )
            if not ok_safe:
                raise RuntimeError(f"FFmpeg Ghép An Toàn thất bại: {tail_safe[-350:]}")
            mode_used = "safe"

        # Hậu kiểm tự động bắt buộc trên tệp tạm trước khi công bố thành phẩm
        if on_progress is not None:
            on_progress(
                MergeProgressInfo(
                    percent=98.0,
                    current_index=len(probed) - 1,
                    total_clips=len(probed),
                    current_name=output_path.name,
                    speed_x=0.0,
                    eta_seconds=0.0,
                    out_time_sec=total_dur,
                    total_duration_sec=total_dur,
                    phase="verifying",
                    active_mode_label="Đang hậu kiểm đầu ra...",
                    bytes_written=tmp_out.stat().st_size if tmp_out.exists() else 0,
                    elapsed_sec=time.monotonic() - t_start,
                )
            )

        ver = verify_merged_output(tmp_out, total_dur, expected_audio, ffmpeg_path=ffmpeg_path)
        _write_merge_log(f"Hậu kiểm: passed={ver.passed} | {ver.summary}")
        if not ver.passed:
            raise RuntimeError(
                f"File ghép không đạt kiểm tra chất lượng: {ver.summary}\n"
                "Vui lòng thử lại với chế độ 'Ghép An Toàn (Mặc định)'."
            )

        os.replace(tmp_out, output_path)
    except Exception:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    if output_settings is not None and output_settings.keep_subtitles:
        _export_shifted_subtitles_sidecar(probed, timeline_segments, output_path, ffmpeg_path)

    final_size = output_path.stat().st_size if output_path.exists() else 0
    if on_progress is not None:
        on_progress(
            MergeProgressInfo(
                percent=100.0,
                current_index=len(probed) - 1,
                total_clips=len(probed),
                current_name=output_path.name,
                speed_x=0.0,
                eta_seconds=0.0,
                out_time_sec=ver.actual_duration_sec,
                total_duration_sec=ver.actual_duration_sec,
                phase="done",
                active_mode_label="Hoàn tất & Đạt hậu kiểm",
            )
        )

    return MergeResult(
        output_path=output_path,
        total_duration_sec=ver.actual_duration_sec,
        output_size_bytes=final_size,
        clip_count=len(probed),
        elapsed_sec=time.monotonic() - t_start,
        mode_requested=mode_norm,
        mode_used=mode_used,
        encoder_used=encoder_used,
        verification=ver,
        timeline_segments=timeline_segments,
        fallback_reason=fallback_reason,
    )
