from __future__ import annotations

# Bảng màu tập trung Premium Black & Red (70% đen than · 20% xám đậm · 10% đỏ điểm nhấn)
PALETTE = {
    "bg_main": "#09090B",
    "bg_sidebar": "#101012",
    "bg_panel": "#151517",
    "bg_card": "#1B1B1F",
    "bg_input": "#202024",
    "bg_hover": "#29292E",
    "border": "#303035",
    "red_primary": "#FF1744",
    "red_vivid": "#FF0033",
    "red_hover": "#FF405F",
    "red_active": "#D9002B",
    "text_primary": "#F5F5F5",
    "text_muted": "#A1A1AA",
    "text_disabled": "#686870",
}

DARK_QSS = """
QWidget {
    background-color: #09090B;
    color: #F5F5F5;
    font-family: "Inter", "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog, QMessageBox {
    background-color: #09090B;
}
QFrame#TopHeader {
    background-color: #101012;
    border-bottom: 1px solid #303035;
}
QFrame#Sidebar {
    background-color: #101012;
    border-right: 1px solid #303035;
}
QFrame#SidebarDivider {
    background-color: #303035;
    max-height: 1px;
    margin: 4px 8px;
}
QPushButton.HeaderPill {
    background-color: #1B1B1F;
    border: 1px solid #303035;
    border-top: 1px solid #3E3E46;
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 500;
    color: #E4E4E7;
}
QPushButton.HeaderPill:hover {
    background-color: #29292E;
    border-color: #FF1744;
    color: #FFFFFF;
}
QPushButton.HeaderPill:pressed {
    background-color: #151517;
    border-color: #D9002B;
}
QPushButton.RailBtn {
    text-align: center;
    padding: 6px 4px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: #A1A1AA;
    font-size: 11px;
    font-weight: 500;
}
QPushButton.RailBtn:hover {
    background-color: #202024;
    border: 1px solid #303035;
    color: #F5F5F5;
}
QPushButton.RailBtn[active="true"] {
    background-color: rgba(255, 23, 68, 0.12);
    border: 1px solid rgba(255, 23, 68, 0.35);
    border-left: 3px solid #FF1744;
    border-radius: 10px;
    color: #FFFFFF;
    font-weight: 600;
}
QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
    color: #FF1744;
    padding: 8px 4px 2px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #A1A1AA;
    padding-bottom: 8px;
}
QPushButton.SidebarBtn {
    text-align: left;
    padding: 9px 14px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: #A1A1AA;
    font-weight: 500;
}
QPushButton.SidebarBtn:hover {
    background-color: #202024;
    color: #F5F5F5;
}
QPushButton.SidebarBtn[active="true"] {
    background-color: rgba(255, 23, 68, 0.12);
    border: 1px solid rgba(255, 23, 68, 0.35);
    border-left: 3px solid #FF1744;
    color: #FFFFFF;
    font-weight: 600;
}

/* Nút phụ chuẩn Black & Red */
QPushButton {
    background-color: #1B1B1F;
    border: 1px solid #303035;
    border-top: 1px solid #3C3C44;
    border-radius: 8px;
    padding: 6px 12px;
    color: #F5F5F5;
    font-size: 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #29292E;
    border-color: #FF1744;
    color: #FFFFFF;
}
QPushButton:pressed {
    background-color: #151517;
    border-color: #D9002B;
    padding-top: 7px;
    padding-bottom: 5px;
}
QPushButton:checked {
    background-color: rgba(255, 23, 68, 0.16);
    border-color: #FF1744;
    color: #FFFFFF;
}
QPushButton:disabled {
    background-color: #151517;
    color: #686870;
    border-color: #242428;
}

/* Nút chính Gradient đỏ tươi (#FF0033 -> #FF4455) */
QPushButton[primary="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455);
    border: 1px solid #FF1744;
    border-top: 1px solid #FF6B7E;
    border-radius: 8px;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF1744, stop:1 #FF596B);
    border-color: #FF405F;
}
QPushButton[primary="true"]:pressed {
    background-color: #D9002B;
    border-color: #B80024;
}
QPushButton[success="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10B981, stop:1 #059669);
    border: 1px solid #34D399;
    border-top: 1px solid #6EE7B7;
    border-radius: 8px;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[success="true"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #34D399, stop:1 #10B981);
}
QPushButton[danger="true"] {
    background-color: rgba(217, 0, 43, 0.22);
    border: 1px solid #9F1239;
    color: #FECDD3;
}
QPushButton[danger="true"]:hover {
    background-color: #D9002B;
    border-color: #FF1744;
    color: #FFFFFF;
}

/* Ô nhập liệu & Dropdown nền đen than, Focus viền đỏ */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #202024;
    border: 1px solid #303035;
    border-radius: 8px;
    padding: 5px 8px;
    color: #F5F5F5;
    selection-background-color: rgba(255, 23, 68, 0.35);
    selection-color: #FFFFFF;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    background-color: #29292E;
    border-color: #42424A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {
    border-color: #FF1744;
    background-color: #202024;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}
QComboBox QAbstractItemView {
    background-color: #151517;
    border: 1px solid #303035;
    color: #F5F5F5;
    selection-background-color: rgba(255, 23, 68, 0.28);
    selection-color: #FFFFFF;
    outline: none;
}

/* Bảng Dịch thuật & Danh sách (2 sắc độ đen, hàng chọn đỏ trong suốt + viền trái đỏ) */
QTableWidget, QTableView {
    background-color: #121215;
    alternate-background-color: #17171B;
    gridline-color: #26262C;
    border: 1px solid #303035;
    border-radius: 8px;
    selection-background-color: rgba(255, 23, 68, 0.16);
    selection-color: #FFFFFF;
    outline: none;
}
QTableWidget::item {
    padding: 4px 6px;
}
QTableWidget::item:selected {
    background-color: rgba(255, 23, 68, 0.16);
    border-left: 2px solid #FF1744;
    color: #FFFFFF;
}
QTableWidget QLineEdit {
    border: 1.5px solid #FF1744;
    background-color: #202024;
    border-radius: 4px;
    padding: 2px 6px;
}
QHeaderView::section {
    background-color: #1B1B1F;
    color: #D4D4D8;
    padding: 7px 8px;
    border: none;
    border-right: 1px solid #2A2A30;
    border-bottom: 1px solid #303035;
    font-weight: 600;
    font-size: 12px;
}
QListWidget {
    background-color: #151517;
    border: 1px solid #303035;
    border-radius: 8px;
    outline: none;
}
QListWidget::item:selected {
    background-color: rgba(255, 23, 68, 0.14);
    border-left: 3px solid #FF1744;
    color: #FFFFFF;
}

/* Thẻ & Hộp nhóm */
QFrame.Card {
    background-color: #1B1B1F;
    border: 1px solid #303035;
    border-radius: 10px;
    padding: 10px;
}
QGroupBox {
    background-color: #151517;
    border: 1px solid #303035;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 12px;
    font-size: 13px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: #FF405F;
}

/* Slider, ProgressBar, Checkbox, Radio, Tab, Tooltip, Scrollbar đồng bộ Đỏ */
QSlider::groove:horizontal {
    height: 4px;
    background: #303035;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #FF1744;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #FF1744;
    border: 1.5px solid #F5F5F5;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}
QSlider::handle:horizontal:hover {
    background: #FF405F;
}
QProgressBar {
    background-color: #1B1B1F;
    border: 1px solid #303035;
    border-radius: 6px;
    text-align: center;
    color: #FFFFFF;
    font-weight: 600;
    height: 18px;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455);
    border-radius: 5px;
}
QCheckBox, QRadioButton {
    color: #F5F5F5;
    spacing: 6px;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 15px;
    height: 15px;
    border: 1.5px solid #4A4A54;
    background-color: #202024;
    border-radius: 4px;
}
QRadioButton::indicator {
    border-radius: 8px;
}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
    background-color: #FF1744;
    border-color: #FF1744;
}
QTabWidget::pane {
    border: 1px solid #303035;
    background-color: #151517;
    border-radius: 8px;
}
QTabBar::tab {
    background-color: #1B1B1F;
    color: #A1A1AA;
    padding: 7px 14px;
    border: 1px solid #303035;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #151517;
    color: #FFFFFF;
    border-top: 2px solid #FF1744;
    font-weight: 600;
}
QToolTip {
    background-color: #202024;
    color: #F5F5F5;
    border: 1px solid #383842;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #36363E;
    border-radius: 3px;
    min-height: 26px;
}
QScrollBar::handle:vertical:hover {
    background: #FF1744;
}
QScrollBar:horizontal {
    background: transparent;
    height: 6px;
    margin: 0 2px;
}
QScrollBar::handle:horizontal {
    background: #36363E;
    border-radius: 3px;
    min-width: 26px;
}
QScrollBar::handle:horizontal:hover {
    background: #FF1744;
}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {
    background: none;
    width: 0px;
    height: 0px;
}
QMenu {
    background-color: #151517;
    border: 1px solid #303035;
    border-radius: 8px;
    padding: 4px;
    color: #F5F5F5;
}
QMenu::item {
    padding: 6px 18px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: rgba(255, 23, 68, 0.20);
    color: #FFFFFF;
}
"""

LIGHT_QSS = """
QWidget {
    background-color: #F6F6F8;
    color: #18181B;
    font-family: "Inter", "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: #F6F6F8;
}
QFrame#TopHeader, QFrame#Sidebar {
    background-color: #FFFFFF;
    border-color: #E4E4E7;
}
QFrame#TopHeader {
    border-bottom: 1px solid #E4E4E7;
}
QFrame#Sidebar {
    border-right: 1px solid #E4E4E7;
}
QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
    color: #D9002B;
    padding: 8px 4px 2px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #71717A;
    padding-bottom: 8px;
}
QPushButton.RailBtn, QPushButton.SidebarBtn {
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: #52525B;
    font-weight: 500;
}
QPushButton.RailBtn:hover, QPushButton.SidebarBtn:hover {
    background-color: #F4F4F5;
    color: #18181B;
}
QPushButton.RailBtn[active="true"], QPushButton.SidebarBtn[active="true"] {
    background-color: rgba(255, 23, 68, 0.10);
    border: 1px solid rgba(255, 23, 68, 0.35);
    border-left: 3px solid #FF1744;
    color: #D9002B;
    font-weight: 600;
}
QFrame#SidebarDivider {
    background-color: #E4E4E7;
    max-height: 1px;
    margin: 4px 8px;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #D4D4D8;
    border-radius: 8px;
    padding: 6px 12px;
    color: #18181B;
}
QPushButton:hover {
    background-color: #F4F4F5;
    border-color: #FF1744;
}
QPushButton:disabled {
    background-color: #F4F4F5;
    color: #A1A1AA;
}
QPushButton[primary="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455);
    border: 1px solid #FF1744;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: #FF1744;
}
QPushButton[danger="true"] {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
    color: #B91C1C;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #D4D4D8;
    border-radius: 8px;
    padding: 5px 8px;
    color: #18181B;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #FF1744;
}
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #FAFAFA;
    gridline-color: #E4E4E7;
    border: 1px solid #D4D4D8;
    border-radius: 8px;
    selection-background-color: rgba(255, 23, 68, 0.14);
    selection-color: #18181B;
}
QHeaderView::section {
    background-color: #F4F4F5;
    color: #3F3F46;
    padding: 7px 8px;
    border: none;
    border-right: 1px solid #E4E4E7;
    border-bottom: 1px solid #E4E4E7;
    font-weight: 600;
}
QFrame.Card {
    background-color: #FFFFFF;
    border: 1px solid #E4E4E7;
    border-radius: 10px;
    padding: 10px;
}
QProgressBar {
    background-color: #E4E4E7;
    border: 1px solid #D4D4D8;
    border-radius: 6px;
    text-align: center;
    color: #18181B;
    height: 18px;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #FF4455);
    border-radius: 5px;
}
QGroupBox {
    border: 1px solid #E4E4E7;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: #D9002B;
}
"""


def get_stylesheet(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
