from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView
from ui.widgets.compact_ui import AccordionSection, CompactSliderRow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_compact_slider_double_click_reset_and_accordion_persistence(qapp):
    sl = CompactSliderRow("Sắc nét", 0, 100, default=0, show_plus=True)
    sl.setValue(38, emit_signal=True)
    assert sl.val_edit.text() == "+38"
    sl.slider.double_clicked.emit()
    assert sl.value() == 0 and sl.val_edit.text() == "0"

    sec = AccordionSection("test_persist_sec", "NHÓM THỬ", default_open=True)
    sec.set_open(False)
    sec2 = AccordionSection("test_persist_sec", "NHÓM THỬ", default_open=True)
    assert sec2.is_open() is False
    sec2.set_open(True)


def test_three_panels_switch_contextual_and_resolutions(qapp, tmp_path: Path):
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

    # Kiểm tra thích ứng trên 3 độ phân giải 1366x768, 1920x1080, 2560x1440
    for w, h in ((1366, 768), (1920, 1080), (2560, 1440)):
        view.resize(w, h)
        view.show()
        qapp.processEvents()

        # Chỉ mở 1 bảng bên phải tại 1 thời điểm & chiều rộng nằm gọn 300–450px
        view.btn_fx_filter.setChecked(True)
        view._toggle_color_filter_panel()
        qapp.processEvents()
        assert view.right_tool_stack.isVisible()
        assert view.right_tool_stack.currentWidget() is view.color_filter_panel
        assert 300 <= view.right_tool_stack.width() <= 450

        # Chuyển sang TEXT -> không mất dữ liệu Bộ lọc
        view.color_filter_panel._rows["sharpen"].setValue(38, emit_signal=True)
        view.btn_fx_text.setChecked(True)
        view._edit_overlay_text()
        qapp.processEvents()
        assert view.right_tool_stack.currentWidget() is view.text_studio_panel
        assert not view.btn_fx_filter.isChecked()
        assert view.color_filter_panel.stack().basic.sharpen == 38.0

        # Chuyển sang CHE SUB -> kiểm tra ẩn/hiện thông số động theo phương pháp
        view.btn_fx_chesub.setChecked(True)
        view._toggle_sub_mask_panel()
        qapp.processEvents()
        assert view.right_tool_stack.currentWidget() is view.sub_mask_panel
        idx_mos = view.sub_mask_panel.mode_combo.findData("mosaic")
        view.sub_mask_panel.mode_combo.setCurrentIndex(idx_mos)
        assert view.sub_mask_panel.row_mosaic.isHidden() is False
        assert view.sub_mask_panel.w_png.isHidden() is True
