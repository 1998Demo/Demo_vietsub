from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QConicalGradient, QFont, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)


class _DoubleClickSlider(QSlider):
    double_clicked = Signal()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.double_clicked.emit()
        event.accept()


class RedResetSlider(QWidget):
    """Thanh trượt đỏ #FF1744 + ô nhập số trực tiếp + nút Reset + nhấp đúp khôi phục mặc định."""

    valueChanged = Signal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        default: float = 0.0,
        step: float = 1.0,
        decimals: int = 0,
        suffix: str = "",
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._default = float(default)
        self._scale = int(round(10 ** decimals))
        self._block = False
        if tooltip:
            self.setToolTip(tooltip)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.slider = _DoubleClickSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(minimum * self._scale)), int(round(maximum * self._scale)))
        self.slider.setSingleStep(max(1, int(round(step * self._scale))))
        self.slider.setToolTip((tooltip + "\n" if tooltip else "") + "Nhấp đúp thanh trượt để khôi phục mặc định")
        self.slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #262630; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #FF1744; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #ffffff; border: 2px solid #FF1744; width: 11px; height: 11px; margin: -4px 0; border-radius: 6px; }"
        )
        self.slider.double_clicked.connect(self.reset_to_default)

        self.spin = QDoubleSpinBox()
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(decimals)
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(68)

        btn_rst = QPushButton("↺")
        btn_rst.setFixedSize(20, 20)
        btn_rst.setToolTip("Khôi phục giá trị mặc định")
        btn_rst.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid #2b2b36; border-radius: 4px; color: #a1a1aa; padding: 0; font-size: 10px; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; }"
        )
        btn_rst.clicked.connect(self.reset_to_default)

        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        lay.addWidget(btn_rst)
        self.setValue(default)

    def _from_slider(self, iv: int) -> None:
        if self._block:
            return
        self._block = True
        val = iv / self._scale
        self.spin.setValue(val)
        self._block = False
        self.valueChanged.emit(val)

    def _from_spin(self, fv: float) -> None:
        if self._block:
            return
        self._block = True
        self.slider.setValue(int(round(fv * self._scale)))
        self._block = False
        self.valueChanged.emit(fv)

    def value(self) -> float:
        return float(self.spin.value())

    def setValue(self, val: float) -> None:
        self._block = True
        self.spin.setValue(val)
        self.slider.setValue(int(round(val * self._scale)))
        self._block = False

    def reset_to_default(self) -> None:
        self.setValue(self._default)
        self.valueChanged.emit(self._default)


class CurveEditorWidget(QWidget):
    """Biểu đồ Đường cong màu (Color Curves) kéo thả điểm + Histogram nền."""

    curveChanged = Signal(list)  # list[list[float]]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(145)
        self._points: list[list[float]] = [[0.0, 0.0], [1.0, 1.0]]
        self._channel_color = QColor("#ffffff")
        self._hist: np.ndarray | None = None
        self._drag_idx: int = -1
        self.setToolTip("Nhấp trái để thêm/kéo điểm · Nhấp phải vào điểm để xóa")

    def set_curve(self, points: list[list[float]], color_hex: str = "#ffffff") -> None:
        self._points = sorted([[float(p[0]), float(p[1])] for p in points], key=lambda x: x[0])
        if len(self._points) < 2:
            self._points = [[0.0, 0.0], [1.0, 1.0]]
        self._channel_color = QColor(color_hex)
        self.update()

    def set_histogram(self, hist: np.ndarray | None) -> None:
        self._hist = hist
        self.update()

    def _to_px(self, x: float, y: float) -> QPointF:
        pad = 10.0
        w = max(10.0, self.width() - pad * 2)
        h = max(10.0, self.height() - pad * 2)
        return QPointF(pad + x * w, pad + (1.0 - y) * h)

    def _from_px(self, pos: QPointF) -> tuple[float, float]:
        pad = 10.0
        w = max(10.0, self.width() - pad * 2)
        h = max(10.0, self.height() - pad * 2)
        return max(0.0, min(1.0, (pos.x() - pad) / w)), max(0.0, min(1.0, 1.0 - (pos.y() - pad) / h))

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()
        p.fillRect(r, QColor("#15151b"))

        pad = 10.0
        w, h = max(10.0, r.width() - pad * 2), max(10.0, r.height() - pad * 2)
        box = QRectF(pad, pad, w, h)

        # Lưới 4x4 + đường chéo gốc
        p.setPen(QPen(QColor("#262632"), 1))
        for i in range(5):
            gx = pad + (w * i / 4.0)
            gy = pad + (h * i / 4.0)
            p.drawLine(QPointF(gx, pad), QPointF(gx, pad + h))
            p.drawLine(QPointF(pad, gy), QPointF(pad + w, gy))
        p.setPen(QPen(QColor("#38384a"), 1, Qt.PenStyle.DashLine))
        p.drawLine(self._to_px(0.0, 0.0), self._to_px(1.0, 1.0))

        # Histogram phía sau (nếu có)
        if self._hist is not None and len(self._hist) > 1:
            mx = max(1.0, float(self._hist.max()))
            n = len(self._hist)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            bw = w / n
            for i, val in enumerate(self._hist):
                bh = (float(val) / mx) * h * 0.85
                p.drawRect(QRectF(pad + i * bw, pad + h - bh, max(1.0, bw), bh))

        # Đường cong nội suy mượt
        xs = np.array([pt[0] for pt in self._points], dtype=np.float32)
        ys = np.array([pt[1] for pt in self._points], dtype=np.float32)
        path = QPainterPath()
        samples = np.linspace(0.0, 1.0, 64)
        vals = np.interp(samples, xs, ys)
        for i, (sx, sy) in enumerate(zip(samples, vals)):
            pt = self._to_px(float(sx), float(sy))
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        p.setPen(QPen(self._channel_color, 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # Các điểm điều khiển
        for idx, (px_n, py_n) in enumerate(self._points):
            c = self._to_px(px_n, py_n)
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.setBrush(QColor("#FF1744") if idx == self._drag_idx else self._channel_color)
            p.drawEllipse(c, 4.5, 4.5)
        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        hit = -1
        for i, (px_n, py_n) in enumerate(self._points):
            pt = self._to_px(px_n, py_n)
            if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= 9.0:
                hit = i
                break

        if event.button() == Qt.MouseButton.RightButton:
            if 0 < hit < len(self._points) - 1:
                self._points.pop(hit)
                self.curveChanged.emit([list(pt) for pt in self._points])
                self.update()
            return

        if hit >= 0:
            self._drag_idx = hit
        else:
            nx, ny = self._from_px(pos)
            self._points.append([round(nx, 3), round(ny, 3)])
            self._points.sort(key=lambda pt: pt[0])
            self._drag_idx = next((i for i, pt in enumerate(self._points) if abs(pt[0] - round(nx, 3)) < 1e-4), -1)
            self.curveChanged.emit([list(pt) for pt in self._points])
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._drag_idx < 0:
            return
        nx, ny = self._from_px(event.position())
        if self._drag_idx == 0:
            nx = 0.0
        elif self._drag_idx == len(self._points) - 1:
            nx = 1.0
        else:
            nx = max(self._points[self._drag_idx - 1][0] + 0.02, min(self._points[self._drag_idx + 1][0] - 0.02, nx))
        self._points[self._drag_idx] = [round(nx, 3), round(ny, 3)]
        self.curveChanged.emit([list(pt) for pt in self._points])
        self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        self._drag_idx = -1
        self.update()


class _WheelCircle(QWidget):
    changed = Signal(float, float, float)  # (r, g, b) in [-1..1]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(96, 96)
        self._px = 0.0  # -1..1
        self._py = 0.0  # -1..1
        self._dragging = False

    def set_rgb(self, r: float, g: float, b: float) -> None:
        # Chuyển ngược offset RGB về tọa độ vòng tròn màu
        x = r - 0.5 * g - 0.5 * b
        y = (g - b) * 0.866
        mag = math.hypot(x, y)
        if mag > 1.0:
            x, y = x / mag, y / mag
        self._px, self._py = x, -y
        self.update()

    def _emit_rgb(self) -> None:
        angle = math.atan2(-self._py, self._px)
        mag = min(1.0, math.hypot(self._px, self._py))
        r = math.cos(angle) * mag
        g = math.cos(angle - 2.0 * math.pi / 3.0) * mag
        b = math.cos(angle + 2.0 * math.pi / 3.0) * mag
        self.changed.emit(round(r, 3), round(g, 3), round(b, 3))

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() * 0.5, self.height() * 0.5)
        rad = min(self.width(), self.height()) * 0.45

        grad = QConicalGradient(c, 0.0)
        for i, col in enumerate(["#ff0000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff", "#ff0000"]):
            grad.setColorAt(i / 6.0, QColor(col))
        p.setPen(QPen(QColor("#333340"), 1.5))
        p.setBrush(grad)
        p.drawEllipse(c, rad, rad)

        # Lớp mờ tâm về trung tính xám
        rad_g = QRadialGradient(c, rad)
        rad_g.setColorAt(0.0, QColor(24, 24, 30, 235))
        rad_g.setColorAt(0.75, QColor(24, 24, 30, 110))
        rad_g.setColorAt(1.0, QColor(24, 24, 30, 15))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(rad_g)
        p.drawEllipse(c, rad, rad)

        # Điểm chọn kéo thả
        dot = QPointF(c.x() + self._px * rad, c.y() + self._py * rad)
        p.setPen(QPen(QColor("#ffffff"), 1.8))
        p.setBrush(QColor("#FF1744"))
        p.drawEllipse(dot, 5.0, 5.0)
        p.end()

    def _update_from_pos(self, pos: QPointF) -> None:
        c = QPointF(self.width() * 0.5, self.height() * 0.5)
        rad = max(10.0, min(self.width(), self.height()) * 0.45)
        dx = (pos.x() - c.x()) / rad
        dy = (pos.y() - c.y()) / rad
        mag = math.hypot(dx, dy)
        if mag > 1.0:
            dx, dy = dx / mag, dy / mag
        self._px, self._py = dx, dy
        self._emit_rgb()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_from_pos(event.position())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._dragging:
            self._update_from_pos(event.position())

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging = False


class ColorWheelWidget(QWidget):
    """Một bánh xe màu (Lift / Gamma / Gain / Offset) gồm vòng màu, thanh Luma, chỉ số RGB & Reset."""

    wheelChanged = Signal(float, float, float, float)  # (r, g, b, luma)

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._r, self._g, self._b, self._luma = 0.0, 0.0, 0.0, 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(3)

        hdr = QHBoxLayout()
        lbl = QLabel(f"<b>{title}</b>")
        lbl.setStyleSheet("font-size: 11px; color: #e4e4e7;")
        btn_rst = QPushButton("↺")
        btn_rst.setFixedSize(18, 18)
        btn_rst.clicked.connect(self.reset)
        hdr.addWidget(lbl)
        hdr.addStretch()
        hdr.addWidget(btn_rst)
        lay.addLayout(hdr)

        self.circle = _WheelCircle()
        self.circle.changed.connect(self._on_rgb)
        lay.addWidget(self.circle, alignment=Qt.AlignmentFlag.AlignCenter)

        self.luma_slider = QSlider(Qt.Orientation.Horizontal)
        self.luma_slider.setRange(-100, 100)
        self.luma_slider.setValue(0)
        self.luma_slider.valueChanged.connect(self._on_luma)
        lay.addWidget(self.luma_slider)

        self.lbl_rgb = QLabel("R:0 G:0 B:0")
        self.lbl_rgb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_rgb.setStyleSheet("font-family: Consolas; font-size: 9px; color: #a1a1aa;")
        lay.addWidget(self.lbl_rgb)

    def set_values(self, r: float, g: float, b: float, luma: float) -> None:
        self._r, self._g, self._b, self._luma = r, g, b, luma
        self.circle.set_rgb(r, g, b)
        self.luma_slider.blockSignals(True)
        self.luma_slider.setValue(int(round(luma * 100)))
        self.luma_slider.blockSignals(False)
        self.lbl_rgb.setText(f"R:{r:+.2f} G:{g:+.2f} B:{b:+.2f}")

    def _on_rgb(self, r: float, g: float, b: float) -> None:
        self._r, self._g, self._b = r, g, b
        self.lbl_rgb.setText(f"R:{r:+.2f} G:{g:+.2f} B:{b:+.2f}")
        self.wheelChanged.emit(self._r, self._g, self._b, self._luma)

    def _on_luma(self, iv: int) -> None:
        self._luma = iv / 100.0
        self.wheelChanged.emit(self._r, self._g, self._b, self._luma)

    def reset(self) -> None:
        self.set_values(0.0, 0.0, 0.0, 0.0)
        self.wheelChanged.emit(0.0, 0.0, 0.0, 0.0)


class VideoScopesWidget(QWidget):
    """Biểu đồ giám sát màu sắc: RGB Histogram / Waveform / Vectorscope / RGB Parade."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(105)
        self._mode = "histogram"  # histogram | waveform | vectorscope | parade
        self._scopes: dict[str, np.ndarray] = {}

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    def set_scopes(self, scopes: dict[str, np.ndarray]) -> None:
        self._scopes = scopes
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()
        p.fillRect(r, QColor("#101015"))
        w, h = float(r.width()), float(r.height())

        if not self._scopes:
            p.setPen(QColor("#71717a"))
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Chọn video để xem biểu đồ màu")
            p.end()
            return

        if self._mode == "histogram":
            for key, col in (("r_hist", QColor(255, 60, 80, 140)), ("g_hist", QColor(50, 230, 120, 140)), ("b_hist", QColor(60, 160, 255, 140))):
                arr = self._scopes.get(key)
                if arr is None or len(arr) == 0:
                    continue
                mx = max(1.0, float(arr.max()))
                bw = w / len(arr)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                for i, v in enumerate(arr):
                    bh = (float(v) / mx) * (h - 6.0)
                    p.drawRect(QRectF(i * bw, h - bh, max(1.0, bw), bh))
        elif self._mode == "waveform":
            arr = self._scopes.get("luma_cols")
            if arr is not None and len(arr) > 1:
                p.setPen(QPen(QColor("#22D3EE"), 1.5))
                step = w / len(arr)
                for i in range(len(arr) - 1):
                    y1 = h - (float(arr[i]) / 255.0) * (h - 8.0) - 4.0
                    y2 = h - (float(arr[i + 1]) / 255.0) * (h - 8.0) - 4.0
                    p.drawLine(QPointF(i * step, y1), QPointF((i + 1) * step, y2))
        elif self._mode == "parade":
            seg_w = w / 3.0
            for idx, (key, col) in enumerate((("r_cols", "#ff4d6d"), ("g_cols", "#4ade80"), ("b_cols", "#38bdf8"))):
                arr = self._scopes.get(key)
                if arr is None or len(arr) < 2:
                    continue
                p.setPen(QPen(QColor(col), 1.3))
                x0 = idx * seg_w
                step = seg_w / len(arr)
                for i in range(len(arr) - 1):
                    y1 = h - (float(arr[i]) / 255.0) * (h - 8.0) - 4.0
                    y2 = h - (float(arr[i + 1]) / 255.0) * (h - 8.0) - 4.0
                    p.drawLine(QPointF(x0 + i * step, y1), QPointF(x0 + (i + 1) * step, y2))
        else:  # vectorscope
            cx, cy = w * 0.5, h * 0.5
            rad = min(w, h) * 0.42
            p.setPen(QPen(QColor("#2e2e3a"), 1))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            rc, gc, bc = self._scopes.get("r_cols"), self._scopes.get("g_cols"), self._scopes.get("b_cols")
            if rc is not None and gc is not None and bc is not None:
                p.setPen(QPen(QColor("#22D3EE"), 2))
                for rv, gv, bv in zip(rc[::3], gc[::3], bc[::3]):
                    cb = ((bv - 0.299 * rv - 0.587 * gv) / 255.0) * rad
                    cr = ((rv - 0.587 * gv - 0.114 * bv) / 255.0) * rad
                    p.drawPoint(QPointF(cx + cb, cy - cr))
        p.end()
