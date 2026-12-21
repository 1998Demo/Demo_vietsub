from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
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


class ProjectsView(QWidget):
    """Màn hình Dự án: tạo/mở/xóa dự án, nhập SRT/ASS/TXT, xuất bản dịch."""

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
        header = QLabel("<h2>Quản lý Dự án</h2>")
        layout.addWidget(header)

        desc = QLabel(
            "Nhập tệp phụ đề <b>SRT</b>, <b>ASS</b> hoặc kịch bản <b>TXT</b> để bắt đầu dịch và lồng tiếng. "
            "Mốc thời gian và thứ tự dòng luôn được bảo toàn."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        bar = QHBoxLayout()
        btn_import = QPushButton(" Nhập SRT / ASS / TXT...")
        btn_import.setIcon(make_svg_icon("import", "#ffffff", 16))
        btn_import.setProperty("primary", True)
        btn_import.clicked.connect(self._pick_import)

        btn_video_srt = QPushButton(" Tải video để tách SRT...")
        btn_video_srt.setIcon(make_svg_icon("video_srt", "#ffffff", 16))
        btn_video_srt.setProperty("primary", True)
        btn_video_srt.clicked.connect(self.on_extract_video_srt)

        btn_open = QPushButton(" Mở dự án chọn")
        btn_open.setIcon(make_svg_icon("folder", "#c8c0da", 16))
        btn_open.clicked.connect(self._open_selected)

        btn_export = QPushButton(" Xuất phụ đề đã dịch...")
        btn_export.setIcon(make_svg_icon("export", "#c8c0da", 16))
        btn_export.clicked.connect(self._pick_export)

        btn_delete = QPushButton(" Xóa dự án")
        btn_delete.setIcon(make_svg_icon("trash", "#fecdd3", 16))
        btn_delete.setProperty("danger", True)
        btn_delete.clicked.connect(self._delete_selected)

        bar.addWidget(btn_import)
        bar.addWidget(btn_video_srt)
        bar.addWidget(btn_open)
        bar.addWidget(btn_export)
        bar.addStretch()
        bar.addWidget(btn_delete)
        layout.addLayout(bar)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tên dự án", "Định dạng", "Tệp nguồn", "Cập nhật lần cuối"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.doubleClicked.connect(self._open_selected)
        layout.addWidget(self.table, 1)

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
