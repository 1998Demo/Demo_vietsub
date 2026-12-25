from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskControl
from core.text_engine.models import TextLayer
from core.text_engine.renderer import TextRenderer

logger = logging.getLogger(__name__)


@dataclass
class TextExportOptions:
    resolution: str = "1080p"  # 720p | 1080p | 2K | 4K
    fps: int = 30  # 24 | 25 | 30 | 50 | 60
    aspect_ratio: str = "source"  # source | 16:9 | 9:16 | 1:1 | 4:5
    bgm_path: Path | None = None
    audio_path: Path | None = None
    bgm_volume: float = 0.30
    voice_volume: float = 1.0
    speed: float = 1.0
    flip_h: bool = False
    flip_v: bool = False
    prefer_gpu: bool = True


def resolve_target_dimensions(
    source_w: int,
    source_h: int,
    resolution: str = "1080p",
    aspect_ratio: str = "source",
) -> tuple[int, int]:
    """Tính kích thước xuất chuẩn (luôn là số chẵn cho H.264/NVENC)."""
    base_map = {
        "720p": 720,
        "1080p": 1080,
        "2K": 1440,
        "2k": 1440,
        "1440p": 1440,
        "4K": 2160,
        "4k": 2160,
        "2160p": 2160,
    }
    short_side = base_map.get(resolution, 1080)

    if aspect_ratio == "16:9":
        w, h = int(short_side * 16 / 9), short_side
    elif aspect_ratio == "9:16":
        w, h = short_side, int(short_side * 16 / 9)
    elif aspect_ratio == "1:1":
        w, h = short_side, short_side
    elif aspect_ratio == "4:5":
        w, h = short_side, int(short_side * 5 / 4)
    else:
        if source_w >= source_h:
            h = short_side
            w = max(2, int(round(short_side * (source_w / max(1, source_h)))))
        else:
            w = short_side
            h = max(2, int(round(short_side * (source_h / max(1, source_w)))))

    # Đảm bảo chẵn
    w = max(2, w - (w % 2))
    h = max(2, h - (h % 2))
    return w, h


def _resolve_ffmpeg_path(audio_engine: AudioEngine) -> Path:
    if hasattr(audio_engine, "_resolve_ffmpeg"):
        return Path(audio_engine._resolve_ffmpeg())
    return Path(audio_engine.ffmpeg_path)


def probe_video_info(audio_engine: AudioEngine, video_path: Path) -> tuple[int, int, float, float]:
    """Đọc (width, height, duration_sec, fps) bằng ffprobe."""
    ffmpeg_p = _resolve_ffmpeg_path(audio_engine)
    ffprobe = ffmpeg_p.with_name("ffprobe.exe" if ffmpeg_p.suffix.lower() == ".exe" else "ffprobe")
    if not ffprobe.exists():
        dur_ms = audio_engine.probe_duration_ms(video_path) if hasattr(audio_engine, "probe_duration_ms") else 10_000
        return 1920, 1080, max(0.2, dur_ms / 1000.0), 30.0
    cmd = [
        str(ffprobe),
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate:format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
    w, h, fps, dur = 1920, 1080, 30.0, 10.0
    try:
        if len(lines) >= 2:
            w, h = int(lines[0]), int(lines[1])
        if len(lines) >= 3 and "/" in lines[2]:
            num, den = lines[2].split("/", 1)
            fps = max(1.0, float(num) / max(1.0, float(den)))
        elif len(lines) >= 3:
            fps = max(1.0, float(lines[2]))
        if len(lines) >= 4:
            dur = max(0.1, float(lines[3]))
    except Exception:
        pass
    if dur <= 0.1:
        dur_ms = audio_engine.probe_duration_ms(video_path) if hasattr(audio_engine, "probe_duration_ms") else 10_000
        dur = max(0.2, dur_ms / 1000.0)
    return w, h, dur, fps


def _has_nvenc(ffmpeg_path: Path) -> bool:
    try:
        res = subprocess.run([str(ffmpeg_path), "-hide_banner", "-encoders"], capture_output=True, text=True, check=False, timeout=5, **no_window_kwargs())
        return "h264_nvenc" in (res.stdout or "")
    except Exception:
        return False


def export_video_with_text_layers(
    video_path: Path,
    layers: list[TextLayer],
    output_mp4: Path,
    options: TextExportOptions,
    audio_engine: AudioEngine,
    renderer: TextRenderer | None = None,
    control: TaskControl | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Xuất video thật bằng FFmpeg kết hợp luồng RGBA trực tiếp từ TextRenderer.

    Preview và Export dùng chung 100% TextRenderer -> chữ, font tiếng Việt, viền, bóng,
    nền, 18 hiệu ứng nghệ thuật, chữ chạy Marquee, Karaoke và Keyframe khớp tuyệt đối!
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {video_path}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    text_renderer = renderer or TextRenderer()

    src_w, src_h, dur_sec, _src_fps = probe_video_info(audio_engine, video_path)
    out_w, out_h = resolve_target_dimensions(src_w, src_h, options.resolution, options.aspect_ratio)
    fps = int(options.fps) if options.fps in {24, 25, 30, 50, 60} else 30
    total_frames = max(1, int(round(dur_sec * fps)))

    if on_progress:
        on_progress(5, f"Chuẩn bị xuất {out_w}×{out_h} @ {fps}fps ({total_frames} khung hình)...")

    # Xây chuỗi bộ lọc nền cho video gốc (scale + pad giữ tỷ lệ, flip nếu bật)
    v_filters: list[str] = [
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease",
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:black",
        f"fps={fps}",
        "format=rgba",
    ]
    if options.flip_h:
        v_filters.append("hflip")
    if options.flip_v:
        v_filters.append("vflip")

    # Thử dùng NVENC nếu hệ thống hỗ trợ, tự động fallback về libx264 nếu gặp lỗi GPU
    ffmpeg_p = _resolve_ffmpeg_path(audio_engine)
    codecs_to_try = ["h264_nvenc", "libx264"] if (options.prefer_gpu and _has_nvenc(ffmpeg_p)) else ["libx264"]
    last_err = ""

    for codec in codecs_to_try:
        cmd: list[str] = [
            str(ffmpeg_p),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{out_w}x{out_h}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
        ]

        has_custom_audio = options.audio_path is not None and Path(options.audio_path).is_file()
        has_bgm = options.bgm_path is not None and options.bgm_path.exists()
        audio_input_idx = 2
        if has_custom_audio:
            cmd.extend(["-i", str(Path(options.audio_path))])
            bgm_input_idx = 3
        else:
            bgm_input_idx = 2
        if has_bgm:
            cmd.extend(["-stream_loop", "-1", "-i", str(options.bgm_path)])

        filter_complex = f"[0:v]{','.join(v_filters)}[base];[base][1:v]overlay=0:0:shortest=1,format=yuv420p[vout]"
        if has_bgm:
            vol_v = max(0.0, min(2.5, options.voice_volume))
            vol_b = max(0.0, min(1.5, options.bgm_volume))
            src_a_ref = f"[{audio_input_idx}:a]" if has_custom_audio else "[0:a]"
            filter_complex += f";{src_a_ref}volume={vol_v:.2f}[a0];[{bgm_input_idx}:a]volume={vol_b:.2f}[a1];[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[aout]"

        cmd.extend(["-filter_complex", filter_complex, "-map", "[vout]"])
        if has_bgm:
            cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
        elif has_custom_audio:
            cmd.extend(["-map", f"{audio_input_idx}:a:0", "-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"])

        if codec == "h264_nvenc":
            cmd.extend(["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"])
        else:
            cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "19"])

        cmd.extend(["-movflags", "+faststart", "-shortest", str(output_mp4)])

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **no_window_kwargs(),
        )
        assert proc.stdin is not None
        assert proc.stderr is not None

        # Đọc stderr trên luồng nền tránh đầy bộ đệm pipe gây treo (deadlock) trên Windows
        stderr_chunks: list[bytes] = []

        def _drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                stderr_chunks.append(proc.stderr.read())
            except Exception:
                pass

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        # Khung trong suốt tái sử dụng khi không có layer nào hiển thị tại thời điểm t
        empty_frame_bytes = bytes(out_w * out_h * 4)
        aborted = False

        try:
            for f_idx in range(total_frames):
                if control:
                    control.check_point()
                t_ms = int(round((f_idx / fps) * 1000.0))
                active_layers = [ly for ly in layers if ly.visible and ly.start_ms <= t_ms <= ly.end_ms]
                if not active_layers:
                    frame_bytes = empty_frame_bytes
                else:
                    qimg = text_renderer.render_rgba_image(active_layers, t_ms, out_w, out_h)
                    ptr = qimg.constBits()
                    frame_bytes = bytes(ptr[: out_w * out_h * 4])

                try:
                    proc.stdin.write(frame_bytes)
                except BrokenPipeError:
                    break

                if on_progress and (f_idx % max(1, fps // 2) == 0 or f_idx == total_frames - 1):
                    pct = 10 + int((f_idx + 1) / total_frames * 85)
                    on_progress(min(96, pct), f"Đang xuất khung hình {f_idx + 1}/{total_frames} ({codec})...")
        except InterruptedError:
            aborted = True
            proc.kill()
            proc.wait()
            raise
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

        stderr_thread.join(timeout=5.0)
        stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="ignore")
        ret = proc.wait()
        if not aborted and ret == 0 and output_mp4.exists() and output_mp4.stat().st_size > 0:
            if on_progress:
                on_progress(100, f"Xuất video thành công: {output_mp4.name}")
            return output_mp4

        last_err = stderr_text[-500:] if stderr_text else f"FFmpeg mã lỗi {ret}"
        logger.warning("Codec %s thất bại (%s), thử codec dự phòng...", codec, last_err)

    raise RuntimeError(f"Xuất video thất bại: {last_err}")
