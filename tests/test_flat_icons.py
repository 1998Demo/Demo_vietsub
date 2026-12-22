from __future__ import annotations

import os
from pathlib import Path

from ui.icons import ASSETS_ICONS_DIR, STATUS_COLORS, get_icon_manager
from ui.theme import BLACK_ORANGE_TOKENS, BLACK_RED_TOKENS


def test_flat_icon_manager_assets_and_required_icons():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    mgr = get_icon_manager()
    mgr.ensure_local_svg_assets()
    assert ASSETS_ICONS_DIR.is_dir()
    assert len(list(ASSETS_ICONS_DIR.glob("*.svg"))) >= 50

    required_icons = [
        # Main & Sidebar
        "house", "captions", "languages", "mic", "audio_waveform", "clapperboard",
        "sparkles", "headphones", "folder_open", "list_ordered", "package", "cable",
        "history", "refresh_cw", "settings", "palette", "download", "bell", "circle_help",
        # Video Editor Toolbar
        "play", "pause", "scissors", "copy", "trash_2", "undo_2", "redo_2",
        "sliders_horizontal", "type", "blend", "stamp", "layers", "volume_2", "volume_x",
        "zoom_in", "zoom_out", "maximize", "gauge",
        # Review Config Cards
        "frame", "audio_lines", "layers_3", "brain_circuit", "mic_vocal", "book_open",
        "podcast", "book_open_text", "film", "laugh", "landmark", "zap", "heart",
        "search", "ghost", "flame",
    ]
    for name in required_icons:
        assert mgr.has_icon(name), f"Missing required Flat 2D icon: {name}"
        pm1 = mgr.pixmap(name, color="#FF8500", size=24)
        pm2 = mgr.pixmap(name, color="#FF8500", size=24)
        assert not pm1.isNull()
        assert pm1 is pm2  # cached

    # Duotone card badge
    badge = mgr.duotone_badge_pixmap("frame", accent_hex="#FF8500", size=28, active=True)
    assert not badge.isNull()


def test_theme_accent_colors_and_status_palette():
    assert BLACK_ORANGE_TOKENS.accent == "#FF8500"
    assert BLACK_ORANGE_TOKENS.accent_hover == "#FFAA33"
    assert BLACK_ORANGE_TOKENS.accent_rgb == "255, 133, 0"

    assert BLACK_RED_TOKENS.accent == "#FF1744"
    assert BLACK_RED_TOKENS.accent_hover == "#FF4565"
    assert BLACK_RED_TOKENS.accent_rgb == "255, 23, 68"

    assert STATUS_COLORS["success"] == "#22C55E"
    assert STATUS_COLORS["warning"] == "#F59E0B"
    assert STATUS_COLORS["error"] == "#EF4444"
    assert STATUS_COLORS["info"] == "#38BDF8"
    assert STATUS_COLORS["disabled"] == "#63636D"


def test_expandable_sidebar_in_mainwindow():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow
    from ui.widgets.sidebar_nav import SIDEBAR_MENU_REGISTRY, strip_vi_accents

    assert len(SIDEBAR_MENU_REGISTRY) == 18
    assert strip_vi_accents("Lồng tiếng AI") == "long tieng ai"

    app = QApplication.instance() or QApplication([])
    win = HVSubMainWindow()
    try:
        sb = win._sidebar
        # Collapse & expand toggle
        was_collapsed = sb.is_collapsed()
        sb.toggle_collapsed()
        assert sb.is_collapsed() is (not was_collapsed)
        if sb.is_collapsed():
            assert sb.maximumWidth() == 64
        else:
            assert sb.minimumWidth() == 200 and sb.maximumWidth() == 300
        # Restore state
        sb.toggle_collapsed()
        assert sb.is_collapsed() is was_collapsed

        # Ensure unimplemented items are honestly disabled with badge
        assert sb._main_buttons["download_video"].isEnabled() is False
        assert sb._main_buttons["download_video"].badge_text == "Đang phát triển"

        # Quick search (Vietnamese without accents) finds submenu item "Che Sub"
        if sb.is_collapsed():
            sb.toggle_collapsed()
        sb.edt_search.setText("che sub")
        assert not sb._sub_containers["cut_merge"].isHidden()
        assert not sb._sub_buttons["cut_chesub"].isHidden()
        assert sb._main_buttons["translate_srt"].isHidden()
        sb._clear_search()

        # Navigation routing
        sb._trigger_item("ai_dubbing")
        assert win.stack.currentIndex() == 2
        sb._trigger_item("translate_srt")
        assert win.stack.currentIndex() == 1
        sb._trigger_item("resource_manager")
        assert win.stack.currentIndex() == 5
        sb._trigger_item("provider_connections")
        assert win.stack.currentIndex() == 4
        sb._trigger_item("general_settings")
        assert win.stack.currentIndex() == 6
    finally:
        win.close()
        app.processEvents()
