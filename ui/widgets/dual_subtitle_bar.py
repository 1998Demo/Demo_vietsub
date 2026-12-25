from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class _DraftLineEdit(QLineEdit):
    """Ô nhập hỗ trợ đầy đủ bộ gõ IME (Việt/Trung), Enter xác nhận, Esc hủy bản nháp, Space nhập khoảng trắng."""

    draft_committed = Signal(str)
    draft_cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._committed_value: str = ""

    def set_committed_text(self, text: str) -> None:
        self._committed_value = text or ""
        self.blockSignals(True)
        self.setText(self._committed_value)
        self.blockSignals(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.blockSignals(True)
            self.setText(self._committed_value)
            self.blockSignals(False)
            self.draft_cancelled.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._committed_value = self.text()
            self.draft_committed.emit(self._committed_value)
            event.accept()
            return
        super().keyPressEvent(event)


class DualSubtitleInlineBar(QFrame):
    """Hai hàng nhập phụ đề trực tiếp giữa Preview và Timeline (§7):
    - Hàng 1: Chữ gốc (xanh dương #1D6FE2) — bật/tắt hiển thị, sửa gốc không ghi đè bản dịch, nút Dịch lại câu.
    - Hàng 2: Bản dịch (tím #8B35D6) — bật/tắt hiển thị, sửa dịch cập nhật Preview ngay, nút Nghe thử & Tạo lại giọng.
    """

    source_edited = Signal(int, str)          # (row_idx, new_source_text)
    translation_edited = Signal(int, str)     # (row_idx, new_translated_text)
    retranslate_requested = Signal(int)       # row_idx
    preview_voice_requested = Signal(int)     # row_idx
    regen_voice_requested = Signal(int)       # row_idx
    visibility_changed = Signal(bool, bool)   # (show_original, show_translation)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_DualSubtitleBar")
        self._row_idx: int = -1
        self.setStyleSheet(
            "QFrame#DM_DualSubtitleBar {"
            "  background-color: #15161C;"
            "  border: 1px solid #292B34;"
            "  border-radius: 8px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 5, 8, 5)
        root.setSpacing(4)

        btn_qss = (
            "QPushButton { background-color: #1D1F28; border: 1px solid #292B34; border-radius: 6px; "
            "color: #F5F6FA; font-size: 10.5px; font-weight: 600; padding: 2px 8px; min-height: 24px; }"
            "QPushButton:hover { border-color: #FF1744; }"
            "QPushButton:checked { background-color: rgba(38, 215, 160, 0.16); border-color: #26D7A0; color: #26D7A0; }"
        )
        edt_qss = (
            "QLineEdit { background-color: #090A0E; border: 1px solid #292B34; border-radius: 6px; "
            "color: #F5F6FA; padding: 2px 8px; font-size: 12px; min-height: 24px; }"
            "QLineEdit:focus { border-color: #FF1744; }"
        )

        # Hàng 1: Chữ gốc
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        lbl_orig = QLabel("● Chữ gốc")
        lbl_orig.setFixedWidth(74)
        lbl_orig.setStyleSheet("color: #60A5FA; font-size: 11px; font-weight: 700; background: transparent;")
        self.btn_vis_orig = QPushButton("Hiện")
        self.btn_vis_orig.setCheckable(True)
        self.btn_vis_orig.setChecked(True)
        self.btn_vis_orig.setFixedWidth(48)
        self.btn_vis_orig.setStyleSheet(btn_qss)
        self.btn_vis_orig.toggled.connect(self._emit_vis)

        self.edt_orig = _DraftLineEdit()
        self.edt_orig.setPlaceholderText("Chữ gốc ASR / OCR / SRT (Enter để lưu, Esc để hủy)...")
        self.edt_orig.setStyleSheet(edt_qss)
        self.edt_orig.draft_committed.connect(self._on_orig_committed)

        self.btn_retranslate = QPushButton("Dịch lại câu")
        self.btn_retranslate.setStyleSheet(btn_qss)
        self.btn_retranslate.clicked.connect(lambda: self.retranslate_requested.emit(self._row_idx) if self._row_idx >= 0 else None)

        for w in (lbl_orig, self.btn_vis_orig, self.edt_orig, self.btn_retranslate):
            r1.addWidget(w, 1 if w is self.edt_orig else 0)
        root.addLayout(r1)

        # Hàng 2: Bản dịch
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        lbl_tr = QLabel("● Bản dịch")
        lbl_tr.setFixedWidth(74)
        lbl_tr.setStyleSheet("color: #C084FC; font-size: 11px; font-weight: 700; background: transparent;")
        self.btn_vis_tr = QPushButton("Hiện")
        self.btn_vis_tr.setCheckable(True)
        self.btn_vis_tr.setChecked(True)
        self.btn_vis_tr.setFixedWidth(48)
        self.btn_vis_tr.setStyleSheet(btn_qss)
        self.btn_vis_tr.toggled.connect(self._emit_vis)

        self.edt_tr = _DraftLineEdit()
        self.edt_tr.setPlaceholderText("Bản dịch tiếng Việt (Enter để lưu, Esc để hủy)...")
        self.edt_tr.setStyleSheet(edt_qss)
        self.edt_tr.draft_committed.connect(self._on_tr_committed)

        self.btn_preview = QPushButton("Nghe thử")
        self.btn_preview.setStyleSheet(btn_qss)
        self.btn_preview.clicked.connect(lambda: self.preview_voice_requested.emit(self._row_idx) if self._row_idx >= 0 else None)

        self.btn_regen = QPushButton("Tạo lại giọng")
        self.btn_regen.setStyleSheet(btn_qss)
        self.btn_regen.clicked.connect(lambda: self.regen_voice_requested.emit(self._row_idx) if self._row_idx >= 0 else None)

        for w in (lbl_tr, self.btn_vis_tr, self.edt_tr, self.btn_preview, self.btn_regen):
            r2.addWidget(w, 1 if w is self.edt_tr else 0)
        root.addLayout(r2)

    def load_cue(self, row_idx: int, original_text: str, translated_text: str) -> None:
        self._row_idx = int(row_idx)
        self.edt_orig.set_committed_text(original_text)
        self.edt_tr.set_committed_text(translated_text)

    def _emit_vis(self) -> None:
        self.btn_vis_orig.setText("Hiện" if self.btn_vis_orig.isChecked() else "Ẩn")
        self.btn_vis_tr.setText("Hiện" if self.btn_vis_tr.isChecked() else "Ẩn")
        self.visibility_changed.emit(self.btn_vis_orig.isChecked(), self.btn_vis_tr.isChecked())

    def _on_orig_committed(self, text: str) -> None:
        if self._row_idx >= 0:
            self.source_edited.emit(self._row_idx, text)

    def _on_tr_committed(self, text: str) -> None:
        if self._row_idx >= 0:
            self.translation_edited.emit(self._row_idx, text)
