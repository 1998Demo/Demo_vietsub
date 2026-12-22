from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
import pytest

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def review_view(tmp_path: Path):
    app = _app()
    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    noop = lambda *a, **kw: None
    rv = ReviewView(
        registry=reg,
        on_generate_review=noop,
        on_send_to_tts=noop,
        on_export_script=noop,
        on_render_video=noop,
        config=cfg,
    )
    rv.resize(1440, 860)
    rv.show()
    app.processEvents()
    try:
        yield rv
    finally:
        rv.stop_playback()
        rv.close()
        rv.deleteLater()
        app.processEvents()


def test_open_close_each_panel_20_times(review_view: ReviewView) -> None:
    app = _app()
    rv = review_view

    cases = [
        ("filter", rv.btn_fx_filter, rv.color_filter_panel),
        ("text", rv.btn_fx_text, rv.text_studio_panel),
        ("coverSub", rv.btn_fx_chesub, rv.sub_mask_panel),
    ]
    for key, btn, widget in cases:
        for _ in range(20):
            btn.click()
            app.processEvents()
            assert rv.active_panel == key
            assert rv.right_tool_stack.isVisible()
            assert rv.right_tool_stack.currentWidget() is widget
            assert btn.isChecked()
            assert rv.right_tool_stack.width() >= 300

            btn.click()
            app.processEvents()
            assert rv.active_panel is None
            assert not rv.right_tool_stack.isVisible()
            assert not btn.isChecked()


def test_switch_3_panels_30_times_and_preserve_data(review_view: ReviewView) -> None:
    app = _app()
    rv = review_view

    # Thiết lập dữ liệu ở cả 3 panel trước khi chuyển qua lại 30 lần
    rv.btn_fx_filter.click()
    rv.color_filter_panel._rows["sharpen"].setValue(38, emit_signal=True)
    rv.color_filter_panel._rows["clarity"].setValue(27, emit_signal=True)

    rv.btn_fx_text.click()
    rv.text_studio_panel.text_edit.setPlainText("Tiếng Việt có dấu 100%")

    rv.btn_fx_chesub.click()
    rv.sub_mask_panel.sl_blur.setValue(65, emit_signal=True)

    order = [
        ("filter", rv.btn_fx_filter, rv.color_filter_panel),
        ("text", rv.btn_fx_text, rv.text_studio_panel),
        ("coverSub", rv.btn_fx_chesub, rv.sub_mask_panel),
    ]
    for i in range(30):
        key, btn, widget = order[i % 3]
        btn.click()
        app.processEvents()
        assert rv.active_panel == key
        assert rv.right_tool_stack.isVisible()
        assert rv.right_tool_stack.currentWidget() is widget
        assert rv.btn_fx_filter.isChecked() == (key == "filter")
        assert rv.btn_fx_text.isChecked() == (key == "text")
        assert rv.btn_fx_chesub.isChecked() == (key == "coverSub")

    # Dữ liệu ở cả 3 panel không bị mất sau 30 lần chuyển đổi
    assert rv.color_filter_panel.stack().basic.sharpen == 38.0
    assert rv.color_filter_panel.stack().basic.clarity == 27.0
    assert rv.text_studio_panel.selected_layer().text == "Tiếng Việt có dấu 100%"
    assert rv.sub_mask_panel.selected_region().blur_strength == 65.0


def test_all_fx_and_queue_restore_never_block_panel_open(review_view: ReviewView) -> None:
    """Hồi quy đúng lỗi gốc: bật 'Tất cả' hoặc nạp video có fx_filter=True không được làm nút Bộ lọc mất tác dụng."""
    app = _app()
    rv = review_view

    # Bật '⚡ Tất cả'
    rv.btn_all_fx.setChecked(True)
    app.processEvents()
    assert rv.active_panel is None

    # Nhấn Bộ lọc phải mở ngay ở lần nhấn đầu tiên
    rv.btn_fx_filter.click()
    app.processEvents()
    assert rv.active_panel == "filter"
    assert rv.right_tool_stack.isVisible()

    # Đóng bằng ESC
    rv._on_escape_pressed()
    app.processEvents()
    assert rv.active_panel is None
    assert not rv.right_tool_stack.isVisible()

    # Nhấn Che Sub phải mở ngay ở lần nhấn đầu tiên
    rv.btn_fx_chesub.click()
    app.processEvents()
    assert rv.active_panel == "coverSub"
    assert rv.right_tool_stack.isVisible()


def test_interactions_sliders_typing_resize_and_timeline_never_close_panel(review_view: ReviewView) -> None:
    app = _app()
    rv = review_view

    # 1. Bộ lọc: kéo slider liên tục 150 bước + mô phỏng cập nhật playhead + đổi kích thước cửa sổ
    rv.btn_fx_filter.click()
    app.processEvents()
    for step in range(150):
        val = (step % 201) - 100
        rv.color_filter_panel._rows["temperature"].setValue(val, emit_signal=True)
        rv._on_player_time_updated(step * 40, 30_000)
    app.processEvents()
    assert rv.active_panel == "filter"
    assert rv.right_tool_stack.isVisible()
    assert rv.color_filter_panel.stack().basic.temperature == 49.0

    # 2. Text: gõ tiếng Việt, kiểm tra giữ nguyên nội dung & không đóng panel
    rv.btn_fx_text.click()
    app.processEvents()
    rv.text_studio_panel.text_edit.setFocus()
    rv.text_studio_panel.text_edit.setPlainText("Review phim hành động cực cuốn")
    rv._on_player_time_updated(2500, 30_000)
    app.processEvents()
    assert rv.active_panel == "text"
    assert rv.right_tool_stack.isVisible()
    assert rv.text_studio_panel.selected_layer().text == "Review phim hành động cực cuốn"

    # 3. Che Sub: đổi dropdown phương pháp + đổi kích thước cửa sổ qua 3 độ phân giải
    rv.btn_fx_chesub.click()
    app.processEvents()
    rv.sub_mask_panel.mode_combo.setCurrentIndex(2)
    for w_px, h_px in ((1366, 768), (1920, 1080), (1440, 860)):
        rv.resize(w_px, h_px)
        app.processEvents()
        assert rv.active_panel == "coverSub"
        assert rv.right_tool_stack.isVisible()
        assert rv.right_tool_stack.width() >= 300

    # 4. Đóng bằng nút X của panel
    rv.sub_mask_panel.close_requested.emit()
    app.processEvents()
    assert rv.active_panel is None
    assert not rv.right_tool_stack.isVisible()
