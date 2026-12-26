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
    """Ô nhập trực tiếp 1 chạm (KHÔNG ReadOnly, KHÔNG cần nhấp đúp):
    - Gõ là cập nhật tức thì qua textChanged.
    - Enter xác nhận, Esc hoàn tác bản nháp, Space nhập khoảng trắng bình thường.
    """

    draft_committed = Signal(str)
    draft_cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(False)
        self.setEnabled(True)
        self._committed_value: str = ""

    def set_committed_text(self, text: str) -> None:
        self._committed_value = text or ""
        if self.hasFocus() and self.text() == self._committed_value:
            return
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
    """Hai hàng chỉnh sửa trực tiếp ngay bên dưới Preview Player chính (§06):
    - Hàng 1: [Chữ gốc] [Ô nhập trực tiếp] [Dịch lại]
    - Hàng 2: [Bản dịch] [Ô nhập trực tiếp] [Tạo lại giọng]
    - Khi sửa Bản dịch -> hiển thị ngay 3 lựa chọn giọng gọn gàng (không tự gọi OpenAI API sau mỗi ký tự):
      [Giữ nguyên giọng hiện tại] · [Cập nhật lời đọc theo bản dịch] · [Tạo lại giọng câu này]
    """

    source_edited = Signal(int, str)          # (row_idx, new_source_text)
    translation_edited = Signal(int, str)     # (row_idx, new_translated_text)
    dubbing_text_synced = Signal(int, str)    # (row_idx, new_dubbing_text)
    retranslate_requested = Signal(int)       # row_idx
    preview_voice_requested = Signal(int)     # row_idx
    regen_voice_requested = Signal(int)       # row_idx
    visibility_changed = Signal(bool, bool)   # (show_original, show_translation)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_DualSubtitleBar")
        self._row_idx: int = -1
        self._loading: bool = False
        self.setStyleSheet(
            "QFrame#DM_DualSubtitleBar {"
            "  background-color: #15161C;"
            "  border: 1px solid #2A2B35;"
            "  border-radius: 8px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8, 4)
        root.setSpacing(4)

        btn_qss = (
            "QPushButton { background-color: #1B1C24; border: 1px solid #2A2B35; border-radius: 6px; "
            "color: #F5F6FA; font-size: 10.5px; font-weight: 600; padding: 2px 8px; min-height: 23px; }"
            "QPushButton:hover { border-color: #FF1744; background-color: #2A121B; }"
            "QPushButton:checked { background-color: rgba(40, 215, 163, 0.14); border-color: #28D7A3; color: #28D7A3; }"
        )
        edt_qss = (
            "QLineEdit { background-color: #0C0D12; border: 1px solid #2A2B35; border-radius: 6px; "
            "color: #F5F6FA; padding: 2px 8px; font-size: 12px; min-height: 24px; }"
            "QLineEdit:focus { border-color: #FF1744; }"
        )

        # Hàng 1 — Nội dung gốc (S1)
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        lbl_orig = QLabel("● Chữ gốc")
        lbl_orig.setFixedWidth(72)
        lbl_orig.setStyleSheet("color: #3184CF; font-size: 11px; font-weight: 700; border: none; background: transparent;")

        self.btn_vis_orig = QPushButton("Hiện")
        self.btn_vis_orig.setCheckable(True)
        self.btn_vis_orig.setChecked(True)
        self.btn_vis_orig.setFixedWidth(44)
        self.btn_vis_orig.setStyleSheet(btn_qss)
        self.btn_vis_orig.toggled.connect(self._emit_vis)

        self.edt_orig = _DraftLineEdit()
        self.edt_orig.setPlaceholderText("Chữ gốc S1 — gõ trực tiếp để sửa lỗi ASR/OCR...")
        self.edt_orig.setStyleSheet(edt_qss)
        self.edt_orig.textChanged.connect(self._on_orig_live_changed)
        self.edt_orig.draft_committed.connect(self._on_orig_committed)

        self.btn_retranslate = QPushButton("Dịch lại")
        self.btn_retranslate.setStyleSheet(btn_qss)
        self.btn_retranslate.clicked.connect(lambda: self.retranslate_requested.emit(self._row_idx) if self._row_idx >= 0 else None)

        for w in (lbl_orig, self.btn_vis_orig, self.edt_orig, self.btn_retranslate):
            r1.addWidget(w, 1 if w is self.edt_orig else 0)
        root.addLayout(r1)

        # Hàng 2 — Nội dung bản dịch (S2)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        lbl_tr = QLabel("● Bản dịch")
        lbl_tr.setFixedWidth(72)
        lbl_tr.setStyleSheet("color: #9654E8; font-size: 11px; font-weight: 700; border: none; background: transparent;")

        self.btn_vis_tr = QPushButton("Hiện")
        self.btn_vis_tr.setCheckable(True)
        self.btn_vis_tr.setChecked(True)
        self.btn_vis_tr.setFixedWidth(44)
        self.btn_vis_tr.setStyleSheet(btn_qss)
        self.btn_vis_tr.toggled.connect(self._emit_vis)

        self.edt_tr = _DraftLineEdit()
        self.edt_tr.setPlaceholderText("Bản dịch S2 — gõ trực tiếp để cập nhật Preview & Timeline tức thì...")
        self.edt_tr.setStyleSheet(edt_qss)
        self.edt_tr.textChanged.connect(self._on_tr_live_changed)
        self.edt_tr.draft_committed.connect(self._on_tr_committed)

        self.btn_preview = QPushButton("Nghe thử")
        self.btn_preview.setStyleSheet(btn_qss)
        self.btn_preview.clicked.connect(lambda: self.preview_voice_requested.emit(self._row_idx) if self._row_idx >= 0 else None)

        self.btn_regen = QPushButton("Tạo lại giọng")
        self.btn_regen.setStyleSheet(
            "QPushButton { background-color: #2A121B; border: 1px solid #FF1744; border-radius: 6px; "
            "color: #FFFFFF; font-size: 10.5px; font-weight: 700; padding: 2px 9px; min-height: 23px; }"
            "QPushButton:hover { background-color: #FF1744; }"
        )
        self.btn_regen.clicked.connect(self._on_regen_clicked)

        for w in (lbl_tr, self.btn_vis_tr, self.edt_tr, self.btn_preview, self.btn_regen):
            r2.addWidget(w, 1 if w is self.edt_tr else 0)
        root.addLayout(r2)

        # Thanh tùy chọn giọng gọn gàng xuất hiện khi người dùng vừa sửa bản dịch (§06)
        self.voice_prompt_bar = QFrame()
        self.voice_prompt_bar.setVisible(False)
        self.voice_prompt_bar.setStyleSheet(
            "QFrame { background-color: #1B1C24; border: 1px solid #2A2B35; border-radius: 6px; }"
        )
        vpl = QHBoxLayout(self.voice_prompt_bar)
        vpl.setContentsMargins(8, 2, 8, 2)
        vpl.setSpacing(6)
        lbl_vp = QLabel("Đã sửa bản dịch (bảo vệ khỏi ghi đè AI):")
        lbl_vp.setStyleSheet("color: #FFB84D; font-size: 10px; font-weight: 600; border: none; background: transparent;")

        self.btn_keep_voice = QPushButton("Giữ nguyên giọng hiện tại")
        self.btn_keep_voice.setStyleSheet(btn_qss)
        self.btn_keep_voice.clicked.connect(lambda: self.voice_prompt_bar.setVisible(False))

        self.btn_sync_dub_text = QPushButton("Cập nhật lời đọc theo bản dịch")
        self.btn_sync_dub_text.setStyleSheet(btn_qss)
        self.btn_sync_dub_text.clicked.connect(self._on_sync_dub_text)

        self.btn_regen_now = QPushButton("Tạo lại giọng câu này")
        self.btn_regen_now.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 5px; "
            "color: #FFFFFF; font-size: 10px; font-weight: 700; padding: 2px 8px; min-height: 21px; }"
            "QPushButton:hover { background-color: #FF365F; }"
        )
        self.btn_regen_now.clicked.connect(self._on_regen_clicked)

        vpl.addWidget(lbl_vp)
        vpl.addStretch()
        vpl.addWidget(self.btn_keep_voice)
        vpl.addWidget(self.btn_sync_dub_text)
        vpl.addWidget(self.btn_regen_now)
        root.addWidget(self.voice_prompt_bar)

    def load_cue(self, row_idx: int, original_text: str, translated_text: str) -> None:
        self._loading = True
        try:
            self._row_idx = int(row_idx)
            self.edt_orig.set_committed_text(original_text)
            self.edt_tr.set_committed_text(translated_text)
            self.voice_prompt_bar.setVisible(False)
        finally:
            self._loading = False

    def _emit_vis(self) -> None:
        self.btn_vis_orig.setText("Hiện" if self.btn_vis_orig.isChecked() else "Ẩn")
        self.btn_vis_tr.setText("Hiện" if self.btn_vis_tr.isChecked() else "Ẩn")
        self.visibility_changed.emit(self.btn_vis_orig.isChecked(), self.btn_vis_tr.isChecked())

    def _on_orig_live_changed(self, text: str) -> None:
        if self._loading or self._row_idx < 0:
            return
        self.source_edited.emit(self._row_idx, text)

    def _on_orig_committed(self, text: str) -> None:
        if self._row_idx >= 0:
            self.source_edited.emit(self._row_idx, text)

    def _on_tr_live_changed(self, text: str) -> None:
        if self._loading or self._row_idx < 0:
            return
        self.voice_prompt_bar.setVisible(True)
        self.translation_edited.emit(self._row_idx, text)

    def _on_tr_committed(self, text: str) -> None:
        if self._row_idx >= 0:
            self.voice_prompt_bar.setVisible(True)
            self.translation_edited.emit(self._row_idx, text)

    def _on_sync_dub_text(self) -> None:
        if self._row_idx >= 0:
            self.dubbing_text_synced.emit(self._row_idx, self.edt_tr.text())
        self.voice_prompt_bar.setVisible(False)

    def _on_regen_clicked(self) -> None:
        if self._row_idx >= 0:
            self.dubbing_text_synced.emit(self._row_idx, self.edt_tr.text())
            self.regen_voice_requested.emit(self._row_idx)
        self.voice_prompt_bar.setVisible(False)
