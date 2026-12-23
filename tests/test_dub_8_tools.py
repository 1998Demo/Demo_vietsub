from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.config_manager import ConfigManager
from core.dubbing import VoiceLibraryManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry
from ui.views.tts_view import TTSView
from ui.widgets.dub_tool_panels import ThumbnailStudioPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_tts_view() -> TTSView:
    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    view = TTSView(
        on_open_voice_by_id=lambda: None,
        on_preview_row=lambda _r: None,
        on_synthesize_all=lambda: None,
        on_speaker_edited=lambda _r, _s: None,
        registry=reg,
    )
    return view


def test_eight_toolbar_buttons_exact_order(qapp):
    view = _make_tts_view()
    expected = [
        ("thumbnail", "Thumbnail"),
        ("filter", "Bộ lọc"),
        ("subtitle", "Phụ đề"),
        ("text", "Text"),
        ("watermark", "Watermark"),
        ("overlay", "Lớp phủ"),
        ("coverSub", "Che Sub"),
        ("voiceRole", "Giọng_Vai"),
    ]
    assert list(view._top_tool_buttons.keys()) == [k for k, _ in expected]
    for key, label in expected:
        btn = view._top_tool_buttons[key]
        assert btn.text().strip() == label
        assert btn.isCheckable() is True
        assert not btn.icon().isNull()
    view.close()


def test_active_panel_state_machine_and_zero_flicker(qapp):
    view = _make_tts_view()
    view.show()
    qapp.processEvents()

    player_id = id(view.video_player)
    assert view.active_panel is None
    assert view.right_panel.isVisible() is False

    panel_keys = ["thumbnail", "filter", "subtitle", "text", "watermark", "overlay", "coverSub", "voiceRole"]

    # Switch across all 8 panels rapidly 3 full rounds (24 switches)
    for _ in range(3):
        for key in panel_keys:
            view.toggle_tool_panel(key)
            qapp.processEvents()
            assert view.active_panel == key
            assert view.right_panel.isVisible() is True
            assert view.right_tool_stack.currentIndex() == view._panel_indices[key]
            assert view._top_tool_buttons[key].isChecked() is True
            for other in panel_keys:
                if other != key:
                    assert view._top_tool_buttons[other].isChecked() is False

    # Clicking the active panel again closes it
    view.toggle_tool_panel("voiceRole")
    qapp.processEvents()
    assert view.active_panel is None
    assert view.right_panel.isVisible() is False

    # ESC closes active panel
    view.toggle_tool_panel("filter")
    qapp.processEvents()
    assert view.active_panel == "filter"
    view._on_esc_pressed()
    qapp.processEvents()
    assert view.active_panel is None
    assert view.right_panel.isVisible() is False

    # Video player instance was never recreated or destroyed
    assert id(view.video_player) == player_id
    view.close()


def test_thumbnail_panel_render_and_export(qapp, tmp_path: Path):
    panel = ThumbnailStudioPanel()
    panel.edt_title.setText("TẬP 10 · CÚ LẬT KÈO KHÔNG TƯỞNG")
    panel.edt_sub.setText("HVSub Studio · Review Phim")

    for ratio, expected_size in (("16:9", (1280, 720)), ("9:16", (720, 1280)), ("1:1", (1080, 1080))):
        panel.cmb_ratio.setCurrentText(ratio)
        pm = panel.render_thumbnail_pixmap()
        assert not pm.isNull()
        assert (pm.width(), pm.height()) == expected_size

    out_png = tmp_path / "thumb_test.png"
    pm = panel.render_thumbnail_pixmap()
    assert pm.save(str(out_png), "PNG") is True
    assert out_png.is_file() and out_png.stat().st_size > 1000
    panel.close()


def test_all_eight_panels_functional_controls(qapp):
    view = _make_tts_view()

    # 1) Filter panel: exact 15 sliders + live stack_changed signal does not crash
    assert len(view.color_filter_panel._rows) == 15
    view.color_filter_panel._rows["temperature"].setValue(25, emit_signal=True)
    assert view.color_filter_panel._stack.basic.temperature == 25.0

    # 2) Subtitle panel: toggle, bilingual, safe zone, karaoke effect
    view.subtitle_panel.chk_enabled.setChecked(True)
    view.subtitle_panel.chk_bilingual.setChecked(True)
    view.subtitle_panel.chk_safezone.setChecked(True)
    assert view.subtitle_panel.cmb_effect.count() >= 7
    view.subtitle_panel.reset_defaults()
    assert view.subtitle_panel.chk_bilingual.isChecked() is False

    # 3) Watermark panel: default OFF, add text watermark, 9-position grid
    from ui.widgets.dub_tool_panels import WatermarkItem

    assert view.watermark_panel.chk_enabled.isChecked() is False
    assert len(view.watermark_panel._pos_btns) == 9
    view.watermark_panel._items.append(WatermarkItem(id="wm_1", kind="text", source="@HVSub"))
    view.watermark_panel.chk_enabled.setChecked(True)
    view.watermark_panel._refresh_list(select_last=True)
    assert len(view.watermark_panel._items) == 1
    view.watermark_panel._set_pos("tl")
    assert view.watermark_panel._items[0].position_9 == "tl"
    view.watermark_panel.reset_defaults()
    assert view.watermark_panel.chk_enabled.isChecked() is False
    assert len(view.watermark_panel._items) == 0

    # 4) Overlay panel: 5 blend modes + 5 display modes
    assert view.overlay_panel.cmb_mode.count() == 5
    assert view.overlay_panel.cmb_blend.count() == 5

    # 5) SubMask panel: add default region & verify live canvas sync
    before = len(view.sub_mask_panel.regions())
    view.sub_mask_panel.add_region()
    assert len(view.sub_mask_panel.regions()) == before + 1

    # 6) TextStudio panel: mounted & has renderer
    assert view.text_studio_panel is not None

    # 7) VoiceRole panel: mounted
    assert view.voice_role_widget is not None

    view.close()
