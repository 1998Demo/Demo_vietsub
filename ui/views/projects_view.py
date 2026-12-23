from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize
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
from ui.theme import get_theme_manager


class ProjectsView(QWidget):
    """Màn hình Tách phụ đề & Quản lý Dự án — đồng bộ 100% Theme Đen-Trắng-Đỏ."""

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
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        hdr_card = QFrame()
        hdr_card.setProperty("class", "Card")
        hc_lay = QVBoxLayout(hdr_card)
        hc_lay.setContentsMargins(12, 10, 12, 10)
        hc_lay.setSpacing(8)

        header = QLabel("<h2 style='margin:0;'>Tách phụ đề & Quản lý Dự án</h2>")
        hc_lay.addWidget(header)

        desc = QLabel(
            "<span style='color:#A1A1AA;'>Nhập tệp phụ đề <b>SRT</b>, <b>ASS</b>, kịch bản <b>TXT</b> hoặc tải video để tách phụ đề AI. "
            "Mốc thời gian và thứ tự dòng luôn được bảo toàn.</span>"
        )
        desc.setWordWrap(True)
        hc_lay.addWidget(desc)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        btn_import = QPushButton(" Nhập SRT / ASS / TXT...")
        btn_import.setIcon(make_svg_icon("upload", "#FFFFFF", 16))
        btn_import.setIconSize(QSize(16, 16))
        btn_import.setProperty("primary", True)
        btn_import.clicked.connect(self._pick_import)

        btn_video_srt = QPushButton(" Tải video để tách SRT...")
        btn_video_srt.setIcon(make_svg_icon("film_play", "#FFFFFF", 16))
        btn_video_srt.setIconSize(QSize(16, 16))
        btn_video_srt.setProperty("primary", True)
        btn_video_srt.clicked.connect(self.on_extract_video_srt)

        self.btn_open = QPushButton(" Mở dự án chọn")
        self.btn_open.setIcon(make_svg_icon("folder_open", "#D4D4D8", 16))
        self.btn_open.setIconSize(QSize(16, 16))
        self.btn_open.clicked.connect(self._open_selected)

        self.btn_export = QPushButton(" Xuất phụ đề đã dịch...")
        self.btn_export.setIcon(make_svg_icon("download", "#D4D4D8", 16))
        self.btn_export.setIconSize(QSize(16, 16))
        self.btn_export.clicked.connect(self._pick_export)

        btn_delete = QPushButton(" Xóa dự án")
        btn_delete.setIcon(make_svg_icon("trash_2", "#FECDD3", 16))
        btn_delete.setIconSize(QSize(16, 16))
        btn_delete.setProperty("danger", True)
        btn_delete.clicked.connect(self._delete_selected)

        bar.addWidget(btn_import)
        bar.addWidget(btn_video_srt)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_export)
        bar.addStretch()
        bar.addWidget(btn_delete)
        hc_lay.addLayout(bar)
        layout.addWidget(hdr_card)

        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tên dự án", "Định dạng", "Tệp nguồn", "Cập nhật lần cuối"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.doubleClicked.connect(self._open_selected)
        layout.addWidget(self.table, 1)

    def _refresh_theme_icons(self, tokens) -> None:
        ico_col = "#D4D4D8" if tokens.is_dark else "#3F3F46"
        self.btn_open.setIcon(make_svg_icon("folder_open", ico_col, 16))
        self.btn_export.setIcon(make_svg_icon("download", ico_col, 16))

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
