from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon
from ui.theme import get_theme_manager

# Bảng màu Premium Dark Mode thống nhất cho cả 3 module (BỘ LỌC · TEXT · CHE SUB)
PALETTE = {
    "bg_main": "#101012",
    "bg_panel": "#151517",
    "bg_input": "#202023",
    "bg_hover": "#29292D",
    "divider": "#303034",
    "accent": "#FF1744",
    "accent_hover": "#FF405F",
    "text": "#F5F5F5",
    "text_muted": "#A1A1AA",
    "track": "#36363B",
}

COMPACT_PANEL_QSS = """
QWidget#CompactPanelRoot {
    background-color: #151517;
    border-left: 1px solid #303034;
    font-family: 'Inter', 'Segoe UI';
    font-size: 12px;
    color: #F5F5F5;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 5px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #36363B;
    border-radius: 2px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #52525B;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
    height: 0px;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QTextEdit {
    background-color: #202023;
    border: 1px solid #303034;
    border-radius: 6px;
    color: #F5F5F5;
    padding: 3px 6px;
    font-size: 12px;
}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTextEdit:hover {
    background-color: #29292D;
    border-color: #42424A;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus {
    border-color: #FF1744;
}
QComboBox::drop-down {
    border: none;
    width: 18px;
}
QPushButton {
    background-color: #202023;
    border: 1px solid #303034;
    border-radius: 6px;
    color: #F5F5F5;
    padding: 3px 8px;
    font-size: 12px;
    min-height: 24px;
}
QPushButton:hover {
    background-color: #29292D;
    border-color: #46464F;
}
QPushButton:checked {
    background-color: rgba(255, 23, 68, 0.22);
    border-color: #FF1744;
    color: #FFFFFF;
}
QCheckBox {
    color: #F5F5F5;
    spacing: 6px;
    font-size: 12px;
}
QLabel {
    color: #F5F5F5;
    background: transparent;
}
"""


class CompactToggleSwitch(QCheckBox):
    """Nút gạt Toggle Switch gọn hiện đại (đỏ #FF1744 khi bật, xám #36363B khi tắt)."""

    def __init__(self, checked: bool = True, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setChecked(checked)
        self.setFixedSize(36, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)

    def hitButton(self, pos) -> bool:  # type: ignore[override]
        return self.rect().contains(pos)

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = get_theme_manager().tokens()
        bg = QColor(t.accent) if self.isChecked() else QColor("#36363B")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0, 1, 36, 18), 9.0, 9.0)
        kx = 19.0 if self.isChecked() else 3.0
        p.setBrush(QColor("#F5F5F5"))
        p.drawEllipse(QRectF(kx, 3.0, 14.0, 14.0))
        p.end()


class _CompactTrackSlider(QSlider):
    double_clicked = Signal()

    def __init__(self, minimum: int, maximum: int, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(minimum, maximum)
        self.setFixedHeight(22)
        self._apply_style()
        get_theme_manager().theme_changed.connect(lambda _t: self._apply_style())

    def _apply_style(self) -> None:
        t = get_theme_manager().tokens()
        self.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #36363B; border-radius: 2px; }"
            f"QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: {t.accent}; border: 1.5px solid #F5F5F5; "
            "width: 11px; height: 11px; margin: -4px 0; border-radius: 6px; }"
            f"QSlider::handle:horizontal:hover {{ background: {t.accent_hover}; }}"
        )

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.double_clicked.emit()
        event.accept()


class CompactSliderRow(QWidget):
    """Component Slider dùng chung cho cả 3 module: [Tên (80px)] [−] [Thanh trượt] [+] [Giá trị (44px)]."""

    valueChanged = Signal(float)

    def __init__(
        self,
        label: str,
        minimum: float,
        maximum: float,
        default: float = 0.0,
        step: float = 1.0,
        decimals: int = 0,
        suffix: str = "",
        show_plus: bool = False,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._min = float(minimum)
        self._max = float(maximum)
        self._default = float(default)
        self._step = float(step)
        self._decimals = int(decimals)
        self._scale = int(round(10 ** self._decimals))
        self._suffix = suffix
        self._show_plus = show_plus
        self._block = False
        self.setFixedHeight(28)
        if tooltip:
            self.setToolTip(tooltip)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.lbl = QLabel(label)
        self.lbl.setFixedWidth(80)
        self.lbl.setStyleSheet("color: #D4D4D8; font-size: 12px;")
        lay.addWidget(self.lbl)

        self.btn_dec = QPushButton("−")
        self.btn_dec.setFixedSize(18, 20)
        self.btn_dec.setAutoRepeat(True)
        self.btn_dec.setAutoRepeatDelay(280)
        self.btn_dec.setAutoRepeatInterval(45)
        self.btn_dec.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #A1A1AA; font-size: 13px; font-weight: 700; padding: 0; min-height: 18px; }"
            "QPushButton:hover { color: #F5F5F5; background: #29292D; border-radius: 4px; }"
        )
        self.btn_dec.clicked.connect(lambda: self.step_by(-self._step))
        lay.addWidget(self.btn_dec)

        self.slider = _CompactTrackSlider(int(round(self._min * self._scale)), int(round(self._max * self._scale)))
        self.slider.setSingleStep(max(1, int(round(self._step * self._scale))))
        self.slider.setToolTip((tooltip + "\n" if tooltip else "") + "Nhấp đúp để đặt lại mặc định")
        self.slider.valueChanged.connect(self._from_slider)
        self.slider.double_clicked.connect(self.reset_default)
        lay.addWidget(self.slider, 1)

        self.btn_inc = QPushButton("+")
        self.btn_inc.setFixedSize(18, 20)
        self.btn_inc.setAutoRepeat(True)
        self.btn_inc.setAutoRepeatDelay(280)
        self.btn_inc.setAutoRepeatInterval(45)
        self.btn_inc.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #FF1744; font-size: 13px; font-weight: 700; padding: 0; min-height: 18px; }"
            "QPushButton:hover { color: #FF405F; background: #29292D; border-radius: 4px; }"
        )
        self.btn_inc.clicked.connect(lambda: self.step_by(self._step))
        lay.addWidget(self.btn_inc)

        self.val_edit = QLineEdit()
        self.val_edit.setFixedSize(46, 22)
        self.val_edit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.val_edit.setStyleSheet(
            "QLineEdit { background: #202023; border: 1px solid #303034; border-radius: 5px; "
            "color: #F5F5F5; font-size: 11px; padding: 0 4px; }"
            "QLineEdit:focus { border-color: #FF1744; background: #29292D; }"
        )
        self.val_edit.editingFinished.connect(self._from_text)
        lay.addWidget(self.val_edit)

        self.setValue(default, emit_signal=False)

    def _fmt(self, val: float) -> str:
        if self._decimals == 0:
            iv = int(round(val))
            s = f"+{iv}" if (self._show_plus and iv > 0) else str(iv)
        else:
            s = f"{val:+.{self._decimals}f}" if (self._show_plus and val > 0) else f"{val:.{self._decimals}f}"
        return f"{s}{self._suffix}"

    def value(self) -> float:
        return self.slider.value() / self._scale

    def setValue(self, val: float, emit_signal: bool = False) -> None:
        clamped = max(self._min, min(self._max, float(val)))
        self._block = True
        self.slider.setValue(int(round(clamped * self._scale)))
        self.val_edit.setText(self._fmt(clamped))
        self._block = False
        if emit_signal:
            self.valueChanged.emit(clamped)

    def step_by(self, delta: float) -> None:
        self.setValue(self.value() + delta, emit_signal=True)

    def reset_default(self) -> None:
        self.setValue(self._default, emit_signal=True)

    def _from_slider(self, iv: int) -> None:
        if self._block:
            return
        val = iv / self._scale
        self.val_edit.setText(self._fmt(val))
        self.valueChanged.emit(val)

    def _from_text(self) -> None:
        raw = self.val_edit.text().strip().replace(self._suffix, "").replace("−", "-").replace("+", "")
        try:
            v = float(raw)
        except ValueError:
            v = self.value()
        self.setValue(v, emit_signal=True)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() in {Qt.Key.Key_Up, Qt.Key.Key_Right}:
            self.step_by(self._step)
            return
        if event.key() in {Qt.Key.Key_Down, Qt.Key.Key_Left}:
            self.step_by(-self._step)
            return
        super().keyPressEvent(event)


_ACCORDION_STATE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "accordion_state.json"


def _load_accordion_state() -> dict[str, bool]:
    try:
        if _ACCORDION_STATE_FILE.exists():
            return {k: bool(v) for k, v in json.loads(_ACCORDION_STATE_FILE.read_text(encoding="utf-8")).items()}
    except Exception:
        pass
    return {}


def _save_accordion_key(key: str, is_open: bool) -> None:
    try:
        data = _load_accordion_state()
        data[key] = bool(is_open)
        _ACCORDION_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _ACCORDION_STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class AccordionSection(QWidget):
    """Nhóm thông số thu gọn/mở rộng (Accordion) + ghi nhớ trạng thái + nút Reset nhóm tùy chọn."""

    reset_clicked = Signal()

    def __init__(
        self,
        section_key: str,
        title: str,
        default_open: bool = True,
        show_reset: bool = False,
        accent_title: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._key = section_key
        saved = _load_accordion_state().get(self._key, None)
        self._open = default_open if saved is None else bool(saved)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        # Thanh tiêu đề Accordion
        hdr_w = QWidget()
        hdr_w.setFixedHeight(26)
        hdr = QHBoxLayout(hdr_w)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(4)

        self.btn_toggle = QPushButton(f"{'▾' if self._open else '▸'}  {title}")
        self.btn_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        col = "#FF1744" if accent_title else "#F5F5F5"
        self.btn_toggle.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {col}; "
            "font-size: 12px; font-weight: 700; text-align: left; padding: 0; min-height: 22px; }"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        self.btn_toggle.clicked.connect(self.toggle)
        hdr.addWidget(self.btn_toggle, 1)

        if show_reset:
            btn_r = QPushButton()
            btn_r.setIcon(make_svg_icon("refresh", "#A1A1AA", 13))
            btn_r.setIconSize(QSize(13, 13))
            btn_r.setFixedSize(22, 22)
            btn_r.setToolTip(f"Đặt lại nhóm {title}")
            btn_r.setStyleSheet(
                "QPushButton { background: transparent; border: none; border-radius: 4px; padding: 0; min-height: 20px; }"
                "QPushButton:hover { background: #29292D; }"
            )
            btn_r.clicked.connect(self.reset_clicked.emit)
            hdr.addWidget(btn_r)

        root.addWidget(hdr_w)

        self.content = QWidget()
        self.content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 2, 0, 6)
        self.content_layout.setSpacing(5)
        self.content.setVisible(self._open)
        root.addWidget(self.content)

        # Đường kẻ phân cách mảnh #303034
        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background-color: #303034;")
        root.addWidget(div)

        self._title = title

    def is_open(self) -> bool:
        return self._open

    def set_open(self, open_state: bool) -> None:
        self._open = bool(open_state)
        self.content.setVisible(self._open)
        self.btn_toggle.setText(f"{'▾' if self._open else '▸'}  {self._title}")
        _save_accordion_key(self._key, self._open)

    def toggle(self) -> None:
        self.set_open(not self._open)


class CompactPanelHeader(QFrame):
    """Header đồng bộ cao 36px cho cả 3 bảng điều khiển."""

    close_requested = Signal()

    def __init__(self, title: str, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(36)
        self.setStyleSheet("QFrame { background-color: #151517; border-bottom: 1px solid #303034; }")
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(12, 4, 10, 4)
        self.row.setSpacing(6)

        ico = QLabel()
        ico.setPixmap(make_svg_icon(icon_name, "#FF1744", 15).pixmap(15, 15))
        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 14px; font-weight: 600; color: #F5F5F5;")
        self.row.addWidget(ico)
        self.row.addWidget(lbl)
        self.row.addStretch()

        self.btn_close = QPushButton("✕")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setToolTip("Đóng bảng điều khiển")
        self.btn_close.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 5px; color: #A1A1AA; min-height: 22px; padding: 0; }"
            "QPushButton:hover { background: #29292D; color: #F5F5F5; }"
        )
        self.btn_close.clicked.connect(self.close_requested.emit)
        self.row.addWidget(self.btn_close)

    def insert_right_widget(self, w: QWidget) -> None:
        self.row.insertWidget(self.row.count() - 1, w)


class CompactPanelFooter(QFrame):
    """Footer cố định cao 48px đồng bộ cho cả 3 module: [ ↺ Đặt lại ]   [ ✓ Áp dụng ]."""

    reset_clicked = Signal()
    apply_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(48)
        self.setStyleSheet("QFrame { background-color: #151517; border-top: 1px solid #303034; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)

        self.btn_reset = QPushButton(" ↺ Đặt lại")
        self.btn_reset.setFixedHeight(30)
        self.btn_reset.setToolTip("Khôi phục toàn bộ thông số về mặc định")
        self.btn_reset.setStyleSheet(
            "QPushButton { background-color: #202023; border: 1px solid #303034; border-radius: 7px; color: #F5F5F5; font-size: 12px; font-weight: 600; padding: 0 14px; }"
            "QPushButton:hover { background-color: #29292D; border-color: #52525B; }"
        )
        self.btn_reset.clicked.connect(self.reset_clicked.emit)

        self.btn_apply = QPushButton(" ✓ Áp dụng")
        self.btn_apply.setFixedHeight(30)
        self.btn_apply.setToolTip("Lưu và áp dụng cấu hình hiện tại")
        self._apply_footer_theme()
        get_theme_manager().theme_changed.connect(lambda _t: self._apply_footer_theme())
        self.btn_apply.clicked.connect(self.apply_clicked.emit)

        lay.addWidget(self.btn_reset)
        lay.addStretch()
        lay.addWidget(self.btn_apply)

    def _apply_footer_theme(self) -> None:
        t = get_theme_manager().tokens()
        self.btn_apply.setStyleSheet(
            f"QPushButton {{ background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.grad_start}, stop:1 {t.grad_end}); "
            f"border: none; border-radius: 7px; color: {t.text_on_accent}; font-size: 12px; font-weight: 700; padding: 0 18px; }}"
            f"QPushButton:hover {{ background-color: {t.accent_hover}; }}"
        )


def make_compact_scroll(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setWidget(inner)
    return sc


class HorizontalScrollStrip(QScrollArea):
    """Bọc thanh công cụ ngang để không ép cửa sổ chính tràn quá chiều rộng màn hình Windows nhỏ."""

    def __init__(self, inner: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._inner = inner
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("HorizontalScrollStrip { background: transparent; border: none; }")
        self.horizontalScrollBar().setStyleSheet(
            "QScrollBar:horizontal { background: transparent; height: 5px; margin: 0px; }"
            "QScrollBar::handle:horizontal { background: #3f3f46; border-radius: 2px; min-width: 24px; }"
            "QScrollBar::handle:horizontal:hover { background: #71717a; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: none; width: 0px; }"
        )
        self.setWidget(inner)
        self.horizontalScrollBar().rangeChanged.connect(self._sync_height)
        self._sync_height(0, 0)

    def _base_height(self) -> int:
        if self._inner.maximumHeight() == self._inner.minimumHeight() and self._inner.minimumHeight() > 0:
            return self._inner.minimumHeight()
        return max(self._inner.minimumSizeHint().height(), self._inner.sizeHint().height(), 28)

    def _sync_height(self, _min: int, max_val: int) -> None:
        extra = 6 if max_val > 0 else 0
        self.setFixedHeight(self._base_height() + extra)

    def minimumSizeHint(self) -> QSize:  # type: ignore[override]
        return QSize(0, self.height() if self.height() > 0 else self._base_height())

    def sizeHint(self) -> QSize:  # type: ignore[override]
        return QSize(0, self.height() if self.height() > 0 else self._base_height())

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        hbar = self.horizontalScrollBar()
        if hbar.maximum() > 0:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta:
                hbar.setValue(hbar.value() - int(delta * 0.5))
                event.accept()
                return
        super().wheelEvent(event)


def make_horizontal_scroll_strip(inner: QWidget) -> HorizontalScrollStrip:
    return HorizontalScrollStrip(inner)
