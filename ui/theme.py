from __future__ import annotations

DARK_QSS = """
QWidget {
    background-color: #16181d;
    color: #e6e9ef;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: #16181d;
}
QFrame#Sidebar {
    background-color: #111318;
    border-right: 1px solid #262a34;
}
QLabel#AppTitle {
    font-size: 18px;
    font-weight: 700;
    color: #7cc4ff;
    padding: 8px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #8f9bb3;
    padding-bottom: 8px;
}
QPushButton.SidebarBtn {
    text-align: left;
    padding: 10px 14px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
    color: #c5cedb;
    font-weight: 500;
}
QPushButton.SidebarBtn:hover {
    background-color: #1f2430;
    color: #ffffff;
}
QPushButton.SidebarBtn[active="true"] {
    background-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}
QPushButton {
    background-color: #232834;
    border: 1px solid #323949;
    border-radius: 6px;
    padding: 6px 12px;
    color: #e6e9ef;
}
QPushButton:hover {
    background-color: #2d3444;
    border-color: #4b556b;
}
QPushButton:disabled {
    background-color: #1c2029;
    color: #677085;
    border-color: #262b36;
}
QPushButton[primary="true"] {
    background-color: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: #1d4ed8;
}
QPushButton[danger="true"] {
    background-color: #7f1d1d;
    border-color: #991b1b;
    color: #fecaca;
}
QPushButton[danger="true"]:hover {
    background-color: #991b1b;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #1d212b;
    border: 1px solid #323949;
    border-radius: 6px;
    padding: 5px 8px;
    color: #e6e9ef;
}
QTableWidget {
    background-color: #1a1e26;
    alternate-background-color: #1f242e;
    gridline-color: #2a303d;
    border: 1px solid #2b3140;
    border-radius: 6px;
    selection-background-color: #1e3a8a;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #14171f;
    color: #b7c1d6;
    padding: 6px;
    border: none;
    border-right: 1px solid #2a303d;
    border-bottom: 1px solid #2a303d;
    font-weight: 600;
}
QFrame.Card {
    background-color: #1c2029;
    border: 1px solid #2d3444;
    border-radius: 10px;
    padding: 10px;
}
QProgressBar {
    background-color: #1f2430;
    border: 1px solid #2f3747;
    border-radius: 6px;
    text-align: center;
    color: #ffffff;
    height: 18px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 5px;
}
QGroupBox {
    border: 1px solid #2d3444;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #93c5fd;
}
"""

LIGHT_QSS = """
QWidget {
    background-color: #f5f7fb;
    color: #1e293b;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: #f5f7fb;
}
QFrame#Sidebar {
    background-color: #ffffff;
    border-right: 1px solid #dbe2ee;
}
QLabel#AppTitle {
    font-size: 18px;
    font-weight: 700;
    color: #1d4ed8;
    padding: 8px 4px;
}
QLabel#AppSubtitle {
    font-size: 11px;
    color: #64748b;
    padding-bottom: 8px;
}
QPushButton.SidebarBtn {
    text-align: left;
    padding: 10px 14px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
    color: #334155;
    font-weight: 500;
}
QPushButton.SidebarBtn:hover {
    background-color: #e8eef8;
    color: #0f172a;
}
QPushButton.SidebarBtn[active="true"] {
    background-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}
QPushButton {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    color: #1e293b;
}
QPushButton:hover {
    background-color: #eef2f8;
    border-color: #94a3b8;
}
QPushButton:disabled {
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}
QPushButton[primary="true"] {
    background-color: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[primary="true"]:hover {
    background-color: #1d4ed8;
}
QPushButton[danger="true"] {
    background-color: #fee2e2;
    border-color: #fca5a5;
    color: #991b1b;
}
QPushButton[danger="true"]:hover {
    background-color: #fecaca;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 8px;
    color: #0f172a;
}
QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f8fafc;
    gridline-color: #e2e8f0;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    selection-background-color: #dbeafe;
    selection-color: #0f172a;
}
QHeaderView::section {
    background-color: #f1f5f9;
    color: #334155;
    padding: 6px;
    border: none;
    border-right: 1px solid #e2e8f0;
    border-bottom: 1px solid #cbd5e1;
    font-weight: 600;
}
QFrame.Card {
    background-color: #ffffff;
    border: 1px solid #dbe2ee;
    border-radius: 10px;
    padding: 10px;
}
QProgressBar {
    background-color: #e2e8f0;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    text-align: center;
    color: #0f172a;
    height: 18px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 5px;
}
QGroupBox {
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #1d4ed8;
}
"""


def get_stylesheet(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
