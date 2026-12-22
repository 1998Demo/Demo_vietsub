from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView
from ui.widgets.video_player import VideoTimelinePlayer


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_video_timeline_80_20_clamp_and_double_click_reset(qapp):
    player = VideoTimelinePlayer()
    player.resize(1200, 700)
    player.show()
    qapp.processEvents()

    # Mặc định Video 80% / Timeline 20% và Timeline >= 100px
    sizes = player.splitter.sizes()
    assert len(sizes) == 2
    ratio = sizes[0] / max(1, sum(sizes))
    assert 0.77 <= ratio <= 0.83
    assert sizes[1] >= VideoTimelinePlayer.MIN_TIMELINE_H

    # Kéo thử ra ngoài giới hạn -> tự kẹp trong 30%..90%
    player.set_video_ratio(0.10, emit_signal=True)
    assert player.video_ratio() == pytest.approx(0.30, abs=0.01)
    player.set_video_ratio(0.99, emit_signal=True)
    assert player.video_ratio() == pytest.approx(0.90, abs=0.01)
    assert player.splitter.sizes()[1] >= VideoTimelinePlayer.MIN_TIMELINE_H

    # Double-click thanh phân cách -> khôi phục 80/20
    player.splitter.handle_double_clicked.emit()
    assert player.video_ratio() == pytest.approx(0.80, abs=0.01)

    # Kiểm tra con trỏ chuẩn ns-resize / nwse-resize
    v_handle = player.splitter.handle(1)
    assert v_handle is not None and v_handle.cursor().shape() == Qt.CursorShape.SplitVCursor
    assert player.corner_handle.cursor().shape() == Qt.CursorShape.SizeFDiagCursor


def test_track_header_horizontal_resize_and_persistence(qapp, tmp_path: Path):
    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    noop = lambda *a, **kw: None

    view = ReviewView(
        registry=reg,
        on_generate_review=noop,
        on_send_to_tts=noop,
        on_export_script=noop,
        on_render_video=noop,
        config=cfg,
    )
    view.resize(1400, 820)
    view.show()
    qapp.processEvents()

    # Con trỏ ew-resize trên các thanh chia ngang
    assert view.main_h_splitter.handle(1).cursor().shape() == Qt.CursorShape.SplitHCursor
    assert view.video_player.tracks_widget.header_splitter.handle(1).cursor().shape() == Qt.CursorShape.SplitHCursor

    # Điều chỉnh tỷ lệ Video, chiều rộng cột Track và kéo góc đồng thời
    view.video_player.set_video_ratio(0.68, emit_signal=True)
    view.video_player.tracks_widget.set_header_width(210)
    view.video_player._on_corner_dragged(25, 30)

    # Kiểm tra đã lưu vào ConfigManager
    cfg2 = ConfigManager(root_dir=tmp_path)
    assert 0.65 <= float(cfg2.get("editor_video_ratio")) <= 0.85
    assert int(cfg2.get("editor_track_header_w")) == 210

    # Tạo lại ReviewView với cùng ConfigManager -> tự khôi phục đúng kích thước đã lưu
    view2 = ReviewView(
        registry=reg,
        on_generate_review=noop,
        on_send_to_tts=noop,
        on_export_script=noop,
        on_render_video=noop,
        config=cfg2,
    )
    assert view2.video_player.video_ratio() == pytest.approx(float(cfg2.get("editor_video_ratio")), abs=0.01)
    assert view2.video_player.tracks_widget.header_width() == 210
