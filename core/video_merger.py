from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl


@dataclass
class MergeClipItem:
    """Thông tin một đoạn video trong hàng đợi ghép."""

    path: Path
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    size_bytes: int = 0
    has_audio: bool = True
    thumbnail_path: Path | None = None
    status: str = "pending"  # pending | processing | done | error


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
    phase: str = "merging"  # probing | merging | finalizing | done


@dataclass
class MergeResult:
    """Kết quả sau khi ghép video hoàn tất."""

    output_path: Path
    total_duration_sec: float
    output_size_bytes: int
    clip_count: int
    elapsed_sec: float
    mode: str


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


def probe_video_clip(path: Path, ffmpeg_path: str = "ffmpeg") -> MergeClipItem:
    """Đọc thời lượng, độ phân giải, FPS, audio và dung lượng thực tế bằng ffprobe."""
    item = MergeClipItem(path=path)
    if path.exists():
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
            timeout=15,
            **no_window_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data: dict[str, Any] = json.loads(proc.stdout)
            fmt = data.get("format") or {}
            if fmt.get("duration"):
                item.duration_sec = max(0.0, float(fmt["duration"]))
            streams = data.get("streams") or []
            item.has_audio = any(s.get("codec_type") == "audio" for s in streams)
            for s in streams:
                if s.get("codec_type") == "video":
                    item.width = int(s.get("width") or 0)
                    item.height = int(s.get("height") or 0)
                    r_fps = str(s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1")
                    if "/" in r_fps:
                        num, den = r_fps.split("/", 1)
                        try:
                            d = float(den)
                            item.fps = round(float(num) / d, 2) if d > 0 else 0.0
                        except ValueError:
                            item.fps = 0.0
                    if item.duration_sec <= 0 and s.get("duration"):
                        try:
                            item.duration_sec = max(0.0, float(s["duration"]))
                        except ValueError:
                            pass
                    break
    except Exception:
        pass
    return item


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


def merge_videos_ffmpeg(
    clips: list[MergeClipItem],
    output_path: Path,
    ffmpeg_path: str = "ffmpeg",
    mode: str = "auto",  # "copy" | "normalize" | "auto"
    control: TaskControl | None = None,
    on_progress: Callable[[MergeProgressInfo], None] | None = None,
) -> MergeResult:
    """Ghép nhiều đoạn video bằng FFmpeg, trả tiến trình thực tế (%, tập hiện tại, speed, ETA).

    - mode='copy': dùng concat demuxer (-c copy), siêu nhanh, giữ nguyên chất lượng gốc.
    - mode='normalize': chuẩn hóa độ phân giải/FPS/audio cùng chuẩn rồi ghép bằng filter_complex.
    - mode='auto': tự chọn copy nếu các clip cùng độ phân giải & audio; khác nhau thì dùng normalize.
    """
    if len(clips) < 2:
        raise ValueError("Cần ít nhất 2 video để ghép.")

    t_start = time.monotonic()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Bảo đảm mọi clip đều có duration_sec thực tế
    probed: list[MergeClipItem] = []
    for c in clips:
        if c.duration_sec <= 0:
            pc = probe_video_clip(c.path, ffmpeg_path=ffmpeg_path)
            c.duration_sec = pc.duration_sec
            c.width = pc.width
            c.height = pc.height
            c.fps = pc.fps
            c.has_audio = pc.has_audio
            c.size_bytes = pc.size_bytes
        probed.append(c)

    total_dur = sum(max(0.1, c.duration_sec) for c in probed)
    cumulative: list[float] = []
    acc = 0.0
    for c in probed:
        acc += max(0.1, c.duration_sec)
        cumulative.append(acc)

    # Quyết định chế độ ghép
    eff_mode = mode
    if eff_mode == "auto":
        dims = {(c.width, c.height) for c in probed if c.width > 0 and c.height > 0}
        audio_flags = {c.has_audio for c in probed}
        eff_mode = "copy" if (len(dims) <= 1 and len(audio_flags) <= 1) else "normalize"

    def _clip_index_at(sec: float) -> int:
        for i, end_s in enumerate(cumulative):
            if sec <= end_s:
                return i
        return len(probed) - 1

    tmp_list: Path | None = None
    try:
        if eff_mode == "copy":
            fd, tmp_name = tempfile.mkstemp(prefix="d98_concat_", suffix=".txt")
            os.close(fd)
            tmp_list = Path(tmp_name)
            lines = []
            for c in probed:
                escaped = str(c.path.resolve()).replace("'", "'\\''")
                lines.append(f"file '{escaped}'")
            tmp_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

            cmd = [
                ffmpeg_path,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(tmp_list),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-nostats",
                str(output_path),
            ]
        else:
            # Chuẩn hóa về kích thước của clip đầu tiên (mặc định 1920x1080 nếu không đọc được)
            ref_w = probed[0].width if probed[0].width > 0 else 1920
            ref_h = probed[0].height if probed[0].height > 0 else 1080
            ref_w += ref_w % 2
            ref_h += ref_h % 2
            all_have_audio = all(c.has_audio for c in probed)

            cmd = [ffmpeg_path, "-y"]
            for c in probed:
                cmd.extend(["-i", str(c.path)])

            v_parts: list[str] = []
            concat_inputs: list[str] = []
            for i, c in enumerate(probed):
                v_parts.append(
                    f"[{i}:v]scale={ref_w}:{ref_h}:force_original_aspect_ratio=decrease,"
                    f"pad={ref_w}:{ref_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p[v{i}]"
                )
                if all_have_audio:
                    v_parts.append(
                        f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]"
                    )
                    concat_inputs.append(f"[v{i}][a{i}]")
                else:
                    concat_inputs.append(f"[v{i}]")

            if all_have_audio:
                filter_complex = ";".join(v_parts) + f";{''.join(concat_inputs)}concat=n={len(probed)}:v=1:a=1[vout][aout]"
                map_args = ["-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k"]
            else:
                filter_complex = ";".join(v_parts) + f";{''.join(concat_inputs)}concat=n={len(probed)}:v=1:a=0[vout]"
                map_args = ["-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]

            cmd.extend(
                [
                    "-filter_complex",
                    filter_complex,
                    *map_args,
                    "-movflags",
                    "+faststart",
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    str(output_path),
                ]
            )

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **no_window_kwargs(),
        )

        last_speed = 0.0
        last_sec = 0.0
        tail_lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if control is not None:
                if control.is_cancelled:
                    proc.kill()
                    raise TaskCancelledError("Đã hủy ghép video theo yêu cầu người dùng.")
                while control.is_paused:
                    time.sleep(0.12)
                    if control.is_cancelled:
                        proc.kill()
                        raise TaskCancelledError("Đã hủy ghép video khi đang tạm dừng.")

            line = raw_line.strip()
            if line:
                tail_lines.append(line)
                if len(tail_lines) > 30:
                    tail_lines.pop(0)
            spd = _parse_ffmpeg_speed(line)
            if spd is not None and spd > 0:
                last_speed = spd

            sec = _parse_ffmpeg_time_sec(line)
            if sec is not None:
                last_sec = max(last_sec, sec)
                pct = min(99.5, (last_sec / total_dur) * 100.0) if total_dur > 0 else 0.0
                idx = _clip_index_at(last_sec)
                rem_media = max(0.0, total_dur - last_sec)
                eta = (rem_media / last_speed) if last_speed > 0.05 else 0.0
                if on_progress is not None:
                    on_progress(
                        MergeProgressInfo(
                            percent=pct,
                            current_index=idx,
                            total_clips=len(probed),
                            current_name=probed[idx].path.name,
                            speed_x=last_speed,
                            eta_seconds=eta,
                            out_time_sec=last_sec,
                            total_duration_sec=total_dur,
                            phase="merging",
                        )
                    )

        proc.wait(timeout=15)
        if proc.returncode != 0:
            # Nếu copy thất bại (khác codec/profile), tự động fallback sang normalize 1 lần
            if eff_mode == "copy" and mode == "auto":
                return merge_videos_ffmpeg(
                    clips=probed,
                    output_path=output_path,
                    ffmpeg_path=ffmpeg_path,
                    mode="normalize",
                    control=control,
                    on_progress=on_progress,
                )
            tail = "\n".join(tail_lines)[-400:]
            raise RuntimeError(f"FFmpeg ghép video thất bại (mã {proc.returncode}): {tail}")

        out_probe = probe_video_clip(output_path, ffmpeg_path=ffmpeg_path)
        final_dur = out_probe.duration_sec if out_probe.duration_sec > 0 else total_dur
        final_size = output_path.stat().st_size if output_path.exists() else 0

        if on_progress is not None:
            on_progress(
                MergeProgressInfo(
                    percent=100.0,
                    current_index=len(probed) - 1,
                    total_clips=len(probed),
                    current_name=output_path.name,
                    speed_x=last_speed,
                    eta_seconds=0.0,
                    out_time_sec=final_dur,
                    total_duration_sec=final_dur,
                    phase="done",
                )
            )

        return MergeResult(
            output_path=output_path,
            total_duration_sec=final_dur,
            output_size_bytes=final_size,
            clip_count=len(probed),
            elapsed_sec=time.monotonic() - t_start,
            mode=eff_mode,
        )
    finally:
        if tmp_list is not None and tmp_list.exists():
            try:
                tmp_list.unlink()
            except OSError:
                pass
