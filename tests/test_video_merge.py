from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from core.config_manager import ConfigManager
from core.subprocess_utils import no_window_kwargs
from core.video_merger import (
    check_stream_copy_compatibility,
    merge_videos_ffmpeg,
    probe_video_clip,
)


def _make_sample_mp4(
    path: Path,
    color: str,
    duration_sec: float = 1.2,
    size: str = "320x180",
    fps: int = 24,
    with_audio: bool = True,
    audio_codec: str = "aac",
    audio_rate: int = 48000,
    audio_channels: int = 2,
    timescale: int | None = None,
) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s={size}:r={fps}:d={duration_sec}",
    ]
    if with_audio:
        ch_layout = "stereo" if audio_channels == 2 else "mono"
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={audio_rate}:duration={duration_sec}"])
        cmd.extend([
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", audio_codec, "-ar", str(audio_rate), "-ac", str(audio_channels),
        ])
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if timescale is not None:
        cmd.extend(["-video_track_timescale", str(timescale)])
    cmd.append(str(path))
    proc = subprocess.run(cmd, capture_output=True, timeout=25, **no_window_kwargs())
    assert proc.returncode == 0, f"Không tạo được video mẫu: {proc.stderr.decode(errors='ignore')[-250:]}"


def test_1_same_specs_auto_uses_fast_copy(tmp_path: Path):
    """Ghép 2 video cùng thông số (cùng codec, FPS, timebase, audio) -> Auto dùng Fast Copy."""
    c1 = tmp_path / "same_01.mp4"
    c2 = tmp_path / "same_02.mp4"
    out = tmp_path / "out_same.mp4"
    _make_sample_mp4(c1, "0x181822", 1.2, fps=24, timescale=90000)
    _make_sample_mp4(c2, "0x450019", 1.5, fps=24, timescale=90000)

    i1, i2 = probe_video_clip(c1), probe_video_clip(c2)
    compat, _ = check_stream_copy_compatibility([i1, i2])
    assert compat is True

    res = merge_videos_ffmpeg([i1, i2], out, mode="auto")
    assert res.mode_used == "fast"
    assert res.verification.passed is True
    assert res.verification.has_audio is True
    assert abs(res.total_duration_sec - (i1.duration_sec + i2.duration_sec)) < 0.35


def test_2_mixed_fps_24_25_30_60_preserves_exact_speed_1x(tmp_path: Path):
    """Ghép 4 video 24fps + 25fps + 30fps + 60fps -> KHÔNG bị tua nhanh, giữ đúng tổng thời lượng 1.0x."""
    specs = [(24, 1.0), (25, 1.0), (30, 1.0), (60, 1.0)]
    clips = []
    for idx, (fps, dur) in enumerate(specs):
        p = tmp_path / f"fps_{fps}_{idx}.mp4"
        _make_sample_mp4(p, "0x1E293B", dur, fps=fps)
        clips.append(probe_video_clip(p))

    expected_total = sum(c.duration_sec for c in clips)
    out = tmp_path / "out_mixed_fps.mp4"
    res = merge_videos_ffmpeg(clips, out, mode="auto")
    assert res.mode_used == "safe"
    assert res.verification.passed is True
    assert res.verification.has_audio is True
    # Không được tua nhanh hay kéo dài bất thường (sai số < 0.35s trên 4.0s)
    assert abs(res.total_duration_sec - expected_total) < 0.35


def test_3_mixed_resolution_and_audio_codecs_safe_merge(tmp_path: Path):
    """Ghép video khác độ phân giải + khác codec/sample rate/kênh âm thanh (AAC 44.1k mono + MP3 48k stereo)."""
    c1 = tmp_path / "res_360.mp4"
    c2 = tmp_path / "res_240.mp4"
    _make_sample_mp4(c1, "0x111118", 1.1, size="640x360", fps=30, audio_codec="aac", audio_rate=44100, audio_channels=1)
    _make_sample_mp4(c2, "0x38000D", 1.3, size="320x240", fps=25, audio_codec="libmp3lame", audio_rate=48000, audio_channels=2)

    i1, i2 = probe_video_clip(c1), probe_video_clip(c2)
    out = tmp_path / "out_mixed_res_audio.mp4"
    res = merge_videos_ffmpeg([i1, i2], out, mode="safe")
    assert res.verification.passed is True
    assert res.verification.has_audio is True
    out_probe = probe_video_clip(out)
    assert out_probe.audio_codec == "aac"
    assert out_probe.audio_sample_rate == 48000
    assert out_probe.audio_channels == 2
    assert abs(res.total_duration_sec - (i1.duration_sec + i2.duration_sec)) < 0.35


def test_4_silent_clip_does_not_drop_audio_for_whole_video(tmp_path: Path):
    """Tập giữa KHÔNG có âm thanh xen giữa 2 tập có tiếng -> tự chèn im lặng, KHÔNG mất tiếng toàn video."""
    c1 = tmp_path / "has_audio_1.mp4"
    c2 = tmp_path / "no_audio_2.mp4"
    c3 = tmp_path / "has_audio_3.mp4"
    _make_sample_mp4(c1, "0x181822", 1.0, with_audio=True)
    _make_sample_mp4(c2, "0x2E0B16", 1.2, with_audio=False)
    _make_sample_mp4(c3, "0x141418", 1.0, with_audio=True)

    clips = [probe_video_clip(c1), probe_video_clip(c2), probe_video_clip(c3)]
    assert clips[0].has_audio is True
    assert clips[1].has_audio is False
    assert clips[2].has_audio is True

    out = tmp_path / "out_with_silent_middle.mp4"
    res = merge_videos_ffmpeg(clips, out, mode="safe")
    assert res.verification.passed is True
    assert res.verification.has_audio is True
    assert abs(res.total_duration_sec - sum(c.duration_sec for c in clips)) < 0.35


def test_5_fast_mode_rejects_incompatible_timebase_instead_of_corrupting(tmp_path: Path):
    """Chế độ Ghép Nhanh phải từ chối khi khác timebase (nguyên nhân chính gây tua nhanh/đứng hình)."""
    c1 = tmp_path / "tb_15360.mp4"
    c2 = tmp_path / "tb_90000.mp4"
    _make_sample_mp4(c1, "0x181822", 1.0, fps=30, timescale=15360)
    _make_sample_mp4(c2, "0x450019", 1.0, fps=30, timescale=90000)

    i1, i2 = probe_video_clip(c1), probe_video_clip(c2)
    compat, reason = check_stream_copy_compatibility([i1, i2])
    assert compat is False
    assert "Timebase" in reason

    with pytest.raises(RuntimeError, match="không tương thích"):
        merge_videos_ffmpeg([i1, i2], tmp_path / "should_fail.mp4", mode="fast")


def test_6_batch_10_clips_safe_merge_and_timeline_sync(tmp_path: Path):
    """Ghép lô 10 tập (> 8 tập) bằng nhánh chuẩn hóa từng tập + kiểm tra mốc Timeline cộng dồn chính xác."""
    clips = []
    for idx in range(10):
        p = tmp_path / f"batch_{idx + 1:02d}.mp4"
        _make_sample_mp4(p, "0x1A1A26" if idx % 2 == 0 else "0x38000D", 0.6, fps=24 if idx % 2 == 0 else 30, with_audio=(idx != 4))
        clips.append(probe_video_clip(p))

    out = tmp_path / "out_batch_10.mp4"
    res = merge_videos_ffmpeg(clips, out, mode="safe")
    assert res.verification.passed is True
    assert res.verification.has_audio is True
    assert res.clip_count == 10
    assert len(res.timeline_segments) == 10
    assert res.timeline_segments[0].start_sec == 0.0
    assert abs(res.total_duration_sec - sum(c.duration_sec for c in clips)) < 0.6


def test_7_video_merge_view_button_click_and_lifecycle(tmp_path: Path, monkeypatch):
    """Kiểm chứng bấm nút 'Bắt đầu ghép video' thật, animations & đóng mở lại module."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication, QFileDialog
    from ui.views.video_merge_view import VideoMergeView

    app = QApplication.instance() or QApplication([])
    c1 = tmp_path / "ep_02.mp4"
    c2 = tmp_path / "ep_01.mp4"
    out = tmp_path / "clicked_merged.mp4"
    _make_sample_mp4(c1, "0x1A1A26", 1.0, fps=24)
    _make_sample_mp4(c2, "0x450019", 1.1, fps=30)

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(out), "MP4 Video (*.mp4)"))

    view = VideoMergeView(config=ConfigManager())
    view.show()
    app.processEvents()
    try:
        assert view.cmb_mode.currentData() == "safe"  # Mặc định là Ghép An Toàn
        view.add_video_paths([c1, c2])
        view.sort_clips_naturally()
        assert [c.path.name for c in view._clips] == ["ep_01.mp4", "ep_02.mp4"]

        view.btn_start_merge.click()
        for _ in range(200):
            app.processEvents()
            if not view._busy and view._last_result is not None:
                break
            time.sleep(0.05)

        assert view._last_result is not None
        assert view._last_result.verification.passed is True
        assert out.exists() and out.stat().st_size > 1000
        assert view.completion_card.isVisible() is True

        view.hide()
        app.processEvents()
        assert view.anim_icon.is_animating() is False
        view.show()
        app.processEvents()
    finally:
        view.close()
        app.processEvents()
