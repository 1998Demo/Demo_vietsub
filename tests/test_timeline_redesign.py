from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.timeline_controller import TimelineController
from ui.widgets.tracks_timeline import TimelineClip, TimelineTrack, TracksTimelineWidget


def test_timeline_controller_zoom_preserves_anchor_and_playhead() -> None:
    ctrl = TimelineController(project_duration_sec=120.0, viewport_width=900.0)
    ctrl.current_time_sec = 25.0
    ctrl.scroll_offset_x = 400.0

    # Cursor-anchored zoom: thời điểm tại anchor_x phải bất biến trước và sau khi zoom
    anchor_x = 320.0
    t_before = ctrl.x_to_time(anchor_x)
    ctrl.set_zoom_factor(2.5, anchor_viewport_x=anchor_x)
    t_after = ctrl.x_to_time(anchor_x)
    assert abs(t_before - t_after) < 0.05
    assert ctrl.current_time_sec == 25.0  # Không nhảy về 0

    # Fit toàn bộ dự án 120s vào viewport 900px (không trừ tên track 2 lần)
    ctrl.fit_to_viewport(viewport_width=900.0, horizontal_padding=28.0)
    assert ctrl.scroll_offset_x == 0.0
    fit_total_px = ctrl.project_duration_sec * ctrl.pixels_per_second
    assert fit_total_px <= 900.0

    # Thước thời gian tự động đổi khoảng chia theo zoom, không bao giờ chồng chữ
    for z in (0.25, 0.5, 1.0, 2.0, 5.0):
        ctrl.zoom_factor = z
        major, _minor = ctrl.compute_ruler_step(min_label_spacing_px=76.0)
        assert major * ctrl.pixels_per_second >= 76.0 or major == 600.0


def test_timeline_widget_synchronous_zoom_across_all_tracks() -> None:
    app = QApplication.instance() or QApplication([])
    w = TracksTimelineWidget()
    w.resize(1100, 260)
    w.load_video_clip("demo.mp4", 60_000)

    # Thêm track Audio A1 và Văn bản T1 cùng có clip 0..10s để kiểm tra zoom đồng bộ
    a1 = w.add_track("A")
    a1.clips.append(TimelineClip(clip_id="aud_1", label="Giọng lồng #1", start_ms=0, end_ms=10_000))
    t1 = w._find_track("T1")
    assert t1 is not None
    t1.clips.append(TimelineClip(clip_id="txt_1", label="Xin chào", start_ms=0, end_ms=10_000))

    w.set_playhead_ms(12_000)
    w.show()
    app.processEvents()

    # Kiểm tra các mức Zoom 50%, 100%, 200%, 400% -> tất cả track V1, A1, T1 co giãn tỷ lệ tuyệt đối
    widths: dict[int, tuple[int, int, int]] = {}
    for pct in (50, 100, 200, 400):
        w.set_zoom_percent(pct)
        app.processEvents()
        v_w = w.canvas._ms_to_x(10_000) - w.canvas._ms_to_x(0)
        a_w = int(round(w.controller.clip_width(10.0)))
        t_w = w.canvas._ms_to_x(t1.clips[0].end_ms) - w.canvas._ms_to_x(t1.clips[0].start_ms)
        assert v_w == t_w == a_w
        assert w.canvas.playhead_ms == 12_000  # Playhead không bị nhảy về 0 khi Zoom
        assert w.lbl_zoom_val.text() == f"{pct}%"
        widths[pct] = (v_w, a_w, t_w)

    assert widths[100][0] == widths[50][0] * 2
    assert widths[200][0] == widths[100][0] * 2
    assert widths[400][0] == widths[200][0] * 2


def test_timeline_preview_speed_volumes_and_format_apply() -> None:
    app = QApplication.instance() or QApplication([])
    w = TracksTimelineWidget()
    w.load_video_clip("demo.mp4", 45_000)
    orig_clip_dur = w._find_track("V1").clips[0].duration_ms

    # Tốc độ xem trước (Preview-only) -> KHÔNG thay đổi thời lượng clip video xuất
    speeds: list[float] = []
    w.preview_speed_changed.connect(speeds.append)
    w.speed_slider.setValue(150)
    assert w.lbl_speed_val.text() == "1.50x"
    assert speeds[-1] == 1.5
    assert w._find_track("V1").clips[0].duration_ms == orig_clip_dur

    # Âm lượng Giọng gốc & Giọng lồng (0..200%, mute toggle)
    orig_vols: list[int] = []
    dub_vols: list[int] = []
    w.orig_volume_changed.connect(orig_vols.append)
    w.dub_volume_changed.connect(dub_vols.append)

    w.orig_vol_slider.setValue(140)
    w.dub_vol_slider.setValue(165)
    assert w.lbl_orig_vol_val.text() == "140%"
    assert w.lbl_dub_vol_val.text() == "165%"
    assert orig_vols[-1] == 140 and dub_vols[-1] == 165

    w._toggle_orig_mute()
    assert w.orig_vol_slider.value() == 0
    w._toggle_orig_mute()
    assert w.orig_vol_slider.value() == 140

    # Cấu hình đầu ra + Áp dụng
    applied: list[dict] = []
    w.project_format_applied.connect(applied.append)
    w.cmb_aspect.setCurrentText("9:16")
    w.cmb_resolution.setCurrentText("1080p")
    w.cmb_fps.setCurrentText("60 FPS")
    w.btn_apply_format.click()
    assert len(applied) == 1
    assert applied[0]["aspect_ratio"] == "9:16"
    assert applied[0]["resolution"] == "1080p"
    assert applied[0]["fps"] == "60 FPS"
