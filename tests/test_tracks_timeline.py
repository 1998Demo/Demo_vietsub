from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.timeline_media import extract_timeline_media
from ui.widgets.tracks_timeline import TracksTimelineWidget


def test_tracks_timeline_combined_video_audio_split_detach_and_undo() -> None:
    app = QApplication.instance() or QApplication([])
    w = TracksTimelineWidget()
    # Mặc định gộp Video + Audio gốc thành V1 duy nhất (chưa tạo A1 riêng)
    assert [t.track_id for t in w.tracks] == ["T1", "V1"]
    assert 60 <= w.canvas.track_h <= 80

    w.load_video_clip("S01E009.mp4", 20_000)
    w.canvas.active_track_id = "V1"
    v1 = w._find_track("V1")
    assert v1 is not None and len(v1.clips) == 1
    assert v1.clips[0].has_embedded_audio is True

    # Tách clip tại mốc 8s -> cả Video & Audio cùng tách, source_in/out khớp tuyệt đối
    w.set_playhead_ms(8_000)
    assert w.split_selected_clip() is True
    assert len(v1.clips) == 2
    assert (v1.clips[0].start_ms, v1.clips[0].end_ms, v1.clips[0].source_out_ms) == (0, 8_000, 8_000)
    assert (v1.clips[1].start_ms, v1.clips[1].end_ms, v1.clips[1].source_in_ms) == (8_000, 20_000, 8_000)

    # Tách âm thanh -> mới tạo Audio Track độc lập A1
    assert w.detach_audio_from_selected_clip() is True
    a1 = w._find_track("A1")
    assert a1 is not None and len(a1.clips) == 1
    assert v1.clips[1].has_embedded_audio is False

    # Hoàn tác Tách âm thanh -> quay về Combined Track
    w.undo()
    assert w._find_track("A1") is None
    assert w._find_track("V1").clips[1].has_embedded_audio is True

    # Nhân đôi clip thứ 2
    assert w.duplicate_selected_clip() is True
    assert len(w._find_track("V1").clips) == 3

    # Tạo khoảng trống rồi bấm Khép trống (Ripple)
    v1 = w._find_track("V1")
    v1.clips[1].start_ms = 10_000
    v1.clips[1].end_ms = 22_000
    w.close_gaps_active_track()
    assert v1.clips[0].start_ms == 0
    assert v1.clips[1].start_ms == v1.clips[0].end_ms
    assert v1.clips[2].start_ms == v1.clips[1].end_ms

    # Gộp & Tách nhóm
    w.group_active_track_clips()
    assert all(c.group_id for c in v1.clips)
    w.ungroup_active_track_clips()
    assert all(c.group_id == "" for c in v1.clips)

    # Thêm track +V, +A, +T và Hoàn tác (Undo)
    w.add_track("V")
    assert any(t.track_id == "V2" for t in w.tracks)
    w.undo()
    assert not any(t.track_id == "V2" for t in w.tracks)
    w.redo()
    assert any(t.track_id == "V2" for t in w.tracks)

    # Xóa clip, tinh chỉnh chiều cao Track & Fit
    w.canvas.active_track_id = "V1"
    before = len(w._find_track("V1").clips)
    assert w.delete_selected_clip() is True
    assert len(w._find_track("V1").clips) == before - 1
    w.set_track_height(74)
    assert w.canvas.track_h == 74
    w.adjust_track_height(-100)
    assert w.canvas.track_h == 44
    w.fit_to_view()
    app.processEvents()


def test_real_filmstrip_thumbnails_and_cyan_waveform_render(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    engine = AudioEngine()
    ffmpeg = Path(engine._resolve_ffmpeg())

    # Tạo video thật 2 giây có hình động testsrc2 + sóng âm sine 440Hz
    mp4 = tmp_path / "sample_filmstrip.mp4"
    cmd = [
        str(ffmpeg),
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x180:rate=24:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False)
    assert res.returncode == 0 and mp4.exists()

    cache_dir = tmp_path / "cache"
    media = extract_timeline_media(mp4, cache_root=cache_dir, audio_engine=engine)
    assert len(media.thumbnails) >= 3
    assert len(media.waveform_peaks) >= 32
    assert max(media.waveform_peaks) > 0.4

    # Khung hình ở đầu và cuối phải khác nhau (không lặp 1 ảnh duy nhất)
    t_first = media.thumbnails[0][1]
    t_last = media.thumbnails[-1][1]
    assert t_first.pixelColor(50, 40) != t_last.pixelColor(50, 40) or bytes(t_first.constBits()[:2000]) != bytes(t_last.constBits()[:2000])

    # Nạp lần 2 đọc ngay từ disk cache
    media2 = extract_timeline_media(mp4, cache_root=cache_dir, audio_engine=engine)
    assert len(media2.thumbnails) == len(media.thumbnails)

    # Render Combined Track lên QPixmap và xác nhận có sóng âm màu xanh ngọc (#58B8D0 / #22D3EE) & Playhead trắng (#FFFFFF)
    w = TracksTimelineWidget()
    w.resize(900, 240)
    w.load_video_clip(mp4.name, media.duration_ms, video_path=mp4)
    w.canvas.media_by_path[str(mp4.resolve())] = media
    w.show()
    app.processEvents()

    pix = w.canvas.grab()
    img = pix.toImage()
    cyan_hits = 0
    white_ph_hits = 0
    for y in range(img.height()):
        for x in range(0, min(img.width(), 400), 2):
            c = img.pixelColor(x, y)
            if c.green() > 160 and c.blue() > 190 and c.red() < 120:
                cyan_hits += 1
            if c.red() > 235 and c.green() > 235 and c.blue() > 235:
                white_ph_hits += 1
    assert cyan_hits > 30, f"Thiếu sóng âm thanh / viền chọn màu xanh ngọc Cyan (cyan_hits={cyan_hits})"
    assert white_ph_hits > 10, f"Thiếu Playhead màu trắng #FFFFFF (white_ph_hits={white_ph_hits})"
