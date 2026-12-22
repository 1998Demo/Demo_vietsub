from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.color_grade import ColorGradeEngine, ColorGradeStack
from ui.icons import make_svg_icon

# Đúng 3 nhóm & 15 thông số theo ảnh tham chiếu
FILTER_GROUPS: list[tuple[str, list[tuple[str, str, int, int]]]] = [
    (
        "MÀU SẮC",
        [
            ("temperature", "Nhiệt độ", -100, 100),
            ("tint", "Tông màu", -100, 100),
            ("saturation", "Bão hòa", -100, 100),
        ],
    ),
    (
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


class _DblClickRedSlider(QSlider):
    """Thanh trượt đỏ #FF1744 cao 5px, nút kéo tròn 14px, nhấp đúp để đưa về 0."""

    double_clicked = Signal()

    def __init__(self, minimum: int, maximum: int, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(minimum, maximum)
        self.setValue(0)
        self.setFixedHeight(22)
        self.setToolTip("Kéo để chỉnh · Nhấp đúp để khôi phục về 0")
        self.setStyleSheet(
            "QSlider::groove:horizontal { height: 5px; background: #2a2a34; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #FF1744; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #FF1744; border: 2px solid #ff6b81; "
            "width: 12px; height: 12px; margin: -5px 0; border-radius: 7px; }"
            "QSlider::handle:horizontal:hover { background: #ff3358; border-color: #ffffff; }"
        )

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.double_clicked.emit()
        event.accept()


class FilterSliderRow(QWidget):
    """Một hàng thông số chuẩn ảnh mẫu: [Tên] [−] [Thanh trượt đỏ] [+] [Giá trị (+38 / -12 / 0)]."""

    valueChanged = Signal(int)

    def __init__(self, label: str, minimum: int, maximum: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._min = minimum
        self._max = maximum
        self._block = False
        self.setFixedHeight(35)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # Cột tên thuộc tính cố định chiều rộng để toàn bộ thanh trượt thẳng hàng tuyệt đối
        lbl = QLabel(label)
        lbl.setFixedWidth(84)
        lbl.setStyleSheet("color: #d4d4d8; font-family: 'Inter', 'Segoe UI'; font-size: 13px;")
        lay.addWidget(lbl)

        # Nút giảm (−) hỗ trợ nhấn giữ liên tục
        self.btn_dec = QPushButton("−")
        self.btn_dec.setFixedSize(22, 22)
        self.btn_dec.setAutoRepeat(True)
        self.btn_dec.setAutoRepeatDelay(300)
        self.btn_dec.setAutoRepeatInterval(45)
        self.btn_dec.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #a1a1aa; font-size: 15px; font-weight: 700; padding: 0; }"
            "QPushButton:hover { color: #ffffff; }"
        )
        self.btn_dec.clicked.connect(lambda: self.step_by(-1))
        lay.addWidget(self.btn_dec)

        # Thanh trượt đỏ #FF1744
        self.slider = _DblClickRedSlider(minimum, maximum)
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.slider.double_clicked.connect(lambda: self.setValue(0, emit_signal=True))
        lay.addWidget(self.slider, 1)

        # Nút tăng (+) hỗ trợ nhấn giữ liên tục
        self.btn_inc = QPushButton("+")
        self.btn_inc.setFixedSize(22, 22)
        self.btn_inc.setAutoRepeat(True)
        self.btn_inc.setAutoRepeatDelay(300)
        self.btn_inc.setAutoRepeatInterval(45)
        self.btn_inc.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #FF1744; font-size: 15px; font-weight: 700; padding: 0; }"
            "QPushButton:hover { color: #ff6b81; }"
        )
        self.btn_inc.clicked.connect(lambda: self.step_by(1))
        lay.addWidget(self.btn_inc)

        # Giá trị số bên phải (cho phép gõ trực tiếp bằng bàn phím, hiện dấu + cho số dương)
        self.val_edit = QLineEdit("0")
        self.val_edit.setFixedWidth(42)
        self.val_edit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.val_edit.setStyleSheet(
            "QLineEdit { background: transparent; border: 1px solid transparent; border-radius: 4px; "
            "color: #d4d4d8; font-family: 'Inter', 'Segoe UI', Consolas; font-size: 13px; padding: 1px 3px; }"
            "QLineEdit:focus { background: #1d1d26; border-color: #FF1744; color: #ffffff; }"
        )
        self.val_edit.editingFinished.connect(self._on_text_committed)
        lay.addWidget(self.val_edit)

    @staticmethod
    def _fmt(v: int) -> str:
        if v > 0:
            return f"+{v}"
        return str(v)

    def value(self) -> int:
        return int(self.slider.value())

    def setValue(self, val: int, emit_signal: bool = False) -> None:
        clamped = max(self._min, min(self._max, int(round(val))))
        self._block = True
        self.slider.setValue(clamped)
        self.val_edit.setText(self._fmt(clamped))
        self._block = False
        if emit_signal:
            self.valueChanged.emit(clamped)

    def step_by(self, delta: int) -> None:
        self.setValue(self.value() + delta, emit_signal=True)

    def _on_slider_changed(self, iv: int) -> None:
        if self._block:
            return
        self.val_edit.setText(self._fmt(iv))
        self.valueChanged.emit(iv)

    def _on_text_committed(self) -> None:
        raw = self.val_edit.text().strip().replace("−", "-").replace("+", "")
        try:
            v = int(round(float(raw)))
        except ValueError:
            v = self.value()
        self.setValue(v, emit_signal=True)


class ColorFilterPanel(QWidget):
    """Bảng BỘ LỌC gọn nhẹ đúng 3 nhóm & 15 thông số theo ảnh tham chiếu (nền #111113, đỏ #FF1744)."""

    stack_changed = Signal()
    apply_clicked = Signal(str)  # giữ chữ ký "full" tương thích với ReviewView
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
        self.setObjectName("ColorFilterPanel")
        self.engine = engine or ColorGradeEngine()
        self._stack = ColorGradeStack()
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._suppress = False
        self._rows: dict[str, FilterSliderRow] = {}

        self.setMinimumWidth(360)
        self.setStyleSheet(
            "QWidget#ColorFilterPanel { background-color: #111113; border-left: 1px solid #262228; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Dòng mô tả phía trên đúng nguyên văn ảnh mẫu
        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        lbl_desc = QLabel("Điều chỉnh không phá hủy · Xem ngay trên video và dùng nguyên thông số khi xuất.")
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #b4b4c0; font-family: 'Inter', 'Segoe UI'; font-size: 12px;")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(24, 24)
        btn_close.setToolTip("Đóng bảng Bộ lọc")
        btn_close.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid #2b2b36; border-radius: 6px; color: #a1a1aa; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; }"
        )
        btn_close.clicked.connect(self.close_requested.emit)
        top_row.addWidget(lbl_desc, 1)
        top_row.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignTop)
        root.addLayout(top_row)

        # Vùng cuộn dọc duy nhất chứa đúng 3 nhóm & 15 thanh trượt
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 6, 4, 8)
        body.setSpacing(20)

        for group_title, params in FILTER_GROUPS:
            g_widget = QWidget()
            g_lay = QVBoxLayout(g_widget)
            g_lay.setContentsMargins(0, 0, 0, 0)
            g_lay.setSpacing(2)

            # Tiêu đề nhóm viết hoa, in đậm, màu đỏ #FF1744 + icon Reset riêng nhóm bên phải
            gh = QHBoxLayout()
            gh.setContentsMargins(0, 0, 0, 6)
            lbl_g = QLabel(group_title)
            lbl_g.setStyleSheet(
                "color: #FF1744; font-family: 'Inter', 'Segoe UI'; font-size: 12px; font-weight: 800; letter-spacing: 0.6px;"
            )
            btn_rst_g = QPushButton()
            btn_rst_g.setIcon(make_svg_icon("refresh", "#a1a1aa", 14))
            btn_rst_g.setIconSize(QSize(14, 14))
            btn_rst_g.setFixedSize(24, 24)
            btn_rst_g.setToolTip(f"Đặt lại nhóm {group_title} về 0")
            btn_rst_g.setStyleSheet(
                "QPushButton { background: transparent; border: none; border-radius: 6px; padding: 0; }"
                "QPushButton:hover { background: rgba(255, 23, 68, 0.16); }"
            )
            keys_in_group = [k for k, _, _, _ in params]
            btn_rst_g.clicked.connect(lambda _=False, ks=keys_in_group: self.reset_group(ks))

            gh.addWidget(lbl_g)
            gh.addStretch()
            gh.addWidget(btn_rst_g)
            g_lay.addLayout(gh)

            for key, label_vi, mn, mx in params:
                row = FilterSliderRow(label_vi, mn, mx)
                row.valueChanged.connect(lambda v, k=key: self._on_param_changed(k, v))
                self._rows[key] = row
                g_lay.addWidget(row)

            body.addWidget(g_widget)

        body.addStretch()
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        # Nút ✓ Áp dụng cố định ở góc dưới bên phải (Gradient đỏ, chữ trắng in đậm, bo góc 10px)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        foot.addStretch()
        self.btn_apply = QPushButton("✓  Áp dụng")
        self.btn_apply.setMinimumSize(132, 38)
        self.btn_apply.setToolTip("Xác nhận và lưu bộ thông số Bộ lọc vào video đang chọn")
        self.btn_apply.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #FF1744,stop:1 #e11d48); "
            "color: #ffffff; border: none; border-radius: 10px; font-family: 'Inter', 'Segoe UI'; "
            "font-size: 13px; font-weight: 700; padding: 0 20px; }"
            "QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #ff3358,stop:1 #f43f5e); }"
        )
        self.btn_apply.clicked.connect(lambda: self.apply_clicked.emit("full"))
        foot.addWidget(self.btn_apply)
        root.addLayout(foot)

    # ==================================================================
    # Public API (100% tương thích với ReviewView & VideoQueue)
    # ==================================================================

    def stack(self) -> ColorGradeStack:
        return self._stack

    def set_stack(self, stack: ColorGradeStack) -> None:
        self._stack = stack.clone()
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def set_sample_frame(self, _frame: QImage) -> None:
        # Không cần tạo thumbnail preset ở bản gọn nhẹ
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
        """Đặt lại duy nhất các thông số trong nhóm được chọn về 0, không ảnh hưởng nhóm khác."""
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
