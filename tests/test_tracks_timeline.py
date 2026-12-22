from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.widgets.tracks_timeline import TracksTimelineWidget


def test_tracks_timeline_split_duplicate_close_gaps_and_undo() -> None:
    app = QApplication.instance() or QApplication([])
    w = TracksTimelineWidget()
    assert [t.track_id for t in w.tracks] == ["T1", "V1", "A1"]

    w.load_video_clip("S01E009.mp4", 20_000)
    w.canvas.active_track_id = "V1"
    v1 = w._find_track("V1")
    assert v1 is not None and len(v1.clips) == 1

    # Tách clip tại mốc 8s
    w.set_playhead_ms(8_000)
    assert w.split_selected_clip() is True
    assert len(v1.clips) == 2
    assert (v1.clips[0].start_ms, v1.clips[0].end_ms) == (0, 8_000)
    assert (v1.clips[1].start_ms, v1.clips[1].end_ms) == (8_000, 20_000)

    # Nhân đôi clip thứ 2
    assert w.duplicate_selected_clip() is True
    assert len(v1.clips) == 3

    # Tạo khoảng trống rồi bấm Khép trống (Ripple)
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
    w.set_track_height(52)
    assert w.canvas.track_h == 52
    w.adjust_track_height(-100)
    assert w.canvas.track_h == 26
    w.fit_to_view()
    app.processEvents()
