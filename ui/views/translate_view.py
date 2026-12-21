from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import Segment
from core.subtitle_io import ms_to_srt_time
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.icons import make_svg_icon


class TranslateView(QWidget):
    """Màn hình Dịch: bảng 2 cột gốc/dịch sửa trực tiếp, chọn provider/model, từ điển, xưng hô, dịch lại dòng chọn."""

    def __init__(
        self,
        registry: ProviderRegistry,
        on_translate_all: Callable[[str, str], None],
        on_translate_selected: Callable[[str, str, list[int]], None],
        on_open_glossary: Callable[[], None],
        on_segment_edited: Callable[[int, str], None],
        on_export_subtitle: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.on_translate_all = on_translate_all
        self.on_translate_selected = on_translate_selected
        self.on_open_glossary = on_open_glossary
        self.on_segment_edited = on_segment_edited
        self.on_export_subtitle = on_export_subtitle
        self._segments: list[Segment] = []
        self._suppress_edit_signal = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Dịch thuật</h2>"))

        # Thanh công cụ
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Nguồn dịch:"))
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumWidth(210)
        bar.addWidget(self.provider_combo)

        bar.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(190)
        bar.addWidget(self.model_combo)

        btn_refresh_models = QPushButton(" Tải model")
        btn_refresh_models.setIcon(make_svg_icon("refresh", "#c8c0da", 15))
        btn_refresh_models.clicked.connect(self.reload_models)
        bar.addWidget(btn_refresh_models)

        btn_glossary = QPushButton(" Từ điển && Xưng hô")
        btn_glossary.setIcon(make_svg_icon("book", "#c8c0da", 16))
        btn_glossary.clicked.connect(self.on_open_glossary)
        bar.addWidget(btn_glossary)

        bar.addStretch()

        self.btn_retranslate = QPushButton(" Dịch lại dòng chọn")
        self.btn_retranslate.setIcon(make_svg_icon("refresh", "#c8c0da", 15))
        self.btn_retranslate.clicked.connect(self._trigger_retranslate)
        bar.addWidget(self.btn_retranslate)

        self.btn_translate_all = QPushButton(" Dịch toàn bộ")
        self.btn_translate_all.setIcon(make_svg_icon("translate", "#ffffff", 16))
        self.btn_translate_all.setProperty("primary", True)
        self.btn_translate_all.clicked.connect(self._trigger_translate_all)
        bar.addWidget(self.btn_translate_all)

        self.btn_export = QPushButton(" Lưu / Xuất SRT...")
        self.btn_export.setIcon(make_svg_icon("export", "#c8c0da", 16))
        self.btn_export.clicked.connect(self._pick_export)
        bar.addWidget(self.btn_export)

        layout.addLayout(bar)

        # Bảng 2 cột Gốc / Dịch (kèm #, Mốc thời gian, Nhân vật)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Mốc thời gian", "Nhân vật", "Lời gốc", "Bản dịch (sửa trực tiếp)"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 48)
        self.table.setColumnWidth(1, 185)
        self.table.setColumnWidth(2, 95)
        self.table.setColumnWidth(3, 330)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        self.provider_combo.currentIndexChanged.connect(self.reload_models)
        self.reload_providers()

    def reload_providers(self) -> None:
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for spec in self.registry.list_specs(kind="translate"):
            suffix = "" if spec.implemented else f" [GĐ{spec.stage}]"
            self.provider_combo.addItem(f"{spec.name}{suffix}", spec.id)
        self.provider_combo.blockSignals(False)
        self.reload_models()

    def reload_models(self) -> None:
        self.model_combo.clear()
        provider_id = self.provider_combo.currentData()
        if not provider_id:
            return
        try:
            provider = self.registry.get_translate_provider(provider_id)
            models = provider.list_models()
            for m in models:
                self.model_combo.addItem(m.name, m.id)
            if not models:
                self.model_combo.addItem("(Chưa có model — kiểm tra kết nối)", "")
        except ProviderNotImplementedError as exc:
            self.model_combo.addItem(str(exc), "")
        except Exception as exc:
            self.model_combo.addItem(f"Lỗi: {exc}", "")

    def set_segments(self, segments: list[Segment]) -> None:
        self._segments = segments
        self._suppress_edit_signal = True
        self.table.setRowCount(0)
        for seg in segments:
            r = self.table.rowCount()
            self.table.insertRow(r)

            it_idx = QTableWidgetItem(str(seg.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_time = QTableWidgetItem(f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_spk = QTableWidgetItem(seg.speaker_id)
            it_spk.setFlags(it_spk.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_src = QTableWidgetItem(seg.source_text)
            it_src.setFlags(it_src.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_tgt = QTableWidgetItem(seg.translated_text)

            self.table.setItem(r, 0, it_idx)
            self.table.setItem(r, 1, it_time)
            self.table.setItem(r, 2, it_spk)
            self.table.setItem(r, 3, it_src)
            self.table.setItem(r, 4, it_tgt)
        self._suppress_edit_signal = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit_signal or item.column() != 4:
            return
        row = item.row()
        if 0 <= row < len(self._segments):
            self.on_segment_edited(row, item.text())

    def _trigger_translate_all(self) -> None:
        pid = str(self.provider_combo.currentData() or "")
        mid = str(self.model_combo.currentData() or "")
        self.on_translate_all(pid, mid)

    def _trigger_retranslate(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if not rows:
            return
        pid = str(self.provider_combo.currentData() or "")
        mid = str(self.model_combo.currentData() or "")
        self.on_translate_selected(pid, mid, rows)

    def _pick_export(self) -> None:
        if not self.on_export_subtitle:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu / Xuất phụ đề đã dịch",
            "output_vi.srt",
            "SRT (*.srt);;ASS (*.ass);;TXT kịch bản (*.txt)",
        )
        if path:
            self.on_export_subtitle(Path(path))
