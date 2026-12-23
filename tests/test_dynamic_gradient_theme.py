from __future__ import annotations

import os
from pathlib import Path

from core.config_manager import ConfigManager
from ui.theme import (
    BLACK_ORANGE_TOKENS,
    BLACK_RED_TOKENS,
    DynamicGradientBackground,
    ThemeAppearanceConfig,
    ThemeTokens,
    build_dark_stylesheet,
    derive_gradient_from_accent,
    get_theme_manager,
)


def test_theme_tokens_and_auto_accent_derivation():
    # Black Red exact Black-White-Red palette
    assert BLACK_RED_TOKENS.resolved_bg_stops() == ("#1A050A", "#101014", "#050505")
    assert BLACK_RED_TOKENS.accent == "#FF0033"
    assert BLACK_RED_TOKENS.resolved_btn_grad() == ("#FF0033", "#D90035")
    assert BLACK_RED_TOKENS.resolved_border_highlight() == "rgba(255, 0, 51, 0.28)"

    # Black Orange exact palette
    assert BLACK_ORANGE_TOKENS.resolved_bg_stops() == ("#1C1008", "#120E0A", "#09090B")
    assert BLACK_ORANGE_TOKENS.accent == "#FF8500"
    assert BLACK_ORANGE_TOKENS.resolved_btn_grad() == ("#FF9500", "#FF6500")
    assert BLACK_ORANGE_TOKENS.resolved_border_highlight() == "rgba(255, 121, 0, 0.25)"

    # Auto gradient derivation for any future theme
    s, m, e = derive_gradient_from_accent("#00E5FF", "#09090B")
    assert e == "#09090B"
    assert s != m and s != e

    custom = ThemeTokens(
        id="black_cyan",
        name="Black Cyan",
        is_dark=True,
        swatch_hex="#00E5FF",
        bg_main="#09090B",
        bg_sidebar="#101215",
        bg_panel="#15181C",
        bg_card="#1B1F24",
        bg_input="#20252B",
        bg_hover="#293038",
        border="#303842",
        accent="#00E5FF",
        accent_bright="#33ECFF",
        accent_hover="#66F0FF",
        accent_active="#00B8CC",
        grad_start="#00E5FF",
        grad_end="#0097A7",
        accent_rgb="0, 229, 255",
        text_primary="#F5F5F5",
        text_muted="#A1A1AA",
        text_disabled="#686870",
        text_on_accent="#101215",
    )
    assert custom.resolved_bg_stops() == (s, m, e)
    qss = build_dark_stylesheet(custom, ThemeAppearanceConfig(style_mode="glass_dark", glass_enabled=True))
    assert "rgba(0, 229, 255, 0.25)" in qss


def test_appearance_config_persistence(tmp_path: Path):
    cfg = ConfigManager(root_dir=tmp_path)
    ap_def = ThemeAppearanceConfig.from_config(cfg)
    assert ap_def.style_mode == "gradient_dark"
    assert ap_def.gradient_enabled is True
    assert ap_def.bg_motion_enabled is True
    assert ap_def.reduced_motion is False

    custom_ap = ThemeAppearanceConfig(
        style_mode="glass_dark",
        gradient_enabled=True,
        gradient_intensity=88,
        glow_intensity=72,
        panel_opacity=86,
        glass_enabled=True,
        bg_motion_enabled=False,
    )
    custom_ap.save_to_config(cfg, save=True)

    cfg2 = ConfigManager(root_dir=tmp_path)
    loaded = ThemeAppearanceConfig.from_config(cfg2)
    assert loaded == custom_ap


def test_dynamic_gradient_widget_caching_and_mainwindow_switching():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow

    app = QApplication.instance() or QApplication([])

    # Verify pixmap caching & zero timer when motion is disabled
    bg = DynamicGradientBackground()
    bg.resize(800, 500)
    ap_grad = ThemeAppearanceConfig(style_mode="gradient_dark", bg_motion_enabled=False)
    bg.apply_theme_state(BLACK_RED_TOKENS, ap_grad)
    assert bg._motion_timer.isActive() is False
    pm1 = bg._render_cached_pixmap(800, 500)
    pm2 = bg._render_cached_pixmap(800, 500)
    assert pm1 is pm2  # exact cached QPixmap reused

    # Motion timer activates when visible & enabled, auto-pauses when hidden/reduced_motion/heavy work
    bg.show()
    bg.apply_theme_state(BLACK_ORANGE_TOKENS, ThemeAppearanceConfig(style_mode="glass_dark", bg_motion_enabled=True))
    assert bg._motion_timer.isActive() is True
    bg.set_heavy_work_paused(True)
    assert bg._motion_timer.isActive() is False
    bg.set_heavy_work_paused(False)
    assert bg._motion_timer.isActive() is True
    bg.apply_theme_state(BLACK_ORANGE_TOKENS, ThemeAppearanceConfig(style_mode="glass_dark", bg_motion_enabled=True, reduced_motion=True))
    assert bg._motion_timer.isActive() is False
    bg.close()

    # Full MainWindow + SettingsView live switching
    win = HVSubMainWindow()
    try:
        assert isinstance(win._bg_root, DynamicGradientBackground)
        for theme_id in ("dark", "black_orange", "light", "dark"):
            win.apply_theme(theme_id)
        for mode in ("solid_dark", "gradient_dark", "glass_dark", "gradient_dark"):
            idx = win.settings_view.style_mode_combo.findData(mode)
            assert idx >= 0
            win.settings_view.style_mode_combo.setCurrentIndex(idx)
            app.processEvents()
        assert get_theme_manager().appearance().style_mode == "gradient_dark"
    finally:
        win.close()
        app.processEvents()
