from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.gpu_manager import GPUManager
from core.model_validator import (
    AutoRepairModel,
    ModelIntegrityError,
    ModelValidator,
    resolve_hf_snapshot_dir,
)
from core.models import Segment, SubtitleDocument
from core.subtitle_io import export_subtitle
from core.task_queue import TaskControl


@dataclass
class EmbeddedSubtitleStream:
    stream_index: int
    codec_name: str
    language: str
    title: str

    @property
    def label(self) -> str:
        parts = [f"Track #{self.stream_index}", self.codec_name.upper()]
        if self.language:
            parts.append(self.language)
        if self.title:
            parts.append(self.title)
        return " — ".join(parts)


class VideoSRTExtractor:
    """Tách phụ đề SRT từ video: hỗ trợ tách phụ đề nhúng (FFmpeg) hoặc nhận dạng giọng nói AI (faster-whisper)."""

    def __init__(
        self,
        audio_engine: AudioEngine,
        gpu_manager: GPUManager,
        models_root: Path | None = None,
        whisper_model_cls: Any = None,
    ) -> None:
        self.audio_engine = audio_engine
        self.gpu_manager = gpu_manager
        self.models_root = Path(models_root) if models_root else None
        self._whisper_model_cls = whisper_model_cls
        self.last_coverage_report: Any = None

    def list_available_whisper_models(self) -> list[tuple[str, str]]:
        """Liệt kê model Whisper đã tải (đã kiểm định đủ vocabulary/config ưu tiên lên đầu) + các model chuẩn."""
        items: list[tuple[str, str]] = []
        validator = ModelValidator()
        if self.models_root:
            whisper_dir = self.models_root / "stt_whisper"
            if whisper_dir.exists():
                dirs = [c for c in whisper_dir.iterdir() if c.is_dir() and any(c.iterdir())]
                scored: list[tuple[int, int, str, Path, bool]] = []
                for child in dirs:
                    resolved = resolve_hf_snapshot_dir(child)
                    rep = validator.validate_whisper_dir(resolved)
                    is_kotoba = 1 if "kotoba" in child.name.lower() else 0
                    # Ưu tiên model đầy đủ tệp (valid=True -> 0) lên trước model thiếu tệp (1)
                    scored.append((0 if rep.valid else 1, is_kotoba, child.name, resolved, rep.valid))
                scored.sort(key=lambda x: (x[0], x[1], x[2]))
                for _vrank, _krank, name, target_dir, is_valid in scored:
                    hint = " (CHỈ tiếng Nhật)" if "kotoba" in name.lower() else " (Đa ngôn ngữ: Trung/Anh/Việt/Nhật)"
                    prefix = "[Đã tải]" if is_valid else "[Thiếu tệp · Cần sửa]"
                    items.append((f"{prefix} {name}{hint}", str(target_dir)))
        items.extend(
            [
                ("Whisper small (Nhanh, nhẹ — phù hợp RTX 3050 4 GB / CPU)", "small"),
                ("Whisper base (Siêu nhanh, rất nhẹ)", "base"),
                ("Whisper medium (Chính xác hơn, ~2.5 GB VRAM INT8)", "medium"),
                ("Whisper large-v3-turbo (Chất lượng cao, ~3.5 GB VRAM INT8)", "large-v3-turbo"),
            ]
        )
        return items

    def probe_subtitle_streams(self, video_path: Path) -> list[EmbeddedSubtitleStream]:
        ffprobe = self.audio_engine._resolve_ffprobe()
        if not ffprobe or not Path(video_path).is_file():
            return []
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "s",
                "-show_entries",
                "stream=index,codec_name:stream_tags=language,title",
                "-of",
                "json",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return []

        streams: list[EmbeddedSubtitleStream] = []
        for s in data.get("streams", []):
            codec = str(s.get("codec_name", ""))
            # Chỉ tách được các phụ đề dạng text sang SRT (bỏ qua PGS/DVD bitmap)
            if codec.lower() in ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle"):
                continue
            tags = s.get("tags") or {}
            streams.append(
                EmbeddedSubtitleStream(
                    stream_index=int(s.get("index", 0)),
                    codec_name=codec or "sub",
                    language=str(tags.get("language", "")),
                    title=str(tags.get("title", "")),
                )
            )
        return streams

    def extract_embedded_srt(
        self,
        video_path: Path,
        stream_index: int,
        output_srt: Path,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        ffmpeg_bin = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError("Không tìm thấy FFmpeg để tách phụ đề nhúng.")
        out_p = Path(output_srt)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        if on_progress:
            on_progress(10, 100, f"Đang tách track phụ đề #{stream_index} từ video...")
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(video_path),
                "-map",
                f"0:{stream_index}",
                "-c:s",
                "srt",
                str(out_p),
            ],
            capture_output=True,
            text=True,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not out_p.exists():
            raise RuntimeError(f"FFmpeg không thể tách phụ đề nhúng: {proc.stderr.strip()}")
        if on_progress:
            on_progress(100, 100, f"Đã tách xong phụ đề nhúng: {out_p.name}")
        return out_p

    def extract_audio_16k_wav(self, media_path: Path, output_wav: Path) -> Path:
        ffmpeg_bin = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError("Không tìm thấy FFmpeg để trích xuất âm thanh từ video.")
        out_p = Path(output_wav)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(media_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(out_p),
            ],
            capture_output=True,
            text=True,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not out_p.exists():
            raise RuntimeError(f"FFmpeg trích xuất âm thanh thất bại: {proc.stderr.strip()}")
        return out_p

    @staticmethod
    def _register_cuda_dll_dirs() -> None:
        if sys.platform != "win32":
            return
        nv_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
        if not nv_root.is_dir():
            return
        cur_path = os.environ.get("PATH", "")
        added: list[str] = []
        for bin_dir in nv_root.glob("*/bin"):
            if not bin_dir.is_dir():
                continue
            bstr = str(bin_dir)
            try:
                os.add_dll_directory(bstr)
            except Exception:
                pass
            if bstr.lower() not in cur_path.lower():
                added.append(bstr)
        if added:
            os.environ["PATH"] = os.pathsep.join(added) + os.pathsep + cur_path

    def _get_whisper_cls(self) -> Any:
        if self._whisper_model_cls is not None:
            return self._whisper_model_cls
        self._register_cuda_dll_dirs()
        from faster_whisper import WhisperModel  # type: ignore

        return WhisperModel

    def transcribe_to_srt(
        self,
        media_path: Path,
        output_srt: Path,
        model_ref: str = "small",
        language: str | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        video_path_for_ocr: Path | None = None,
    ) -> Path:
        if control:
            control.check_point()
        media_p = Path(media_path)
        out_p = Path(output_srt)
        out_p.parent.mkdir(parents=True, exist_ok=True)

        wav_tmp = out_p.parent / f"{media_p.stem}_stt_16k.wav"
        try:
            if on_progress:
                on_progress(5, 100, "Đang trích xuất âm thanh 16kHz từ video bằng FFmpeg...")
            self.extract_audio_16k_wav(media_p, wav_tmp)
            total_ms = max(1, self.audio_engine.get_duration_ms(wav_tmp))

            if control:
                control.check_point()

            # Xác định đường dẫn thực tế: nếu truyền "AUTO"/rỗng -> tự chọn model đã tải tốt nhất (hoặc "small")
            if not model_ref or str(model_ref).strip().lower() in ("auto", "default", "tự động"):
                avail = self.list_available_whisper_models()
                model_ref = avail[0][1] if avail else "small"
            resolved_ref = model_ref
            ref_path = Path(model_ref)
            if not ref_path.exists() and ("/" not in model_ref and "\\" not in model_ref) and self.models_root:
                short_key = model_ref.strip().lower()
                candidates = [
                    self.models_root / "stt_whisper" / f"faster-whisper-{short_key}",
                    self.models_root / "stt_whisper" / f"whisper-{short_key}",
                    self.models_root / "stt_whisper" / short_key,
                ]
                for cand in candidates:
                    if cand.is_dir() and any(cand.iterdir()):
                        ref_path = cand
                        break

            if ref_path.exists() or ("/" in model_ref or "\\" in model_ref):
                resolved_path = resolve_hf_snapshot_dir(ref_path)
                validator = ModelValidator()
                rep = validator.validate_whisper_dir(resolved_path)
                if not rep.valid:
                    if on_progress:
                        on_progress(10, 100, f"Phát hiện thiếu tệp ở {rep.model_name}, đang tự động sửa lỗi...")
                    repairer = AutoRepairModel()
                    ok_fix, _fix_msg, rep_after = repairer.repair_whisper_model(
                        rep,
                        full_redownload=False,
                        verify_load=False,
                        on_progress=lambda pct, msg: on_progress(10 + int(pct * 0.05), 100, msg) if on_progress else None,
                    )
                    if not ok_fix or not rep_after.valid:
                        raise ModelIntegrityError(rep_after, operation="Tách phụ đề AI (Faster-Whisper)")
                    resolved_path = Path(rep_after.resolved_dir or resolved_path)
                resolved_ref = str(resolved_path)

            if on_progress:
                on_progress(12, 100, f"Đang nạp model Whisper ({Path(resolved_ref).name})...")

            WhisperModel = self._get_whisper_cls()

            def _load_model(device: str) -> Any:
                from core.perf_profiler import get_perf_profiler

                prof = get_perf_profiler()
                try:
                    if device == "gpu":
                        pref_type = "float16" if self.gpu_manager.vram_limit_gb >= 6.0 else "int8_float16"
                        for ct in (pref_type, "int8_float16", "int8"):
                            try:
                                m = WhisperModel(resolved_ref, device="cuda", compute_type=ct)
                                prof.set_runtime_state(
                                    ai_engine=f"Faster-Whisper ({Path(resolved_ref).name})",
                                    active_device=f"CUDA GPU ({ct})",
                                )
                                return m
                            except Exception as gpu_exc:
                                if "vocabulary" in str(gpu_exc).lower():
                                    raise
                        m = WhisperModel(resolved_ref, device="cpu", compute_type="int8")
                        prof.set_runtime_state(
                            ai_engine=f"Faster-Whisper ({Path(resolved_ref).name})",
                            active_device="CPU (int8 fallback)",
                        )
                        return m
                    m = WhisperModel(resolved_ref, device="cpu", compute_type="int8")
                    prof.set_runtime_state(
                        ai_engine=f"Faster-Whisper ({Path(resolved_ref).name})",
                        active_device="CPU (int8)",
                    )
                    return m
                except Exception as load_exc:
                    if "vocabulary" in str(load_exc).lower() or "model.bin" in str(load_exc).lower():
                        rep_err = ModelValidator().validate_whisper_dir(resolved_ref)
                        if rep_err.valid:
                            rep_err.valid = False
                            rep_err.reason = f"CTranslate2 không thể nạp model '{Path(resolved_ref).name}': {load_exc}"
                            rep_err.suggested_fix = "Nhấn 'Tải lại model' để làm mới bộ tệp cấu hình và từ vựng."
                        raise ModelIntegrityError(rep_err, operation="Tách phụ đề AI (Faster-Whisper)") from load_exc
                    raise

            model = self.gpu_manager.acquire(f"whisper:{resolved_ref}", loader=_load_model)

            if control:
                control.check_point()
            if on_progress:
                on_progress(18, 100, "Đang nhận dạng giọng nói và tạo mốc thời gian SRT...")

            lang_arg = None if (not language or language == "auto") else language

            from core.subtitle_recovery import (
                SourceCoverageReport,
                detect_uncovered_speech_gaps,
                is_meaningful_short_utterance,
                is_whisper_noise_hallucination,
                merge_and_reindex_segments,
                recover_missing_speech_with_whisper,
                recover_onscreen_subtitles_ocr,
            )

            def _normalize_text_key(t: str) -> str:
                return "".join(ch for ch in t.lower().strip() if ch.isalnum())

            def _filter_hallucinations(raw_items: list[tuple[int, int, str, float, float]]) -> list[Segment]:
                """Lọc ảo giác Whisper trên nhạc nền/im lặng NHƯNG tuyệt đối bảo toàn câu thoại ngắn (<1s) và câu lặp thật khác thời điểm."""
                cleaned: list[tuple[int, int, str, float]] = []
                i = 0
                n = len(raw_items)
                while i < n:
                    s_ms, e_ms, txt, no_sp, avg_lp = raw_items[i]
                    if is_whisper_noise_hallucination(txt, no_sp, avg_lp):
                        i += 1
                        continue
                    key = _normalize_text_key(txt)
                    # Chỉ lọc chuỗi lặp ảo giác sát nhau (gap < 350ms, >= 3 lần liên tiếp VÀ điểm tin cậy thấp);
                    # KHÔNG bao giờ xóa các câu lặp có thật ở các thời điểm cách nhau!
                    j = i + 1
                    while (
                        j < n
                        and key
                        and _normalize_text_key(raw_items[j][2]) == key
                        and (raw_items[j][0] - raw_items[j - 1][1]) < 350
                    ):
                        j += 1
                    run_len = j - i
                    if run_len >= 3:
                        low_conf = sum(1 for k in range(i, j) if raw_items[k][3] > 0.45 or raw_items[k][4] < -0.75)
                        if low_conf >= 2:
                            i = j
                            continue
                    # Nếu câu ngắn (<=12 ký tự) bị kéo dài bất thường > 6 giây (thường do lẫn khoảng nghỉ dài) -> thu gọn về cuối đoạn
                    dur_ms = e_ms - s_ms
                    if len(key) <= 12 and dur_ms > 6000:
                        s_ms = max(s_ms, e_ms - 2600)
                    import math as _m
                    conf = round(max(0.05, min(1.0, _m.exp(max(-4.0, min(0.0, avg_lp))) * (1.0 - min(0.85, max(0.0, no_sp))))), 3)
                    cleaned.append((s_ms, e_ms, txt, conf))
                    i += 1

                out_segs: list[Segment] = []
                for idx, (s_ms, e_ms, txt, conf) in enumerate(cleaned, start=1):
                    out_segs.append(
                        Segment(
                            index=idx,
                            start_ms=s_ms,
                            end_ms=e_ms,
                            speaker_id="NV1",
                            source_text=txt,
                            source_method="asr",
                            confidence=conf,
                        )
                    )
                return out_segs

            def _run_transcribe(mdl: Any) -> list[Segment]:
                try:
                    seg_iter, _info = mdl.transcribe(
                        str(wav_tmp),
                        language=lang_arg,
                        vad_filter=True,
                        vad_parameters={
                            "threshold": 0.35,
                            "min_speech_duration_ms": 120,
                            "min_silence_duration_ms": 220,
                            "speech_pad_ms": 250,
                        },
                        beam_size=5,
                        condition_on_previous_text=False,
                        no_speech_threshold=0.72,
                        compression_ratio_threshold=2.4,
                        log_prob_threshold=-1.2,
                    )
                except TypeError:
                    seg_iter, _info = mdl.transcribe(
                        str(wav_tmp),
                        language=lang_arg,
                        vad_filter=True,
                        beam_size=5,
                    )
                raw_items: list[tuple[int, int, str, float, float]] = []
                for item in seg_iter:
                    if control:
                        control.check_point()
                    text = str(getattr(item, "text", "")).strip()
                    if not text:
                        continue
                    start_ms = max(0, int(round(float(getattr(item, "start", 0.0)) * 1000)))
                    end_ms = max(start_ms + 180, int(round(float(getattr(item, "end", 0.0)) * 1000)))
                    no_sp = float(getattr(item, "no_speech_prob", 0.0) or 0.0)
                    avg_lp = float(getattr(item, "avg_logprob", 0.0) or 0.0)
                    raw_items.append((start_ms, end_ms, text, no_sp, avg_lp))
                    if on_progress:
                        pct = 18 + int(round(min(1.0, end_ms / total_ms) * 68))
                        on_progress(pct, 100, f"Đang nhận dạng... đã tách {len(raw_items)} dòng phụ đề")
                base_segs = _filter_hallucinations(raw_items)

                # BƯỚC KIỂM TRA NGUỒN & PHỤC HỒI LỜI THOẠI BỊ SÓT (VAD Gap Recovery + OCR Cross-Check §3.1)
                cov = SourceCoverageReport(
                    video_duration_ms=total_ms,
                    initial_segment_count=len(base_segs),
                )
                gaps = detect_uncovered_speech_gaps(wav_tmp, base_segs, video_duration_ms=total_ms)
                extra_vad: list[Segment] = []
                if gaps:
                    if on_progress:
                        on_progress(88, 100, f"Phát hiện {len(gaps)} khoảng có lời nói chưa có phụ đề — đang quét bổ sung...")
                    extra_vad = recover_missing_speech_with_whisper(
                        mdl,
                        wav_tmp,
                        base_segs,
                        gaps,
                        language=lang_arg,
                        control=control,
                    )
                    cov.recovered_vad_count = len(extra_vad)

                merged = merge_and_reindex_segments(base_segs, extra_vad, video_duration_ms=total_ms)

                # Nếu vẫn còn khoảng trống có tiếng nói trên video, đối chiếu thêm OCR phụ đề trên khung hình (nếu có RapidOCR)
                rem_gaps = detect_uncovered_speech_gaps(wav_tmp, merged, video_duration_ms=total_ms)
                extra_ocr: list[Segment] = []
                ocr_vid = video_path_for_ocr if (video_path_for_ocr and Path(video_path_for_ocr).is_file()) else (
                    media_p if media_p.suffix.lower() in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".ts", ".flv"} else None
                )
                if rem_gaps and ocr_vid is not None:
                    ff_bin = str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")
                    extra_ocr = recover_onscreen_subtitles_ocr(ocr_vid, rem_gaps, ffmpeg_path=ff_bin)
                    if extra_ocr:
                        cov.ocr_cross_checked = True
                        cov.recovered_ocr_count = len(extra_ocr)
                        merged = merge_and_reindex_segments(merged, extra_ocr, video_duration_ms=total_ms)
                        rem_gaps = detect_uncovered_speech_gaps(wav_tmp, merged, video_duration_ms=total_ms)

                cov.uncovered_gaps = rem_gaps
                cov.suspected_gap_count = len(gaps)
                cov.final_segment_count = len(merged)
                cov.asr_count = sum(1 for s in merged if getattr(s, "source_method", "asr") in ("asr", "vad_gap_recovery"))
                cov.ocr_count = sum(1 for s in merged if getattr(s, "source_method", "") == "ocr")
                cov.manual_check_count = len(rem_gaps) + sum(1 for s in merged if float(getattr(s, "confidence", 1.0)) < 0.45)
                cov.short_cues_preserved = sum(
                    1 for s in merged if (s.end_ms - s.start_ms) < 1000 and is_meaningful_short_utterance(s.source_text)
                )
                self.last_coverage_report = cov
                return merged

            try:
                segments = _run_transcribe(model)
            except Exception as exc:
                err_low = str(exc).lower()
                if any(k in err_low for k in ("cublas", "cudnn", "cudart", "cuda", "dll")):
                    if on_progress:
                        on_progress(15, 100, "Thiếu thư viện CUDA — tự động chuyển sang Whisper CPU...")
                    cpu_model = WhisperModel(resolved_ref, device="cpu", compute_type="int8")
                    segments = _run_transcribe(cpu_model)
                else:
                    raise

            doc = SubtitleDocument(format="srt", source_path=str(media_p), segments=segments)
            export_subtitle(doc, out_p, use_translated=False)
            if on_progress:
                on_progress(100, 100, f"Hoàn tất tách {len(segments)} dòng SRT tại {out_p.name}.")
            return out_p
        finally:
            wav_tmp.unlink(missing_ok=True)
