from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.subtitle_io import ms_to_srt_time
from ui.icons import make_svg_icon


class CueInspectorCard(QFrame):
    """Bảng 'Lời thoại' dùng chung vị trí bên phải với bảng 'Xử lý AI' khi chọn câu sau xử lý.

    - Điều hướng Câu trước / Câu sau, xem điểm vào/ra, sửa lời đọc (đánh dấu audio cũ cần tạo lại).
    - Chọn giọng, tốc độ, âm lượng, Đồng bộ phụ đề, Nghe thử và Tạo lại riêng câu đó với content_version chống ghi đè kết quả cũ.
    """

    prev_cue_requested = Signal()
    next_cue_requested = Signal()
    text_edited = Signal(int, str, int, bool)  # (row_idx, new_text, content_version, sync_subtitle)
    preview_cue_requested = Signal(int)  # row_idx
    regenerate_cue_requested = Signal(int, str, int, float, int)  # (row_idx, text, content_version, speed, volume_pct)
    switch_to_ai_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_CueInspectorCard")
        self.setMinimumWidth(240)
        self.setMaximumWidth(360)
        self._row_idx: int = -1
        self._total_rows: int = 0
        self._cue_id: str = ""
        self._content_version: int = 1
        self._start_ms: int = 0
        self._end_ms: int = 0
        self._suppress_text: bool = False

        self.setStyleSheet(
            "QFrame#DM_CueInspectorCard {"
            "  background-color: #15161C;"
            "  border: 1px solid #292B34;"
            "  border-radius: 14px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(7)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(make_svg_icon("mic", "#FF1744", 16).pixmap(16, 16))
        lbl_title = QLabel("Lời thoại")
        lbl_title.setStyleSheet("color: #F5F6FA; font-size: 14px; font-weight: 700; background: transparent;")
        self.btn_back_ai = QPushButton("Xử lý AI")
        self.btn_back_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back_ai.setFixedHeight(26)
        self.btn_back_ai.setStyleSheet(
            "QPushButton { background-color: #1D1F28; border: 1px solid #292B34; border-radius: 6px; "
            "color: #A9ACB8; font-size: 11px; font-weight: 600; padding: 0 8px; }"
            "QPushButton:hover { border-color: #FF1744; color: #F5F6FA; }"
        )
        self.btn_back_ai.clicked.connect(self.switch_to_ai_requested.emit)
        hdr.addWidget(ic)
        hdr.addWidget(lbl_title)
        hdr.addStretch()
        hdr.addWidget(self.btn_back_ai)
        root.addLayout(hdr)

        # Prev / Next navigation row
        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)
        nav_qss = (
            "QPushButton { background-color: #1B1D26; border: 1px solid #292B34; border-radius: 7px; "
            "color: #F5F6FA; font-size: 11px; font-weight: 600; padding: 3px 7px; }"
            "QPushButton:hover { border-color: #FF1744; }"
            "QPushButton:disabled { color: #525563; }"
        )
        self.btn_prev = QPushButton("◀ Trước")
        self.btn_prev.setStyleSheet(nav_qss)
        self.btn_prev.clicked.connect(self.prev_cue_requested.emit)

        self.lbl_index = QLabel("Chưa chọn")
        self.lbl_index.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_index.setStyleSheet("color: #A9ACB8; font-family: Consolas, monospace; font-size: 11px; font-weight: 700;")

        self.btn_next = QPushButton("Sau ▶")
        self.btn_next.setStyleSheet(nav_qss)
        self.btn_next.clicked.connect(self.next_cue_requested.emit)

        nav_row.addWidget(self.btn_prev)
        nav_row.addWidget(self.lbl_index, 1)
        nav_row.addWidget(self.btn_next)
        root.addLayout(nav_row)

        # Timecodes + Status badge (xếp gọn 2 dòng nhỏ để không bao giờ bị cắt chữ bên phải)
        self.lbl_timecode = QLabel("00:00:00,000 → 00:00:00,000")
        self.lbl_timecode.setStyleSheet("color: #A9ACB8; font-family: Consolas, monospace; font-size: 10.5px;")
        self.lbl_dirty_badge = QLabel("")
        self.lbl_dirty_badge.setStyleSheet("color: #FFB84D; font-size: 10.5px; font-weight: 700;")
        root.addWidget(self.lbl_timecode)
        root.addWidget(self.lbl_dirty_badge)

        # Editable speech text
        self.txt_speech = QPlainTextEdit()
        self.txt_speech.setPlaceholderText("Chọn một câu trên Timeline để chỉnh lời đọc và tạo lại riêng câu đó...")
        self.txt_speech.setFixedHeight(92)
        self.txt_speech.setStyleSheet(
            "QPlainTextEdit { background-color: #090A0E; border: 1px solid #292B34; border-radius: 8px; "
            "color: #F5F6FA; padding: 8px; font-size: 12.5px; }"
            "QPlainTextEdit:focus { border-color: #FF1744; }"
        )
        self.txt_speech.textChanged.connect(self._on_text_changed)
        root.addWidget(self.txt_speech)

        # Overflow warning label (amber #FFB84D)
        self.lbl_overflow_warn = QLabel("")
        self.lbl_overflow_warn.setWordWrap(True)
        self.lbl_overflow_warn.setStyleSheet("color: #FFB84D; font-size: 11px; background: transparent;")
        self.lbl_overflow_warn.setVisible(False)
        root.addWidget(self.lbl_overflow_warn)

        # Voice + Speed + Volume controls
        voice_row = QHBoxLayout()
        voice_row.addWidget(QLabel("Giọng đọc:"))
        self.cmb_voice = QComboBox()
        self.cmb_voice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_voice.setMinimumContentsLength(8)
        self.cmb_voice.setStyleSheet(
            "QComboBox { background-color: #090A0E; border: 1px solid #292B34; border-radius: 7px; "
            "color: #F5F6FA; padding: 3px 8px; font-size: 11.5px; }"
        )
        voice_row.addWidget(self.cmb_voice, 1)
        root.addLayout(voice_row)

        tune_row = QHBoxLayout()
        tune_row.setSpacing(5)
        tune_row.addWidget(QLabel("Tốc độ:"))
        self.sp_speed = QDoubleSpinBox()
        self.sp_speed.setRange(0.7, 1.6)
        self.sp_speed.setSingleStep(0.05)
        self.sp_speed.setValue(1.0)
        self.sp_speed.setSuffix("x")
        self.sp_speed.setFixedWidth(62)
        tune_row.addWidget(self.sp_speed)

        tune_row.addWidget(QLabel("Âm:"))
        self.sl_vol = QSlider(Qt.Orientation.Horizontal)
        self.sl_vol.setRange(0, 200)
        self.sl_vol.setValue(100)
        self.lbl_vol = QLabel("100%")
        self.lbl_vol.setFixedWidth(34)
        self.sl_vol.valueChanged.connect(lambda v: self.lbl_vol.setText(f"{v}%"))
        tune_row.addWidget(self.sl_vol, 1)
        tune_row.addWidget(self.lbl_vol)
        root.addLayout(tune_row)

        self.chk_sync_sub = QCheckBox("Đồng bộ phụ đề khi sửa lời đọc")
        self.chk_sync_sub.setChecked(True)
        self.chk_sync_sub.setStyleSheet("color: #A9ACB8; font-size: 11.5px;")
        root.addWidget(self.chk_sync_sub)

        # Bottom action buttons: Nghe thử | Tạo lại câu
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_preview = QPushButton(" ▶  Nghe thử")
        self.btn_preview.setFixedHeight(36)
        self.btn_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview.setStyleSheet(
            "QPushButton { background-color: #1B1D26; border: 1px solid #292B34; border-radius: 8px; "
            "color: #F5F6FA; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { border-color: #26D7A0; color: #FFFFFF; }"
        )
        self.btn_preview.clicked.connect(self._on_preview_clicked)

        self.btn_regen = QPushButton(" ↻  Tạo lại câu")
        self.btn_regen.setFixedHeight(36)
        self.btn_regen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_regen.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: 1px solid #FF4565; border-radius: 8px; "
            "color: #FFFFFF; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FF4565; }"
        )
        self.btn_regen.clicked.connect(self._on_regen_clicked)

        act_row.addWidget(self.btn_preview, 1)
        act_row.addWidget(self.btn_regen, 1)
        root.addLayout(act_row)
        root.addStretch(1)

    @property
    def current_content_version(self) -> int:
        return self._content_version

    def load_cue(
        self,
        *,
        row_idx: int,
        total_rows: int,
        cue_id: str,
        start_ms: int,
        end_ms: int,
        text: str,
        voice_label: str = "",
        dirty: bool = False,
        content_version: int = 1,
    ) -> None:
        self._row_idx = int(row_idx)
        self._total_rows = max(0, int(total_rows))
        self._cue_id = str(cue_id or f"row_{row_idx}")
        self._start_ms = max(0, int(start_ms))
        self._end_ms = max(self._start_ms + 100, int(end_ms))
        self._content_version = max(1, int(content_version))

        self.lbl_index.setText(f"Câu {self._row_idx + 1} / {self._total_rows}")
        self.btn_prev.setEnabled(self._row_idx > 0)
        self.btn_next.setEnabled(self._row_idx + 1 < self._total_rows)
        self.lbl_timecode.setText(f"{ms_to_srt_time(self._start_ms)} → {ms_to_srt_time(self._end_ms)}")
        self.lbl_dirty_badge.setText("● Cần tạo lại audio" if dirty else "✓ Đồng bộ")
        self.lbl_dirty_badge.setStyleSheet(
            "color: #FFB84D; font-size: 10.5px; font-weight: 700;"
            if dirty
            else "color: #26D7A0; font-size: 10.5px; font-weight: 700;"
        )

        self._suppress_text = True
        self.txt_speech.setPlainText(text or "")
        self._suppress_text = False
        if voice_label and self.cmb_voice.findText(voice_label) < 0:
            self.cmb_voice.addItem(voice_label)
        if voice_label:
            self.cmb_voice.setCurrentText(voice_label)
        self._check_overflow_warning(text or "")

    def _check_overflow_warning(self, text: str) -> None:
        dur_sec = max(0.3, (self._end_ms - self._start_ms) / 1000.0)
        words = len((text or "").split())
        est_sec = words / max(1.0, 3.2 * float(self.sp_speed.value()))
        if words > 3 and est_sec > dur_sec * 1.15:
            self.lbl_overflow_warn.setText(
                f"⚠ Lời đọc ước tính ~{est_sec:.1f}s dài hơn đoạn {dur_sec:.1f}s (không tự cắt tiếng — có thể tăng tốc độ hoặc kéo rộng clip)."
            )
            self.lbl_overflow_warn.setVisible(True)
        else:
            self.lbl_overflow_warn.setVisible(False)

    def _on_text_changed(self) -> None:
        if self._suppress_text or self._row_idx < 0:
            return
        self._content_version += 1
        txt = self.txt_speech.toPlainText().strip()
        self.lbl_dirty_badge.setText("● Cần tạo lại audio")
        self.lbl_dirty_badge.setStyleSheet("color: #FFB84D; font-size: 10.5px; font-weight: 700;")
        self._check_overflow_warning(txt)
        self.text_edited.emit(self._row_idx, txt, self._content_version, self.chk_sync_sub.isChecked())

    def _on_preview_clicked(self) -> None:
        if self._row_idx >= 0:
            self.preview_cue_requested.emit(self._row_idx)

    def _on_regen_clicked(self) -> None:
        if self._row_idx >= 0:
            self.regenerate_cue_requested.emit(
                self._row_idx,
                self.txt_speech.toPlainText().strip(),
                self._content_version,
                float(self.sp_speed.value()),
                int(self.sl_vol.value()),
            )
