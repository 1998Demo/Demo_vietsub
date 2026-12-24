from __future__ import annotations

import json
import os
import subprocess
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.auto_pipeline import AutoPipelineJob, AutoPipelineOrchestrator
from core.models import Segment, SubtitleDocument
from core.project_isolation import ProjectWorkspace
from core.subtitle_io import export_subtitle
from core.tts_cache import TTSCache
from core.video_merger import probe_video_clip
from ui.widgets.pipeline_progress_dialog import PipelineProgressDialog


def _make_wav_bytes(duration_sec: float = 0.8, freq: float = 440.0) -> bytes:
    import io
    import math
    import struct

    sr = 22050
    n = int(sr * duration_sec)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            val = int(16000 * math.sin(2.0 * math.pi * freq * i / sr))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _make_real_mp4(ffmpeg: str, path: Path, *, with_audio: bool = True, duration_sec: int = 3) -> Path:
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=24:duration={duration_sec}",
    ]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=520:duration={duration_sec}"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if with_audio:
        cmd.extend(["-c:a", "aac", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(path))
    res = subprocess.run(cmd, capture_output=True, check=False)
    assert res.returncode == 0 and path.is_file(), res.stderr.decode(errors="ignore")
    return path


class _MockExtractor:
    def __init__(self, segments_to_write: list[Segment]) -> None:
        self.segments_to_write = segments_to_write
        self.called = 0

    def transcribe_to_srt(self, *, media_path: Path, output_srt: Path, **kwargs) -> Path:
        self.called += 1
        assert Path(media_path).is_file()
        doc = SubtitleDocument(format="srt", source_path=str(output_srt), segments=self.segments_to_write)
        export_subtitle(doc, output_srt, use_translated=False)
        return output_srt


class _MockTranslatePipeline:
    def __init__(self) -> None:
        self.called = 0

    def translate_segments(self, *, segments: list[Segment], indices=None, on_batch_saved=None, **kwargs) -> None:
        self.called += 1
        idxs = indices if indices is not None else list(range(len(segments)))
        batch = []
        for i in idxs:
            segments[i].translated_text = f"Bản dịch Việt #{segments[i].index}: {segments[i].source_text}"
            batch.append(segments[i])
        if on_batch_saved:
            on_batch_saved(batch)


class _MockTTSProvider:
    provider_id = "mock_tts"

    def synthesize(self, text: str, voice_id: str, opts) -> tuple[bytes, str]:
        return _make_wav_bytes(0.7, 480.0), ".wav"


class _MockRegistry:
    def get_translate_provider(self, pid: str):
        return object()

    def get_tts_provider(self, pid: str):
        return _MockTTSProvider()


def _build_orchestrator(tmp_path: Path, asr_segments: list[Segment]) -> tuple[AutoPipelineOrchestrator, _MockExtractor, _MockTranslatePipeline, str]:
    ae = AudioEngine()
    ff = str(ae._resolve_ffmpeg())
    ext = _MockExtractor(asr_segments)
    tp = _MockTranslatePipeline()
    orch = AutoPipelineOrchestrator(
        audio_engine=ae,
        video_extractor=ext,
        translate_pipeline=tp,
        provider_registry=_MockRegistry(),
        cache=TTSCache(tmp_path / "cache"),
        db=None,
    )
    return orch, ext, tp, ff


def test_01_new_video_without_srt_runs_full_5_stages_and_renders_mp4(tmp_path: Path) -> None:
    """TEST 01: Video mới hoàn toàn (không SRT, không bản dịch, không cache) -> tự động chạy đủ 5 bước & ra MP4 thật."""
    asr_segs = [
        Segment(index=1, start_ms=200, end_ms=1200, source_text="Hello world"),
        Segment(index=2, start_ms=1400, end_ms=2600, source_text="Welcome to Demo98"),
    ]
    orch, ext, tp, ff = _build_orchestrator(tmp_path, asr_segs)
    mp4 = _make_real_mp4(ff, tmp_path / "video_new.mp4", with_audio=True, duration_sec=3)
    ws = ProjectWorkspace.create(tmp_path / "exports", project_id=101, video_path=mp4)

    job = AutoPipelineJob(project_id=101, video_path=mp4, workspace=ws, segments=[], render_video=True)
    stage_events: list[tuple[int, str]] = []
    report = orch.run_auto_pipeline(
        job,
        on_stage_update=lambda idx, st, _pct, _msg: stage_events.append((idx, st)),
    )

    assert report["ok"] is True
    assert ext.called == 1
    assert tp.called == 1
    assert job.skipped_stages == []
    assert len(job.segments) == 2
    assert all(s.translated_text.startswith("Bản dịch Việt") for s in job.segments)
    assert job.output_video_path is not None and job.output_video_path.is_file()
    assert job.output_srt_path is not None and job.output_srt_path.is_file()
    assert job.checkpoint_path is not None and job.checkpoint_path.is_file()

    # Kiểm tra video MP4 thành phẩm có đủ hình + tiếng
    out_info = probe_video_clip(job.output_video_path, ffmpeg_path=ff)
    assert out_info.probe_ok and out_info.has_audio and out_info.duration_sec >= 2.0

    # Kiểm tra cấu trúc dữ liệu thống nhất trong checkpoint JSON
    cp = json.loads(job.checkpoint_path.read_text(encoding="utf-8"))
    assert len(cp["segments"]) == 2
    assert cp["segments"][0]["status"] == "dubbed"
    assert cp["segments"][0]["original_text"] == "Hello world"


def test_02_video_with_original_subtitles_skips_asr_and_translates(tmp_path: Path) -> None:
    """TEST 02: Có video & phụ đề gốc nhưng chưa dịch -> bỏ qua Tách Sub, tự động Dịch + Lồng tiếng + Render."""
    orch, ext, tp, ff = _build_orchestrator(tmp_path, [])
    mp4 = _make_real_mp4(ff, tmp_path / "video_sub.mp4", with_audio=True, duration_sec=3)
    ws = ProjectWorkspace.create(tmp_path / "exports", project_id=102, video_path=mp4)
    orig_segs = [Segment(index=1, start_ms=300, end_ms=1500, source_text="Original line")]

    job = AutoPipelineJob(project_id=102, video_path=mp4, workspace=ws, segments=orig_segs, render_video=False)
    report = orch.run_auto_pipeline(job)

    assert report["ok"] is True
    assert ext.called == 0  # Đã bỏ qua ASR!
    assert tp.called == 1
    assert "extract_sub" in job.skipped_stages
    assert "translate" not in job.skipped_stages


def test_03_video_with_vietnamese_translation_skips_asr_and_translate(tmp_path: Path) -> None:
    """TEST 03: Đã có bản dịch tiếng Việt hợp lệ -> bỏ qua cả Tách Sub và Dịch, nhảy thẳng Lồng tiếng."""
    orch, ext, tp, ff = _build_orchestrator(tmp_path, [])
    mp4 = _make_real_mp4(ff, tmp_path / "video_vi.mp4", with_audio=True, duration_sec=3)
    ws = ProjectWorkspace.create(tmp_path / "exports", project_id=103, video_path=mp4)
    vi_segs = [
        Segment(index=1, start_ms=200, end_ms=1500, source_text="Hello", translated_text="Xin chào các bạn"),
    ]

    job = AutoPipelineJob(project_id=103, video_path=mp4, workspace=ws, segments=vi_segs, render_video=False)
    report = orch.run_auto_pipeline(job)

    assert report["ok"] is True
    assert ext.called == 0
    assert tp.called == 0
    assert "extract_sub" in job.skipped_stages
    assert "translate" in job.skipped_stages
    assert job.dubbed_audio_path is not None and job.dubbed_audio_path.is_file()


def test_04_new_video_after_old_video_is_fully_isolated(tmp_path: Path) -> None:
    """TEST 04: Xử lý video mới sau video cũ -> Fingerprint, Workspace, Segment hoàn toàn độc lập."""
    orch1, _, _, ff = _build_orchestrator(
        tmp_path, [Segment(index=1, start_ms=200, end_ms=1100, source_text="Old video line")]
    )
    mp4_a = _make_real_mp4(ff, tmp_path / "video_a.mp4", with_audio=True, duration_sec=2)
    ws_a = ProjectWorkspace.create(tmp_path / "exports", project_id=201, video_path=mp4_a)
    job_a = AutoPipelineJob(project_id=201, video_path=mp4_a, workspace=ws_a, segments=[], render_video=False)
    orch1.run_auto_pipeline(job_a)

    orch2, _, _, _ = _build_orchestrator(
        tmp_path, [Segment(index=1, start_ms=200, end_ms=1400, source_text="Brand new video line")]
    )
    mp4_b = _make_real_mp4(ff, tmp_path / "video_b.mp4", with_audio=True, duration_sec=3)
    ws_b = ProjectWorkspace.create(tmp_path / "exports", project_id=202, video_path=mp4_b)
    job_b = AutoPipelineJob(project_id=202, video_path=mp4_b, workspace=ws_b, segments=[], render_video=False)
    orch2.run_auto_pipeline(job_b)

    assert job_a.source_fingerprint != job_b.source_fingerprint
    assert job_a.job_id != job_b.job_id
    assert job_b.segments[0].source_text == "Brand new video line"
    assert "Old video" not in job_b.segments[0].translated_text


def test_05_silent_or_no_audio_video_reports_real_error_without_fake_subtitles(tmp_path: Path) -> None:
    """TEST 05: Video không có luồng âm thanh hoặc không có lời thoại -> báo đúng nguyên nhân, KHÔNG tạo phụ đề giả."""
    orch_no_aud, ext1, _, ff = _build_orchestrator(tmp_path, [])
    mp4_mute = _make_real_mp4(ff, tmp_path / "video_no_audio.mp4", with_audio=False, duration_sec=2)
    ws1 = ProjectWorkspace.create(tmp_path / "exports", project_id=301, video_path=mp4_mute)
    job1 = AutoPipelineJob(project_id=301, video_path=mp4_mute, workspace=ws1, segments=[], render_video=False)

    with pytest.raises(RuntimeError, match="không có luồng âm thanh"):
        orch_no_aud.run_auto_pipeline(job1)
    assert ext1.called == 0
    assert job1.segments == []

    # Video có âm thanh nhưng ASR không phát hiện lời thoại nào -> báo rõ ràng, không tạo phụ đề giả
    orch_empty_asr, ext2, _, _ = _build_orchestrator(tmp_path, [])
    mp4_music = _make_real_mp4(ff, tmp_path / "video_music_only.mp4", with_audio=True, duration_sec=2)
    ws2 = ProjectWorkspace.create(tmp_path / "exports", project_id=302, video_path=mp4_music)
    job2 = AutoPipelineJob(project_id=302, video_path=mp4_music, workspace=ws2, segments=[], render_video=False)

    with pytest.raises(RuntimeError, match="Không phát hiện lời thoại nào"):
        orch_empty_asr.run_auto_pipeline(job2)
    assert ext2.called == 1
    assert job2.segments == []


def test_06_no_video_and_no_subtitles_and_5_stage_dialog(tmp_path: Path) -> None:
    """Trường hợp 5: Không có cả video lẫn phụ đề -> yêu cầu chọn đầu vào; kiểm tra UI 5 công đoạn."""
    orch, _, _, _ = _build_orchestrator(tmp_path, [])
    job = AutoPipelineJob(project_id=401, video_path=None, workspace=None, segments=[])
    with pytest.raises(ValueError, match="Chưa chọn video nguồn và chưa có phụ đề"):
        orch.run_auto_pipeline(job)

    app = QApplication.instance() or QApplication([])
    dlg = PipelineProgressDialog("demo_test.mp4")
    dlg.stage_signal.emit(0, "running", 15, "Đang tách lời thoại...")
    dlg.stage_signal.emit(0, "done", 22, "Đã tạo 2 câu phụ đề")
    dlg.finished_signal.emit("Hoàn tất 2 câu thoại")
    app.processEvents()
    assert dlg.progress.value() == 100
    assert dlg.btn_close.isEnabled() is True
    dlg.close()
