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

    def list_available_whisper_models(self) -> list[tuple[str, str]]:
        """Liệt kê model Whisper đã tải trong Kho Model (ưu tiên lên đầu) + các model chuẩn."""
        items: list[tuple[str, str]] = []
        if self.models_root:
            whisper_dir = self.models_root / "stt_whisper"
            if whisper_dir.exists():
                dirs = [c for c in whisper_dir.iterdir() if c.is_dir() and any(c.iterdir())]
                # Ưu tiên model đa ngôn ngữ (whisper-large-v3-turbo) lên trước model chuyên tiếng Nhật (kotoba)
                dirs.sort(key=lambda d: (1 if "kotoba" in d.name.lower() else 0, d.name))
                for child in dirs:
                    model_bin = next(child.rglob("model.bin"), None)
                    target_dir = model_bin.parent if model_bin else child
                    hint = " (CHỈ tiếng Nhật)" if "kotoba" in child.name.lower() else " (Đa ngôn ngữ: Trung/Anh/Việt/Nhật)"
                    items.append((f"[Đã tải] {child.name}{hint}", str(target_dir)))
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

    def _get_whisper_cls(self) -> Any:
        if self._whisper_model_cls is not None:
            return self._whisper_model_cls
        self._register_cuda_dll_dirs()
        from faster_whisper import WhisperModel  # type: ignore

        return WhisperModel

    @staticmethod
    def _register_cuda_dll_dirs() -> None:
        """Đăng ký thư mục DLL của nvidia-cublas-cu12 / nvidia-cudnn-cu12 trong .venv trên Windows."""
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

    def transcribe_to_srt(
        self,
        media_path: Path,
        output_srt: Path,
        model_ref: str = "small",
        language: str | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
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
            if on_progress:
                on_progress(12, 100, f"Đang nạp model Whisper ({Path(model_ref).name})...")

            WhisperModel = self._get_whisper_cls()

            def _load_model(device: str) -> Any:
                if device == "gpu":
                    try:
                        return WhisperModel(model_ref, device="cuda", compute_type="int8_float16")
                    except Exception:
                        return WhisperModel(model_ref, device="cpu", compute_type="int8")
                return WhisperModel(model_ref, device="cpu", compute_type="int8")

            model = self.gpu_manager.acquire(f"whisper:{model_ref}", loader=_load_model)

            if control:
                control.check_point()
            if on_progress:
                on_progress(18, 100, "Đang nhận dạng giọng nói và tạo mốc thời gian SRT...")

            lang_arg = None if (not language or language == "auto") else language

            def _run_transcribe(mdl: Any) -> list[Segment]:
                seg_iter, _info = mdl.transcribe(
                    str(wav_tmp),
                    language=lang_arg,
                    vad_filter=True,
                    beam_size=5,
                )
                out_segs: list[Segment] = []
                idx = 1
                for item in seg_iter:
                    if control:
                        control.check_point()
                    text = str(getattr(item, "text", "")).strip()
                    if not text:
                        continue
                    start_ms = max(0, int(round(float(getattr(item, "start", 0.0)) * 1000)))
                    end_ms = max(start_ms + 200, int(round(float(getattr(item, "end", 0.0)) * 1000)))
                    out_segs.append(
                        Segment(
                            index=idx,
                            start_ms=start_ms,
                            end_ms=end_ms,
                            speaker_id="NV1",
                            source_text=text,
                        )
                    )
                    idx += 1
                    if on_progress:
                        pct = 18 + int(round(min(1.0, end_ms / total_ms) * 78))
                        on_progress(pct, 100, f"Đang nhận dạng... đã tách {len(out_segs)} dòng phụ đề")
                return out_segs

            try:
                segments = _run_transcribe(model)
            except Exception as exc:
                err_low = str(exc).lower()
                if any(k in err_low for k in ("cublas", "cudnn", "cudart", "cuda", "dll")):
                    if on_progress:
                        on_progress(15, 100, "Thiếu thư viện CUDA — tự động chuyển sang chạy Whisper CPU...")
                    cpu_model = WhisperModel(model_ref, device="cpu", compute_type="int8")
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
