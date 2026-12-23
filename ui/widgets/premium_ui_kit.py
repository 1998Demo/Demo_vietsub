from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.subprocess_utils import no_window_kwargs
from ui.icons import make_svg_icon

# ==============================================================================
# BẢNG MÀU PREMIUM DARK UI THỐNG NHẤT — DEMO98 VIETSUB
# ==============================================================================
PREMIUM_PALETTE = {
    "bg_main": "#0D0E13",
    "bg_nav": "#111218",
    "bg_card": "#181A22",
    "bg_hover": "#232630",
    "border": "#2C2F3A",
    "accent_red": "#FF003C",
    "accent_red_light": "#FF365D",
    "accent_red_pressed": "#CC0030",
    "text_primary": "#F5F6FA",
    "text_secondary": "#A0A6B8",
    "text_muted": "#6B7280",
    "success": "#25D695",
    "info": "#459BFF",
    "warning": "#FFB547",
    "ai_purple": "#A78BFA",
    "font_family": '"Inter", "Be Vietnam Pro", "Segoe UI Variable", "Segoe UI", sans-serif',
}

_REDUCED_MOTION_GLOBAL = False


def set_reduced_motion(enabled: bool) -> None:
    global _REDUCED_MOTION_GLOBAL
    _REDUCED_MOTION_GLOBAL = bool(enabled)


def is_reduced_motion() -> bool:
    return _REDUCED_MOTION_GLOBAL


# ==============================================================================
# 1. BIỂU ĐỒ SPARKLINE HIỆU NĂNG THỜI GIAN THỰC (CPU / GPU)
# ==============================================================================
class LiveSparklineWidget(QWidget):
    """Biểu đồ đường mềm mại theo thời gian thực (QPainter thuần, nền đặc, không giật lag)."""

    def __init__(
        self,
        color_hex: str = "#459BFF",
        max_points: int = 24,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._color = QColor(color_hex)
        self._max_points = max(8, int(max_points))
        self._values: deque[float] = deque([0.0] * self._max_points, maxlen=self._max_points)
        self.setMinimumHeight(40)
        self.setMaximumHeight(52)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def set_color(self, color_hex: str) -> None:
        self._color = QColor(color_hex)
        self.update()

    def push_value(self, pct: float) -> None:
        v = max(0.0, min(100.0, float(pct)))
        self._values.append(v)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if w < 10 or h < 10:
            p.end()
            return

        # Lưới ngang mảnh tạo chiều sâu dashboard
        grid_pen = QPen(QColor(255, 255, 255, 16), 1.0)
        p.setPen(grid_pen)
        p.drawLine(QPointF(0, h * 0.35), QPointF(w, h * 0.35))
        p.drawLine(QPointF(0, h * 0.70), QPointF(w, h * 0.70))

        vals = list(self._values)
        n = len(vals)
        if n < 2:
            p.end()
            return

        step_x = w / float(n - 1)
        pad_top, pad_bot = 4.0, 3.0
        usable_h = max(4.0, h - pad_top - pad_bot)

        pts = [QPointF(i * step_x, pad_top + usable_h * (1.0 - v / 100.0)) for i, v in enumerate(vals)]

        line_path = QPainterPath(pts[0])
        for i in range(1, len(pts)):
            prev = pts[i - 1]
            cur = pts[i]
            mid_x = (prev.x() + cur.x()) * 0.5
            line_path.cubicTo(QPointF(mid_x, prev.y()), QPointF(mid_x, cur.y()), cur)

        # Vùng gradient phía dưới đường biểu đồ
        area_path = QPainterPath(line_path)
        area_path.lineTo(QPointF(pts[-1].x(), h))
        area_path.lineTo(QPointF(pts[0].x(), h))
        area_path.closeSubpath()

        fill_grad = QLinearGradient(0, 0, 0, h)
        c_top = QColor(self._color)
        c_top.setAlpha(72)
        c_bot = QColor(self._color)
        c_bot.setAlpha(4)
        fill_grad.setColorAt(0.0, c_top)
        fill_grad.setColorAt(1.0, c_bot)
        p.fillPath(area_path, fill_grad)

        # Đường nét chính + chấm sáng điểm cuối
        stroke_pen = QPen(self._color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(stroke_pen)
        p.drawPath(line_path)

        last_pt = pts[-1]
        p.setBrush(self._color)
        p.setPen(QPen(QColor("#F5F6FA"), 1.2))
        p.drawEllipse(last_pt, 3.0, 3.0)
        p.end()


# ==============================================================================
# 2. BIỂU ĐỒ VÒNG TRÒN TIẾN ĐỘ CÀI ĐẶT MODEL AI (DONUT CHART)
# ==============================================================================
class DonutProgressChart(QWidget):
    """Biểu đồ vòng tròn trực quan hiển thị tỷ lệ Model AI đã cài đặt / cần cập nhật / chưa cài."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._installed = 0
        self._updates = 0
        self._total = 0
        self.setFixedSize(136, 136)

    def set_stats(self, installed: int, updates: int, total: int) -> None:
        self._installed = max(0, int(installed))
        self._updates = max(0, int(updates))
        self._total = max(0, int(total))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        size = min(self.width(), self.height())
        thickness = 13.0
        margin = thickness / 2.0 + 4.0
        rect = QRectF(margin, margin, size - margin * 2, size - margin * 2)

        # Vòng nền
        bg_pen = QPen(QColor("#232630"), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(bg_pen)
        p.drawArc(rect, 0, 360 * 16)

        pct = int(round((self._installed / self._total) * 100)) if self._total > 0 else 0
        if self._total > 0 and self._installed > 0:
            span_inst = -int(round(360.0 * (self._installed / self._total) * 16))
            inst_pen = QPen(QColor(PREMIUM_PALETTE["success"]), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(inst_pen)
            p.drawArc(rect, 90 * 16, span_inst)

            if self._updates > 0:
                span_upd = -int(round(360.0 * min(self._updates, self._total) / self._total * 16))
                upd_pen = QPen(QColor(PREMIUM_PALETTE["warning"]), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                p.setPen(upd_pen)
                p.drawArc(rect, 90 * 16 + span_inst, span_upd)

        # Chữ phần trăm ở tâm
        p.setPen(QColor(PREMIUM_PALETTE["text_primary"]))
        f_pct = QFont("Segoe UI", 20, QFont.Weight.Bold)
        p.setFont(f_pct)
        p.drawText(QRectF(0, size * 0.28, size, 32), Qt.AlignmentFlag.AlignCenter, f"{pct}%")

        p.setPen(QColor(PREMIUM_PALETTE["text_secondary"]))
        f_sub = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        p.setFont(f_sub)
        p.drawText(
            QRectF(0, size * 0.56, size, 22),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._installed}/{self._total} đã cài",
        )
        p.end()


# ==============================================================================
# 3. THANH TIẾN TRÌNH GRADIENT + SHIMMER NHẸ
# ==============================================================================
class GradientProgressBar(QWidget):
    """Thanh tiến trình bo tròn với dải màu gradient và ánh sáng chạy nhẹ khi đang tải."""

    def __init__(
        self,
        color_start: str = "#FF003C",
        color_end: str = "#FF365D",
        height: int = 8,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._c1 = QColor(color_start)
        self._c2 = QColor(color_end)
        self._value = 0.0
        self._shimmer_active = False
        self._shimmer_pos = 0.0
        self.setFixedHeight(height)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick_shimmer)

    def set_value(self, pct: float) -> None:
        self._value = max(0.0, min(100.0, float(pct)))
        self.update()

    def set_shimmer(self, active: bool) -> None:
        self._shimmer_active = bool(active) and (not is_reduced_motion())
        if self._shimmer_active and not self._timer.isActive():
            self._timer.start()
        elif not self._shimmer_active and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick_shimmer(self) -> None:
        self._shimmer_pos = (self._shimmer_pos + 0.035) % 1.4
        self.update()

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        # Track nền
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#232630"))
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)

        fill_w = w * (self._value / 100.0)
        if fill_w > 1.0:
            grad = QLinearGradient(0, 0, fill_w, 0)
            grad.setColorAt(0.0, self._c1)
            grad.setColorAt(1.0, self._c2)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(0, 0, fill_w, h), r, r)

            if self._shimmer_active:
                sx = fill_w * (self._shimmer_pos - 0.2)
                sw = max(24.0, fill_w * 0.25)
                sgrad = QLinearGradient(sx, 0, sx + sw, 0)
                sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sgrad.setColorAt(0.5, QColor(255, 255, 255, 95))
                sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.setClipRect(QRectF(0, 0, fill_w, h))
                p.setBrush(sgrad)
                p.drawRoundedRect(QRectF(0, 0, fill_w, h), r, r)
        p.end()


# ==============================================================================
# 4. CÔNG TẮC BẬT / TẮT TRƯỢT MƯỢT (ANIMATED TOGGLE SWITCH)
# ==============================================================================
class AnimatedToggleSwitch(QWidget):
    """Công tắc bật/tắt 160ms mượt mà theo phong cách Premium Dark UI."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, accent: str = "#FF003C", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._accent = QColor(accent)
        self._knob_pos = 1.0 if self._checked else 0.0
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"knobPos", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_knob_pos(self) -> float:
        return self._knob_pos

    def _set_knob_pos(self, v: float) -> None:
        self._knob_pos = float(v)
        self.update()

    knobPos = Property(float, _get_knob_pos, _set_knob_pos)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = True) -> None:
        new_val = bool(checked)
        if new_val == self._checked:
            return
        self._checked = new_val
        target = 1.0 if self._checked else 0.0
        if animate and not is_reduced_motion():
            self._anim.stop()
            self._anim.setStartValue(self._knob_pos)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._knob_pos = target
            self.update()
        self.toggled.emit(self._checked)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked, animate=True)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        # Pha màu nền giữa xám và đỏ theo _knob_pos
        c_off = QColor("#2C2F3A")
        c_on = self._accent
        t = self._knob_pos
        bg = QColor(
            int(c_off.red() + (c_on.red() - c_off.red()) * t),
            int(c_off.green() + (c_on.green() - c_off.green()) * t),
            int(c_off.blue() + (c_on.blue() - c_off.blue()) * t),
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)

        knob_d = h - 6.0
        kx = 3.0 + (w - knob_d - 6.0) * t
        p.setBrush(QColor("#F5F6FA"))
        p.drawEllipse(QRectF(kx, 3.0, knob_d, knob_d))
        p.end()


# ==============================================================================
# 5. BẢNG CHI TIẾT TRƯỢT TỪ BÊN PHẢI (SLIDE-OVER DETAIL DRAWER)
# ==============================================================================
class SlideOverDrawer(QFrame):
    """Bảng chi tiết trượt 250ms từ cạnh phải (nền đặc #181A22, hỗ trợ phím ESC để đóng)."""

    closed = Signal()

    def __init__(self, parent: QWidget, width: int = 380) -> None:
        super().__init__(parent)
        self._drawer_w = max(320, int(width))
        self._is_open = False
        self.setObjectName("PremiumSlideDrawer")
        self.setStyleSheet(
            """
            QFrame#PremiumSlideDrawer {
                background-color: #181A22;
                border-left: 1px solid #2C2F3A;
                border-top-left-radius: 14px;
                border-bottom-left-radius: 14px;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.lbl_title = QLabel("Chi tiết tài nguyên")
        self.lbl_title.setStyleSheet("color: #F5F6FA; font-size: 16px; font-weight: 700; background: transparent;")
        self.btn_close = QPushButton()
        self.btn_close.setIcon(make_svg_icon("x_circle", "#A0A6B8", 18))
        self.btn_close.setFixedSize(32, 32)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Đóng bảng chi tiết (ESC)")
        self.btn_close.setStyleSheet(
            "QPushButton { background: #232630; border: 1px solid #2C2F3A; border-radius: 8px; }"
            "QPushButton:hover { background: #2C2F3A; border-color: #FF003C; }"
        )
        self.btn_close.clicked.connect(self.close_drawer)
        hdr.addWidget(self.lbl_title, 1)
        hdr.addWidget(self.btn_close)
        root.addLayout(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("background: transparent; border: none;")
        self.body_widget = QWidget()
        self.body_widget.setStyleSheet("background: transparent;")
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(0, 0, 4, 0)
        self.body_layout.setSpacing(10)
        self.scroll.setWidget(self.body_widget)
        root.addWidget(self.scroll, 1)

        self.footer_layout = QHBoxLayout()
        self.footer_layout.setSpacing(8)
        root.addLayout(self.footer_layout)

        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(250)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc.activated.connect(self.close_drawer)
        self.hide()

    def clear_body(self) -> None:
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        while self.footer_layout.count():
            item = self.footer_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def open_drawer(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        pw, ph = parent.width(), parent.height()
        dw = min(self._drawer_w, max(300, int(pw * 0.44)))
        self.setFixedSize(dw, max(240, ph))
        self.raise_()
        self.show()
        self._is_open = True
        end_pos = QPoint(pw - dw, 0)
        if is_reduced_motion():
            self.move(end_pos)
            return
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.setStartValue(QPoint(pw + 12, 0))
        self._anim.setEndValue(end_pos)
        self._anim.start()

    def close_drawer(self) -> None:
        if not self._is_open:
            return
        self._is_open = False
        parent = self.parentWidget()
        if parent is None or is_reduced_motion():
            self.hide()
            self.closed.emit()
            return
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(parent.width() + 16, 0))
        self._anim.finished.connect(self._on_close_done)
        self._anim.start()

    def _on_close_done(self) -> None:
        self.hide()
        self.closed.emit()

    def sync_geometry(self) -> None:
        parent = self.parentWidget()
        if parent is None or not self._is_open:
            return
        pw, ph = parent.width(), parent.height()
        dw = min(self._drawer_w, max(300, int(pw * 0.44)))
        self.setFixedSize(dw, max(240, ph))
        self.move(pw - dw, 0)


# ==============================================================================
# 6. THÔNG BÁO TOAST GÓC DƯỚI PHẢI
# ==============================================================================
class PremiumToast(QFrame):
    """Thông báo Toast đặc nền nổi ở góc dưới phải, tự đóng sau 3.5 giây hoặc đóng thủ công."""

    def __init__(self, parent: QWidget, message: str, kind: str = "info", duration_ms: int = 3600) -> None:
        super().__init__(parent)
        color_map = {
            "success": PREMIUM_PALETTE["success"],
            "error": PREMIUM_PALETTE["accent_red"],
            "warning": PREMIUM_PALETTE["warning"],
            "info": PREMIUM_PALETTE["info"],
        }
        accent = color_map.get(kind, PREMIUM_PALETTE["info"])
        self.setStyleSheet(
            f"""
            QFrame {{
                background-color: #181A22;
                border: 1px solid #2C2F3A;
                border-left: 4px solid {accent};
                border-radius: 10px;
            }}
            """
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)

        lbl = QLabel(message)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 500; background: transparent; border: none;")
        btn_x = QPushButton("×")
        btn_x.setFixedSize(24, 24)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setStyleSheet(
            "QPushButton { background: transparent; color: #A0A6B8; border: none; font-size: 16px; font-weight: 700; }"
            "QPushButton:hover { color: #FFFFFF; background: #232630; border-radius: 6px; }"
        )
        btn_x.clicked.connect(self.dismiss)
        lay.addWidget(lbl, 1)
        lay.addWidget(btn_x)

        self.setMinimumWidth(280)
        self.setMaximumWidth(420)
        self.adjustSize()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._timer.start(max(1500, int(duration_ms)))

    def show_in_corner(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        self.adjustSize()
        x = max(16, p.width() - self.width() - 20)
        y = max(16, p.height() - self.height() - 20)
        self.move(x, y)
        self.raise_()
        self.show()

    def dismiss(self) -> None:
        self._timer.stop()
        self.hide()
        self.deleteLater()


def show_toast(parent: QWidget | None, message: str, kind: str = "info", duration_ms: int = 3600) -> PremiumToast | None:
    if parent is None:
        return None
    toast = PremiumToast(parent, message, kind=kind, duration_ms=duration_ms)
    toast.show_in_corner()
    return toast


# ==============================================================================
# 7. GIÁM SÁT PHẦN CỨNG THỜI GIAN THỰC KHÔNG BLOCK MAIN THREAD
# ==============================================================================
@dataclass
class LiveMetricsSample:
    cpu_pct: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0
    ram_pct: float = 0.0
    disk_free_gb: float = 0.0
    disk_total_gb: float = 0.0
    disk_pct: float = 0.0
    gpu_name: str = ""
    gpu_pct: float = 0.0
    vram_used_mb: int = 0
    vram_total_mb: int = 0
    has_nvidia: bool = False


class _MetricsWorker(QObject):
    sampled = Signal(object)

    def __init__(self, disk_path: Path) -> None:
        super().__init__()
        self._disk_path = disk_path

    def sample_once(self) -> None:
        sample = LiveMetricsSample()
        # 1. CPU & RAM
        try:
            import psutil

            sample.cpu_pct = float(psutil.cpu_percent(interval=None))
            vm = psutil.virtual_memory()
            sample.ram_total_gb = vm.total / (1024**3)
            sample.ram_used_gb = (vm.total - vm.available) / (1024**3)
            sample.ram_pct = float(vm.percent)
        except Exception:
            try:
                if sys.platform == "win32":
                    import ctypes

                    class _MEMSTAT(ctypes.Structure):
                        _fields_ = [
                            ("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                        ]

                    ms = _MEMSTAT()
                    ms.dwLength = ctypes.sizeof(_MEMSTAT)
                    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                        sample.ram_total_gb = ms.ullTotalPhys / (1024**3)
                        sample.ram_used_gb = (ms.ullTotalPhys - ms.ullAvailPhys) / (1024**3)
                        sample.ram_pct = float(ms.dwMemoryLoad)
            except Exception:
                pass

        # 2. Disk
        try:
            target = self._disk_path if self._disk_path.exists() else Path.cwd()
            du = shutil.disk_usage(target)
            sample.disk_total_gb = du.total / (1024**3)
            sample.disk_free_gb = du.free / (1024**3)
            sample.disk_pct = ((du.total - du.free) / du.total * 100.0) if du.total > 0 else 0.0
        except Exception:
            pass

        # 3. NVIDIA GPU thực tế qua nvidia-smi (tự nhận diện GPU trên máy, KHÔNG hardcode)
        try:
            smi = shutil.which("nvidia-smi")
            if smi:
                out = subprocess.check_output(
                    [
                        smi,
                        "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                        "--format=csv,noheader,nounits",
                    ],
                    stderr=subprocess.DEVNULL,
                    timeout=1.2,
                    text=True,
                    **no_window_kwargs(),
                ).strip()
                if out:
                    parts = [p.strip() for p in out.splitlines()[0].split(",")]
                    if len(parts) >= 4:
                        sample.has_nvidia = True
                        sample.gpu_name = parts[0]
                        sample.gpu_pct = float(parts[1])
                        sample.vram_used_mb = int(float(parts[2]))
                        sample.vram_total_mb = int(float(parts[3]))
        except Exception:
            pass

        self.sampled.emit(sample)


class HardwareLiveMonitor(QObject):
    """Đọc số liệu CPU/GPU/RAM/Ổ cứng mỗi 2 giây ở luồng phụ, tự động dừng khi tab bị ẩn."""

    metrics_updated = Signal(object)

    def __init__(self, disk_path: Path, interval_ms: int = 2000, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._disk_path = disk_path
        self._running = False
        self._thread: QThread | None = None
        self._worker: _MetricsWorker | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(max(1200, int(interval_ms)))
        self._timer.timeout.connect(self._request_sample)

    def start(self) -> None:
        if self._running or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        self._running = True
        self._thread = QThread()
        self._worker = _MetricsWorker(self._disk_path)
        self._worker.moveToThread(self._thread)
        self._worker.sampled.connect(self.metrics_updated.emit)
        self._thread.start()
        self._timer.start()
        self._request_sample()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        if self._thread is not None:
            try:
                if self._thread.isRunning():
                    self._thread.quit()
                    self._thread.wait(800)
            except RuntimeError:
                pass
            self._thread = None
            self._worker = None

    def _request_sample(self) -> None:
        if self._worker is not None and self._running:
            QTimer.singleShot(0, self._worker.sample_once)
