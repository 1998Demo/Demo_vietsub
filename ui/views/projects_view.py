from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import Project
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager


class ProjectsView(QWidget):
    """Màn hình Tách phụ đề & Quản lý Dự án — áp trực tiếp Theme Đen-Trắng-Đỏ (không rơi về nền trắng/nút OS)."""

    def __init__(
        self,
        on_import_file: Callable[[Path], None],
        on_extract_video_srt: Callable[[], None],
        on_open_project: Callable[[int], None],
        on_delete_project: Callable[[int], None],
        on_export_subtitle: Callable[[Path], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_import_file = on_import_file
        self.on_extract_video_srt = on_extract_video_srt
        self.on_open_project = on_open_project
        self.on_delete_project = on_delete_project
        self.on_export_subtitle = on_export_subtitle
        self._projects: list[Project] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)

        hdr_card = QFrame()
        hdr_card.setProperty("class", "Card")
        hc_lay = QVBoxLayout(hdr_card)
        hc_lay.setContentsMargins(14, 12, 14, 12)
        hc_lay.setSpacing(8)

        self.lbl_title = QLabel("Tách phụ đề & Quản lý Dự án")
        self.lbl_title.setStyleSheet("color: #FFFFFF; font-size: 20px; font-weight: 700; background: transparent;")
        hc_lay.addWidget(self.lbl_title)

        self.lbl_desc = QLabel(
            "Nhập tệp phụ đề SRT, ASS, kịch bản TXT hoặc tải video để tách phụ đề AI. "
            "Mốc thời gian và thứ tự dòng luôn được bảo toàn."
        )
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("color: #A1A1AA; font-size: 13px; background: transparent;")
        hc_lay.addWidget(self.lbl_desc)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.btn_import = QPushButton("  Nhập SRT / ASS / TXT...")
        self.btn_import.setIcon(make_svg_icon("upload", "#FFFFFF", 18))
        self.btn_import.setIconSize(QSize(18, 18))
        self.btn_import.setFixedHeight(38)
        self.btn_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import.setStyleSheet(
            "QPushButton { background-color: #FF0033; border: 1px solid #FF2851; border-radius: 8px; "
            "color: #FFFFFF; font-weight: 700; font-size: 13px; padding: 0 14px; }"
            "QPushButton:hover { background-color: #FF2851; border-color: #FF4D6D; }"
            "QPushButton:pressed { background-color: #CC0029; }"
        )
        self.btn_import.clicked.connect(self._pick_import)

        self.btn_video_srt = QPushButton("  Tải video để tách SRT...")
        self.btn_video_srt.setIcon(make_svg_icon("film_play", "#FFFFFF", 18))
        self.btn_video_srt.setIconSize(QSize(18, 18))
        self.btn_video_srt.setFixedHeight(38)
        self.btn_video_srt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_video_srt.setStyleSheet(
            "QPushButton { background-color: #990020; border: 1px solid #CC0029; border-radius: 8px; "
            "color: #FFFFFF; font-weight: 700; font-size: 13px; padding: 0 14px; }"
            "QPushButton:hover { background-color: #CC0029; border-color: #FF0033; }"
            "QPushButton:pressed { background-color: #7A0019; }"
        )
        self.btn_video_srt.clicked.connect(self.on_extract_video_srt)

        sec_btn_qss = (
            "QPushButton { background-color: #1F1F24; border: 1px solid #34343A; border-radius: 8px; "
            "color: #FFFFFF; font-weight: 600; font-size: 13px; padding: 0 14px; }"
            "QPushButton:hover { background-color: #29292F; border-color: #FF0033; }"
            "QPushButton:pressed { background-color: #16161A; }"
            "QPushButton:disabled { background-color: #141418; color: #686870; border-color: #26262C; }"
        )

        self.btn_open = QPushButton("  Mở dự án chọn")
        self.btn_open.setIcon(make_svg_icon("folder_open", "#D4D4D8", 18))
        self.btn_open.setIconSize(QSize(18, 18))
        self.btn_open.setFixedHeight(38)
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.setStyleSheet(sec_btn_qss)
        self.btn_open.clicked.connect(self._open_selected)

        self.btn_export = QPushButton("  Xuất phụ đề đã dịch...")
        self.btn_export.setIcon(make_svg_icon("download", "#D4D4D8", 18))
        self.btn_export.setIconSize(QSize(18, 18))
        self.btn_export.setFixedHeight(38)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.setStyleSheet(sec_btn_qss)
        self.btn_export.clicked.connect(self._pick_export)

        self.btn_delete = QPushButton("  Xóa dự án")
        self.btn_delete.setIcon(make_svg_icon("trash_2", "#FF4D6D", 18))
        self.btn_delete.setIconSize(QSize(18, 18))
        self.btn_delete.setFixedHeight(38)
        self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete.setStyleSheet(
            "QPushButton { background-color: rgba(255, 0, 51, 0.08); border: 1px solid #FF0033; border-radius: 8px; "
            "color: #FECDD3; font-weight: 600; font-size: 13px; padding: 0 14px; }"
            "QPushButton:hover { background-color: #FF0033; border-color: #FF2851; color: #FFFFFF; }"
            "QPushButton:pressed { background-color: #CC0029; }"
        )
        self.btn_delete.clicked.connect(self._delete_selected)

        bar.addWidget(self.btn_import)
        bar.addWidget(self.btn_video_srt)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_export)
        bar.addStretch()
        bar.addWidget(self.btn_delete)
        hc_lay.addLayout(bar)
        layout.addWidget(hdr_card)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tên dự án", "Định dạng", "Tệp nguồn", "Cập nhật lần cuối"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setMouseTracking(True)
        self.table.doubleClicked.connect(self._open_selected)
        apply_dark_table_theme(self.table)
        layout.addWidget(self.table, 1)

        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)

    def _refresh_theme_icons(self, tokens) -> None:
        ico_col = "#D4D4D8" if tokens.is_dark else "#3F3F46"
        self.btn_open.setIcon(make_svg_icon("folder_open", ico_col, 18))
        self.btn_export.setIcon(make_svg_icon("download", ico_col, 18))
        apply_dark_table_theme(self.table, tokens)

    def set_projects(self, projects: list[Project]) -> None:
        self._projects = projects
        self.table.setRowCount(0)
        for p in projects:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(p.name))
            self.table.setItem(r, 1, QTableWidgetItem(p.source_format.upper()))
            self.table.setItem(r, 2, QTableWidgetItem(p.source_path))
            self.table.setItem(r, 3, QTableWidgetItem(p.updated_at[:19].replace("T", " ")))

    def _pick_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp phụ đề hoặc kịch bản",
            "",
            "Phụ đề & Kịch bản (*.srt *.ass *.txt)",
        )
        if path:
            self.on_import_file(Path(path))

    def _pick_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất phụ đề đã dịch",
            "output_vi.srt",
            "SRT (*.srt);;ASS (*.ass);;TXT kịch bản (*.txt)",
        )
        if path:
            self.on_export_subtitle(Path(path))

    def _selected_project(self) -> Project | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._projects):
            return self._projects[row]
        return None

    def _open_selected(self) -> None:
        p = self._selected_project()
        if p and p.id is not None:
            self.on_open_project(p.id)

    def _delete_selected(self) -> None:
        p = self._selected_project()
        if not p or p.id is None:
            return
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa dự án",
            f"Bạn có chắc muốn xóa dự án '{p.name}' khỏi danh sách cục bộ?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.on_delete_project(p.id)
