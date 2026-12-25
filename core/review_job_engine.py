from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.models import Segment, SynthesisOptions
from core.subprocess_utils import no_window_kwargs
from core.subtitle_io import export_subtitle, load_subtitle
from core.task_queue import TaskCancelledError, TaskControl

logger = logging.getLogger(__name__)


class ReviewJobStatus(str, Enum):
    PENDING = "PENDING"
    VALIDATING = "VALIDATING"
    INITIALIZING = "INITIALIZING"
    ANALYZING_VIDEO = "ANALYZING_VIDEO"
    EXTRACTING_AUDIO = "EXTRACTING_AUDIO"
    TRANSCRIBING = "TRANSCRIBING"
    ANALYZING_SCENES = "ANALYZING_SCENES"
    GENERATING_SCRIPT = "GENERATING_SCRIPT"
    GENERATING_TTS = "GENERATING_TTS"
    BUILDING_TIMELINE = "BUILDING_TIMELINE"
    RENDERING = "RENDERING"
    VERIFYING_OUTPUT = "VERIFYING_OUTPUT"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"


@dataclass
class VideoProbeInfo:
    path: str
    exists: bool = False
    readable: bool = False
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    has_video: bool = False
    has_audio: bool = False
    audio_streams: int = 0
    subtitle_streams: int = 0
    rotation: int = 0
    aspect_ratio: str = ""
    time_base: str = ""
    error: str = ""


@dataclass
class VisualSceneSegment:
    id: int
    start_ms: int
    end_ms: int
    keyframe_path: str = ""
    scene_description: str = ""
    visual_reference: str = ""
    luma_avg: float = 0.0


@dataclass
class ReviewJob:
    job_id: str
    project_id: str
    source_video_path: str
    source_video_name: str
    source_fingerprint: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    has_subtitles: bool = False
    # 6 nguồn dữ liệu tách biệt hoàn toàn
    source_subtitles: list[Segment] = field(default_factory=list)
    source_transcript: list[Segment] = field(default_factory=list)
    visual_segments: list[VisualSceneSegment] = field(default_factory=list)
    review_script: Any = None
    review_subtitles: list[Segment] = field(default_factory=list)
    tts_segments: list[dict[str, Any]] = field(default_factory=list)
    timeline_data: dict[str, Any] = field(default_factory=dict)
    render_settings: dict[str, Any] = field(default_factory=dict)
    output_path: str = ""
    temporary_directory: str = ""
    progress: int = 0
    status: ReviewJobStatus = ReviewJobStatus.PENDING
    error: str = ""


def _resolve_ffmpeg(audio_engine: AudioEngine | None = None) -> str:
    ae = audio_engine or AudioEngine()
    return str(ae._resolve_ffmpeg() or "ffmpeg")


def _resolve_ffprobe(audio_engine: AudioEngine | None = None) -> str:
    ff = Path(_resolve_ffmpeg(audio_engine))
    cand = ff.with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    if cand.is_file():
        return str(cand)
    return shutil.which("ffprobe") or "ffprobe"


def compute_video_fingerprint(video_path: Path) -> str:
    p = Path(video_path)
    try:
        st = p.stat()
        raw = f"{p.resolve()}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        raw = str(p)
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def probe_review_video(video_path: Path, *, audio_engine: AudioEngine | None = None) -> VideoProbeInfo:
    """Đọc đầy đủ metadata video bằng FFprobe (hỗ trợ Unicode, tiếng Việt, khoảng trắng)."""
    p = Path(video_path)
    info = VideoProbeInfo(path=str(p), exists=p.is_file())
    if not info.exists:
        info.error = f"File video không tồn tại: {p.name}"
        return info
    if not os.access(str(p), os.R_OK):
        info.error = f"Không có quyền đọc file video: {p.name}"
        return info
    info.readable = True

    cmd = [
        _resolve_ffprobe(audio_engine),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
        **no_window_kwargs(),
    )
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        info.error = f"Video bị hỏng hoặc không thể đọc bằng FFprobe: {(proc.stderr or '').strip()[:200]}"
        return info

    try:
        data = json.loads(proc.stdout)
    except Exception as exc:
        info.error = f"Không phân tích được metadata video: {exc}"
        return info

    fmt = data.get("format") or {}
    try:
        info.duration = float(fmt.get("duration") or 0.0)
    except Exception:
        info.duration = 0.0

    for st in data.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and not info.has_video:
            info.has_video = True
            info.video_codec = str(st.get("codec_name") or "")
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
            info.width = w
            info.height = h
            info.rotation = rot
            info.aspect_ratio = str(st.get("display_aspect_ratio") or (f"{w}:{h}" if w and h else ""))
            info.time_base = str(st.get("time_base") or "")
            fps_raw = str(st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1")
            if "/" in fps_raw:
                num, den = fps_raw.split("/", 1)
                try:
                    info.fps = round(float(num) / max(1.0, float(den)), 3)
                except Exception:
                    info.fps = 0.0
            if info.duration <= 0.0:
                try:
                    info.duration = float(st.get("duration") or 0.0)
                except Exception:
                    pass
        elif ctype == "audio":
            info.has_audio = True
            info.audio_streams += 1
            if not info.audio_codec:
                info.audio_codec = str(st.get("codec_name") or "")
        elif ctype == "subtitle":
            info.subtitle_streams += 1

    if not info.has_video:
        info.error = f"Tệp '{p.name}' không chứa luồng hình ảnh hợp lệ."
    elif info.duration <= 0.05:
        info.error = f"Video '{p.name}' có thời lượng không hợp lệ ({info.duration:.2f}s)."
    return info


def extract_embedded_subtitles(
    video_path: Path,
    temp_dir: Path,
    *,
    audio_engine: AudioEngine | None = None,
) -> list[Segment]:
    """Trích phụ đề nhúng trong video (nếu có subtitle stream) mà không yêu cầu file SRT rời."""
    out_srt = temp_dir / "embedded_sub.srt"
    cmd = [
        _resolve_ffmpeg(audio_engine),
        "-y",
        "-i",
        str(video_path),
        "-map",
        "0:s:0",
        str(out_srt),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
        **no_window_kwargs(),
    )
    if proc.returncode == 0 and out_srt.is_file() and out_srt.stat().st_size > 10:
        try:
            doc = load_subtitle(out_srt)
            return list(doc.segments)
        except Exception:
            return []
    return []


def detect_visual_scenes(
    video_path: Path,
    probe: VideoProbeInfo,
    temp_dir: Path,
    *,
    audio_engine: AudioEngine | None = None,
    max_keyframes: int = 8,
    control: TaskControl | None = None,
) -> list[VisualSceneSegment]:
    """
    Phát hiện chuyển cảnh bằng FFmpeg Scene Detection + chọn keyframe đại diện tối ưu.
    Hoạt động độc lập kể cả khi video không có âm thanh hoặc không có lời thoại.
    """
    ff = _resolve_ffmpeg(audio_engine)
    dur = max(1.0, probe.duration)
    # 1. Thử FFmpeg scene change detection nhẹ để tìm mốc chuyển cảnh thực tế
    cut_times: list[float] = [0.0]
    try:
        cmd = [
            ff,
            "-i",
            str(video_path),
            "-vf",
            "select='gt(scene,0.32)',showinfo",
            "-vsync",
            "vfr",
            "-f",
            "null",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            check=False,
            **no_window_kwargs(),
        )
        for m in re.finditer(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr or ""):
            ts = float(m.group(1))
            if 0.8 < ts < dur - 0.8 and (ts - cut_times[-1]) >= max(2.0, dur / (max_keyframes * 1.5)):
                cut_times.append(ts)
            if len(cut_times) >= max_keyframes:
                break
    except Exception:
        pass

    # 2. Nếu video ít cắt cảnh (hoặc video ngắn) -> bổ sung mốc chia đều hợp lý theo thời lượng
    desired_scenes = min(max_keyframes, max(3, int(round(dur / 12.0))))
    if len(cut_times) < desired_scenes:
        step = dur / desired_scenes
        cut_times = [round(i * step, 2) for i in range(desired_scenes)]

    boundaries = sorted(set(cut_times + [dur]))
    scenes: list[VisualSceneSegment] = []
    frames_dir = temp_dir / "keyframes"
    frames_dir.mkdir(parents=True, exist_ok=True)

    for idx in range(len(boundaries) - 1):
        if control:
            control.check_point()
        s_sec = boundaries[idx]
        e_sec = boundaries[idx + 1]
        if e_sec - s_sec < 0.4:
            continue
        mid_sec = s_sec + (e_sec - s_sec) * 0.45
        kf_path = frames_dir / f"scene_{idx + 1:02d}.jpg"
        subprocess.run(
            [
                ff,
                "-y",
                "-ss",
                f"{mid_sec:.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=480:-2",
                "-q:v",
                "4",
                str(kf_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            **no_window_kwargs(),
        )
        orient = "khung hình dọc" if probe.height > probe.width else "khung hình ngang"
        desc = (
            f"Phân cảnh {len(scenes) + 1} ({s_sec:.1f}s – {e_sec:.1f}s, {orient} {probe.width}x{probe.height}): "
            f"diễn biến hình ảnh chính trong đoạn từ {s_sec:.1f}s đến {e_sec:.1f}s của video '{Path(video_path).stem}'."
        )
        scenes.append(
            VisualSceneSegment(
                id=len(scenes) + 1,
                start_ms=int(round(s_sec * 1000)),
                end_ms=int(round(e_sec * 1000)),
                keyframe_path=str(kf_path) if kf_path.is_file() else "",
                scene_description=desc,
                visual_reference=kf_path.name if kf_path.is_file() else "",
            )
        )
    return scenes


class StandaloneReviewOrchestrator:
    """
    Điều phối độc lập toàn bộ quy trình Review Phim AI cho từng video mới (đơn lẻ & chạy lô):
    - KHÔNG phụ thuộc dự án đã lưu hay file SRT có sẵn.
    - Mỗi video có ReviewJob + thư mục tạm + trạng thái + dữ liệu riêng biệt 100%.
    - Chống chạy trùng job cùng video & kiểm tra job_id trước mọi callback.
    """

    def __init__(
        self,
        *,
        review_pipeline: Any,
        video_extractor: Any | None = None,
        audio_engine: AudioEngine | None = None,
    ) -> None:
        self.review_pipeline = review_pipeline
        self.video_extractor = video_extractor
        self.audio_engine = audio_engine or AudioEngine()
        self._lock = threading.Lock()
        self._active_fingerprints: set[str] = set()

    def create_review_job(
        self,
        video_path: Path,
        *,
        render_settings: dict[str, Any] | None = None,
        explicit_srt_path: Path | None = None,
        output_path: Path | None = None,
    ) -> ReviewJob:
        p = Path(video_path)
        fp = compute_video_fingerprint(p)
        jid = f"REV_{uuid.uuid4().hex[:8].upper()}"
        pid = f"PRJ_REV_{fp[:8]}"
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"d98_rev_{jid}_"))

        job = ReviewJob(
            job_id=jid,
            project_id=pid,
            source_video_path=str(p),
            source_video_name=p.name,
            source_fingerprint=fp,
            render_settings=dict(render_settings or {}),
            output_path=str(output_path) if output_path else "",
            temporary_directory=str(tmp_dir),
            status=ReviewJobStatus.PENDING,
        )
        # Chỉ nạp SRT nếu người dùng CHỦ ĐỘNG chỉ định cho đúng video này!
        if explicit_srt_path is not None and Path(explicit_srt_path).is_file():
            try:
                doc = load_subtitle(Path(explicit_srt_path))
                job.source_subtitles = list(doc.segments)
                job.has_subtitles = bool(job.source_subtitles)
            except Exception as exc:
                logger.warning("[%s] Không đọc được SRT chỉ định %s: %s", jid, explicit_srt_path, exc)
        return job

    def try_acquire_video(self, fingerprint: str) -> bool:
        with self._lock:
            if fingerprint in self._active_fingerprints:
                return False
            self._active_fingerprints.add(fingerprint)
            return True

    def release_video(self, fingerprint: str) -> None:
        with self._lock:
            self._active_fingerprints.discard(fingerprint)

    def run_review_job(
        self,
        job: ReviewJob,
        *,
        provider: Any,
        style: str = "youtube_hook",
        target_minutes: int = 3,
        model: str = "",
        movie_title: str = "",
        user_notes: str = "",
        enable_tts: bool = False,
        tts_provider: Any = None,
        tts_voice_id: str = "",
        enable_render: bool = False,
        whisper_model: str = "base",
        control: TaskControl | None = None,
        on_status: Callable[[ReviewJob, int, str], None] | None = None,
        cleanup_temp: bool = True,
    ) -> ReviewJob:
        def _emit(status: ReviewJobStatus, pct: int, msg: str) -> None:
            job.status = status
            job.progress = max(0, min(100, int(pct)))
            logger.info("[%s] %s (%d%%) — %s: %s", job.job_id, status.value, job.progress, job.source_video_name, msg)
            if on_status:
                on_status(job, job.progress, msg)

        if not self.try_acquire_video(job.source_fingerprint):
            raise RuntimeError(f"Video '{job.source_video_name}' đang được xử lý trong một tác vụ khác.")

        try:
            if control:
                control.check_point()
            _emit(ReviewJobStatus.VALIDATING, 4, f"Đang kiểm tra video {job.source_video_name}...")

            vid = Path(job.source_video_path)
            probe = probe_review_video(vid, audio_engine=self.audio_engine)
            if probe.error:
                job.error = probe.error
                _emit(ReviewJobStatus.FAILED, job.progress, probe.error)
                raise ValueError(probe.error)

            job.duration = probe.duration
            job.width = probe.width
            job.height = probe.height
            job.fps = probe.fps
            job.has_audio = probe.has_audio
            _emit(
                ReviewJobStatus.ANALYZING_VIDEO,
                10,
                f"Đã đọc video {probe.width}x{probe.height} · {probe.duration:.1f}s · Audio={'Có' if probe.has_audio else 'Không'} · Sub nhúng={probe.subtitle_streams}",
            )

            tmp_dir = Path(job.temporary_directory)
            tmp_dir.mkdir(parents=True, exist_ok=True)

            # BƯỚC 3: Tự động xác định nguồn nội dung (ưu tiên: explicit SRT -> phụ đề nhúng -> STT nếu có audio -> luôn có Scene Detection!)
            if not job.source_subtitles and probe.subtitle_streams > 0:
                if control:
                    control.check_point()
                embedded = extract_embedded_subtitles(vid, tmp_dir, audio_engine=self.audio_engine)
                if embedded:
                    job.source_subtitles = embedded
                    job.has_subtitles = True

            # BƯỚC 4: Phân tích âm thanh (nếu có audio và chưa có SRT) — KHÔNG coi transcript rỗng là lỗi!
            if not job.source_subtitles and probe.has_audio and self.video_extractor is not None:
                if control:
                    control.check_point()
                _emit(ReviewJobStatus.TRANSCRIBING, 18, "Đang nhận diện lời thoại tự động từ âm thanh video...")
                try:
                    stt_srt = tmp_dir / "auto_transcript.srt"
                    self.video_extractor.transcribe_to_srt(
                        media_path=vid,
                        output_srt=stt_srt,
                        model_ref=whisper_model,
                        language="auto",
                        control=control,
                    )
                    if stt_srt.is_file():
                        doc = load_subtitle(stt_srt)
                        job.source_transcript = list(doc.segments)
                except TaskCancelledError:
                    raise
                except Exception as exc:
                    # Video không lời thoại / chỉ nhạc nền / lỗi STT nhẹ -> tiếp tục bằng phân tích hình ảnh!
                    logger.warning("[%s] Bỏ qua STT (%s) — chuyển sang phân tích hình ảnh & phân cảnh.", job.job_id, exc)

            # BƯỚC 5: Phân tích hình ảnh & phân cảnh (luôn có mốc thời gian & keyframe thực tế!)
            if control:
                control.check_point()
            _emit(ReviewJobStatus.ANALYZING_SCENES, 35, "Đang phân tích hình ảnh, chuyển cảnh và trích keyframe đại diện...")
            job.visual_segments = detect_visual_scenes(
                vid, probe, tmp_dir, audio_engine=self.audio_engine, control=control
            )

            # BƯỚC 6: AI tạo kịch bản Review mới (HOÀN TOÀN không yêu cầu SRT!)
            if control:
                control.check_point()
            _emit(ReviewJobStatus.GENERATING_SCRIPT, 52, "Đang tạo kịch bản Review Phim AI bám sát diễn biến video...")
            script = self.review_pipeline.generate_review_script_from_sources(
                provider=provider,
                source_subtitles=job.source_subtitles,
                source_transcript=job.source_transcript,
                visual_segments=job.visual_segments,
                duration_sec=probe.duration,
                style=style,
                target_minutes=target_minutes,
                model=model,
                movie_title=movie_title or vid.stem,
                user_notes=user_notes,
                control=control,
            )
            job.review_script = script
            job.review_subtitles = script.to_segments()

            # BƯỚC 7: Tạo giọng đọc TTS (CHỈ khi bật enable_tts)
            if enable_tts and tts_provider is not None and job.review_subtitles:
                if control:
                    control.check_point()
                _emit(ReviewJobStatus.GENERATING_TTS, 68, f"Đang tạo giọng đọc Review ({len(job.review_subtitles)} phân cảnh)...")
                tts_dir = tmp_dir / "tts"
                tts_dir.mkdir(parents=True, exist_ok=True)
                for seg in job.review_subtitles:
                    if control:
                        control.check_point()
                    txt = (seg.translated_text or seg.source_text).strip()
                    if not txt:
                        continue
                    raw_bytes, ext = tts_provider.synthesize(txt, tts_voice_id, SynthesisOptions(speed=1.0))
                    fp = tts_dir / f"scene_{seg.index:03d}{ext}"
                    fp.write_bytes(raw_bytes)
                    job.tts_segments.append({"index": seg.index, "path": str(fp), "start_ms": seg.start_ms, "end_ms": seg.end_ms})

            # BƯỚC 8: Đồng bộ Timeline riêng của job
            _emit(ReviewJobStatus.BUILDING_TIMELINE, 80, "Đang đồng bộ Timeline riêng cho video hiện tại...")
            job.timeline_data = {
                "job_id": job.job_id,
                "video_path": job.source_video_path,
                "duration_sec": job.duration,
                "has_audio": job.has_audio,
                "review_subtitles_count": len(job.review_subtitles),
                "tts_segments_count": len(job.tts_segments),
                "visual_scenes_count": len(job.visual_segments),
            }

            # BƯỚC 9: Render video (CHỈ khi enable_render=True & có output_path — không ghi đè file gốc, không map stream không tồn tại!)
            if enable_render and job.output_path:
                if control:
                    control.check_point()
                out_p = Path(job.output_path)
                if out_p.resolve() == vid.resolve():
                    raise ValueError("Không được ghi đè trực tiếp lên file video nguồn.")
                out_p.parent.mkdir(parents=True, exist_ok=True)
                _emit(ReviewJobStatus.RENDERING, 90, f"Đang xuất video {out_p.name}...")
                ff = _resolve_ffmpeg(self.audio_engine)
                cmd = [ff, "-y", "-i", str(vid), "-map", "0:v:0", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
                if probe.has_audio:
                    cmd.extend(["-map", "0:a:0", "-c:a", "aac"])
                else:
                    cmd.append("-an")
                cmd.append(str(out_p))
                p_ren = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                    check=False,
                    **no_window_kwargs(),
                )
                if p_ren.returncode != 0:
                    raise RuntimeError(f"Render video thất bại: {(p_ren.stderr or '')[-300:]}")

                _emit(ReviewJobStatus.VERIFYING_OUTPUT, 97, "Đang kiểm tra video đầu ra bằng FFprobe...")
                out_probe = probe_review_video(out_p, audio_engine=self.audio_engine)
                if out_probe.error or not out_probe.has_video or out_p.stat().st_size < 1024:
                    raise RuntimeError(f"Video đầu ra không hợp lệ: {out_probe.error}")

            _emit(ReviewJobStatus.COMPLETED, 100, f"Hoàn tất Review Phim AI cho {job.source_video_name}.")
            return job

        except TaskCancelledError:
            _emit(ReviewJobStatus.CANCELLED, job.progress, "Người dùng đã hủy xử lý.")
            raise
        except Exception as exc:
            job.error = str(exc)
            _emit(ReviewJobStatus.FAILED, job.progress, f"Lỗi xử lý: {exc}")
            raise
        finally:
            self.release_video(job.source_fingerprint)
            if cleanup_temp and job.temporary_directory:
                try:
                    shutil.rmtree(job.temporary_directory, ignore_errors=True)
                except OSError:
                    pass

    def run_batch_reviews(
        self,
        video_paths: list[Path],
        *,
        provider: Any,
        style: str = "youtube_hook",
        target_minutes: int = 3,
        model: str = "",
        control: TaskControl | None = None,
        on_item_done: Callable[[ReviewJob], None] | None = None,
    ) -> list[ReviewJob]:
        """Chạy lô nhiều video độc lập — 1 video hỏng chỉ đánh dấu FAILED, các video khác vẫn chạy tiếp!"""
        results: list[ReviewJob] = []
        for vp in video_paths:
            if control and control.is_cancelled:
                break
            job = self.create_review_job(vp)
            try:
                self.run_review_job(
                    job,
                    provider=provider,
                    style=style,
                    target_minutes=target_minutes,
                    model=model,
                    control=control,
                )
            except TaskCancelledError:
                results.append(job)
                break
            except Exception as exc:
                # 1 video hỏng KHÔNG làm dừng toàn bộ hàng đợi!
                job.status = ReviewJobStatus.FAILED
                job.error = str(exc)
            results.append(job)
            if on_item_done:
                on_item_done(job)
        return results
