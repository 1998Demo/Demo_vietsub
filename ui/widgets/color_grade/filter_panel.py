from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from core.color_grade import ColorGradeEngine, ColorGradeStack
from ui.widgets.compact_ui import (
    COMPACT_PANEL_QSS,
    AccordionSection,
    CompactPanelFooter,
    CompactPanelHeader,
    CompactSliderRow,
    make_compact_scroll,
)

# Đúng 3 nhóm & 15 thông số chuẩn gọn nhẹ
FILTER_GROUPS: list[tuple[str, str, list[tuple[str, str, int, int]]]] = [
    (
        "filter_color",
        "MÀU SẮC",
        [
            ("temperature", "Nhiệt độ", -100, 100),
            ("tint", "Tông màu", -100, 100),
            ("saturation", "Bão hòa", -100, 100),
        ],
    ),
    (
        "filter_light",
        "ÁNH SÁNG",
        [
            ("exposure", "Phơi sáng", -100, 100),
            ("contrast", "Tương phản", -100, 100),
            ("highlights", "Vùng sáng", -100, 100),
            ("shadows", "Bóng", -100, 100),
            ("whites", "Điểm trắng", -100, 100),
            ("blacks", "Điểm đen", -100, 100),
            ("brightness", "Độ chói", -100, 100),
        ],
    ),
    (
        "filter_fx",
        "HIỆU ỨNG",
        [
            ("sharpen", "Sắc nét", 0, 100),
            ("clarity", "Độ rõ", 0, 100),
            ("grain", "Hạt phim", 0, 100),
            ("softness", "Làm mềm", 0, 100),
            ("vignette", "Viền tối", 0, 100),
        ],
    ),
]


class ColorFilterPanel(QWidget):
    """Bảng BỘ LỌC Compact UI (340px mặc định, 3 nhóm Accordion, 15 CompactSliderRow, Footer cố định)."""

    stack_changed = Signal()
    apply_clicked = Signal(str)
    preview_3s_requested = Signal()
    eyedropper_requested = Signal()
    close_requested = Signal()

    def __init__(
        self,
        engine: ColorGradeEngine | None = None,
        preset_storage: Path | None = None,
        lut_storage: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CompactPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(COMPACT_PANEL_QSS)
        self.setMinimumWidth(300)
        self.setMaximumWidth(450)

        self.engine = engine or ColorGradeEngine()
        self._stack = ColorGradeStack()
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._suppress = False
        self._rows: dict[str, CompactSliderRow] = {}
        self._sections: list[AccordionSection] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header 36px đồng bộ
        header = CompactPanelHeader("Bộ lọc", "sliders")
        header.close_requested.connect(self.close_requested.emit)
        root.addWidget(header)

        # Nội dung cuộn dọc mảnh 5px, không cuộn ngang
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(12, 8, 12, 8)
        body.setSpacing(10)

        lbl_desc = QLabel("Điều chỉnh không phá hủy · Xem ngay trên video và dùng nguyên thông số khi xuất.")
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        body.addWidget(lbl_desc)

        for sec_key, group_title, params in FILTER_GROUPS:
            sec = AccordionSection(sec_key, group_title, default_open=True, show_reset=True, accent_title=True)
            keys_in_group = [k for k, _, _, _ in params]
            sec.reset_clicked.connect(lambda ks=keys_in_group: self.reset_group(ks))
            for key, label_vi, mn, mx in params:
                row = CompactSliderRow(
                    label=label_vi,
                    minimum=mn,
                    maximum=mx,
                    default=0,
                    step=1,
                    decimals=0,
                    show_plus=True,
                    tooltip=f"Chỉnh {label_vi} ({mn}..{mx})",
                )
                row.valueChanged.connect(lambda v, k=key: self._on_param_changed(k, int(round(v))))
                self._rows[key] = row
                sec.content_layout.addWidget(row)
            self._sections.append(sec)
            body.addWidget(sec)

        body.addStretch()
        root.addWidget(make_compact_scroll(inner), 1)

        # Footer cố định 48px đồng bộ [ ↺ Đặt lại ]  [ ✓ Áp dụng ]
        footer = CompactPanelFooter()
        footer.reset_clicked.connect(self.reset_all)
        footer.apply_clicked.connect(lambda: self.apply_clicked.emit("full"))
        root.addWidget(footer)

    # ==================================================================
    # Public API
    # ==================================================================

    def stack(self) -> ColorGradeStack:
        return self._stack

    def set_stack(self, stack: ColorGradeStack) -> None:
        self._stack = stack.clone()
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def set_sample_frame(self, _frame: QImage) -> None:
        pass

    def set_playback_context(self, _time_ms: int, _duration_ms: int) -> None:
        pass

    def select_hsl_from_hex(self, _hex_color: str) -> None:
        pass

    def _push_undo(self) -> None:
        self._undo_stack.append(self._stack.to_dict())
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._stack.to_dict())
        self._stack = ColorGradeStack.from_dict(self._undo_stack.pop())
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._stack.to_dict())
        self._stack = ColorGradeStack.from_dict(self._redo_stack.pop())
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def reset_group(self, keys: list[str]) -> None:
        self._push_undo()
        self._suppress = True
        for k in keys:
            setattr(self._stack.basic, k, 0.0)
            if k in self._rows:
                self._rows[k].setValue(0, emit_signal=False)
        self._suppress = False
        self.stack_changed.emit()

    def reset_all(self) -> None:
        self._push_undo()
        self._stack = ColorGradeStack()
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def _on_param_changed(self, key: str, val: int) -> None:
        if self._suppress:
            return
        self._push_undo()
        setattr(self._stack.basic, key, float(val))
        self.stack_changed.emit()

    def _sync_ui_from_stack(self) -> None:
        self._suppress = True
        b = self._stack.basic
        for key, row in self._rows.items():
            row.setValue(int(round(float(getattr(b, key, 0.0)))), emit_signal=False)
        self._suppress = False

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_Z:
                self.undo()
                return
            if event.key() == Qt.Key.Key_Y:
                self.redo()
                return
        super().keyPressEvent(event)
