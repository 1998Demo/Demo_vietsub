from __future__ import annotations

DARK_QSS = """
QWidget {
    background-color: #13111c;
    color: #ece9f6;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: #13111c;
}
QFrame#TopHeader {
    background-color: #110e1a;
    border-bottom: 1px solid #261f38;
}
QFrame#Sidebar {
    background-color: #141020;
    border-right: 1px solid #261f38;
}
QPushButton.HeaderPill {
    background-color: #1c172b;
    border: 1px solid #302847;
    border-top: 1px solid #443963;
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 11px;
    color: #d8d0ec;
}
QPushButton.HeaderPill:hover {
    background-color: #28203d;
    border-color: #8b5cf6;
    color: #ffffff;
}
QPushButton.RailBtn {
    text-align: center;
    padding: 8px 4px;
    border: 1px solid transparent;
    border-radius: 12px;
    background-color: transparent;
    color: #b7aecf;
    font-size: 10px;
    font-weight: 500;
}
QPushButton.RailBtn:hover {
    background-color: rgba(168, 85, 247, 0.14);
    border: 1px solid rgba(168, 85, 247, 0.35);
    color: #ffffff;
}
QPushButton.RailBtn[active="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(244,63,94,0.24), stop:0.6 rgba(168,85,247,0.20), stop:1 rgba(99,102,241,0.14));
    border: 1px solid rgba(217, 70, 239, 0.55);
    border-left: 3px solid qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #f43f5e, stop:0.5 #d946ef, stop:1 #818cf8);
    color: #ffffff;
    font-weight: 600;
}
QPushButton[success="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #059669);
    border: 1px solid #34d399;
    border-top: 1px solid #6ee7b7;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[success="true"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #34d399, stop:1 #10b981);
}
QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
    color: #e879f9;
    padding: 8px 4px 2px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #9e93b8;
    padding-bottom: 8px;
}
QPushButton.SidebarBtn {
    text-align: left;
    padding: 10px 14px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: #c8c0da;
    font-weight: 500;
}
QPushButton.SidebarBtn:hover {
    background-color: #241e35;
    color: #ffffff;
}
QPushButton.SidebarBtn[active="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(244,63,94,0.22), stop:0.5 rgba(168,85,247,0.18), stop:1 rgba(99,102,241,0.10));
    border: 1px solid rgba(192, 38, 211, 0.45);
    border-left: 4px solid qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #f43f5e, stop:0.5 #c026d3, stop:1 #818cf8);
    color: #ffffff;
    font-weight: 600;
}
QFrame#SidebarDivider {
    background-color: #2b243d;
    max-height: 1px;
    margin: 4px 6px;
}
QPushButton {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #28223a, stop:1 #1e192d);
    border: 1px solid #352d4b;
    border-top: 1px solid #493f66;
    border-radius: 8px;
    padding: 6px 12px;
    color: #ece9f6;
}
QPushButton:hover {
    background-color: #2c2540;
    border-color: #5b4b82;
}
QPushButton:disabled {
    background-color: #191524;
    color: #665e7d;
    border-color: #262036;
}
QPushButton[primary="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #db2777, stop:1 #7c3aed);
    border: 1px solid #a855f7;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ec4899, stop:1 #8b5cf6);
}
QPushButton[danger="true"] {
    background-color: #581c2c;
    border-color: #9f1239;
    color: #fecdd3;
}
QPushButton[danger="true"]:hover {
    background-color: #881337;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #1c1829;
    border: 1px solid #352d4b;
    border-radius: 7px;
    padding: 5px 8px;
    color: #ece9f6;
}
QTableWidget {
    background-color: #171422;
    alternate-background-color: #1c1829;
    gridline-color: #2a233c;
    border: 1px solid #2e2642;
    border-radius: 8px;
    selection-background-color: rgba(168, 85, 247, 0.35);
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #14111e;
    color: #beb4d6;
    padding: 7px 6px;
    border: none;
    border-right: 1px solid #2a233c;
    border-bottom: 1px solid #2a233c;
    font-weight: 600;
}
QFrame.Card {
    background-color: #1b1728;
    border: 1px solid #302845;
    border-radius: 10px;
    padding: 10px;
}
QProgressBar {
    background-color: #1e192d;
    border: 1px solid #352d4b;
    border-radius: 6px;
    text-align: center;
    color: #ffffff;
    height: 18px;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f43f5e, stop:1 #8b5cf6);
    border-radius: 5px;
}
QGroupBox {
    border: 1px solid #302845;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #d8b4fe;
}
"""

LIGHT_QSS = """
QWidget {
    background-color: #f6f5fa;
    color: #1e1b2e;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: #f6f5fa;
}
QFrame#Sidebar {
    background-color: #ffffff;
    border-right: 1px solid #e2dff0;
}
QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
    color: #9333ea;
    padding: 8px 4px 2px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #6b6384;
    padding-bottom: 8px;
}
QPushButton.SidebarBtn {
    text-align: left;
    padding: 10px 14px;
    border: 1px solid transparent;
    border-radius: 10px;
    background-color: transparent;
    color: #3f3856;
    font-weight: 500;
}
QPushButton.SidebarBtn:hover {
    background-color: #f0ecf9;
    color: #1e1b2e;
}
QPushButton.SidebarBtn[active="true"] {
    background-color: #f3e8ff;
    border: 1px solid #d8b4fe;
    border-left: 4px solid #a855f7;
    color: #6b21a8;
    font-weight: 600;
}
QFrame#SidebarDivider {
    background-color: #e2dff0;
    max-height: 1px;
    margin: 4px 6px;
}
QPushButton {
    background-color: #ffffff;
    border: 1px solid #d6d0e6;
    border-radius: 8px;
    padding: 6px 12px;
    color: #1e1b2e;
}
QPushButton:hover {
    background-color: #f1edf9;
    border-color: #a855f7;
}
QPushButton:disabled {
    background-color: #f1f0f6;
    color: #9d96b0;
    border-color: #e4e1ef;
}
QPushButton[primary="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #db2777, stop:1 #7c3aed);
    border: 1px solid #9333ea;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ec4899, stop:1 #8b5cf6);
}
QPushButton[danger="true"] {
    background-color: #ffe4e6;
    border-color: #fda4af;
    color: #9f1239;
}
QPushButton[danger="true"]:hover {
    background-color: #fecdd3;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #d6d0e6;
    border-radius: 7px;
    padding: 5px 8px;
    color: #1e1b2e;
}
QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #faf9fd;
    gridline-color: #e6e2f2;
    border: 1px solid #d6d0e6;
    border-radius: 8px;
    selection-background-color: #ede9fe;
    selection-color: #1e1b2e;
}
QHeaderView::section {
    background-color: #f1eef9;
    color: #3f3856;
    padding: 7px 6px;
    border: none;
    border-right: 1px solid #e6e2f2;
    border-bottom: 1px solid #d6d0e6;
    font-weight: 600;
}
QFrame.Card {
    background-color: #ffffff;
    border: 1px solid #e2dff0;
    border-radius: 10px;
    padding: 10px;
}
QProgressBar {
    background-color: #e9e5f5;
    border: 1px solid #d6d0e6;
    border-radius: 6px;
    text-align: center;
    color: #1e1b2e;
    height: 18px;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f43f5e, stop:1 #8b5cf6);
    border-radius: 5px;
}
QGroupBox {
    border: 1px solid #d6d0e6;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #7c3aed;
}
"""


def get_stylesheet(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
