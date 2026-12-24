from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.models import ProviderSpec
from core.review_job_engine import (
    ReviewJobStatus,
    StandaloneReviewOrchestrator,
    probe_review_video,
)
from core.review_pipeline import ReviewPhimPipeline as ReviewPipeline
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl
from providers.translate.mock_translate import MockTranslateProvider
from providers.tts.mock_tts import MockTTSProvider


def _ff() -> str:
    return str(AudioEngine()._resolve_ffmpeg() or "ffmpeg")


def _make_video(path: Path, *, duration: float = 4.0, with_audio: bool = True, size: str = "320x180") -> Path:
    cmd = [_ff(), "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:duration={duration}:rate=24"]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=260:duration={duration}:sample_rate=44100"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if with_audio:
        cmd.extend(["-c:a", "aac", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(path))
    p = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert p.returncode == 0 and path.is_file(), p.stderr
    return path


def _make_mkv_with_embedded_sub(path: Path, srt_path: Path) -> Path:
    base_mp4 = path.with_suffix(".mp4")
    _make_video(base_mp4, duration=4.0, with_audio=True)
    cmd = [
        _ff(), "-y", "-i", str(base_mp4), "-i", str(srt_path),
        "-map", "0:v", "-map", "0:a", "-map", "1:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "srt",
        str(path),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert p.returncode == 0 and path.is_file(), p.stderr
    return path


def _mock_tr() -> MockTranslateProvider:
    return MockTranslateProvider(ProviderSpec(id="mock_translate", name="Mock Translate", kind="translate", adapter="mock", implemented=True))


def _mock_tts() -> MockTTSProvider:
    return MockTTSProvider(ProviderSpec(id="mock_tts", name="Mock TTS", kind="tts", adapter="mock", implemented=True))


class _EmptySTTExtractor:
    """Giả lập video có nhạc nền nhưng không có lời thoại (transcript rỗng)."""

    def transcribe_to_srt(self, *, media_path: Path, output_srt: Path, **_kw) -> None:
        output_srt.write_text("", encoding="utf-8")


class _FailingProvider:
    """Giả lập AI Provider lỗi API (TEST 16)."""

    provider_id = "failing_api"
    spec = ProviderSpec(id="failing_api", name="Failing API", kind="translate", adapter="x", implemented=True)

    def translate(self, *_a, **_kw):
        raise RuntimeError("HTTP 429: Hết hạn mức API nhà cung cấp.")


def test_01_02_03_04_08_standalone_no_srt_no_audio_music_only_and_72s(tmp_path: Path) -> None:
    ae = AudioEngine()
    orch = StandaloneReviewOrchestrator(review_pipeline=ReviewPipeline(ae), video_extractor=_EmptySTTExtractor(), audio_engine=ae)
    tr = _mock_tr()

    # TEST 01 & 02: Video mới hoàn toàn, không dự án, không SRT
    v1 = _make_video(tmp_path / "new_movie.mp4", duration=4.5, with_audio=True)
    j1 = orch.create_review_job(v1)
    orch.run_review_job(j1, provider=tr, enable_tts=False, enable_render=False)
    assert j1.status == ReviewJobStatus.COMPLETED
    assert j1.review_script is not None and len(j1.review_script.scenes) >= 1
    assert len(j1.visual_segments) >= 1

    # TEST 03 & 15: Video hoàn toàn không có âm thanh + tắt TTS + render đầu ra hợp lệ (không map 0:a)
    v_silent = _make_video(tmp_path / "silent_only.mp4", duration=3.5, with_audio=False)
    out_silent = tmp_path / "silent_out.mp4"
    j_sil = orch.create_review_job(v_silent, output_path=out_silent)
    orch.run_review_job(j_sil, provider=tr, enable_tts=False, enable_render=True)
    assert j_sil.status == ReviewJobStatus.COMPLETED
    assert j_sil.has_audio is False
    assert out_silent.is_file() and out_silent.stat().st_size > 1024

    # TEST 04: Video có nhạc nền nhưng transcript rỗng -> không dừng, vẫn hoàn tất bằng visual scenes
    assert len(j1.source_transcript) == 0 and j1.status == ReviewJobStatus.COMPLETED

    # TEST 08: Video 1 phút 12 giây (72s) không có phụ đề (tái hiện ảnh lỗi người dùng)
    v72 = _make_video(tmp_path / "video_72s.mp4", duration=72.0, with_audio=False, size="160x90")
    j72 = orch.create_review_job(v72)
    orch.run_review_job(j72, provider=tr, enable_tts=False, enable_render=False)
    assert j72.status == ReviewJobStatus.COMPLETED
    assert j72.duration >= 71.0
    assert j72.review_script is not None and len(j72.review_script.scenes) >= 3


def test_05_06_07_11_embedded_explicit_isolation_and_unicode_path(tmp_path: Path) -> None:
    ae = AudioEngine()
    orch = StandaloneReviewOrchestrator(review_pipeline=ReviewPipeline(ae), audio_engine=ae)
    tr = _mock_tr()

    # TEST 05: Video có phụ đề nhúng (MKV)
    srt_file = tmp_path / "sub.srt"
    srt_file.write_text("1\n00:00:00,200 --> 00:00:02,000\nXin chào từ phụ đề nhúng\n", encoding="utf-8")
    mkv = _make_mkv_with_embedded_sub(tmp_path / "with_embedded.mkv", srt_file)
    j_emb = orch.create_review_job(mkv)
    orch.run_review_job(j_emb, provider=tr)
    assert j_emb.status == ReviewJobStatus.COMPLETED
    assert len(j_emb.source_subtitles) == 1
    assert "phụ đề nhúng" in j_emb.source_subtitles[0].source_text

    # TEST 06: File SRT chỉ định riêng cho video hiện tại
    v_exp = _make_video(tmp_path / "explicit.mp4", duration=3.0)
    j_exp = orch.create_review_job(v_exp, explicit_srt_path=srt_file)
    orch.run_review_job(j_exp, provider=tr, enable_tts=True, tts_provider=_mock_tts(), tts_voice_id="mock_vi_female_1")
    assert j_exp.status == ReviewJobStatus.COMPLETED
    assert len(j_exp.source_subtitles) == 1
    assert len(j_exp.tts_segments) >= 1

    # TEST 07: Cô lập hoàn toàn video A vs video B (job_id, fingerprint, temp_dir, script riêng)
    assert j_emb.job_id != j_exp.job_id
    assert j_emb.source_fingerprint != j_exp.source_fingerprint

    # TEST 11: Đường dẫn tiếng Việt có dấu, khoảng trắng & ký tự đặc biệt
    vn_dir = tmp_path / "Thư mục Phim Cổ Trang — Bản Đẹp"
    vn_dir.mkdir(parents=True, exist_ok=True)
    v_vn = _make_video(vn_dir / "Tập 01 (Full HD) - Review.mp4", duration=3.0, with_audio=False)
    out_vn = vn_dir / "Tập 01 - Đã Xuất.mp4"
    j_vn = orch.create_review_job(v_vn, output_path=out_vn)
    orch.run_review_job(j_vn, provider=tr, enable_render=True)
    assert j_vn.status == ReviewJobStatus.COMPLETED and out_vn.is_file()


def test_09_10_12_13_16_batch_corrupt_dedup_cancel_and_provider_error(tmp_path: Path) -> None:
    ae = AudioEngine()
    orch = StandaloneReviewOrchestrator(review_pipeline=ReviewPipeline(ae), audio_engine=ae)
    tr = _mock_tr()

    # TEST 09 & 10: Chạy lô 4 video trong đó 1 video bị hỏng -> 1 FAILED, 3 COMPLETED độc lập
    vids = [_make_video(tmp_path / f"ep_{i}.mp4", duration=2.5, with_audio=False) for i in range(3)]
    bad_vid = tmp_path / "corrupt.mp4"
    bad_vid.write_bytes(b"NOT_A_REAL_VIDEO_FILE")
    batch_results = orch.run_batch_reviews([vids[0], bad_vid, vids[1], vids[2]], provider=tr)
    assert len(batch_results) == 4
    assert batch_results[0].status == ReviewJobStatus.COMPLETED
    assert batch_results[1].status == ReviewJobStatus.FAILED and "hỏng" in batch_results[1].error.lower()
    assert batch_results[2].status == ReviewJobStatus.COMPLETED
    assert batch_results[3].status == ReviewJobStatus.COMPLETED

    # TEST 12: Chống tạo job trùng lặp cùng video
    fp = batch_results[0].source_fingerprint
    assert orch.try_acquire_video(fp) is True
    assert orch.try_acquire_video(fp) is False
    orch.release_video(fp)

    # TEST 13: Hủy tác vụ an toàn
    ctrl = TaskControl()
    ctrl.cancel()
    j_can = orch.create_review_job(vids[0])
    with pytest.raises(TaskCancelledError):
        orch.run_review_job(j_can, provider=tr, control=ctrl)
    assert j_can.status == ReviewJobStatus.CANCELLED

    # TEST 16: AI Provider lỗi -> báo đúng nguyên nhân lỗi, KHÔNG báo thiếu SRT!
    j_err = orch.create_review_job(vids[0])
    with pytest.raises(Exception) as exc_info:
        orch.run_review_job(j_err, provider=_FailingProvider())
    assert "chưa có phụ đề" not in str(exc_info.value).lower()
    assert j_err.status == ReviewJobStatus.FAILED
