from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal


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


BLACK_RED_TOKENS = ThemeTokens(
    id="dark",
    name="Black Red – Đen Đỏ",
    is_dark=True,
    swatch_hex="#FF1744",
    bg_main="#09090B",
    bg_sidebar="#101012",
    bg_panel="#151517",
    bg_card="#1B1B1F",
    bg_input="#202024",
    bg_hover="#29292E",
    border="#303035",
    accent="#FF1744",
    accent_bright="#FF0033",
    accent_hover="#FF405F",
    accent_active="#D9002B",
    grad_start="#FF0033",
    grad_end="#FF4455",
    accent_rgb="255, 23, 68",
    text_primary="#F5F5F5",
    text_muted="#A1A1AA",
    text_disabled="#686870",
    text_on_accent="#FFFFFF",
)

BLACK_ORANGE_TOKENS = ThemeTokens(
    id="black_orange",
    name="Black Orange – Đen Cam",
    is_dark=True,
    swatch_hex="#FF7900",
    bg_main="#090A0C",
    bg_sidebar="#101114",
    bg_panel="#16171A",
    bg_card="#1C1D21",
    bg_input="#232429",
    bg_hover="#2B2C30",
    border="#34353A",
    accent="#FF7900",
    accent_bright="#FF9500",
    accent_hover="#FFAA33",
    accent_active="#E86500",
    grad_start="#FF6500",
    grad_end="#FFAA00",
    accent_rgb="255, 121, 0",
    text_primary="#F5F5F5",
    text_muted="#A1A1AA",
    text_disabled="#686870",
    text_on_accent="#151515",
)

LIGHT_TOKENS = ThemeTokens(
    id="light",
    name="Light – Sáng",
    is_dark=False,
    swatch_hex="#E4E4E7",
    bg_main="#F6F6F8",
    bg_sidebar="#FFFFFF",
    bg_panel="#FFFFFF",
    bg_card="#FFFFFF",
    bg_input="#FFFFFF",
    bg_hover="#F4F4F5",
    border="#E4E4E7",
    accent="#FF1744",
    accent_bright="#FF0033",
    accent_hover="#FF405F",
    accent_active="#D9002B",
    grad_start="#FF0033",
    grad_end="#FF4455",
    accent_rgb="255, 23, 68",
    text_primary="#18181B",
    text_muted="#71717A",
    text_disabled="#A1A1AA",
    text_on_accent="#FFFFFF",
)

THEME_PRESETS: dict[str, ThemeTokens] = {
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


def build_dark_stylesheet(t: ThemeTokens) -> str:
    """Sinh QSS hoàn chỉnh cho mọi Dark Theme (Black Red / Black Orange) từ Design Tokens."""
    return f"""
QWidget {{
    background-color: {t.bg_main};
    color: {t.text_primary};
    font-family: "Inter", "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}}
QMainWindow, QDialog, QMessageBox {{
    background-color: {t.bg_main};
}}
QFrame#TopHeader {{
    background-color: {t.bg_sidebar};
    border-bottom: 1px solid {t.border};
}}
QFrame#Sidebar {{
    background-color: {t.bg_sidebar};
    border-right: 1px solid {t.border};
}}
QFrame#SidebarDivider {{
    background-color: {t.border};
    max-height: 1px;
    margin: 4px 8px;
}}
QPushButton.HeaderPill {{
    background-color: {t.bg_card};
    border: 1px solid {t.border};
    border-top: 1px solid #42434C;
    border-radius: 8px;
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
    padding: 6px 4px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: {t.text_muted};
    font-size: 11px;
    font-weight: 500;
}}
QPushButton.RailBtn:hover {{
    background-color: {t.bg_input};
    border: 1px solid {t.border};
    color: {t.text_primary};
}}
QPushButton.RailBtn[active="true"] {{
    background-color: rgba({t.accent_rgb}, 0.12);
    border: 1px solid rgba({t.accent_rgb}, 0.36);
    border-left: 3px solid {t.accent};
    border-radius: 10px;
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
    background-color: {t.bg_input};
    color: {t.text_primary};
}}
QPushButton.SidebarBtn[active="true"] {{
    background-color: rgba({t.accent_rgb}, 0.12);
    border: 1px solid rgba({t.accent_rgb}, 0.36);
    border-left: 3px solid {t.accent};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton {{
    background-color: {t.bg_card};
    border: 1px solid {t.border};
    border-top: 1px solid #40414A;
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
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.grad_start}, stop:1 {t.grad_end});
    border: 1px solid {t.accent};
    border-top: 1px solid {t.accent_hover};
    border-radius: 8px;
    color: {t.text_on_accent};
    font-weight: 700;
}}
QPushButton[primary="true"]:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.accent}, stop:1 {t.accent_hover});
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
    border-color: #46474F;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: {t.accent};
    background-color: {t.bg_input};
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background-color: {t.bg_panel};
    border: 1px solid {t.border};
    color: {t.text_primary};
    selection-background-color: rgba({t.accent_rgb}, 0.25);
    selection-color: #FFFFFF;
    outline: none;
}}
QTableWidget, QTableView {{
    background-color: #111215;
    alternate-background-color: {t.bg_panel};
    gridline-color: #26272D;
    border: 1px solid {t.border};
    border-radius: 8px;
    selection-background-color: rgba({t.accent_rgb}, 0.16);
    selection-color: #FFFFFF;
    outline: none;
}}
QTableWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:selected {{
    background-color: rgba({t.accent_rgb}, 0.16);
    border-left: 2px solid {t.accent};
    color: #FFFFFF;
}}
QTableWidget QLineEdit {{
    border: 1.5px solid {t.accent};
    background-color: {t.bg_input};
    border-radius: 4px;
    padding: 2px 6px;
}}
QHeaderView::section {{
    background-color: {t.bg_card};
    color: #D4D4D8;
    padding: 7px 8px;
    border: none;
    border-right: 1px solid #2A2B31;
    border-bottom: 1px solid {t.border};
    font-weight: 600;
    font-size: 12px;
}}
QListWidget {{
    background-color: {t.bg_panel};
    border: 1px solid {t.border};
    border-radius: 8px;
    outline: none;
}}
QListWidget::item:selected {{
    background-color: rgba({t.accent_rgb}, 0.14);
    border-left: 3px solid {t.accent};
    color: #FFFFFF;
}}
QFrame.Card {{
    background-color: {t.bg_card};
    border: 1px solid {t.border};
    border-radius: 10px;
    padding: 10px;
}}
QGroupBox {{
    background-color: {t.bg_panel};
    border: 1px solid {t.border};
    border-radius: 8px;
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
    background: {t.accent};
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
    background-color: {t.bg_card};
    border: 1px solid {t.border};
    border-radius: 6px;
    text-align: center;
    color: #FFFFFF;
    font-weight: 600;
    height: 18px;
}}
QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.grad_start}, stop:1 {t.grad_end});
    border-radius: 5px;
}}
QCheckBox, QRadioButton {{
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
    border: 1px solid {t.border};
    background-color: {t.bg_panel};
    border-radius: 8px;
}}
QTabBar::tab {{
    background-color: {t.bg_card};
    color: {t.text_muted};
    padding: 7px 14px;
    border: 1px solid {t.border};
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-right: 2px;
}}
QTabBar::tab:selected {{
    background-color: {t.bg_panel};
    color: #FFFFFF;
    border-top: 2px solid {t.accent};
    font-weight: 600;
}}
QToolTip {{
    background-color: {t.bg_input};
    color: {t.text_primary};
    border: 1px solid {t.border};
    border-radius: 6px;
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
    background-color: {t.bg_panel};
    border: 1px solid {t.border};
    border-radius: 8px;
    padding: 4px;
    color: {t.text_primary};
}}
QMenu::item {{
    padding: 6px 18px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background-color: rgba({t.accent_rgb}, 0.20);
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
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455);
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
QProgressBar::chunk { background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455); border-radius: 5px; }
QGroupBox { border: 1px solid #E4E4E7; border-radius: 8px; margin-top: 12px; padding-top: 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 6px; color: #D9002B; }
"""


class ThemeManager(QObject):
    """Bộ quản lý Theme tập trung dùng Design Tokens, phát tín hiệu cập nhật tức thì không nhấp nháy."""

    theme_changed = Signal(object)  # ThemeTokens

    def __init__(self) -> None:
        super().__init__()
        self._current_id: str = "dark"

    def list_themes(self) -> list[ThemeTokens]:
        return [BLACK_RED_TOKENS, BLACK_ORANGE_TOKENS, LIGHT_TOKENS]

    def current_theme_id(self) -> str:
        return self._current_id

    def tokens(self) -> ThemeTokens:
        return THEME_PRESETS.get(self._current_id, BLACK_RED_TOKENS)

    def stylesheet_for(self, theme_id: str) -> str:
        key = (theme_id or "dark").strip().lower()
        if key == "light":
            return LIGHT_QSS
        tok = THEME_PRESETS.get(key, BLACK_RED_TOKENS)
        return build_dark_stylesheet(tok)

    def set_theme(self, theme_id: str) -> ThemeTokens:
        key = (theme_id or "dark").strip().lower()
        if key == "black_red":
            key = "dark"
        if key not in THEME_PRESETS:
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


def get_stylesheet(theme: str) -> str:
    return get_theme_manager().stylesheet_for(theme)
