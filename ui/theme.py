from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPalette, QPixmap, QRadialGradient
from PySide6.QtWidgets import QAbstractItemView, QWidget


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "#09090B").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (9, 9, 11)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def _blend_hex(base_hex: str, tint_hex: str, ratio: float) -> str:
    """Pha màu mượt giữa màu nền và màu chủ đạo theo tỷ lệ ratio (0..1)."""
    r1, g1, b1 = _hex_to_rgb(base_hex)
    r2, g2, b2 = _hex_to_rgb(tint_hex)
    t = max(0.0, min(1.0, float(ratio)))
    return _rgb_to_hex(
        round(r1 + (r2 - r1) * t),
        round(g1 + (g2 - g1) * t),
        round(b1 + (b2 - b1) * t),
    )


def derive_gradient_from_accent(accent_hex: str, base_hex: str = "#09090B") -> tuple[str, str, str]:
    """Tự động tính 3 điểm màu Gradient nền từ Accent Color cho mọi Theme hiện tại & tương lai."""
    start = _blend_hex(base_hex, accent_hex, 0.11)
    mid = _blend_hex(base_hex, accent_hex, 0.045)
    return (start, mid, base_hex)


@dataclass
class ThemeAppearanceConfig:
    """Cấu hình Hiệu ứng giao diện (Animated Aurora Mesh Gradient Background & Glassmorphism)."""

    style_mode: str = "gradient_dark"  # "solid_dark" | "gradient_dark" | "glass_dark"
    gradient_enabled: bool = True
    gradient_intensity: int = 80       # 0..100
    glow_intensity: int = 75           # 0..100 (8–18% ánh sáng đỏ dịu trên nền đen)
    panel_opacity: int = 88            # 80..100 (%)
    glass_enabled: bool = True
    bg_motion_enabled: bool = True
    reduced_motion: bool = False

    @classmethod
    def defaults(cls) -> "ThemeAppearanceConfig":
        return cls()

    @classmethod
    def from_config(cls, config: Any) -> "ThemeAppearanceConfig":
        if config is None:
            return cls.defaults()
        mode = str(config.get("ui_style_mode", "gradient_dark") or "gradient_dark")
        if mode not in {"solid_dark", "gradient_dark", "glass_dark"}:
            mode = "gradient_dark"
        return cls(
            style_mode=mode,
            gradient_enabled=bool(config.get("ui_gradient_enabled", mode != "solid_dark")),
            gradient_intensity=max(0, min(100, int(config.get("ui_gradient_intensity", 80)))),
            glow_intensity=max(0, min(100, int(config.get("ui_glow_intensity", 75)))),
            panel_opacity=max(80, min(100, int(config.get("ui_panel_opacity", 88)))),
            glass_enabled=bool(config.get("ui_glass_enabled", mode != "solid_dark")),
            bg_motion_enabled=bool(config.get("ui_bg_motion_enabled", True)),
            reduced_motion=bool(config.get("ui_reduced_motion", False)),
        )

    def save_to_config(self, config: Any, save: bool = True) -> None:
        if config is None:
            return
        config.set("ui_style_mode", self.style_mode, save=False)
        config.set("ui_gradient_enabled", bool(self.gradient_enabled), save=False)
        config.set("ui_gradient_intensity", int(self.gradient_intensity), save=False)
        config.set("ui_glow_intensity", int(self.glow_intensity), save=False)
        config.set("ui_panel_opacity", int(self.panel_opacity), save=False)
        config.set("ui_glass_enabled", bool(self.glass_enabled), save=False)
        config.set("ui_bg_motion_enabled", bool(self.bg_motion_enabled), save=False)
        config.set("ui_reduced_motion", bool(self.reduced_motion), save=save)

    @property
    def is_gradient_active(self) -> bool:
        return self.style_mode != "solid_dark" and self.gradient_enabled

    @property
    def is_glass_active(self) -> bool:
        return self.style_mode == "glass_dark" or (self.style_mode != "solid_dark" and self.glass_enabled)

    @property
    def is_motion_active(self) -> bool:
        return self.is_gradient_active and self.bg_motion_enabled and (not self.reduced_motion)


@dataclass(frozen=True)
class ThemeTokens:
    """Bộ Design Tokens tập trung cho toàn bộ giao diện HVSub."""

    id: str
    name: str
    is_dark: bool
    swatch_hex: str

    bg_main: str
    bg_sidebar: str
    bg_panel: str
    bg_card: str
    bg_input: str
    bg_hover: str
    border: str

    accent: str
    accent_bright: str
    accent_hover: str
    accent_active: str
    grad_start: str
    grad_end: str
    accent_rgb: str  # "R, G, B" dùng cho rgba(...)

    text_primary: str
    text_muted: str
    text_disabled: str
    text_on_accent: str

    # Dynamic Gradient Background & Glassmorphism tokens (tự tính nếu để rỗng)
    bg_grad_start: str = ""
    bg_grad_mid: str = ""
    bg_grad_end: str = ""
    btn_grad_start: str = ""
    btn_grad_end: str = ""
    ambient_glow_alpha: float = 0.12
    border_highlight: str = ""

    def resolved_bg_stops(self) -> tuple[str, str, str]:
        if self.bg_grad_start and self.bg_grad_mid and self.bg_grad_end:
            return (self.bg_grad_start, self.bg_grad_mid, self.bg_grad_end)
        return derive_gradient_from_accent(self.accent, self.bg_main)

    def resolved_btn_grad(self) -> tuple[str, str]:
        return (self.btn_grad_start or self.grad_start, self.btn_grad_end or self.grad_end)

    def resolved_border_highlight(self) -> str:
        return self.border_highlight or f"rgba({self.accent_rgb}, 0.25)"


BLACK_RED_TOKENS = ThemeTokens(
    id="dark",
    name="Demo98 Premium Dark – Đen Trắng Đỏ",
    is_dark=True,
    swatch_hex="#FF003C",
    bg_main="#0D0E13",
    bg_sidebar="#111218",
    bg_panel="#111218",
    bg_card="#181A22",
    bg_input="#111218",
    bg_hover="#232630",
    border="#2C2F3A",
    accent="#FF003C",
    accent_bright="#FF365D",
    accent_hover="#FF365D",
    accent_active="#CC0030",
    grad_start="#FF003C",
    grad_end="#FF365D",
    accent_rgb="255, 0, 60",
    text_primary="#F5F6FA",
    text_muted="#A0A6B8",
    text_disabled="#6B7280",
    text_on_accent="#FFFFFF",
    bg_grad_start="#160B10",
    bg_grad_mid="#0F1016",
    bg_grad_end="#0D0E13",
    btn_grad_start="#FF003C",
    btn_grad_end="#CC0030",
    ambient_glow_alpha=0.11,
    border_highlight="rgba(255, 0, 60, 0.28)",
)

BLACK_ORANGE_TOKENS = ThemeTokens(
    id="black_orange",
    name="Black Orange – Đen Cam",
    is_dark=True,
    swatch_hex="#FF7900",
    bg_main="#09090B",
    bg_sidebar="#101114",
    bg_panel="#16171A",
    bg_card="#1C1D21",
    bg_input="#232429",
    bg_hover="#2B2C30",
    border="#34353A",
    accent="#FF8500",
    accent_bright="#FF9500",
    accent_hover="#FFAA33",
    accent_active="#E86500",
    grad_start="#FF9500",
    grad_end="#FF6500",
    accent_rgb="255, 133, 0",
    text_primary="#F5F5F5",
    text_muted="#A1A1AA",
    text_disabled="#686870",
    text_on_accent="#151515",
    bg_grad_start="#1C1008",
    bg_grad_mid="#120E0A",
    bg_grad_end="#09090B",
    btn_grad_start="#FF9500",
    btn_grad_end="#FF6500",
    ambient_glow_alpha=0.12,
    border_highlight="rgba(255, 121, 0, 0.25)",
)

PRO_DARK_TOKENS = ThemeTokens(
    id="pro_dark",
    name="Demo98 Pro Dark – Xanh Công Nghệ",
    is_dark=True,
    swatch_hex="#3478F6",
    bg_main="#0D1017",
    bg_sidebar="#111620",
    bg_panel="#171D29",
    bg_card="#1E2635",
    bg_input="#10151F",
    bg_hover="#253044",
    border="#2B3548",
    accent="#3478F6",
    accent_bright="#5290FF",
    accent_hover="#5290FF",
    accent_active="#2563EB",
    grad_start="#3478F6",
    grad_end="#22C7D9",
    accent_rgb="52, 120, 246",
    text_primary="#F3F5F9",
    text_muted="#A6B0C3",
    text_disabled="#768197",
    text_on_accent="#FFFFFF",
    bg_grad_start="#0F172A",
    bg_grad_mid="#0D1017",
    bg_grad_end="#0A0D14",
    btn_grad_start="#3478F6",
    btn_grad_end="#2563EB",
    ambient_glow_alpha=0.10,
    border_highlight="rgba(52, 120, 246, 0.30)",
)

LIGHT_TOKENS = ThemeTokens(
    id="light",
    name="Demo98 Pro Light – Sáng",
    is_dark=False,
    swatch_hex="#2563EB",
    bg_main="#F3F5F9",
    bg_sidebar="#FFFFFF",
    bg_panel="#FFFFFF",
    bg_card="#FFFFFF",
    bg_input="#FFFFFF",
    bg_hover="#EEF2F8",
    border="#E1E6EF",
    accent="#2563EB",
    accent_bright="#3B82F6",
    accent_hover="#1D4ED8",
    accent_active="#1E40AF",
    grad_start="#2563EB",
    grad_end="#3B82F6",
    accent_rgb="37, 99, 235",
    text_primary="#172033",
    text_muted="#596579",
    text_disabled="#94A3B8",
    text_on_accent="#FFFFFF",
)

THEME_PRESETS: dict[str, ThemeTokens] = {
    "pro_dark": PRO_DARK_TOKENS,
    "dark": BLACK_RED_TOKENS,
    "black_red": BLACK_RED_TOKENS,
    "black_orange": BLACK_ORANGE_TOKENS,
    "light": LIGHT_TOKENS,
}

# Tương thích ngược
PALETTE = {
    "bg_main": BLACK_RED_TOKENS.bg_main,
    "bg_sidebar": BLACK_RED_TOKENS.bg_sidebar,
    "bg_panel": BLACK_RED_TOKENS.bg_panel,
    "bg_card": BLACK_RED_TOKENS.bg_card,
    "bg_input": BLACK_RED_TOKENS.bg_input,
    "bg_hover": BLACK_RED_TOKENS.bg_hover,
    "border": BLACK_RED_TOKENS.border,
    "red_primary": BLACK_RED_TOKENS.accent,
    "text_primary": BLACK_RED_TOKENS.text_primary,
    "text_muted": BLACK_RED_TOKENS.text_muted,
}


def _rgba_from_hex(hex_color: str, alpha: float) -> str:
    r, g, b = _hex_to_rgb(hex_color)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.2f})"


def build_dark_stylesheet(
    t: ThemeTokens,
    appearance: ThemeAppearanceConfig | None = None,
) -> str:
    """Sinh QSS hoàn chỉnh cho mọi Dark Theme (Solid Dark / Gradient Dark / Glass Dark) từ Design Tokens."""
    ap = appearance or ThemeAppearanceConfig.defaults()
    btn_s, btn_e = t.resolved_btn_grad()
    b_hi = t.resolved_border_highlight()

    use_grad = ap.is_gradient_active
    use_glass = ap.is_glass_active
    p_alpha = max(0.80, min(1.0, ap.panel_opacity / 100.0))

    if use_glass:
        sidebar_bg = _rgba_from_hex(t.bg_sidebar, max(0.82, p_alpha - 0.05))
        header_bg = _rgba_from_hex(t.bg_sidebar, max(0.84, p_alpha - 0.03))
        panel_bg = _rgba_from_hex(t.bg_panel, max(0.84, p_alpha - 0.02))
        card_bg = _rgba_from_hex(t.bg_card, max(0.85, p_alpha))
        menu_bg = _rgba_from_hex(t.bg_panel, 0.94)
        panel_border = b_hi
        top_sheen = "rgba(255, 255, 255, 0.14)"
        card_radius = 12
    elif use_grad:
        sidebar_bg = _rgba_from_hex(t.bg_sidebar, max(0.88, p_alpha))
        header_bg = _rgba_from_hex(t.bg_sidebar, max(0.90, p_alpha))
        panel_bg = _rgba_from_hex(t.bg_panel, max(0.90, p_alpha))
        card_bg = _rgba_from_hex(t.bg_card, max(0.92, p_alpha))
        menu_bg = _rgba_from_hex(t.bg_panel, 0.96)
        panel_border = t.border
        top_sheen = "rgba(255, 255, 255, 0.09)"
        card_radius = 10
    else:
        sidebar_bg = t.bg_sidebar
        header_bg = t.bg_sidebar
        panel_bg = t.bg_panel
        card_bg = t.bg_card
        menu_bg = t.bg_panel
        panel_border = t.border
        top_sheen = "#40414A"
        card_radius = 10

    page_bg = "transparent" if use_grad else t.bg_main

    return f"""
QWidget {{
    background-color: transparent;
    color: {t.text_primary};
    font-family: "Inter", "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}}
QMainWindow, QDialog, QMessageBox, QInputDialog, QFileDialog {{
    background-color: {t.bg_main};
    color: {t.text_primary};
}}
QWidget#DynamicRoot, QStackedWidget, QStackedWidget > QWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: {page_bg};
}}
QLabel {{
    background-color: transparent;
}}
QFrame#TopHeader {{
    background-color: {header_bg};
    border-bottom: 1px solid {panel_border};
}}
QFrame#Sidebar {{
    background-color: {sidebar_bg};
    border-right: 1px solid {panel_border};
}}
QFrame#SidebarDivider {{
    background-color: {t.border};
    max-height: 1px;
    margin: 4px 8px;
}}
QFrame#CompactPanelRoot {{
    background-color: {panel_bg};
    border: 1px solid {panel_border};
    border-top: 1px solid {top_sheen};
    border-radius: {card_radius}px;
}}
QPushButton.HeaderPill {{
    background-color: {card_bg};
    border: 1px solid {panel_border};
    border-top: 1px solid {top_sheen};
    border-radius: 10px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 500;
    color: #E4E4E7;
}}
QPushButton.HeaderPill:hover {{
    background-color: {t.bg_hover};
    border-color: {t.accent};
    color: #FFFFFF;
}}
QPushButton.HeaderPill:pressed {{
    background-color: {t.bg_panel};
    border-color: {t.accent_active};
}}
QPushButton.RailBtn {{
    text-align: center;
    padding: 6px 8px;
    border: 1px solid transparent;
    border-radius: 12px;
    background-color: transparent;
    color: #A1A1AA;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton.RailBtn:hover {{
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.08);
    color: #FFFFFF;
}}
QPushButton.RailBtn[active="true"] {{
    background-color: rgba({t.accent_rgb}, 0.12);
    border: 1px solid rgba({t.accent_rgb}, 0.28);
    border-left: 3px solid {t.accent};
    border-radius: 12px;
    color: #FFFFFF;
    font-weight: 600;
}}
QLabel#AppTitle {{
    font-size: 19px;
    font-weight: 700;
    color: {t.accent};
    padding: 8px 4px 2px 4px;
}}
QLabel#AppSubtitle {{
    font-size: 11px;
    color: {t.text_muted};
    padding-bottom: 8px;
}}
QPushButton.SidebarBtn {{
    text-align: left;
    padding: 9px 14px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: {t.text_muted};
    font-weight: 500;
}}
QPushButton.SidebarBtn:hover {{
    background-color: rgba({t.accent_rgb}, 0.08);
    color: {t.text_primary};
}}
QPushButton.SidebarBtn[active="true"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba({t.accent_rgb}, 0.18), stop:1 rgba({t.accent_rgb}, 0.06));
    border: 1px solid rgba({t.accent_rgb}, 0.36);
    border-left: 3px solid {t.accent};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton {{
    background-color: {card_bg};
    border: 1px solid {panel_border};
    border-top: 1px solid {top_sheen};
    border-radius: 8px;
    padding: 6px 12px;
    color: {t.text_primary};
    font-size: 12px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {t.bg_hover};
    border-color: {t.accent};
    color: #FFFFFF;
}}
QPushButton:pressed {{
    background-color: {t.bg_panel};
    border-color: {t.accent_active};
    padding-top: 7px;
    padding-bottom: 5px;
}}
QPushButton:checked {{
    background-color: rgba({t.accent_rgb}, 0.18);
    border-color: {t.accent};
    color: #FFFFFF;
}}
QPushButton:disabled {{
    background-color: {t.bg_panel};
    color: {t.text_disabled};
    border-color: #24252A;
}}
QPushButton[primary="true"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {btn_s}, stop:1 {btn_e});
    border: 1px solid {t.accent};
    border-top: 1px solid {t.accent_hover};
    border-radius: 8px;
    color: {t.text_on_accent};
    font-weight: 700;
}}
QPushButton[primary="true"]:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.accent_hover}, stop:1 {btn_s});
    border-color: {t.accent_hover};
}}
QPushButton[primary="true"]:pressed {{
    background-color: {t.accent_active};
    border-color: {t.accent_active};
}}
QPushButton[success="true"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10B981, stop:1 #059669);
    border: 1px solid #34D399;
    border-top: 1px solid #6EE7B7;
    border-radius: 8px;
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton[success="true"]:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #34D399, stop:1 #10B981);
}}
QPushButton[danger="true"] {{
    background-color: rgba(217, 0, 43, 0.22);
    border: 1px solid #9F1239;
    color: #FECDD3;
}}
QPushButton[danger="true"]:hover {{
    background-color: #D9002B;
    border-color: #FF1744;
    color: #FFFFFF;
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {{
    background-color: {t.bg_input};
    border: 1px solid {t.border};
    border-radius: 8px;
    padding: 5px 8px;
    color: {t.text_primary};
    selection-background-color: rgba({t.accent_rgb}, 0.35);
    selection-color: #FFFFFF;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    background-color: {t.bg_hover};
    border-color: {b_hi};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1.5px solid {t.accent};
    background-color: {t.bg_input};
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background-color: {menu_bg};
    border: 1px solid {b_hi};
    color: {t.text_primary};
    selection-background-color: rgba({t.accent_rgb}, 0.25);
    selection-color: #FFFFFF;
    outline: none;
}}
QTableWidget, QTableView, QAbstractItemView {{
    background-color: #121214;
    alternate-background-color: #1C1C20;
    color: #EAEAEA;
    gridline-color: #303034;
    border: 1px solid #303034;
    border-radius: 8px;
    selection-background-color: #480019;
    selection-color: #FFFFFF;
    outline: none;
}}
QTableWidget::item, QTableView::item {{
    background-color: #161618;
    color: #EAEAEA;
    padding: 5px 8px;
}}
QTableWidget::item:alternate, QTableView::item:alternate {{
    background-color: #1C1C20;
}}
QTableWidget::item:hover, QTableView::item:hover {{
    background-color: #29292F;
    color: #FFFFFF;
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: #480019;
    border-left: 2px solid {t.accent};
    color: #FFFFFF;
}}
QTableCornerButton::section {{
    background-color: #202024;
    border: none;
    border-right: 1px solid #303034;
    border-bottom: 1px solid #303034;
}}
QTableWidget QLineEdit, QTableView QLineEdit {{
    border: 1.5px solid {t.accent};
    background-color: {t.bg_input};
    color: #FFFFFF;
    border-radius: 4px;
    padding: 2px 6px;
}}
QHeaderView {{
    background-color: #202024;
}}
QHeaderView::section {{
    background-color: #202024;
    color: #FFFFFF;
    padding: 8px 10px;
    border: none;
    border-right: 1px solid #303034;
    border-bottom: 1px solid #303034;
    font-weight: 600;
    font-size: 12px;
}}
QListWidget {{
    background-color: {panel_bg};
    border: 1px solid {panel_border};
    border-radius: {card_radius}px;
    outline: none;
}}
QListWidget::item:selected {{
    background-color: rgba({t.accent_rgb}, 0.16);
    border-left: 3px solid {t.accent};
    color: #FFFFFF;
}}
QFrame.Card {{
    background-color: {card_bg};
    border: 1px solid {panel_border};
    border-top: 1px solid {top_sheen};
    border-radius: {card_radius}px;
    padding: 10px;
}}
QGroupBox {{
    background-color: {panel_bg};
    border: 1px solid {panel_border};
    border-top: 1px solid {top_sheen};
    border-radius: {card_radius}px;
    margin-top: 12px;
    padding-top: 12px;
    font-size: 13px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: {t.accent_hover};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {t.border};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {btn_s}, stop:1 {btn_e});
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {t.accent};
    border: 1.5px solid #F5F5F5;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{
    background: {t.accent_hover};
}}
QProgressBar {{
    background-color: {card_bg};
    border: 1px solid {panel_border};
    border-radius: 6px;
    text-align: center;
    color: #FFFFFF;
    font-weight: 600;
    height: 18px;
}}
QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {btn_s}, stop:1 {btn_e});
    border-radius: 5px;
}}
QCheckBox, QRadioButton {{
    background-color: transparent;
    color: {t.text_primary};
    spacing: 6px;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border: 1.5px solid #4A4B55;
    background-color: {t.bg_input};
    border-radius: 4px;
}}
QRadioButton::indicator {{
    border-radius: 8px;
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: {t.accent};
    border-color: {t.accent};
}}
QTabWidget::pane {{
    border: 1px solid {panel_border};
    background-color: {panel_bg};
    border-radius: {card_radius}px;
}}
QTabWidget > QStackedWidget, QTabWidget > QStackedWidget > QWidget {{
    background-color: transparent;
}}
QTabBar::tab {{
    background-color: {card_bg};
    color: {t.text_muted};
    padding: 7px 14px;
    border: 1px solid {t.border};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 2px;
}}
QTabBar::tab:hover:!selected {{
    background-color: {t.bg_hover};
    color: #FFFFFF;
    border-color: {b_hi};
}}
QTabBar::tab:selected {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba({t.accent_rgb}, 0.22), stop:1 {panel_bg});
    color: #FFFFFF;
    border-color: {b_hi};
    border-top: 2px solid {t.accent};
    font-weight: 600;
}}
QToolTip {{
    background-color: {menu_bg};
    color: {t.text_primary};
    border: 1px solid {b_hi};
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 12px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: #383942;
    border-radius: 3px;
    min-height: 26px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t.accent};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 6px;
    margin: 0 2px;
}}
QScrollBar::handle:horizontal {{
    background: #383942;
    border-radius: 3px;
    min-width: 26px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {t.accent};
}}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none;
    width: 0px;
    height: 0px;
}}
QMenu {{
    background-color: {menu_bg};
    border: 1px solid {b_hi};
    border-top: 1px solid {top_sheen};
    border-radius: {card_radius}px;
    padding: 4px;
    color: {t.text_primary};
}}
QMenu::item {{
    padding: 6px 18px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: rgba({t.accent_rgb}, 0.22);
    color: #FFFFFF;
}}
"""


DARK_QSS = build_dark_stylesheet(BLACK_RED_TOKENS)
BLACK_ORANGE_QSS = build_dark_stylesheet(BLACK_ORANGE_TOKENS)

LIGHT_QSS = """
QWidget {
    background-color: #F6F6F8;
    color: #18181B;
    font-family: "Inter", "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog { background-color: #F6F6F8; }
QFrame#TopHeader { background-color: #FFFFFF; border-bottom: 1px solid #E4E4E7; }
QFrame#Sidebar { background-color: #FFFFFF; border-right: 1px solid #E4E4E7; }
QLabel#AppTitle { font-size: 19px; font-weight: 700; color: #D9002B; padding: 8px 4px 2px 4px; }
QLabel#AppSubtitle { font-size: 11px; color: #71717A; padding-bottom: 8px; }
QPushButton.RailBtn, QPushButton.SidebarBtn {
    border: 1px solid transparent; border-radius: 10px; background-color: transparent; color: #52525B; font-weight: 500;
}
QPushButton.RailBtn:hover, QPushButton.SidebarBtn:hover { background-color: #F4F4F5; color: #18181B; }
QPushButton.RailBtn[active="true"], QPushButton.SidebarBtn[active="true"] {
    background-color: rgba(255, 23, 68, 0.10); border: 1px solid rgba(255, 23, 68, 0.35);
    border-left: 3px solid #FF1744; color: #D9002B; font-weight: 600;
}
QFrame#SidebarDivider { background-color: #E4E4E7; max-height: 1px; margin: 4px 8px; }
QPushButton { background-color: #FFFFFF; border: 1px solid #D4D4D8; border-radius: 8px; padding: 6px 12px; color: #18181B; }
QPushButton:hover { background-color: #F4F4F5; border-color: #FF1744; }
QPushButton:disabled { background-color: #F4F4F5; color: #A1A1AA; }
QPushButton[primary="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF1744, stop:1 #D50032);
    border: 1px solid #FF1744; color: #FFFFFF; font-weight: 600;
}
QPushButton[danger="true"] { background-color: #FEE2E2; border-color: #FCA5A5; color: #B91C1C; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #FFFFFF; border: 1px solid #D4D4D8; border-radius: 8px; padding: 5px 8px; color: #18181B;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #FF1744; }
QTableWidget {
    background-color: #FFFFFF; alternate-background-color: #FAFAFA; gridline-color: #E4E4E7;
    border: 1px solid #D4D4D8; border-radius: 8px; selection-background-color: rgba(255, 23, 68, 0.14); selection-color: #18181B;
}
QHeaderView::section {
    background-color: #F4F4F5; color: #3F3F46; padding: 7px 8px; border: none;
    border-right: 1px solid #E4E4E7; border-bottom: 1px solid #E4E4E7; font-weight: 600;
}
QFrame.Card { background-color: #FFFFFF; border: 1px solid #E4E4E7; border-radius: 10px; padding: 10px; }
QProgressBar { background-color: #E4E4E7; border: 1px solid #D4D4D8; border-radius: 6px; text-align: center; color: #18181B; height: 18px; }
QProgressBar::chunk { background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF1744, stop:1 #D50032); border-radius: 5px; }
QGroupBox { border: 1px solid #E4E4E7; border-radius: 8px; margin-top: 12px; padding-top: 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 6px; color: #D9002B; }
"""


class DynamicGradientBackground(QWidget):
    """Nền Animated Aurora + Mesh Gradient hiện đại (Đen sâu #050505 · Đen than #101014 ·
    Đỏ rượu vang #38000D · Đỏ đậm #650018 · Đỏ thương hiệu #FF0033).

    Tối ưu hiệu năng cao:
    - Vẽ trên buffer Mesh 240×140 rồi phóng mượt lên khung nền -> <0.5% CPU, không dải màu.
    - Chu kỳ chuyển động mềm mại ~24 giây, cường độ ánh sáng 8–18% tập trung ở các góc/cạnh.
    - Tự tạm dừng khi thu nhỏ cửa sổ, khi render video nặng, hoặc khi bật Reduced Motion.
    - Không bao giờ phủ lên Video Preview hay nội dung video xuất ra.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DynamicRoot")
        self._tokens: ThemeTokens = BLACK_RED_TOKENS
        self._appearance: ThemeAppearanceConfig = ThemeAppearanceConfig.defaults()
        self._cache_pixmap: QPixmap | None = None
        self._cache_key: tuple[Any, ...] = ()
        self._phase: float = 0.0
        self._heavy_work_paused: bool = False

        self._motion_timer = QTimer(self)
        self._motion_timer.setInterval(80)  # ~12.5fps trên chu kỳ 24s -> siêu mượt & cực nhẹ CPU
        self._motion_timer.timeout.connect(self._tick_motion)

    def _should_animate(self) -> bool:
        return (
            self._tokens.is_dark
            and self._appearance.is_motion_active
            and (not self._heavy_work_paused)
            and self.isVisible()
            and not bool(self.windowState() & Qt.WindowState.WindowMinimized)
        )

    def _sync_timer(self) -> None:
        if self._should_animate():
            if not self._motion_timer.isActive():
                self._motion_timer.start()
        else:
            if self._motion_timer.isActive():
                self._motion_timer.stop()

    def set_heavy_work_paused(self, paused: bool) -> None:
        """Tạm dừng hiệu ứng nền khi đang render/xuất video nặng để ưu tiên 100% CPU/GPU."""
        self._heavy_work_paused = bool(paused)
        self._sync_timer()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self._sync_timer()

    def changeEvent(self, event) -> None:  # type: ignore[override]
        super().changeEvent(event)
        self._sync_timer()

    def apply_theme_state(self, tokens: ThemeTokens, appearance: ThemeAppearanceConfig) -> None:
        self._tokens = tokens
        self._appearance = appearance
        self._cache_pixmap = None
        self._cache_key = ()
        if not appearance.is_motion_active:
            self._phase = 0.0
        self._sync_timer()
        self.update()

    def _tick_motion(self) -> None:
        # 2*pi / 0.021 ≈ 300 ticks * 80ms = 24 giây/chu kỳ
        self._phase = (self._phase + 0.021) % (2.0 * math.pi)
        self._cache_pixmap = None
        self.update()

    def _render_cached_pixmap(self, w: int, h: int) -> QPixmap:
        t = self._tokens
        ap = self._appearance
        phase_bucket = round(self._phase, 2) if ap.is_motion_active else 0.0
        key = (
            t.id,
            ap.style_mode,
            ap.gradient_enabled,
            ap.gradient_intensity,
            ap.glow_intensity,
            phase_bucket,
        )
        if self._cache_pixmap is not None and self._cache_key == key:
            return self._cache_pixmap

        # Vẽ trên lưới Mesh độ phân giải tối ưu (240×140) để khử phân dải & giảm >95% tải CPU
        mw, mh = 240, 140
        pm = QPixmap(mw, mh)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if (not t.is_dark) or (not ap.is_gradient_active):
            p.fillRect(0, 0, mw, mh, QColor(t.bg_main))
            p.end()
            self._cache_pixmap = pm
            self._cache_key = key
            return pm

        # 1. Nền Đen sâu #050505 -> Đen than #101014
        g_scale = max(0.0, min(1.0, ap.gradient_intensity / 100.0))
        lin = QLinearGradient(0, 0, mw, mh)
        lin.setColorAt(0.0, QColor("#050505"))
        lin.setColorAt(0.50, QColor(_blend_hex("#050505", "#101014", g_scale)))
        lin.setColorAt(1.0, QColor("#050505"))
        p.fillRect(0, 0, mw, mh, lin)

        # 2. Aurora + Mesh Gradient lan tỏa mềm mại ở các góc/cạnh (cường độ 8–18%)
        glow_scale = max(0.0, min(1.0, ap.glow_intensity / 100.0))
        if glow_scale > 0.01:
            ar, ag, ab = _hex_to_rgb(t.accent)
            # Đỏ rượu vang (#38000D) · Đỏ đậm (#650018) · Đỏ thương hiệu (#FF0033) cho theme Đen Đỏ
            is_red = t.id == "dark"
            c_wine = QColor(56, 0, 13, int(255 * min(0.22, 0.18 * glow_scale))) if is_red else QColor(ar, ag, ab, int(255 * 0.14 * glow_scale))
            c_deep = QColor(101, 0, 24, int(255 * min(0.18, 0.15 * glow_scale))) if is_red else QColor(ar, ag, ab, int(255 * 0.12 * glow_scale))
            c_brand = QColor(ar, ag, ab, int(255 * min(0.16, 0.13 * glow_scale)))

            ph = self._phase if ap.is_motion_active else 0.0
            # Blob 1: Góc trên trái luân chuyển mềm mại
            c1 = QPointF(mw * (0.12 + 0.09 * math.sin(ph)), mh * (0.10 + 0.08 * math.cos(ph * 0.8)))
            r1 = QRadialGradient(c1, mw * 0.58)
            r1.setColorAt(0.0, c_brand)
            r1.setColorAt(0.45, c_deep)
            r1.setColorAt(1.0, QColor(ar, ag, ab, 0))
            p.fillRect(0, 0, mw, mh, r1)

            # Blob 2: Góc dưới phải đối xứng (Đỏ rượu vang #38000D)
            c2 = QPointF(mw * (0.88 + 0.08 * math.cos(ph * 0.9)), mh * (0.90 + 0.08 * math.sin(ph * 0.7)))
            r2 = QRadialGradient(c2, mw * 0.56)
            r2.setColorAt(0.0, c_deep)
            r2.setColorAt(0.50, c_wine)
            r2.setColorAt(1.0, QColor(ar, ag, ab, 0))
            p.fillRect(0, 0, mw, mh, r2)

            # Blob 3: Cạnh trên phải cực dịu tạo chiều sâu Aurora Mesh
            c3 = QPointF(mw * (0.84 + 0.07 * math.sin(ph * 1.1 + 1.4)), mh * (0.14 + 0.06 * math.cos(ph)))
            r3 = QRadialGradient(c3, mw * 0.42)
            r3.setColorAt(0.0, c_wine)
            r3.setColorAt(1.0, QColor(ar, ag, ab, 0))
            p.fillRect(0, 0, mw, mh, r3)

        # 3. Giữ khu vực trung tâm tối sâu (#080808) để nội dung & chữ luôn nổi bật, không mỏi mắt
        center_rad = QRadialGradient(QPointF(mw * 0.5, mh * 0.52), mw * 0.46)
        center_rad.setColorAt(0.0, QColor(8, 8, 8, 125))
        center_rad.setColorAt(1.0, QColor(8, 8, 8, 0))
        p.fillRect(0, 0, mw, mh, center_rad)

        p.end()
        self._cache_pixmap = pm
        self._cache_key = key
        return pm

    def paintEvent(self, event) -> None:  # type: ignore[override]
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        pm = self._render_cached_pixmap(w, h)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawPixmap(0, 0, w, h, pm)
        p.end()


class ThemeManager(QObject):
    """Bộ quản lý Theme tập trung dùng Design Tokens + Dynamic Gradient/Glassmorphism."""

    theme_changed = Signal(object)       # ThemeTokens
    appearance_changed = Signal(object)  # ThemeAppearanceConfig

    def __init__(self) -> None:
        super().__init__()
        self._current_id: str = "dark"
        self._appearance: ThemeAppearanceConfig = ThemeAppearanceConfig.defaults()
        self._custom_themes: dict[str, ThemeTokens] = {}

    def register_theme(self, tokens: ThemeTokens) -> None:
        """Đăng ký thêm Theme mới bất kỳ; tự động hưởng Dynamic Gradient từ Accent Color."""
        self._custom_themes[tokens.id.strip().lower()] = tokens

    def list_themes(self) -> list[ThemeTokens]:
        return [BLACK_RED_TOKENS, BLACK_ORANGE_TOKENS, LIGHT_TOKENS, *self._custom_themes.values()]

    def current_theme_id(self) -> str:
        return self._current_id

    def tokens(self) -> ThemeTokens:
        if self._current_id in self._custom_themes:
            return self._custom_themes[self._current_id]
        return THEME_PRESETS.get(self._current_id, BLACK_RED_TOKENS)

    def appearance(self) -> ThemeAppearanceConfig:
        return self._appearance

    def set_appearance(self, appearance: ThemeAppearanceConfig) -> ThemeAppearanceConfig:
        self._appearance = appearance
        self.appearance_changed.emit(appearance)
        return appearance

    def stylesheet_for(self, theme_id: str, appearance: ThemeAppearanceConfig | None = None) -> str:
        key = (theme_id or "dark").strip().lower()
        if key == "light":
            return LIGHT_QSS
        tok = self._custom_themes.get(key) or THEME_PRESETS.get(key, BLACK_RED_TOKENS)
        return build_dark_stylesheet(tok, appearance or self._appearance)

    def set_theme(self, theme_id: str) -> ThemeTokens:
        key = (theme_id or "dark").strip().lower()
        if key == "black_red":
            key = "dark"
        if key not in THEME_PRESETS and key not in self._custom_themes:
            key = "dark"
        self._current_id = key
        tok = self.tokens()
        self.theme_changed.emit(tok)
        return tok


_THEME_MANAGER: ThemeManager | None = None


def get_theme_manager() -> ThemeManager:
    global _THEME_MANAGER
    if _THEME_MANAGER is None:
        _THEME_MANAGER = ThemeManager()
    return _THEME_MANAGER


def get_stylesheet(theme: str, appearance: ThemeAppearanceConfig | None = None) -> str:
    return get_theme_manager().stylesheet_for(theme, appearance)


def build_app_palette(tokens: ThemeTokens) -> QPalette:
    """Tạo QPalette đầy đủ (đặc biệt Base/AlternateBase/Highlight) để Windows 11 không bao giờ rơi về nền trắng mặc định."""
    pal = QPalette()
    if tokens.is_dark:
        pal.setColor(QPalette.ColorRole.Window, QColor(tokens.bg_main))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#121214"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#1C1C20"))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#181818"))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#EAEAEA"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#181818"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#480019"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#A1A1AA"))
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#686870"))
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#686870"))
    else:
        pal.setColor(QPalette.ColorRole.Window, QColor("#F8F9FA"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#18181B"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#F4F4F5"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#18181B"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#18181B"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#FFE4E6"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#18181B"))
    return pal


def apply_dark_table_theme(table: QAbstractItemView, tokens: ThemeTokens | None = None) -> None:
    """Ép trực tiếp QPalette + viewport + QSS lên từng QTableWidget/QTableView để triệt tiêu 100% nền trắng trên Windows."""
    tok = tokens or get_theme_manager().tokens()
    if not tok.is_dark:
        table.setStyleSheet("")
        table.setPalette(build_app_palette(tok))
        if table.viewport() is not None:
            table.viewport().setPalette(build_app_palette(tok))
        return

    pal = build_app_palette(tok)
    pal.setColor(QPalette.ColorRole.Window, QColor("#121214"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#121214"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#1C1C20"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#EAEAEA"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#480019"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))

    table.setPalette(pal)
    table.setAutoFillBackground(True)
    vp = table.viewport()
    if vp is not None:
        vp.setPalette(pal)
        vp.setAutoFillBackground(True)

    table.setStyleSheet(
        "QTableWidget, QTableView, QAbstractItemView {"
        "  background-color: #121214; alternate-background-color: #1C1C20; color: #EAEAEA;"
        "  gridline-color: #303034; border: 1px solid #303034; border-radius: 8px;"
        "  selection-background-color: #480019; selection-color: #FFFFFF; outline: none;"
        "}"
        "QTableWidget::item, QTableView::item { background-color: #161618; color: #EAEAEA; padding: 6px 8px; }"
        "QTableWidget::item:alternate, QTableView::item:alternate { background-color: #1C1C20; }"
        "QTableWidget::item:hover, QTableView::item:hover { background-color: #29292F; color: #FFFFFF; }"
        "QTableWidget::item:selected, QTableView::item:selected { background-color: #480019; color: #FFFFFF; border-left: 2px solid #FF0033; }"
        "QHeaderView { background-color: #202024; }"
        "QHeaderView::section { background-color: #202024; color: #FFFFFF; padding: 8px 10px; border: none; border-right: 1px solid #303034; border-bottom: 1px solid #303034; font-weight: 600; font-size: 12px; }"
        "QTableCornerButton::section { background-color: #202024; border: none; border-right: 1px solid #303034; border-bottom: 1px solid #303034; }"
        "QScrollBar:vertical { background: #121214; width: 8px; margin: 2px; }"
        "QScrollBar::handle:vertical { background: #45454D; border-radius: 4px; min-height: 28px; }"
        "QScrollBar::handle:vertical:hover { background: #FF0033; }"
        "QScrollBar:horizontal { background: #121214; height: 8px; margin: 2px; }"
        "QScrollBar::handle:horizontal { background: #45454D; border-radius: 4px; min-width: 28px; }"
        "QScrollBar::handle:horizontal:hover { background: #FF0033; }"
        "QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; width: 0px; height: 0px; }"
    )
