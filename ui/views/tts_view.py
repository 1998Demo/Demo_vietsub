from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import CharacterVoiceConfig, Segment
from ui.icons import make_svg_icon


class TTSView(QWidget):
    """Màn hình Lồng tiếng: danh sách câu, nhân vật, giọng, nghe thử, cấu hình giọng theo ID, tạo hàng loạt."""

    def __init__(
        self,
        on_open_voice_by_id: Callable[[], None],
        on_preview_row: Callable[[int], None],
        on_synthesize_all: Callable[[], None],
        on_speaker_edited: Callable[[int, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_open_voice_by_id = on_open_voice_by_id
        self.on_preview_row = on_preview_row
        self.on_synthesize_all = on_synthesize_all
        self.on_speaker_edited = on_speaker_edited
        self._segments: list[Segment] = []
        self._voice_map: dict[str, CharacterVoiceConfig] = {}
        self._suppress_edit = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Lồng tiếng TTS</h2>"))

        bar = QHBoxLayout()
        btn_voice_cfg = QPushButton(" Cấu hình Giọng theo ID...")
        btn_voice_cfg.setIcon(make_svg_icon("tts", "#c8c0da", 16))
        btn_voice_cfg.clicked.connect(self.on_open_voice_by_id)
        bar.addWidget(btn_voice_cfg)

        btn_preview = QPushButton(" Nghe thử dòng chọn")
        btn_preview.setIcon(make_svg_icon("play", "#c8c0da", 15))
        btn_preview.clicked.connect(self._preview_selected)
        bar.addWidget(btn_preview)

        bar.addStretch()

        self.btn_synth_all = QPushButton(" Tạo giọng hàng loạt && Ghép file")
        self.btn_synth_all.setIcon(make_svg_icon("tts", "#ffffff", 16))
        self.btn_synth_all.setProperty("primary", True)
        self.btn_synth_all.clicked.connect(self.on_synthesize_all)
        bar.addWidget(self.btn_synth_all)

        self.btn_open_export = QPushButton(" Mở thư mục xuất")
        self.btn_open_export.setIcon(make_svg_icon("folder", "#c8c0da", 16))
        self.btn_open_export.clicked.connect(self._open_export_folder)
        bar.addWidget(self.btn_open_export)
        self._last_merged_path: Path | None = None

        layout.addLayout(bar)

        self.lbl_export_info = QLabel("Chưa xuất file lồng tiếng.")
        layout.addWidget(self.lbl_export_info)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["#", "ID nhân vật", "Giọng gán", "Nội dung đọc", "Khung (ms)", "Thực tế (ms) / Tốc độ", "Cảnh báo"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 95)
        self.table.setColumnWidth(2, 175)
        self.table.setColumnWidth(3, 290)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(5, 145)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

    def set_data(self, segments: list[Segment], voice_map: dict[str, CharacterVoiceConfig]) -> None:
        self._segments = segments
        self._voice_map = voice_map
        self._suppress_edit = True
        self.table.setRowCount(0)
        for seg in segments:
            r = self.table.rowCount()
            self.table.insertRow(r)
            vcfg = voice_map.get(seg.speaker_id)
            voice_label = f"{vcfg.provider_id} / {vcfg.voice_id}" if vcfg else "Mặc định (mock_tts)"
            text = seg.translated_text or seg.source_text

            it_idx = QTableWidgetItem(str(seg.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_spk = QTableWidgetItem(seg.speaker_id)
            it_voice = QTableWidgetItem(voice_label)
            it_voice.setFlags(it_voice.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_text = QTableWidgetItem(text)
            it_text.setFlags(it_text.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_target = QTableWidgetItem(str(seg.target_duration_ms))
            it_target.setFlags(it_target.flags() & ~Qt.ItemFlag.ItemIsEditable)
            dur_str = f"{seg.tts_duration_ms}ms ({seg.tts_speed_applied:.2f}x)" if seg.tts_duration_ms else "—"
            it_actual = QTableWidgetItem(dur_str)
            it_actual.setFlags(it_actual.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_warn = QTableWidgetItem(seg.duration_warning)
            it_warn.setFlags(it_warn.flags() & ~Qt.ItemFlag.ItemIsEditable)

            self.table.setItem(r, 0, it_idx)
            self.table.setItem(r, 1, it_spk)
            self.table.setItem(r, 2, it_voice)
            self.table.setItem(r, 3, it_text)
            self.table.setItem(r, 4, it_target)
            self.table.setItem(r, 5, it_actual)
            self.table.setItem(r, 6, it_warn)
        self._suppress_edit = False

    def set_merged_output(self, path: Path | None) -> None:
        self._last_merged_path = path
        if path and path.exists():
            self.lbl_export_info.setText(f"Đã xuất file ghép hoàn chỉnh: <b>{path}</b>")
        else:
            self.lbl_export_info.setText("Chưa xuất file lồng tiếng.")

    def _open_export_folder(self) -> None:
        if self._last_merged_path and self._last_merged_path.parent.exists():
            if hasattr(os, "startfile"):
                os.startfile(str(self._last_merged_path.parent))  # type: ignore[attr-defined]

    def _preview_selected(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._segments):
            self.on_preview_row(row)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit or item.column() != 1:
            return
        row = item.row()
        if 0 <= row < len(self._segments):
            self.on_speaker_edited(row, item.text().strip() or "NV1")
