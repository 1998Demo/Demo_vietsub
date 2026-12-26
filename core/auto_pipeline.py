from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.dubbing import (
    DubAudioParams,
    DubExporter,
    DubExportOptions,
    DubMixConfig,
    SmartDubbingEngine,
    VocalSeparatorAndMixer,
)
from core.hardsub_ass import HardSubStyle
from core.models import CharacterVoiceConfig, Segment, SubtitleDocument
from core.project_isolation import ProjectWorkspace, compute_source_fingerprint, new_job_id
from core.speaker_diarizer import diarize_segments_from_audio
from core.subprocess_utils import no_window_kwargs
from core.subtitle_io import export_subtitle, load_subtitle
from core.task_queue import TaskControl
from core.timeline_sync import (
    TimelineSyncAudit,
    apply_voice_offset_to_clips,
    audit_timeline_sync,
)
from core.video_merger import MergeClipItem, probe_video_clip

_logger = logging.getLogger("demo98.auto_pipeline")

# 7 công đoạn chuẩn DM Tool (bắt buộc theo thứ tự — §2):
# 01 Đọc video -> 02 Tách phụ đề -> 03 Dịch -> 04 Quét lại bản dịch chi tiết -> 05 Lồng tiếng chuẩn -> 06 Chạy lại bản lỗi -> 07 Render
PIPELINE_STAGES: tuple[tuple[str, str], ...] = (
    ("read_video", "Đọc video"),
    ("extract_sub", "Tách phụ đề"),
    ("translate", "Dịch"),
    ("review_translation", "Quét lại bản dịch chi tiết"),
    ("dubbing", "Lồng tiếng chuẩn"),
    ("retry_errors", "Chạy lại bản lỗi"),
    ("render", "Render"),
)


@dataclass
class AutoPipelineJob:
    """Trạng thái thống nhất duy nhất của một phiên xử lý AI theo từng video (không bắt buộc tạo/lưu dự án)."""

    project_id: int = 0
    job_id: str = field(default_factory=new_job_id)
    session_id: str = field(default_factory=new_job_id)
    session_version: int = 1
    video_path: Path | None = None
    workspace: ProjectWorkspace | None = None
    segments: list[Segment] = field(default_factory=list)
    voice_map: dict[str, CharacterVoiceConfig] = field(default_factory=dict)
    audio_params: DubAudioParams = field(default_factory=DubAudioParams)
    mix_config: DubMixConfig = field(default_factory=DubMixConfig)
    compute_mode: str = "gpu"
    asr_model_ref: str = "base"
    source_language: str = "auto"
    translate_provider_id: str = ""
    translate_model_id: str = ""
    translation_quality_mode: str = "high"  # fast | high | deep
    enable_vision_context: bool = False
    sync_tolerance_ms: int = 120
    render_video: bool = False
    hardsub_enabled: bool = True
    hardsub_style: HardSubStyle = field(default_factory=HardSubStyle)
    sub_masks: list[Any] = field(default_factory=list)
    auto_erase_sub: bool = False
    auto_erase_model: str = "sttn_cuda"
    output_dir: Path | None = None
    clone_consent_confirmed: bool = False
    voice_offset_ms: int = 0
    pause_before_tts: bool = False
    paused_for_srt_edit: bool = False

    # Kết quả trung gian & thành phẩm
    video_info: MergeClipItem | None = None
    video_analysis: Any | None = None
    sync_audit: TimelineSyncAudit | None = None
    source_fingerprint: str = ""
    extracted_audio_path: Path | None = None
    embedded_srt_path: Path | None = None
    diarization: Any | None = None
    dub_stats: Any | None = None
    dubbed_audio_path: Path | None = None
    mixed_audio_path: Path | None = None
    output_srt_path: Path | None = None
    checkpoint_path: Path | None = None
    output_video_path: Path | None = None
    coverage_report: Any | None = None
    multipass_report: Any | None = None
    review_report: dict[str, Any] = field(default_factory=dict)
    repair_report: dict[str, Any] = field(default_factory=dict)
    final_audit_summary: Any | None = None
    context_memory: Any | None = None

    # Theo dõi trạng thái & nhật ký 7 công đoạn
    stage_states: dict[str, str] = field(
        default_factory=lambda: {code: "pending" for code, _ in PIPELINE_STAGES}
    )
    stage_details: dict[str, list[str]] = field(
        default_factory=lambda: {code: [] for code, _ in PIPELINE_STAGES}
    )
    stage_logs: list[str] = field(default_factory=list)
    skipped_stages: list[str] = field(default_factory=list)

    def has_valid_video(self) -> bool:
        return bool(self.video_path and Path(self.video_path).is_file())

    def has_valid_transcript(self) -> bool:
        if not self.segments:
            return False
        valid = [
            s for s in self.segments
            if ((s.source_text or "").strip() or (s.translated_text or "").strip())
            and s.end_ms > s.start_ms
        ]
        return len(valid) > 0

    def untranslated_indices(self) -> list[int]:
        from core.openai_translation_engine import contains_chinese_chars

        out: list[int] = []
        for i, s in enumerate(self.segments):
            tr = (s.translated_text or "").strip()
            if (not tr) or contains_chinese_chars(tr):
                out.append(i)
        return out

    def has_valid_translation(self) -> bool:
        return self.has_valid_transcript() and len(self.untranslated_indices()) == 0

    def valid_translated_indices(self) -> list[int]:
        bad = set(self.untranslated_indices())
        return [i for i in range(len(self.segments)) if i not in bad]

    def missing_tts_indices(self) -> list[int]:
        out: list[int] = []
        for i, s in enumerate(self.segments):
            p = Path(s.tts_audio_path) if s.tts_audio_path else None
            if p is None or not p.is_file() or p.stat().st_size < 128:
                out.append(i)
        return out

    def has_valid_dubbing(self) -> bool:
        return self.has_valid_translation() and len(self.missing_tts_indices()) == 0

    def to_unified_segment_dicts(self) -> list[dict[str, Any]]:
        """Xuất danh sách segment theo chuẩn dữ liệu thống nhất dùng chung cho mọi module."""
        rows: list[dict[str, Any]] = []
        for s in self.segments:
            vcfg = self.voice_map.get(s.speaker_id)
            has_audio = bool(s.tts_audio_path and Path(s.tts_audio_path).is_file())
            has_tr = bool((s.translated_text or "").strip())
            status = "dubbed" if has_audio else ("translated" if has_tr else "transcribed")
            rows.append({
                "job_id": self.job_id,
                "project_id": self.project_id,
                "segment_id": s.index,
                "cue_id": s.stable_id,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "original_text": s.source_text,
                "translated_text": s.translated_text,
                "dubbing_text": s.effective_dubbing_text,
                "speaker_id": s.speaker_id or "NV1",
                "listener_id": getattr(s, "listener_id", "") or "",
                "translate_status": getattr(s, "translate_status", "pending"),
                "review_status": getattr(s, "review_status", "pending"),
                "tts_status": getattr(s, "tts_status", "pending"),
                "quality_flags": list(getattr(s, "quality_flags", []) or []),
                "voice_id": vcfg.voice_id if vcfg else "",
                "audio_path": s.tts_audio_path or "",
                "audio_duration_ms": s.tts_duration_ms,
                "status": status,
                "error_message": s.duration_warning if (s.duration_warning or "").startswith("LỖI") else "",
                "user_edited": bool(s.ass_meta.get("user_edited") == "1") if s.ass_meta else False,
                "locked": bool(s.ass_meta.get("locked") == "1") if s.ass_meta else False,
            })
        return rows


StageUpdateCallback = Callable[[int, str, int, str], None]  # (stage_idx, status, percent, message)
StageDataCallback = Callable[[str, list[Segment]], None]  # (stage_code, segments)


class AutoPipelineOrchestrator:
    """
    Bộ điều phối xử lý tự động duy nhất cho Demo98 VietSub.
    Tự động kiểm tra dữ liệu hiện có và chỉ chạy các công đoạn còn thiếu:
      01. Tách Sub -> 02. Dịch -> 03. Lồng tiếng -> 04. Lưu dự án -> 05. Render
    """

    def __init__(
        self,
        *,
        audio_engine: AudioEngine,
        video_extractor: Any,
        translate_pipeline: Any,
        provider_registry: Any,
        cache: Any,
        db: Any | None = None,
        glossary_fn: Callable[[int], list[Any]] | None = None,
        pronouns_fn: Callable[[int], list[Any]] | None = None,
        speed_min: float = 0.95,
        speed_max: float = 1.15,
    ) -> None:
        self.audio_engine = audio_engine
        self.video_extractor = video_extractor
        self.translate_pipeline = translate_pipeline
        self.provider_registry = provider_registry
        self.cache = cache
        self.db = db
        self.glossary_fn = glossary_fn
        self.pronouns_fn = pronouns_fn
        self.speed_min = speed_min
        self.speed_max = speed_max

    def _ffmpeg(self) -> str:
        return str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")

    def _log(self, job: AutoPipelineJob, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        job.stage_logs.append(line)
        _logger.info("[%s] %s", job.job_id, msg)

    def _emit_stage(
        self,
        job: AutoPipelineJob,
        stage_idx: int,
        status: str,
        percent: int,
        detail: str,
        on_stage_update: StageUpdateCallback | None,
        on_progress: Callable[[int, int, str], None] | None,
    ) -> None:
        code, title = PIPELINE_STAGES[stage_idx]
        job.stage_states[code] = status
        if status == "skipped" and code not in job.skipped_stages:
            job.skipped_stages.append(code)
        job.stage_details.setdefault(code, []).append(f"[{time.strftime('%H:%M:%S')}] {detail}")
        self._log(job, f"{title} [{status}]: {detail}")
        if on_stage_update is not None:
            on_stage_update(stage_idx, status, percent, detail)
        if on_progress is not None:
            on_progress(percent, 100, f"{title} — {detail}")

    def _probe_embedded_subtitle_stream(self, video_path: Path) -> int | None:
        """Kiểm tra video có luồng phụ đề nhúng dạng chữ (srt/ass/webvtt/mov_text) hay không."""
        ff = Path(self._ffmpeg())
        ffprobe = ff.with_name("ffprobe.exe" if ff.suffix.lower() == ".exe" else "ffprobe")
        probe_bin = str(ffprobe) if ffprobe.is_file() else "ffprobe"
        try:
            proc = subprocess.run(
                [
                    probe_bin,
                    "-v", "error",
                    "-select_streams", "s",
                    "-show_entries", "stream=index,codec_name",
                    "-of", "json",
                    str(video_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                **no_window_kwargs(),
            )
            if proc.returncode != 0:
                return None
            data = json.loads(proc.stdout or "{}")
            text_codecs = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
            for st in data.get("streams") or []:
                if str(st.get("codec_name", "")).lower() in text_codecs:
                    return int(st.get("index", 0))
        except Exception:
            return None
        return None

    def _extract_embedded_subtitles(self, video_path: Path, out_srt: Path, stream_index: int) -> bool:
        out_srt.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                [
                    self._ffmpeg(),
                    "-y",
                    "-i", str(video_path),
                    "-map", f"0:{stream_index}",
                    str(out_srt),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                **no_window_kwargs(),
            )
            return proc.returncode == 0 and out_srt.is_file() and out_srt.stat().st_size > 16
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 10 bước chuẩn hóa đảm bảo dữ liệu hợp lệ từng công đoạn
    # ------------------------------------------------------------------
    def ensure_source_video(
        self,
        job: AutoPipelineJob,
        *,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> MergeClipItem | None:
        if not job.has_valid_video():
            if job.has_valid_transcript():
                job.render_video = False
                self._emit_stage(job, 0, "skipped", 8, "Đang xử lý từ tệp phụ đề SRT có sẵn.", on_stage_update, on_progress)
                return None
            raise ValueError(
                "Chưa chọn video nguồn và chưa có phụ đề. "
                "Vui lòng chọn tệp video (MP4/MKV/MOV) hoặc nhập tệp SRT trước khi bắt đầu."
            )
        assert job.video_path is not None
        from core.video_analyzer import analyze_video_deep

        self._emit_stage(job, 0, "running", 2, "Đang đọc video...", on_stage_update, on_progress)
        ws_dir = job.workspace.root_dir if job.workspace is not None else None
        analysis = analyze_video_deep(
            job.video_path,
            ffmpeg_path=self._ffmpeg(),
            workspace_dir=ws_dir,
            gpu_available=(job.compute_mode == "gpu"),
            session_id=job.session_id,
            session_version=job.session_version,
            generate_assets=True,
            on_status=lambda msg: self._emit_stage(job, 0, "running", 5, msg, on_stage_update, on_progress),
        )
        job.video_analysis = analysis
        if not analysis.readable or analysis.corrupted:
            self._emit_stage(job, 0, "failed", 5, analysis.error or "Video bị hỏng hoặc không đọc được.", on_stage_update, on_progress)
            raise RuntimeError(f"Video không hợp lệ hoặc bị hỏng: {analysis.error or job.video_path.name}")

        job.source_fingerprint = compute_source_fingerprint(job.video_path)
        vinfo = probe_video_clip(job.video_path, ffmpeg_path=self._ffmpeg())
        if not vinfo.probe_ok or vinfo.duration_sec <= 0.05:
            raise RuntimeError(f"Video không hợp lệ hoặc bị hỏng: {vinfo.probe_error or job.video_path.name}")
        job.video_info = vinfo
        vfr_tag = "VFR" if analysis.is_vfr else "CFR"
        self._emit_stage(
            job,
            0,
            "done",
            10,
            f"{analysis.filename} · {analysis.duration_mmss} · {analysis.width}×{analysis.height} · {analysis.fps:.2f} FPS ({vfr_tag}) · {analysis.video_codec}/{analysis.audio_codec}",
            on_stage_update,
            on_progress,
        )
        return vinfo

    def ensure_audio_extracted(self, job: AutoPipelineJob) -> Path | None:
        if not job.has_valid_video():
            return None
        assert job.video_path is not None and job.workspace is not None
        vinfo = job.video_info
        if vinfo is not None and not vinfo.has_audio:
            if not job.has_valid_transcript():
                raise RuntimeError(
                    "Video không có luồng âm thanh (audio track) để tách lời thoại. "
                    "Vui lòng chọn video có âm thanh hoặc nhập tệp phụ đề SRT thủ công."
                )
            return None

        wav_out = job.workspace.audio_dir / f"{job.workspace.video_id}_source_16k.wav"
        if wav_out.is_file() and wav_out.stat().st_size > 1024:
            job.extracted_audio_path = wav_out
            return wav_out

        proc = subprocess.run(
            [
                self._ffmpeg(),
                "-y",
                "-i", str(job.video_path),
                "-vn",
                "-ac", "1",
                "-ar", "16000",
                "-c:a", "pcm_s16le",
                str(wav_out),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not wav_out.is_file() or wav_out.stat().st_size <= 1024:
            if not job.has_valid_transcript():
                raise RuntimeError(
                    "Không thể trích xuất âm thanh từ video (luồng audio bị lỗi hoặc rỗng)."
                )
            return None
        job.extracted_audio_path = wav_out
        return wav_out

    def ensure_transcript(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_data: StageDataCallback | None = None,
    ) -> list[Segment]:
        if job.has_valid_transcript():
            self._emit_stage(
                job,
                1,
                "skipped",
                24,
                f"Đã có sẵn {len(job.segments)} câu phụ đề hợp lệ — bỏ qua bước Tách phụ đề.",
                on_stage_update,
                on_progress,
            )
            return job.segments

        assert job.video_path is not None and job.workspace is not None
        self._emit_stage(job, 1, "running", 12, "Đang kiểm tra phụ đề nhúng & chuẩn bị nhận dạng đa nguồn...", on_stage_update, on_progress)

        out_srt = job.workspace.subtitle_dir / f"{job.video_path.stem}_orig.srt"
        embedded_idx = self._probe_embedded_subtitle_stream(job.video_path)
        extracted_embedded = False
        if embedded_idx is not None:
            self._log(job, f"Phát hiện luồng phụ đề nhúng #{embedded_idx}, đang trích xuất...")
            if self._extract_embedded_subtitles(job.video_path, out_srt, embedded_idx):
                doc_emb = load_subtitle(out_srt)
                if doc_emb.segments:
                    for s in doc_emb.segments:
                        s.source_method = "embedded"
                    job.segments = doc_emb.segments
                    job.embedded_srt_path = out_srt
                    extracted_embedded = True
                    self._log(job, f"Đã trích xuất {len(job.segments)} câu từ phụ đề nhúng.")

        if not extracted_embedded:
            self.ensure_audio_extracted(job)
            self._emit_stage(
                job,
                1,
                "running",
                16,
                f"Đang nhận diện lời thoại ASR + VAD + OCR ({job.asr_model_ref})...",
                on_stage_update,
                on_progress,
            )
            self.video_extractor.transcribe_to_srt(
                media_path=job.extracted_audio_path or job.video_path,
                output_srt=out_srt,
                model_ref=job.asr_model_ref,
                language=job.source_language,
                control=control,
                on_progress=on_progress,
                video_path_for_ocr=job.video_path,
            )
            job.coverage_report = getattr(self.video_extractor, "last_coverage_report", None)
            doc = load_subtitle(out_srt)
            job.segments = doc.segments

        # Kẹp tuyệt đối mọi câu phụ đề trong biên thời lượng video thật (loại bỏ câu vượt quá độ dài video)
        if job.video_info is not None and job.video_info.duration_sec > 0.2 and job.segments:
            max_vid_ms = int(round(job.video_info.duration_sec * 1000.0))
            clamped: list[Segment] = []
            for seg in job.segments:
                st = max(0, int(seg.start_ms))
                en = min(max_vid_ms, int(seg.end_ms))
                if st >= max_vid_ms - 80 or en <= st + 80:
                    continue
                seg.start_ms = st
                seg.end_ms = en
                seg.index = len(clamped) + 1
                clamped.append(seg)
            if clamped:
                job.segments = clamped

        if not job.has_valid_transcript():
            raise RuntimeError(
                "Không phát hiện lời thoại nào trong âm thanh video "
                "(video không có tiếng nói hoặc chỉ chứa nhạc nền/im lặng). "
                "Hệ thống không tạo phụ đề giả — vui lòng kiểm tra lại video hoặc nhập tệp SRT."
            )

        # Lưu vào DB & nhận diện nhân vật theo âm thanh gốc
        if self.db is not None and job.project_id > 0:
            self.db.replace_segments(job.project_id, job.segments)
            job.segments = self.db.list_segments(job.project_id)

        if job.has_valid_video() and job.video_path is not None:
            try:
                job.diarization = diarize_segments_from_audio(
                    job.video_path,
                    job.segments,
                    ffmpeg_path=self._ffmpeg(),
                )
                if self.db is not None:
                    for s in job.segments:
                        self.db.update_segment(s)
            except Exception as exc:
                self._log(job, f"Bỏ qua phân vai âm thanh tự động ({exc}); giữ nguyên nhân vật mặc định.")

        if on_stage_data is not None:
            on_stage_data("extract_sub", list(job.segments))

        self._emit_stage(
            job,
            1,
            "done",
            26,
            f"Đã tách {len(job.segments)} câu phụ đề gốc.",
            on_stage_update,
            on_progress,
        )
        return job.segments

    def ensure_translation(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_data: StageDataCallback | None = None,
        skip_review: bool = True,
    ) -> list[Segment]:
        if not job.has_valid_transcript():
            raise RuntimeError("Chưa có phụ đề gốc hợp lệ để dịch.")

        need_tr = job.untranslated_indices()
        if not need_tr:
            self._emit_stage(
                job,
                2,
                "skipped",
                42,
                f"Đã có sẵn bản dịch tiếng Việt hợp lệ ({len(job.segments)} câu) — bỏ qua bước Dịch.",
                on_stage_update,
                on_progress,
            )
            return job.segments

        self._emit_stage(
            job,
            2,
            "running",
            30,
            f"Đang dịch {len(need_tr)}/{len(job.segments)} câu sang tiếng Việt...",
            on_stage_update,
            on_progress,
        )
        cfg_obj = getattr(self.provider_registry, "config", None)
        tr_pid = (job.translate_provider_id or "").strip()
        tr_mid = (job.translate_model_id or "").strip()
        if not tr_pid or (
            tr_pid == "gemini_web"
            and cfg_obj is not None
            and not bool(cfg_obj.get("web_session_mode_enabled", False))
        ):
            tr_pid = str(cfg_obj.get("default_translate_provider", "gemini") or "gemini") if cfg_obj is not None else "gemini"
            if tr_pid == "gemini_web":
                tr_pid = "gemini"
            if not tr_mid or tr_mid == "gemini-web-active":
                tr_mid = str(cfg_obj.get("default_translate_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite") if cfg_obj is not None else "gemini-3.5-flash-lite"

        tr_prov = self.provider_registry.get_translate_provider(tr_pid)
        glossary = self.glossary_fn(job.project_id) if self.glossary_fn else []
        pronouns = self.pronouns_fn(job.project_id) if self.pronouns_fn else []

        def _on_batch_saved(batch: list[Segment]) -> None:
            if self.db is not None:
                for x in batch:
                    self.db.update_segment(x)
            self._write_checkpoint(job)
            if on_stage_data is not None:
                on_stage_data("translate", list(job.segments))

        try:
            from core.openai_translation_engine import OpenAIRoleModelConfig

            rm = OpenAIRoleModelConfig.from_config(cfg_obj)
            if tr_pid == "openai":
                low_mid = tr_mid.lower()
                is_valid_openai_mid = bool(
                    tr_mid
                    and not any(bad in low_mid for bad in ("gemini", "claude", "deepseek", "qwen", "grok", "astra", "gpt-6", "auto", "web-active"))
                )
                if is_valid_openai_mid:
                    rm.translation_model = tr_mid
                else:
                    tr_mid = rm.translation_model
                    job.translate_model_id = tr_mid
            self.translate_pipeline.translate_segments(
                provider=tr_prov,
                segments=job.segments,
                glossary=glossary,
                pronouns=pronouns,
                model=tr_mid,
                indices=need_tr,
                quality_mode=job.translation_quality_mode or "high",
                role_models=(rm if tr_pid == "openai" else None),
                video_path=job.video_path,
                enable_vision=job.enable_vision_context,
                context_memory=job.context_memory,
                control=control,
                on_progress=on_progress,
                on_batch_saved=_on_batch_saved,
                skip_review=skip_review,
            )
            mp_rep = getattr(self.translate_pipeline, "last_multipass_report", None)
            if mp_rep is not None:
                job.multipass_report = mp_rep
                job.context_memory = mp_rep.memory
        except Exception as primary_exc:
            # Lưu lại toàn bộ câu đã dịch hợp lệ trước khi dừng (không xóa kết quả đã đạt · §02/§09)
            self._write_checkpoint(job)
            if on_stage_data is not None:
                on_stage_data("translate", list(job.segments))

            done_cnt = len(job.valid_translated_indices())
            tot_cnt = len(job.segments)
            miss_cnt = max(0, tot_cnt - done_cnt)
            is_quota = bool(getattr(primary_exc, "is_quota_exhausted", False))
            if is_quota:
                for idx_m in job.untranslated_indices():
                    if not job.segments[idx_m].manual_edited:
                        job.segments[idx_m].translate_status = "waiting_api"
                self._emit_stage(
                    job,
                    2,
                    "paused",
                    min(42, 30 + int((done_cnt / max(1, tot_cnt)) * 12)),
                    f"Tạm dừng – OpenAI API không đủ hạn mức (Đã dịch {done_cnt}/{tot_cnt} · Còn thiếu {miss_cnt} câu).",
                    on_stage_update,
                    on_progress,
                )
                raise

            # Nếu người dùng chọn OpenAI API (Chất lượng cao/Chuyên sâu), KHÔNG tự âm thầm chuyển sang Google Translate
            # khi gặp lỗi API key / model / quyền truy cập / hạn mức (§9 & §11)!
            if tr_pid == "openai":
                self._emit_stage(
                    job,
                    2,
                    "error",
                    min(42, 30 + int((done_cnt / max(1, tot_cnt)) * 12)),
                    f"Dịch thuật tạm dừng ({done_cnt}/{tot_cnt} câu đạt · Còn thiếu {miss_cnt} câu): {str(primary_exc)[:120]}",
                    on_stage_update,
                    on_progress,
                )
                raise
            remaining = job.untranslated_indices()
            if remaining and tr_pid != "google_translate":
                self._log(job, f"Nguồn dịch '{tr_pid}' gián đoạn ({primary_exc}) → tự động dự phòng sang Google Translate cho {len(remaining)} câu còn lại.")
                fb_prov = self.provider_registry.get_translate_provider("google_translate")
                self.translate_pipeline.translate_segments(
                    provider=fb_prov,
                    segments=job.segments,
                    glossary=glossary,
                    pronouns=pronouns,
                    model="",
                    indices=remaining,
                    control=control,
                    on_progress=on_progress,
                    on_batch_saved=_on_batch_saved,
                )
            else:
                raise

        if not job.has_valid_translation():
            still_missing = len(job.untranslated_indices())
            done_cnt = len(job.segments) - still_missing
            self._emit_stage(
                job,
                2,
                "error",
                min(42, 30 + int((done_cnt / max(1, len(job.segments))) * 12)),
                f"Chưa hoàn thành dịch: {done_cnt}/{len(job.segments)} câu hợp lệ · Còn thiếu {still_missing} câu.",
                on_stage_update,
                on_progress,
            )
            raise RuntimeError(
                f"Công đoạn dịch thuật chưa hoàn tất (Đã dịch {done_cnt}/{len(job.segments)} câu · Còn thiếu {still_missing} câu chưa có bản dịch tiếng Việt)."
            )

        self._write_checkpoint(job)
        if on_stage_data is not None:
            on_stage_data("translate", list(job.segments))

        self._emit_stage(
            job,
            2,
            "done",
            44,
            f"Đã dịch {len(job.segments)}/{len(job.segments)} câu sang tiếng Việt.",
            on_stage_update,
            on_progress,
        )
        return job.segments

    def ensure_detailed_review(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_data: StageDataCallback | None = None,
    ) -> dict[str, Any]:
        """Công đoạn 04 — Quét lại bản dịch chi tiết (§6.1–§6.4 & §13).
        KHÔNG được đánh dấu hoàn thành nếu chưa có bản dịch tiếng Việt hợp lệ để kiểm duyệt!"""
        if not job.has_valid_translation():
            miss = len(job.untranslated_indices())
            ok_c = len(job.segments) - miss
            self._emit_stage(
                job,
                3,
                "error",
                46,
                f"Chưa thể kiểm duyệt: mới có {ok_c}/{len(job.segments)} câu dịch hợp lệ (còn thiếu {miss} câu).",
                on_stage_update,
                on_progress,
            )
            raise RuntimeError(f"Chưa thể quét lại bản dịch vì còn {miss}/{len(job.segments)} câu chưa dịch hợp lệ.")

        self._emit_stage(
            job,
            3,
            "running",
            48,
            f"Đang kiểm duyệt độc lập {len(job.segments)} câu đối chiếu nguyên tác...",
            on_stage_update,
            on_progress,
        )
        cfg_obj = getattr(self.provider_registry, "config", None)
        tr_pid = (job.translate_provider_id or "").strip()
        if not tr_pid and cfg_obj is not None:
            tr_pid = str(cfg_obj.get("default_translate_provider", "") or "").strip()

        def _on_saved(batch: list[Segment]) -> None:
            if self.db is not None:
                for x in batch:
                    try:
                        self.db.update_segment(x)
                    except Exception:
                        pass
            self._write_checkpoint(job)

        review_rep: dict[str, Any] = {}
        try:
            if tr_pid == "openai":
                oai_prov = self.provider_registry.get_translate_provider("openai")
                if bool(getattr(oai_prov, "SUPPORTS_STRUCTURED_OUTPUTS", False)):
                    from core.openai_translation_engine import OpenAICinematicTranslationEngine, OpenAIRoleModelConfig

                    rm = OpenAIRoleModelConfig.from_config(cfg_obj)
                    if job.translate_model_id:
                        rm.translation_model = job.translate_model_id
                    eng = OpenAICinematicTranslationEngine(
                        oai_prov,
                        role_models=rm,
                        quality_mode=job.translation_quality_mode or "high",
                    )
                    review_rep = eng.run_stage4_detailed_review(
                        job.segments,
                        memory=job.context_memory,
                        target_lang="vi",
                        report=job.multipass_report,
                        control=control,
                        on_progress=on_progress,
                        on_batch_saved=_on_saved,
                    )
        except Exception as exc:
            # Nếu OpenAI hết credit / lỗi hạn mức / lỗi xác thực -> TẠM DỪNG sạch, KHÔNG nuốt lỗi thành tích xanh!
            if bool(getattr(exc, "is_quota_exhausted", False)) or getattr(exc, "rate_kind", "") in ("invalid_key", "permission_denied", "unknown_429"):
                self._emit_stage(
                    job,
                    3,
                    "paused",
                    50,
                    "Tạm dừng – OpenAI API không đủ hạn mức ở bước Kiểm duyệt (đã giữ nguyên toàn bộ bản dịch).",
                    on_stage_update,
                    on_progress,
                )
                raise
            self._log(job, f"Cảnh báo kiểm duyệt độc lập OpenAI: {exc}")

        if not review_rep:
            from core.openai_translation_engine import contains_chinese_chars, is_punctuation_only

            total = len(job.segments)
            failed_ids: list[str] = []
            for s in job.segments:
                tr = (s.translated_text or "").strip()
                if not tr or is_punctuation_only(tr) or contains_chinese_chars(tr):
                    s.translate_status = "error"
                    failed_ids.append(s.stable_id)
                else:
                    if not (s.dubbing_text or "").strip():
                        s.dubbing_text = tr
                    if s.review_status == "pending":
                        s.review_status = "approved"
                        s.review_category = s.review_category or "DAT"
            ok_cnt = total - len(failed_ids)
            review_rep = {
                "total_source": total,
                "translated": ok_cnt,
                "reviewed": total,
                "accurate": ok_cnt,
                "edited": 0,
                "context_suspect": 0,
                "pronoun_fix": 0,
                "missing_content": len(failed_ids),
                "uncertain": 0,
                "coverage_pct": round((ok_cnt / max(1, total)) * 100.0, 1) if total else 0.0,
                "revised_ids": [],
                "failed_ids": failed_ids,
            }

        job.review_report = review_rep
        self._write_checkpoint(job)
        if on_stage_data is not None:
            on_stage_data("review_translation", list(job.segments))

        st = "done_warning" if review_rep.get("failed_ids") else "done"
        self._emit_stage(
            job,
            3,
            st,
            56,
            f"Đã kiểm duyệt {review_rep.get('reviewed', len(job.segments))}/{len(job.segments)} câu (Đạt: {review_rep.get('accurate', 0)}, Biên tập: {review_rep.get('edited', 0)}, Phủ: {review_rep.get('coverage_pct', 0)}%).",
            on_stage_update,
            on_progress,
        )
        return review_rep

    def ensure_tts_audio(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_line_saved: Callable[[Segment], None] | None = None,
        on_stage_data: StageDataCallback | None = None,
    ) -> list[Segment]:
        # Chỉ tổng hợp giọng cho các câu đã có bản dịch tiếng Việt hợp lệ — TUYỆT ĐỐI không đưa tiếng Trung vào TTS Việt (§06)
        valid_tr_set = set(job.valid_translated_indices())
        if not valid_tr_set:
            self._emit_stage(
                job,
                4,
                "error",
                58,
                f"Đã tạo giọng 0/{len(job.segments)} câu — Chưa có bản dịch tiếng Việt hợp lệ để lồng tiếng.",
                on_stage_update,
                on_progress,
            )
            raise RuntimeError("Chưa có bản dịch tiếng Việt hợp lệ để tạo giọng lồng tiếng.")

        missing_all = job.missing_tts_indices()
        missing = [i for i in missing_all if i in valid_tr_set]
        for i in missing_all:
            if i not in valid_tr_set:
                job.segments[i].tts_status = "waiting_translation"

        if not missing:
            self._emit_stage(
                job,
                4,
                "running",
                70,
                f"Đã có sẵn {len(valid_tr_set)}/{len(job.segments)} file giọng lồng — chuyển sang đồng bộ & phối âm...",
                on_stage_update,
                on_progress,
            )
            return job.segments

        assert job.workspace is not None
        self._emit_stage(
            job,
            4,
            "running",
            60,
            f"Đang tạo giọng lồng tiếng chuẩn cho {len(missing)}/{len(job.segments)} câu...",
            on_stage_update,
            on_progress,
        )
        # Mặc định duy nhất 1 giọng Ngọc Huyền V1 (Local V1 / Piper ONNX) cho toàn bộ lời thoại
        ngoc_huyen_cfg: CharacterVoiceConfig | None = None
        for pid_cand in ("local_v1", "piper"):
            try:
                prov = self.provider_registry.get_tts_provider(pid_cand)
                vs = prov.list_voices()
                if vs:
                    chosen = next(
                        (v for v in vs if "ngochuyen1-ngoc_huyen" in v.id.lower()),
                        next((v for v in vs if "ngoc_huyen" in v.id.lower() or "ngoc-huyen" in v.id.lower()), vs[0]),
                    )
                    ngoc_huyen_cfg = CharacterVoiceConfig(
                        speaker_id="NV1",
                        display_name=chosen.name,
                        provider_id=pid_cand,
                        voice_id=chosen.id,
                    )
                    break
            except Exception:
                continue

        if ngoc_huyen_cfg is None:
            ngoc_huyen_cfg = CharacterVoiceConfig(
                speaker_id="NV1",
                display_name="Edge-TTS HoaiMy",
                provider_id="edge_tts",
                voice_id="vi-VN-HoaiMyNeural",
            )

        default_voice = ngoc_huyen_cfg
        speakers = sorted({(s.speaker_id or "NV1") for s in job.segments})
        for spk in speakers:
            if spk not in job.voice_map or not job.voice_map[spk].voice_id:
                job.voice_map[spk] = CharacterVoiceConfig(
                    speaker_id=spk,
                    display_name=default_voice.display_name,
                    provider_id=default_voice.provider_id,
                    voice_id=default_voice.voice_id,
                )

        engine = SmartDubbingEngine(
            cache=self.cache,
            audio_engine=self.audio_engine,
            speed_min=self.speed_min,
            speed_max=self.speed_max,
            sync_tolerance_ms=int(getattr(job, "sync_tolerance_ms", 120) or 120),
        )

        # Tách biệt hoàn toàn TTS cục bộ khỏi OpenAI API (§06 & §07):
        # Khi người dùng dùng engine TTS cục bộ (Piper / Local V1 / Kokoro / VieNeu / OmniVoice...),
        # KHÔNG tự ý gọi OpenAI GPT-4.1 trong bước tạo giọng trừ khi người dùng chủ động bật
        # 'openai_dubbing_shorten_enabled' VÀ OpenAI không ở trạng thái hết credit!
        _LOCAL_TTS_PIDS = {"local_v1", "local_v2", "piper", "kokoro", "vieneu_v3", "omnivoice", "vits_vi", "zerotts", "mock_tts"}
        used_tts_pids = {v.provider_id for v in job.voice_map.values() if v.provider_id} or {default_voice.provider_id}
        is_pure_local_tts = all(pid in _LOCAL_TTS_PIDS for pid in used_tts_pids)

        shorten_fn = None
        try:
            cfg_obj = getattr(self.provider_registry, "config", None)
            allow_oai_shorten = bool(cfg_obj.get("openai_dubbing_shorten_enabled", False)) if cfg_obj is not None else False
            tr_pid_now = (job.translate_provider_id or "").strip()
            if (not is_pure_local_tts or allow_oai_shorten) and tr_pid_now == "openai":
                oai_prov = self.provider_registry.get_translate_provider("openai")
                quota_dead = bool(hasattr(oai_prov, "is_quota_exhausted_for_current_key") and oai_prov.is_quota_exhausted_for_current_key())
                if (not quota_dead) and bool(getattr(oai_prov, "SUPPORTS_STRUCTURED_OUTPUTS", False)):
                    from core.openai_translation_engine import OpenAICinematicTranslationEngine, OpenAIRoleModelConfig

                    p5_eng = OpenAICinematicTranslationEngine(
                        oai_prov,
                        role_models=OpenAIRoleModelConfig.from_config(cfg_obj),
                        quality_mode=job.translation_quality_mode or "high",
                    )

                    def _shorten_p5(seg_in: Segment, target_ms: int, actual_ms: int) -> str | None:
                        if hasattr(oai_prov, "is_quota_exhausted_for_current_key") and oai_prov.is_quota_exhausted_for_current_key():
                            return None
                        return p5_eng.optimize_dubbing_text_for_duration(
                            seg_in,
                            target_ms,
                            actual_ms,
                            memory=job.context_memory,
                            model_id=job.translate_model_id or None,
                        )

                    shorten_fn = _shorten_p5
        except Exception:
            shorten_fn = None

        def _line_cb(seg: Segment) -> None:
            if self.db is not None:
                try:
                    self.db.update_segment(seg)
                except Exception:
                    pass
            if on_line_saved is not None:
                on_line_saved(seg)

        vid_dur_ms = int(round(job.video_info.duration_sec * 1000.0)) if (job.video_info and job.video_info.duration_sec > 0) else 0
        job.dub_stats = engine.synthesize_batch_resilient(
            provider_resolver=self.provider_registry.get_tts_provider,
            segments=job.segments,
            voice_map=job.voice_map,
            default_voice=default_voice,
            params=job.audio_params,
            output_dir=job.workspace.audio_dir,
            indices=missing,
            video_duration_ms=vid_dur_ms,
            compute_mode=job.compute_mode,
            clone_consent_confirmed=job.clone_consent_confirmed,
            control=control,
            on_progress=on_progress,
            on_line_saved=_line_cb,
            shorten_dubbing_text_fn=shorten_fn,
        )

        valid_clips = [
            s for s in job.segments
            if s.tts_audio_path and Path(s.tts_audio_path).is_file() and Path(s.tts_audio_path).stat().st_size >= 128
        ]
        if not valid_clips:
            self._emit_stage(
                job,
                4,
                "error",
                62,
                f"Đã tạo giọng 0/{len(job.segments)} câu — Không tạo được file âm thanh lồng tiếng hợp lệ.",
                on_stage_update,
                on_progress,
            )
            raise RuntimeError("Không tạo được file âm thanh lồng tiếng TTS hợp lệ nào.")

        if on_stage_data is not None:
            on_stage_data("dubbing", list(job.segments))
        return job.segments

    def ensure_audio_sync(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        assert job.workspace is not None
        clips = [
            (s.start_ms, Path(s.tts_audio_path), s.index)
            for s in job.segments
            if s.tts_audio_path and Path(s.tts_audio_path).is_file()
        ]
        if not clips:
            raise RuntimeError("Không có đoạn âm thanh TTS nào để đồng bộ vào Timeline.")
        # Áp dụng Dời giọng (voice_offset_ms) theo timestamp tuyệt đối (không cộng dồn thời lượng)
        clips = apply_voice_offset_to_clips(clips, job.voice_offset_ms)
        dub_wav = job.workspace.audio_dir / f"{job.workspace.video_id}_dubbed.wav"
        vid_dur_ms = int(round(job.video_info.duration_sec * 1000.0)) if (job.video_info and job.video_info.duration_sec > 0) else None
        self.audio_engine.merge_segments_to_timeline(
            clips,
            dub_wav,
            total_duration_ms=vid_dur_ms,
            control=control,
            on_progress=on_progress,
        )
        if not dub_wav.is_file() or dub_wav.stat().st_size < 128:
            raise RuntimeError("File âm thanh lồng tiếng ghép Timeline bị rỗng hoặc không được tạo.")
        job.dubbed_audio_path = dub_wav
        return dub_wav

    def ensure_audio_mixed(
        self,
        job: AutoPipelineJob,
        *,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        assert job.workspace is not None and job.dubbed_audio_path is not None
        mixed_wav = job.workspace.audio_dir / f"{job.workspace.video_id}_mixed.wav"
        mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)
        final_audio = mixer.mix_final_audio(
            job.dubbed_audio_path,
            mixed_wav,
            mix=job.mix_config,
            video_path=job.video_path,
            normalize=True,
        )
        job.mixed_audio_path = final_audio
        missing_tts = len(job.missing_tts_indices())
        voiced_cnt = len(job.segments) - missing_tts
        stage5_status = "done" if (voiced_cnt > 0 and missing_tts == 0) else ("done_warning" if voiced_cnt > 0 else "error")
        stage5_msg = (
            f"Đã tạo giọng, đồng bộ & phối âm hoàn tất ({voiced_cnt}/{len(job.segments)} câu)."
            if missing_tts == 0
            else f"Đã tạo giọng {voiced_cnt}/{len(job.segments)} câu · Còn thiếu {missing_tts} câu."
        )
        self._emit_stage(
            job,
            4,
            stage5_status,
            80,
            stage5_msg,
            on_stage_update,
            on_progress,
        )
        return final_audio

    def _write_checkpoint(self, job: AutoPipelineJob) -> Path | None:
        if job.workspace is None:
            return None
        cp = job.workspace.root_dir / f"project_checkpoint_{job.job_id}.json"
        payload = {
            "project_id": job.project_id,
            "job_id": job.job_id,
            "video_path": str(job.video_path) if job.video_path else "",
            "source_fingerprint": job.source_fingerprint,
            "stage_states": dict(job.stage_states),
            "segments": job.to_unified_segment_dicts(),
        }
        cp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        job.checkpoint_path = cp
        return cp

    @staticmethod
    def _normalize_subtitle_sync(segments: list[Segment], video_duration_ms: int = 0) -> None:
        """Chuẩn hóa mốc thời gian phụ đề khớp 1-1 với giọng lồng tiếng, chống chồng lấn và chống vượt thời lượng video."""
        if not segments:
            return
        for i, seg in enumerate(segments):
            seg.start_ms = max(0, int(seg.start_ms))
            end_ms = max(seg.start_ms + 250, int(seg.end_ms))
            if seg.tts_duration_ms and seg.tts_duration_ms > 0:
                voice_end = seg.start_ms + int(seg.tts_duration_ms)
                if voice_end > end_ms:
                    end_ms = voice_end
            if i + 1 < len(segments):
                next_start = max(seg.start_ms + 200, int(segments[i + 1].start_ms))
                if end_ms > next_start - 20:
                    end_ms = max(seg.start_ms + 180, next_start - 20)
            if video_duration_ms > 0:
                if seg.start_ms >= video_duration_ms - 100:
                    seg.start_ms = max(0, video_duration_ms - 250)
                if end_ms > video_duration_ms:
                    end_ms = video_duration_ms
                if end_ms <= seg.start_ms:
                    end_ms = min(video_duration_ms, seg.start_ms + 180)
            seg.end_ms = end_ms

    def ensure_subtitles(
        self,
        job: AutoPipelineJob,
        *,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        assert job.workspace is not None
        vid_dur_ms = int(round(job.video_info.duration_sec * 1000.0)) if (job.video_info and job.video_info.duration_sec > 0) else 0
        self._normalize_subtitle_sync(job.segments, vid_dur_ms)
        stem = job.video_path.stem if job.video_path else f"session_{job.job_id[:8]}"
        out_srt = job.workspace.subtitle_dir / f"{stem}_vi.srt"
        doc = SubtitleDocument(format="srt", source_path=str(out_srt), segments=job.segments)
        export_subtitle(doc, out_srt, use_translated=True)
        job.output_srt_path = out_srt
        if self.db is not None and int(job.project_id or 0) > 0:
            if hasattr(self.db, "update_segments_batch"):
                self.db.update_segments_batch(job.segments)
            else:
                for s in job.segments:
                    if getattr(s, "id", None) is not None:
                        self.db.update_segment(s)
        self._write_checkpoint(job)
        return out_srt

    def ensure_retry_errors(
        self,
        job: AutoPipelineJob,
        *,
        max_repair_passes: int = 2,
        control: TaskControl | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_data: StageDataCallback | None = None,
    ) -> dict[str, Any]:
        """Công đoạn 06 — Chạy lại bản lỗi tự động tối đa 2 lượt sửa bổ sung (§8.1–§8.5)."""
        from core.dubbing.cue_audit import audit_dubbing_cues
        from core.openai_translation_engine import _is_non_retryable_api_error

        vid_dur_ms = int(round(job.video_info.duration_sec * 1000.0)) if (job.video_info and job.video_info.duration_sec > 0) else 0
        tol_ms = int(getattr(job, "sync_tolerance_ms", 120) or 120)

        self._emit_stage(job, 5, "running", 84, "Đang kiểm định toàn bộ phụ đề, bản dịch và giọng đọc...", on_stage_update, on_progress)
        summary = audit_dubbing_cues(job.segments, video_duration_ms=vid_dur_ms, overflow_tolerance_ms=tol_ms)
        initial_err_ids = {iss.cue_id for iss in summary.issues if not iss.ignored and iss.severity in ("error", "warning")}
        fixed_ids: set[str] = set()
        api_aborted_reason = ""
        passes_run = 0

        if not initial_err_ids:
            job.final_audit_summary = summary
            job.repair_report = {
                "passes_run": 0,
                "initial_issues": 0,
                "auto_fixed_count": 0,
                "remaining_issues": 0,
                "remaining_errors": 0,
                "api_aborted_reason": "",
            }
            self._emit_stage(
                job,
                5,
                "done",
                94,
                f"Kiểm định sạch lỗi ({summary.ok_count}/{summary.total} câu đạt) — sẵn sàng mở Preview.",
                on_stage_update,
                on_progress,
            )
            return job.repair_report

        cfg_obj = getattr(self.provider_registry, "config", None)
        tr_pid = (job.translate_provider_id or "").strip() or (str(cfg_obj.get("default_translate_provider", "") or "").strip() if cfg_obj else "")

        for pass_no in range(1, max(1, int(max_repair_passes)) + 1):
            if control:
                control.check_point()
            passes_run = pass_no
            active_issues = [iss for iss in summary.issues if not iss.ignored]
            if not active_issues:
                break

            self._emit_stage(
                job,
                5,
                "retrying",
                85 + pass_no * 3,
                f"Lượt sửa lỗi {pass_no}/{max_repair_passes}: xử lý {len({i.cue_id for i in active_issues})} câu có vấn đề...",
                on_stage_update,
                on_progress,
            )

            # 8.2 Nhóm lỗi dịch thuật -> gửi lại đúng ID lỗi tới OpenAI (dừng ngay nếu lỗi API key/hết credit)
            tr_error_map: dict[str, str] = {}
            for iss in active_issues:
                if iss.step == "translate" and not iss.manual_edited:
                    tr_error_map[iss.cue_id] = f"{iss.code}: {iss.reason}"

            audio_changed = False
            if tr_error_map and tr_pid == "openai" and not api_aborted_reason:
                try:
                    oai_prov = self.provider_registry.get_translate_provider("openai")
                    if bool(getattr(oai_prov, "SUPPORTS_STRUCTURED_OUTPUTS", False)):
                        from core.openai_translation_engine import OpenAICinematicTranslationEngine, OpenAIRoleModelConfig

                        rm = OpenAIRoleModelConfig.from_config(cfg_obj)
                        if job.translate_model_id:
                            rm.translation_model = job.translate_model_id
                        eng = OpenAICinematicTranslationEngine(
                            oai_prov,
                            role_models=rm,
                            quality_mode=job.translation_quality_mode or "high",
                        )
                        rep_tr = eng.targeted_repair_translation(
                            job.segments,
                            tr_error_map,
                            memory=job.context_memory,
                            target_lang="vi",
                            control=control,
                        )
                        for cid in rep_tr.get("fixed_ids") or []:
                            fixed_ids.add(cid)
                        for s in job.segments:
                            if s.stable_id in tr_error_map:
                                s.retry_count += 1
                except Exception as exc:
                    if _is_non_retryable_api_error(exc):
                        api_aborted_reason = str(exc)
                        self._log(job, f"Dừng sửa dịch tự động do lỗi API không thể thử lại: {exc}")
                    else:
                        self._log(job, f"Sửa dịch lượt {pass_no} tạm lỗi: {exc}")

            # 8.3 Nhóm lỗi giọng đọc / đồng bộ -> chỉ tạo lại đúng những câu bị lỗi hoặc quá dài / giọng cũ
            tts_retry_indices: list[int] = []
            for iss in active_issues:
                if iss.step in ("tts", "sync") and iss.code in (
                    "MISSING_AUDIO",
                    "UNREADABLE_AUDIO",
                    "SILENT_AUDIO",
                    "STALE_AUDIO",
                    "AUDIO_OVERFLOW",
                ):
                    if 0 <= iss.index < len(job.segments):
                        tts_retry_indices.append(iss.index)
            # Các câu vừa dịch sửa xong có dubbing_text mới cũng cần tạo lại audio
            for idx_s, s in enumerate(job.segments):
                if s.stable_id in fixed_ids and s.tts_audio_path:
                    if s.dubbing_text_hash and s.dubbing_text_hash != s.compute_dubbing_text_hash():
                        tts_retry_indices.append(idx_s)

            tts_retry_indices = sorted(set(tts_retry_indices))
            if tts_retry_indices and job.workspace is not None:
                default_v = next(iter(job.voice_map.values()), None)
                if default_v is not None:
                    # Lượt 2 cho phép mở rộng nhẹ speed_max lên tối đa 1.35x (vẫn giữ tự nhiên) để cứu câu tràn dài
                    pass_speed_max = min(1.35, self.speed_max + (0.08 if pass_no >= 2 else 0.0))
                    dub_eng = SmartDubbingEngine(
                        cache=self.cache,
                        audio_engine=self.audio_engine,
                        speed_min=self.speed_min,
                        speed_max=pass_speed_max,
                        sync_tolerance_ms=tol_ms,
                    )
                    dub_eng.synthesize_batch_resilient(
                        provider_resolver=self.provider_registry.get_tts_provider,
                        segments=job.segments,
                        voice_map=job.voice_map,
                        default_voice=default_v,
                        params=job.audio_params,
                        output_dir=job.workspace.audio_dir,
                        indices=tts_retry_indices,
                        video_duration_ms=vid_dur_ms,
                        compute_mode=job.compute_mode,
                        clone_consent_confirmed=job.clone_consent_confirmed,
                        control=control,
                    )
                    for idx_r in tts_retry_indices:
                        job.segments[idx_r].retry_count += 1
                    audio_changed = True

            if audio_changed and job.workspace is not None:
                try:
                    self.ensure_audio_sync(job, control=control)
                    self.ensure_audio_mixed(job, on_stage_update=None, on_progress=None)
                except Exception as exc:
                    self._log(job, f"Cảnh báo ghép lại audio sau lượt sửa {pass_no}: {exc}")

            summary = audit_dubbing_cues(job.segments, video_duration_ms=vid_dur_ms, overflow_tolerance_ms=tol_ms)
            rem_ids = {iss.cue_id for iss in summary.issues if not iss.ignored and iss.severity in ("error", "warning")}
            fixed_ids.update(initial_err_ids - rem_ids)
            if not rem_ids:
                break

        rem_all = {iss.cue_id for iss in summary.issues if not iss.ignored and iss.severity in ("error", "warning")}
        job.final_audit_summary = summary
        job.repair_report = {
            "passes_run": passes_run,
            "initial_issues": len(initial_err_ids),
            "auto_fixed_count": len(initial_err_ids - rem_all),
            "remaining_issues": len(rem_all),
            "remaining_errors": summary.error_count,
            "api_aborted_reason": api_aborted_reason,
        }
        self._write_checkpoint(job)
        if on_stage_data is not None:
            on_stage_data("retry_errors", list(job.segments))

        if summary.error_count > 0:
            st_final = "needs_check"
            msg_final = f"Đã tự động khắc phục {len(initial_err_ids - rem_all)} câu · Còn {summary.error_count} lỗi cần kiểm tra thủ công."
        elif summary.warning_count > 0:
            st_final = "done_warning"
            msg_final = f"Đã tự động khắc phục {len(initial_err_ids - rem_all)} câu · Còn {summary.warning_count} cảnh báo nhẹ."
        else:
            st_final = "done"
            msg_final = f"Đã tự động khắc phục toàn bộ {len(initial_err_ids)} câu lỗi ({summary.ok_count}/{summary.total} câu đạt)."

        self._emit_stage(job, 5, st_final, 94, msg_final, on_stage_update, on_progress)
        return job.repair_report

    def ensure_auto_sub_mask(
        self,
        job: AutoPipelineJob,
        *,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> list[Any]:
        """Tự động dò vùng phụ đề cứng bằng RapidOCR PP-OCRv4 DBNet và tạo vùng xóa nền AI nếu bật tự động xóa sub."""
        if not job.auto_erase_sub or not job.has_valid_video():
            return job.sub_masks
        if job.sub_masks:
            return job.sub_masks
        assert job.video_path is not None
        from core.sub_mask import detect_subtitle_regions_in_video, get_ocr_model_status

        ok_ocr, _ = get_ocr_model_status()
        if not ok_ocr:
            self._log(job, "Bỏ qua tự động xóa sub vì chưa có model RapidOCR.")
            return job.sub_masks

        m = (job.auto_erase_model or "sttn_cuda").strip().lower()
        if m == "fast_blur":
            mode_code, ai_qual = "gaussian_blur", "migan"
        elif m == "fast_clone":
            mode_code, ai_qual = "clone_neighbor", "migan"
        elif m == "sttn_cuda":
            mode_code, ai_qual = "video_inpaint", "sttn_cuda"
        elif m == "lama":
            mode_code, ai_qual = "ai_inpaint", "lama"
        else:
            mode_code, ai_qual = "ai_inpaint", "migan"

        if on_progress is not None:
            on_progress(49, 100, f"Đang tự động dò phụ đề cứng (RapidOCR + {ai_qual})...")

        cfg = getattr(self.provider_registry, "config", None)
        root_dir = getattr(cfg, "root_dir", None) if cfg is not None else None
        cache_dir = (getattr(cfg, "data_root", Path(".")) / "data" / "cache" / "sub_ocr") if cfg is not None else None

        res = detect_subtitle_regions_in_video(
            video_path=job.video_path,
            scan_mode="standard",
            roi_y_min=0.56,
            roi_y_max=0.99,
            project_root=root_dir,
            cache_root=cache_dir,
            audio_engine=self.audio_engine,
            default_mode=mode_code,
            ai_quality=ai_qual,
            on_progress=(lambda pct, msg: on_progress(49, 100, msg)) if on_progress is not None else None,
        )
        if res.regions:
            job.sub_masks = list(res.regions)
            self._log(job, f"Tự động xóa Sub: {res.message}")
        else:
            self._log(job, f"Tự động xóa Sub: {res.message}")
        return job.sub_masks

    def ensure_render(
        self,
        job: AutoPipelineJob,
        *,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path | None:
        if not job.render_video or not job.has_valid_video():
            # Tách sự kiện TTS hoàn tất khỏi lệnh Render: giữ bước Render ở trạng thái chờ người dùng xác nhận Xuất video
            job.stage_states["render"] = "pending"
            if on_progress is not None:
                on_progress(100, 100, "Sẵn sàng chỉnh sửa trên Preview — bấm Xuất video khi đã duyệt xong.")
            return None

        assert job.workspace is not None and job.video_path is not None and job.mixed_audio_path is not None
        self._emit_stage(
            job,
            6,
            "running",
            95,
            "Đang render video MP4 có giọng lồng & phụ đề tiếng Việt...",
            on_stage_update,
            on_progress,
        )
        out_mp4 = job.workspace.render_dir / f"{job.video_path.stem}_vietsub_dub.mp4"
        exporter = DubExporter(audio_engine=self.audio_engine)
        opts = DubExportOptions(
            export_format="mp4_with_sub" if job.hardsub_enabled else "mp4_dub",
            hardsub_enabled=job.hardsub_enabled,
            subtitle_mode="vi",
            export_srt_sidecar=True,
            hardsub_style=job.hardsub_style,
            sub_masks=list(job.sub_masks or []),
        )
        exporter.export(
            job.mixed_audio_path,
            out_mp4,
            opts,
            video_path=job.video_path,
            segments=job.segments,
        )
        final_out = out_mp4
        try:
            import shutil

            target_dir: Path | None = None
            if job.output_dir is not None and str(job.output_dir).strip():
                target_dir = Path(job.output_dir)
            else:
                cfg = getattr(self.provider_registry, "config", None)
                raw_final_dir = str(cfg.get("final_video_dir", "") or "").strip() if cfg is not None else ""
                if raw_final_dir:
                    target_dir = Path(raw_final_dir)
            if target_dir is not None:
                target_dir.mkdir(parents=True, exist_ok=True)
                dest_mp4 = target_dir / out_mp4.name
                if dest_mp4.resolve() != out_mp4.resolve():
                    shutil.copy2(out_mp4, dest_mp4)
                srt_side = out_mp4.with_suffix(".srt")
                if srt_side.is_file():
                    dest_srt = target_dir / srt_side.name
                    if dest_srt.resolve() != srt_side.resolve():
                        shutil.copy2(srt_side, dest_srt)
                final_out = dest_mp4
        except Exception:
            pass
        job.output_video_path = final_out
        return final_out

    def validate_output(
        self,
        job: AutoPipelineJob,
        *,
        on_stage_update: StageUpdateCallback | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        report: dict[str, Any] = {
            "ok": True,
            "segments_count": len(job.segments),
            "dubbed_audio": str(job.dubbed_audio_path) if job.dubbed_audio_path else "",
            "output_srt": str(job.output_srt_path) if job.output_srt_path else "",
            "output_video": str(job.output_video_path) if job.output_video_path else "",
            "skipped_stages": list(job.skipped_stages),
        }
        if job.dubbed_audio_path is None or not job.dubbed_audio_path.is_file() or job.dubbed_audio_path.stat().st_size < 128:
            raise RuntimeError("Kiểm tra đầu ra thất bại: không tìm thấy file âm thanh lồng tiếng hợp lệ.")

        # Kiểm định đồng bộ thực tế (Video D vs Phụ đề vs Giọng lồng) — không giấu lỗi vượt biên
        video_dur_ms = int(round(job.video_info.duration_sec * 1000.0)) if job.video_info else 0
        dub_dur_ms = self.audio_engine.get_duration_ms(job.dubbed_audio_path) if job.dubbed_audio_path else 0
        job.sync_audit = audit_timeline_sync(
            job.segments,
            video_dur_ms,
            dubbed_audio_duration_ms=dub_dur_ms,
            voice_offset_ms=job.voice_offset_ms,
            job_id=job.job_id,
            expected_job_id=job.job_id,
        )
        report["sync_audit"] = job.sync_audit.to_dict()
        if job.render_video and job.has_valid_video():
            if job.output_video_path is None or not job.output_video_path.is_file() or job.output_video_path.stat().st_size < 1024:
                raise RuntimeError("Kiểm tra đầu ra thất bại: video MP4 thành phẩm không tồn tại hoặc bị rỗng.")
            out_info = probe_video_clip(job.output_video_path, ffmpeg_path=self._ffmpeg())
            if not out_info.probe_ok or not out_info.has_audio:
                raise RuntimeError(
                    f"Video thành phẩm không đạt chuẩn kiểm định (probe_ok={out_info.probe_ok}, has_audio={out_info.has_audio})."
                )
            report["output_duration_sec"] = round(out_info.duration_sec, 2)
            self._emit_stage(
                job,
                6,
                "done",
                100,
                f"Render hoàn tất ({out_info.duration_sec:.1f}s · {job.output_video_path.name}).",
                on_stage_update,
                on_progress,
            )
        else:
            if on_progress is not None:
                on_progress(95, 100, "Sẵn sàng chỉnh sửa trên Preview — bấm Render video khi đã duyệt xong.")
        return report

    def run_auto_pipeline(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_stage_data: StageDataCallback | None = None,
        on_line_saved: Callable[[Segment], None] | None = None,
    ) -> dict[str, Any]:
        """Chạy tuần tự 7 công đoạn chuẩn DM Tool (01 Đọc video .. 07 Render) có lưu trung gian & kiểm định."""
        self.ensure_source_video(job, on_stage_update=on_stage_update, on_progress=on_progress)
        self.ensure_transcript(
            job,
            control=control,
            on_stage_update=on_stage_update,
            on_progress=on_progress,
            on_stage_data=on_stage_data,
        )
        self.ensure_translation(
            job,
            control=control,
            on_stage_update=on_stage_update,
            on_progress=on_progress,
            on_stage_data=on_stage_data,
            skip_review=True,
        )
        self.ensure_detailed_review(
            job,
            control=control,
            on_stage_update=on_stage_update,
            on_progress=on_progress,
            on_stage_data=on_stage_data,
        )
        self.ensure_auto_sub_mask(job, on_progress=on_progress)
        if job.pause_before_tts:
            self.ensure_subtitles(job, on_stage_update=None, on_progress=None)
            job.paused_for_srt_edit = True
            self._emit_stage(
                job,
                4,
                "pending",
                56,
                "Đã dừng sau khi quét lại bản dịch — Hãy chỉnh sửa lời thoại/thời gian rồi bấm 'Tiếp tục tạo giọng'.",
                on_stage_update,
                on_progress,
            )
            return {
                "job_id": job.job_id,
                "paused_for_srt_edit": True,
                "segments_count": len(job.segments),
                "output_srt": str(job.output_srt_path or ""),
            }
        self.ensure_tts_audio(
            job,
            control=control,
            on_stage_update=on_stage_update,
            on_progress=on_progress,
            on_line_saved=on_line_saved,
            on_stage_data=on_stage_data,
        )
        self.ensure_audio_sync(job, control=control, on_progress=on_progress)
        self.ensure_audio_mixed(job, on_stage_update=on_stage_update, on_progress=on_progress)
        self.ensure_subtitles(job, on_stage_update=on_stage_update, on_progress=on_progress)
        self.ensure_retry_errors(
            job,
            max_repair_passes=2,
            control=control,
            on_stage_update=on_stage_update,
            on_progress=on_progress,
            on_stage_data=on_stage_data,
        )
        self.ensure_render(job, on_stage_update=on_stage_update, on_progress=on_progress)
        return self.validate_output(job, on_stage_update=on_stage_update, on_progress=on_progress)

    async def run_auto_pipeline_async(
        self,
        job: AutoPipelineJob,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_stage_update: StageUpdateCallback | None = None,
        on_stage_data: StageDataCallback | None = None,
        on_line_saved: Callable[[Segment], None] | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self.run_auto_pipeline,
            job,
            control=control,
            on_progress=on_progress,
            on_stage_update=on_stage_update,
            on_stage_data=on_stage_data,
            on_line_saved=on_line_saved,
        )
