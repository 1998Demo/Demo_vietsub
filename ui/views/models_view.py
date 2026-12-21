from __future__ import annotations

import os
import webbrowser
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.model_hub import ModelAsset, ModelHubManager
from ui.icons import make_svg_icon


class ModelsView(QWidget):
    """Màn hình Kho Model Offline: xem danh mục, tải & giải nén 1 chạm, mở thư mục, xóa model."""

    def __init__(
        self,
        hub: ModelHubManager,
        on_download_asset: Callable[[ModelAsset], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.hub = hub
        self.on_download_asset = on_download_asset
        self._visible_assets: list[ModelAsset] = []

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Kho Model AI Offline</h2>"))

        desc = QLabel(
            "Quản lý & tải trực tiếp các model offline (Whisper STT, FunASR phim Trung, RapidOCR, "
            "Xóa Sub cứng AI, Tách nhạc nền, Phân vai Mặt + Giọng + VAD, Dịch Hy-MT3 7B). "
            "Model được giải nén vào thư mục <code>models/</code> (không đẩy lên Git)."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Nhóm model:"))
        self.cat_combo = QComboBox()
        self.cat_combo.addItem("Tất cả nhóm", "all")
        for cid, label in self.hub.list_categories():
            self.cat_combo.addItem(label, cid)
        self.cat_combo.currentIndexChanged.connect(self.refresh_table)
        bar.addWidget(self.cat_combo)

        btn_hub = QPushButton("Mở trang Hub")
        btn_hub.clicked.connect(lambda: webbrowser.open(self.hub.hub_url) if self.hub.hub_url else None)
        bar.addWidget(btn_hub)

        bar.addStretch()

        btn_download = QPushButton(" Tải && Cài đặt model chọn")
        btn_download.setIcon(make_svg_icon("models", "#ffffff", 16))
        btn_download.setProperty("primary", True)
        btn_download.clicked.connect(self._download_selected)
        bar.addWidget(btn_download)

        btn_open_dir = QPushButton(" Mở thư mục")
        btn_open_dir.setIcon(make_svg_icon("folder", "#c8c0da", 16))
        btn_open_dir.clicked.connect(self._open_selected_dir)
        bar.addWidget(btn_open_dir)

        btn_remove = QPushButton(" Xóa model")
        btn_remove.setIcon(make_svg_icon("trash", "#fecdd3", 16))
        btn_remove.setProperty("danger", True)
        btn_remove.clicked.connect(self._remove_selected)
        bar.addWidget(btn_remove)

        layout.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Tên model", "Nhóm", "Gợi ý RTX 3050 4 GB", "Trạng thái", "Mô tả"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 260)
        self.table.setColumnWidth(1, 210)
        self.table.setColumnWidth(2, 210)
        self.table.setColumnWidth(3, 120)
        layout.addWidget(self.table, 1)

        self.refresh_table()

    def refresh_table(self) -> None:
        cat = str(self.cat_combo.currentData() or "all")
        self._visible_assets = self.hub.list_assets(cat)
        self.table.setRowCount(0)
        for asset in self._visible_assets:
            r = self.table.rowCount()
            self.table.insertRow(r)
            installed = self.hub.is_installed(asset)
            if asset.archive_type == "external_repo":
                status_text = "Kho ngoài (GitHub)"
            else:
                status_text = "Đã tải" if installed else "Chưa tải"

            for c, val in enumerate(
                (asset.name, asset.category_label, asset.vram_note, status_text, asset.description)
            ):
                it = QTableWidgetItem(val)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, it)

    def _selected_asset(self) -> ModelAsset | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._visible_assets):
            return self._visible_assets[row]
        return None

    def _download_selected(self) -> None:
        asset = self._selected_asset()
        if not asset:
            return
        if asset.archive_type == "external_repo":
            webbrowser.open(asset.url)
            QMessageBox.information(
                self,
                asset.name,
                f"Đã mở trang GitHub chính thức của {asset.name}.\n"
                "Với RTX 3050 4 GB VRAM, khuyến nghị chạy bản Q4_K_M qua Ollama.",
            )
            return
        self.on_download_asset(asset)

    def _open_selected_dir(self) -> None:
        asset = self._selected_asset()
        if not asset:
            return
        target = self.hub.asset_dir(asset)
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _remove_selected(self) -> None:
        asset = self._selected_asset()
        if not asset or not self.hub.is_installed(asset):
            return
        ans = QMessageBox.question(
            self,
            "Xóa model offline",
            f"Bạn có chắc muốn xóa dữ liệu đã tải của '{asset.name}' để giải phóng ổ đĩa?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.hub.remove_asset(asset)
            self.refresh_table()
