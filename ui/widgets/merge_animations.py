from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".ts", ".m4v", ".flv", ".wmv"}


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def _ease_out_cubic(t: float) -> float:
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp(t)
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


class AnimatedPushButton(QPushButton):
    """Nút bấm 2D hiện đại có hiệu ứng Hover mượt 180ms và Click Scale 0.97."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._scale = 1.0
        self._animations_enabled = True
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._scale_anim = QVariantAnimation(self)
        self._scale_anim.setDuration(140)
        self._scale_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scale_anim.valueChanged.connect(self._on_scale_changed)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled:
            self._scale_anim.stop()
            self._scale = 1.0
            self.update()

    def _animate_scale(self, target: float) -> None:
        if not self._animations_enabled:
            return
        self._scale_anim.stop()
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def _on_scale_changed(self, val: Any) -> None:
        self._scale = float(val)
        self.update()

    def mousePressEvent(self, event) -> None:
        self._animate_scale(0.97)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._animate_scale(1.0)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        if abs(self._scale - 1.0) < 0.002:
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        p.translate(cx, cy)
        p.scale(self._scale, self._scale)
        p.translate(-cx, -cy)
        p.end()
        super().paintEvent(event)


class AnimatedMergeIconWidget(QWidget):
    """Icon 2D Vector động: 3 đoạn phim trượt vào nhau thành 1 cuộn phim + nút Play ở giữa (chu kỳ 4.8s).

    - Hover: phóng nhẹ 105% (180ms EaseOut) và chuyển điểm nhấn đỏ thương hiệu.
    - Tự dừng khi ẩn hoặc khi người dùng tắt hiệu ứng trong Settings.
    """

    def __init__(self, size: int = 56, accent_hex: str = "#FF0033", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = QColor(accent_hex)
        self._phase = 0.0
        self._hover = 0.0
        self._animations_enabled = True
        self._heavy_mode = False
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._loop_anim = QVariantAnimation(self)
        self._loop_anim.setStartValue(0.0)
        self._loop_anim.setEndValue(1.0)
        self._loop_anim.setDuration(4800)  # 4.8s mượt mà
        self._loop_anim.setLoopCount(-1)
        self._loop_anim.valueChanged.connect(self._on_phase)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover)

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self._sync_running()

    def set_heavy_mode(self, heavy: bool) -> None:
        self._heavy_mode = bool(heavy)
        self._sync_running()

    def is_animating(self) -> bool:
        return self._loop_anim.state() == QVariantAnimation.State.Running

    def _sync_running(self) -> None:
        if self._animations_enabled and (not self._heavy_mode) and self.isVisible():
            if self._loop_anim.state() != QVariantAnimation.State.Running:
                self._loop_anim.start()
        else:
            if self._loop_anim.state() == QVariantAnimation.State.Running:
                self._loop_anim.stop()
            self._phase = 0.58  # Trạng thái đẹp nhất: đã ghép + hiện nút Play
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_running()

    def hideEvent(self, event) -> None:
        self._loop_anim.stop()
        super().hideEvent(event)

    def enterEvent(self, event) -> None:
        if self._animations_enabled:
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        else:
            self._hover = 1.0
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._animations_enabled:
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        else:
            self._hover = 0.0
            self.update()
        super().leaveEvent(event)

    def _on_phase(self, val: Any) -> None:
        self._phase = float(val)
        self.update()

    def _on_hover(self, val: Any) -> None:
        self._hover = float(val)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0

        # Hover scale 105%
        scale = 1.0 + 0.05 * self._hover
        p.translate(cx, cy)
        p.scale(scale, scale)
        p.translate(-cx, -cy)

        # Nền khung icon tối bo góc
        bg_rect = QRectF(3, 3, w - 6, h - 6)
        p.setBrush(QColor("#141418"))
        border_col = QColor(self._accent) if self._hover > 0.35 else QColor("#303038")
        border_col.setAlpha(220 if self._hover > 0.35 else 180)
        p.setPen(QPen(border_col, 1.3))
        p.drawRoundedRect(bg_rect, 12, 12)

        # Tính toán độ ghép (merge_t: 0 = tách rời, 1 = hợp nhất) & độ hiện nút Play
        t = self._phase
        if t < 0.36:
            merge_t = _ease_in_out_cubic(t / 0.36)
            play_alpha = 0.0
            seam_glow = 0.0
        elif t < 0.50:
            merge_t = 1.0
            k = (t - 0.36) / 0.14
            play_alpha = _ease_out_cubic(k)
            seam_glow = math.sin(k * math.pi)
        elif t < 0.82:
            merge_t = 1.0
            play_alpha = 1.0
            seam_glow = 0.0
        else:
            k = (t - 0.82) / 0.18
            merge_t = 1.0 - _ease_in_out_cubic(k)
            play_alpha = max(0.0, 1.0 - k * 2.2)
            seam_glow = 0.0

        # 3 đoạn phim trượt vào nhau
        seg_w = w * 0.19
        seg_h = h * 0.44
        gap = (1.0 - merge_t) * (w * 0.075)
        y0 = (h - seg_h) / 2.0
        mid_x = cx - seg_w / 2.0
        left_x = mid_x - seg_w - gap
        right_x = mid_x + seg_w + gap

        stroke_col = QColor(
            int(240 + (self._accent.red() - 240) * self._hover),
            int(240 + (self._accent.green() - 240) * self._hover),
            int(245 + (self._accent.blue() - 245) * self._hover),
        )
        fill_col = QColor(self._accent)
        fill_col.setAlpha(int(26 + 34 * merge_t + 30 * self._hover))

        if merge_t > 0.96:
            # Hợp nhất thành 1 cuộn phim duy nhất
            unified = QRectF(left_x, y0, seg_w * 3.0, seg_h)
            p.setBrush(fill_col)
            p.setPen(QPen(stroke_col, 1.8))
            p.drawRoundedRect(unified, 6, 6)
            # Đục lỗ phim trên & dưới tinh tế
            hole_pen = QPen(QColor(255, 255, 255, 90), 1.2)
            p.setPen(hole_pen)
            for i in range(4):
                hx = unified.left() + 5 + i * ((unified.width() - 10) / 3.0)
                p.drawLine(QPointF(hx - 1.5, unified.top() + 3.2), QPointF(hx + 1.5, unified.top() + 3.2))
                p.drawLine(QPointF(hx - 1.5, unified.bottom() - 3.2), QPointF(hx + 1.5, unified.bottom() - 3.2))
        else:
            p.setBrush(fill_col)
            p.setPen(QPen(stroke_col, 1.7))
            for idx, sx in enumerate((left_x, mid_x, right_x)):
                dy = (1.0 - merge_t) * (3.0 if idx == 1 else -2.0)
                p.drawRoundedRect(QRectF(sx, y0 + dy, seg_w, seg_h), 4, 4)

        # Điểm nối phát sáng đỏ nhẹ khi vừa khít
        if seam_glow > 0.02:
            gcol = QColor(self._accent)
            gcol.setAlpha(int(210 * seam_glow))
            p.setPen(QPen(gcol, 2.0))
            p.drawLine(QPointF(mid_x, y0 + 2), QPointF(mid_x, y0 + seg_h - 2))
            p.drawLine(QPointF(mid_x + seg_w, y0 + 2), QPointF(mid_x + seg_w, y0 + seg_h - 2))

        # Nút Play ở giữa sau khi ghép
        if play_alpha > 0.02:
            p_col = QColor(self._accent)
            p_col.setAlpha(int(255 * play_alpha))
            p.setBrush(p_col)
            p.setPen(Qt.PenStyle.NoPen)
            pr = w * 0.125 * (0.85 + 0.15 * play_alpha)
            tri = QPolygonF([
                QPointF(cx - pr * 0.55, cy - pr * 0.78),
                QPointF(cx + pr * 0.95, cy),
                QPointF(cx - pr * 0.55, cy + pr * 0.78),
            ])
            p.drawPolygon(tri)


class AnimatedDropZoneWidget(QWidget):
    """Vùng kéo thả video có minh họa thumbnail kết nối, viền nét đứt chạy & hiệu ứng thả mượt."""

    files_dropped = Signal(list)
    clicked = Signal()

    def __init__(self, accent_hex: str = "#FF0033", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(112)
        self.setMaximumHeight(132)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent = QColor(accent_hex)
        self._dash_offset = 0.0
        self._pulse_t = 0.0
        self._is_dragging = False
        self._drop_flight = 0.0
        self._animations_enabled = True
        self._heavy_mode = False

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS nhẹ nhàng
        self._timer.timeout.connect(self._tick)

        self._drop_anim = QVariantAnimation(self)
        self._drop_anim.setStartValue(0.0)
        self._drop_anim.setEndValue(1.0)
        self._drop_anim.setDuration(420)
        self._drop_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._drop_anim.valueChanged.connect(self._on_drop_anim)
        self._drop_anim.finished.connect(self._on_drop_done)

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self._sync_timer()

    def set_heavy_mode(self, heavy: bool) -> None:
        self._heavy_mode = bool(heavy)
        self._sync_timer()

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def _sync_timer(self) -> None:
        if self._animations_enabled and (not self._heavy_mode) and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._dash_offset = (self._dash_offset + (0.9 if self._is_dragging else 0.45)) % 24.0
        self._pulse_t = (self._pulse_t + 0.04) % (math.pi * 2.0)
        self.update()

    def _on_drop_anim(self, val: Any) -> None:
        self._drop_flight = float(val)
        self.update()

    def _on_drop_done(self) -> None:
        self._drop_flight = 0.0
        self.update()

    def trigger_drop_feedback(self) -> None:
        if self._animations_enabled:
            self._drop_anim.stop()
            self._drop_anim.start()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            urls = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            if any(p.suffix.lower() in VIDEO_EXTS for p in urls):
                self._is_dragging = True
                self.update()
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._is_dragging = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._is_dragging = False
        paths: list[Path] = []
        for u in event.mimeData().urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                    paths.append(p)
        if paths:
            self.trigger_drop_feedback()
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(2, 2, self.width() - 4, self.height() - 4)

        # Nền sáng đỏ mờ khi kéo video vào
        if self._is_dragging:
            bg = QColor(self._accent)
            bg.setAlpha(36)
        else:
            bg = QColor("#151519")
            bg.setAlpha(235)
        p.setBrush(bg)

        # Viền nét đứt chuyển động nhẹ
        pen_col = QColor(self._accent) if self._is_dragging else QColor("#454550")
        pen_col.setAlpha(235 if self._is_dragging else 185)
        pen = QPen(pen_col, 1.6, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([6, 6])
        pen.setDashOffset(self._dash_offset)
        p.setPen(pen)
        p.drawRoundedRect(rect, 12, 12)

        # Minh họa động 3 thumbnail đang kết nối nhau bên trái-giữa
        cx = self.width() / 2.0
        top_y = 18.0
        card_w, card_h = 46.0, 30.0
        osc = math.sin(self._pulse_t) * 2.5 if not self._is_dragging else 0.0
        flight_scale = 1.0 - 0.35 * self._drop_flight
        flight_dy = 26.0 * self._drop_flight

        p.save()
        p.translate(cx, top_y + card_h / 2.0 + flight_dy)
        p.scale(flight_scale, flight_scale)
        p.translate(-cx, -(top_y + card_h / 2.0))

        gap = 12.0 - osc
        xs = [cx - card_w * 1.5 - gap, cx - card_w * 0.5, cx + card_w * 0.5 + gap]

        # Đường kết nối đỏ mảnh giữa các thumbnail
        link_col = QColor(self._accent)
        link_col.setAlpha(int((180 if self._is_dragging else 130) * (1.0 - self._drop_flight)))
        p.setPen(QPen(link_col, 1.8))
        p.drawLine(QPointF(xs[0] + card_w, top_y + card_h / 2.0), QPointF(xs[1], top_y + card_h / 2.0))
        p.drawLine(QPointF(xs[1] + card_w, top_y + card_h / 2.0), QPointF(xs[2], top_y + card_h / 2.0))

        # Vẽ 3 thẻ thumbnail nhỏ
        for idx, x in enumerate(xs):
            r = QRectF(x, top_y, card_w, card_h)
            c_fill = QColor("#202028")
            c_fill.setAlpha(int(255 * (1.0 - 0.6 * self._drop_flight)))
            p.setBrush(c_fill)
            c_bdr = QColor(self._accent) if (idx == 1 or self._is_dragging) else QColor("#3F3F4A")
            c_bdr.setAlpha(int(230 * (1.0 - 0.5 * self._drop_flight)))
            p.setPen(QPen(c_bdr, 1.3))
            p.drawRoundedRect(r, 6, 6)
            # Nút Play mini ở thẻ giữa
            if idx == 1:
                p.setBrush(QColor(self._accent))
                p.setPen(Qt.PenStyle.NoPen)
                tri = QPolygonF([
                    QPointF(r.center().x() - 3.5, r.center().y() - 5.0),
                    QPointF(r.center().x() + 5.5, r.center().y()),
                    QPointF(r.center().x() - 3.5, r.center().y() + 5.0),
                ])
                p.drawPolygon(tri)
        p.restore()

        # Chữ hướng dẫn gọn gàng
        font_main = QFont("Segoe UI", 10)
        font_main.setBold(True)
        p.setFont(font_main)
        p.setPen(QColor("#FFFFFF"))
        title_txt = "Thả video vào đây để thêm vào danh sách ghép" if self._is_dragging else "Kéo thả nhiều video vào đây hoặc nhấn để chọn file"
        p.drawText(QRectF(12, top_y + card_h + 12, self.width() - 24, 22), Qt.AlignmentFlag.AlignCenter, title_txt)

        font_sub = QFont("Segoe UI", 9)
        p.setFont(font_sub)
        p.setPen(QColor("#A1A1AA"))
        p.drawText(
            QRectF(12, top_y + card_h + 33, self.width() - 24, 20),
            Qt.AlignmentFlag.AlignCenter,
            "Hỗ trợ MP4 · MKV · MOV · AVI · WEBM · Giữ nguyên âm thanh & phụ đề",
        )


class ShimmerProgressBar(QWidget):
    """Thanh tiến trình Gradient #FF0033 → #FF4565 có ánh sáng Shimmer chạy khi đang xử lý."""

    def __init__(self, accent_hex: str = "#FF0033", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(16)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._value = 0.0  # 0..100
        self._accent = QColor(accent_hex)
        self._accent_light = QColor("#FF4565") if accent_hex.upper() in ("#FF0033", "#FF1744") else QColor(accent_hex).lighter(128)
        self._shimmer_pos = -0.3
        self._running = False
        self._paused = False
        self._animations_enabled = True

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self._accent_light = QColor("#FF4565") if accent_hex.upper() in ("#FF0033", "#FF1744") else QColor(accent_hex).lighter(128)
        self.update()

    def set_value(self, percent: float) -> None:
        self._value = _clamp(percent, 0.0, 100.0)
        self.update()

    def value(self) -> float:
        return self._value

    def set_running(self, running: bool, paused: bool = False) -> None:
        self._running = bool(running)
        self._paused = bool(paused)
        self._sync_timer()
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self._sync_timer()

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def _sync_timer(self) -> None:
        if self._animations_enabled and self._running and (not self._paused) and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._shimmer_pos += 0.035
        if self._shimmer_pos > 1.35:
            self._shimmer_pos = -0.35
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        # Track tối
        p.setBrush(QColor("#1E1E24"))
        p.setPen(QPen(QColor("#303038"), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), r, r)

        fill_w = (w - 2.0) * (self._value / 100.0)
        if fill_w > 2.0:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(1.0, 1.0, fill_w, h - 2.0), r - 1.0, r - 1.0)
            p.save()
            p.setClipPath(clip)

            grad = QLinearGradient(0, 0, max(fill_w, 1.0), 0)
            grad.setColorAt(0.0, self._accent)
            grad.setColorAt(1.0, self._accent_light)
            p.fillRect(QRectF(1.0, 1.0, fill_w, h - 2.0), grad)

            # Ánh sáng Shimmer chạy nhẹ khi đang xử lý (dừng khi paused)
            if self._running and (not self._paused) and self._animations_enabled:
                sx = self._shimmer_pos * fill_w
                sw = max(44.0, fill_w * 0.25)
                sgrad = QLinearGradient(sx - sw, 0, sx + sw, 0)
                sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sgrad.setColorAt(0.5, QColor(255, 255, 255, 95))
                sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.fillRect(QRectF(1.0, 1.0, fill_w, h - 2.0), sgrad)
            p.restore()


class MergeFilmstripPreviewWidget(QWidget):
    """Khu vực Animation Preview trực quan cho quá trình ghép video:

    - Nền Animated Mesh Gradient đen–đỏ (8–15%) + đường kết nối mảnh.
    - Các tập video dạng Filmstrip nằm ngang (có thumbnail thật).
    - Khi ghép: đường quét ánh sáng đỏ bám sát % FFmpeg thật, điểm kết nối phát sáng đỏ 300ms.
    - Khi hoàn thành: hợp nhất thành 1 đoạn phim dài thống nhất + dấu tích Stroke Animation.
    """

    def __init__(self, accent_hex: str = "#FF0033", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._accent = QColor(accent_hex)
        self._clips: list[dict[str, Any]] = []  # {name, duration, pixmap, status}
        self._state: str = "idle"  # idle | ready | merging | paused | completed
        self._progress: float = 0.0  # 0..100 thực tế từ FFmpeg
        self._active_clip_idx: int = -1
        self._last_seam_idx: int = -1
        self._seam_flash_idx: int = -1
        self._seam_flash_alpha: float = 0.0
        self._check_progress: float = 0.0
        self._mesh_t: float = 0.0
        self._animations_enabled: bool = True
        self._heavy_mode: bool = False

        self._mesh_timer = QTimer(self)
        self._mesh_timer.setInterval(45)
        self._mesh_timer.timeout.connect(self._tick_mesh)

        # Điểm kết nối phát sáng đỏ 300ms
        self._seam_anim = QVariantAnimation(self)
        self._seam_anim.setStartValue(1.0)
        self._seam_anim.setEndValue(0.0)
        self._seam_anim.setDuration(300)
        self._seam_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._seam_anim.valueChanged.connect(self._on_seam_flash)

        # Stroke Animation vẽ dấu tích khi hoàn thành
        self._check_anim = QVariantAnimation(self)
        self._check_anim.setStartValue(0.0)
        self._check_anim.setEndValue(1.0)
        self._check_anim.setDuration(480)
        self._check_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._check_anim.valueChanged.connect(self._on_check_progress)

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self._sync_timer()
        self.update()

    def set_heavy_mode(self, heavy: bool) -> None:
        self._heavy_mode = bool(heavy)
        self._mesh_timer.setInterval(110 if heavy else 45)
        self._sync_timer()

    def is_animating(self) -> bool:
        return self._mesh_timer.isActive()

    def _sync_timer(self) -> None:
        should_run = (
            self._animations_enabled
            and self.isVisible()
            and self._state != "paused"
        )
        if should_run:
            if not self._mesh_timer.isActive():
                self._mesh_timer.start()
        else:
            self._mesh_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._mesh_timer.stop()
        self._seam_anim.stop()
        self._check_anim.stop()
        super().hideEvent(event)

    def set_clips(self, clips_data: list[dict[str, Any]]) -> None:
        """Cập nhật danh sách tập video (name, duration, thumb_path, status)."""
        parsed: list[dict[str, Any]] = []
        for c in clips_data:
            pm = c.get("pixmap")
            if pm is None and c.get("thumb_path"):
                tp = Path(c["thumb_path"])
                if tp.exists():
                    loaded = QPixmap(str(tp))
                    if not loaded.isNull():
                        pm = loaded
            parsed.append({
                "name": str(c.get("name", "Video")),
                "duration": float(c.get("duration", 0.0)),
                "pixmap": pm,
                "status": str(c.get("status", "pending")),
            })
        self._clips = parsed
        if self._state not in ("merging", "paused"):
            self._state = "ready" if len(self._clips) >= 2 else "idle"
            self._progress = 0.0
            self._check_progress = 0.0
            self._last_seam_idx = -1
        self.update()

    def set_merge_state(self, state: str, progress: float = 0.0, active_index: int = -1) -> None:
        """Cập nhật trạng thái thật từ FFmpeg (idle | ready | merging | paused | completed)."""
        prev_state = self._state
        self._state = state
        self._progress = _clamp(progress, 0.0, 100.0)
        self._active_clip_idx = active_index

        # Kích hoạt điểm nối phát sáng đỏ 300ms khi vừa bước sang tập tiếp theo
        if state == "merging" and active_index > 0 and active_index != self._last_seam_idx:
            self._last_seam_idx = active_index
            self._seam_flash_idx = active_index - 1
            if self._animations_enabled:
                self._seam_anim.stop()
                self._seam_anim.start()
            else:
                self._seam_flash_alpha = 0.0

        # Khi vừa hoàn thành -> chạy Stroke Animation dấu tích
        if state == "completed" and prev_state != "completed":
            self._progress = 100.0
            if self._animations_enabled:
                self._check_progress = 0.0
                self._check_anim.stop()
                self._check_anim.start()
            else:
                self._check_progress = 1.0

        self._sync_timer()
        self.update()

    def _tick_mesh(self) -> None:
        self._mesh_t = (self._mesh_t + 0.018) % (math.pi * 2.0)
        self.update()

    def _on_seam_flash(self, val: Any) -> None:
        self._seam_flash_alpha = float(val)
        self.update()

    def _on_check_progress(self, val: Any) -> None:
        self._check_progress = float(val)
        self.update()

    def _draw_mesh_background(self, p: QPainter, rect: QRectF) -> None:
        # Nền đen sâu bo góc
        p.setBrush(QColor("#0F0F13"))
        p.setPen(QPen(QColor("#2E2E36"), 1.0))
        p.drawRoundedRect(rect, 12, 12)

        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(1, 1, -1, -1), 11, 11)
        p.save()
        p.setClipPath(clip)

        # 2 vùng ánh sáng đỏ chuyển động chậm cường độ 8–15%
        w, h = rect.width(), rect.height()
        x1 = w * (0.22 + 0.14 * math.sin(self._mesh_t))
        y1 = h * (0.28 + 0.16 * math.cos(self._mesh_t * 0.8))
        g1 = QRadialGradient(QPointF(x1, y1), max(w, h) * 0.48)
        c1 = QColor(self._accent)
        c1.setAlpha(34 if self._state == "merging" else 24)  # ~10–13%
        g1.setColorAt(0.0, c1)
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(rect, g1)

        x2 = w * (0.78 + 0.12 * math.cos(self._mesh_t * 0.7))
        y2 = h * (0.74 + 0.14 * math.sin(self._mesh_t * 0.9))
        g2 = QRadialGradient(QPointF(x2, y2), max(w, h) * 0.42)
        c2 = QColor(self._accent)
        c2.setAlpha(26 if self._state == "merging" else 18)  # ~8–10%
        g2.setColorAt(0.0, c2)
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(rect, g2)

        # Đường kết nối mảnh phía sau tạo cảm giác hội tụ
        line_col = QColor(self._accent)
        line_col.setAlpha(36)
        p.setPen(QPen(line_col, 1.0))
        cy = rect.center().y()
        p.drawLine(QPointF(rect.left() + 18, cy), QPointF(rect.right() - 18, cy))
        p.restore()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        self._draw_mesh_background(p, rect)

        w, h = rect.width(), rect.height()
        # Nhãn góc trên trái
        font_hdr = QFont("Segoe UI", 9)
        font_hdr.setBold(True)
        p.setFont(font_hdr)
        p.setPen(QColor("#A1A1AA"))
        state_titles = {
            "idle": "MÔ PHỎNG GHÉP VIDEO · THÊM ÍT NHẤT 2 TẬP ĐỂ XEM TIMELINE",
            "ready": f"SẴN SÀNG GHÉP {len(self._clips)} TẬP VIDEO THÀNH 1 ĐOẠN PHIM THỐNG NHẤT",
            "merging": f"ĐANG GHÉP VIDEO TRỰC TIẾP · {self._progress:.1f}%",
            "paused": f"ĐÃ TẠM DỪNG · {self._progress:.1f}%",
            "completed": "GHÉP VIDEO THÀNH CÔNG · ĐÃ HỢP NHẤT HOÀN CHỈNH",
        }
        p.drawText(QRectF(16, 10, w - 32, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, state_titles.get(self._state, ""))

        if not self._clips:
            # Minh họa 3 khung phim trống nhẹ nhàng đang chờ nhập
            strip_h = 74.0
            y0 = (h - strip_h) / 2.0 + 10.0
            seg_w = min(130.0, (w - 96.0) / 3.0)
            gap = 18.0
            start_x = (w - (seg_w * 3.0 + gap * 2.0)) / 2.0
            for i in range(3):
                sx = start_x + i * (seg_w + gap)
                sr = QRectF(sx, y0, seg_w, strip_h)
                p.setBrush(QColor(26, 26, 32, 180))
                p.setPen(QPen(QColor("#363642"), 1.2, Qt.PenStyle.DashLine))
                p.drawRoundedRect(sr, 8, 8)
                p.setPen(QColor("#71717A"))
                p.drawText(sr, Qt.AlignmentFlag.AlignCenter, f"Đoạn {i + 1}")
            return

        # Vẽ Filmstrip nằm ngang
        margin_x = 22.0
        avail_w = max(120.0, w - margin_x * 2.0)
        strip_h = min(104.0, max(72.0, h - 86.0))
        y0 = (h - strip_h) / 2.0 + 10.0
        n = len(self._clips)

        # Khoảng hở co dần về 0 khi đang ghép / hoàn thành
        if self._state == "completed":
            gap = 0.0
        elif self._state in ("merging", "paused"):
            gap = max(0.0, 8.0 * (1.0 - self._progress / 100.0))
        else:
            gap = 8.0 if n <= 8 else 4.0

        total_dur = sum(max(0.5, float(c["duration"]) or 1.0) for c in self._clips)
        usable_w = max(60.0, avail_w - gap * (n - 1))

        x_cur = margin_x
        clip_rects: list[QRectF] = []
        for c in self._clips:
            weight = max(0.5, float(c["duration"]) or 1.0) / total_dur
            cw = max(24.0, usable_w * weight)
            clip_rects.append(QRectF(x_cur, y0, cw, strip_h))
            x_cur += cw + gap

        # Chuẩn hóa lại để vừa khít avail_w nếu có nhiều clip nhỏ
        actual_span = clip_rects[-1].right() - margin_x
        if actual_span > avail_w and actual_span > 1:
            ratio = avail_w / actual_span
            x_cur = margin_x
            scaled_rects: list[QRectF] = []
            for r in clip_rects:
                nw = max(14.0, r.width() * ratio)
                scaled_rects.append(QRectF(x_cur, y0, nw, strip_h))
                x_cur += nw + gap * ratio
            clip_rects = scaled_rects

        timeline_left = clip_rects[0].left()
        timeline_right = clip_rects[-1].right()
        scan_x = timeline_left + (timeline_right - timeline_left) * (self._progress / 100.0)

        # Vẽ từng đoạn phim trong Filmstrip
        font_clip = QFont("Segoe UI", 8)
        font_clip.setBold(True)
        for i, (c, sr) in enumerate(zip(self._clips, clip_rects)):
            done_clip = (
                self._state == "completed"
                or (self._state in ("merging", "paused") and sr.right() <= scan_x + 2.0)
                or c["status"] == "done"
            )
            active_clip = (
                self._state in ("merging", "paused")
                and (i == self._active_clip_idx or (sr.left() <= scan_x <= sr.right()))
            )

            rad = 0.0 if self._state == "completed" else 6.0
            clip_path = QPainterPath()
            clip_path.addRoundedRect(sr, rad, rad)
            p.save()
            p.setClipPath(clip_path)

            # Nền thumbnail thật hoặc tối
            pm: QPixmap | None = c.get("pixmap")
            if pm is not None and not pm.isNull():
                p.drawPixmap(sr.toRect(), pm)
                # Lớp phủ tối nhẹ để chữ dễ đọc
                p.fillRect(sr, QColor(10, 10, 14, 95 if not done_clip else 65))
            else:
                p.fillRect(sr, QColor("#1D1D24" if not done_clip else "#231419"))

            # Răng cưa cuộn phim trên & dưới
            p.fillRect(QRectF(sr.left(), sr.top(), sr.width(), 10), QColor(8, 8, 10, 185))
            p.fillRect(QRectF(sr.left(), sr.bottom() - 10, sr.width(), 10), QColor(8, 8, 10, 185))
            p.setBrush(QColor("#3F3F4A"))
            p.setPen(Qt.PenStyle.NoPen)
            hx = sr.left() + 6.0
            while hx < sr.right() - 6.0:
                p.drawRoundedRect(QRectF(hx, sr.top() + 3, 5, 4), 1, 1)
                p.drawRoundedRect(QRectF(hx, sr.bottom() - 7, 5, 4), 1, 1)
                hx += 13.0

            # Nhãn tập + thời lượng
            if sr.width() >= 48:
                p.setFont(font_clip)
                p.setPen(QColor("#FFFFFF"))
                short_name = c["name"]
                if len(short_name) > 14:
                    short_name = short_name[:12] + "…"
                p.drawText(
                    QRectF(sr.left() + 6, sr.top() + 14, sr.width() - 12, 18),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    f"#{i + 1} {short_name}",
                )
                dur = float(c["duration"])
                if dur > 0:
                    p.setPen(QColor("#D4D4D8"))
                    p.drawText(
                        QRectF(sr.left() + 6, sr.bottom() - 28, sr.width() - 12, 16),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        f"{dur:.1f}s",
                    )
            p.restore()

            # Viền từng đoạn (khi chưa hợp nhất hoàn toàn)
            if self._state != "completed":
                if active_clip:
                    bcol = QColor(self._accent)
                    bw = 1.8
                elif done_clip:
                    bcol = QColor("#22C55E")
                    bcol.setAlpha(185)
                    bw = 1.4
                else:
                    bcol = QColor("#383844")
                    bw = 1.1
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(bcol, bw))
                p.drawRoundedRect(sr, rad, rad)

        # Nếu đã hoàn thành: viền đỏ thống nhất bao toàn bộ dải phim + dấu tích Stroke Animation
        if self._state == "completed":
            unified = QRectF(timeline_left, y0, timeline_right - timeline_left, strip_h)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(self._accent, 2.0))
            p.drawRoundedRect(unified, 8, 8)

            # Vòng tròn gọn + dấu tích Stroke Animation ở giữa
            c_center = unified.center()
            rad_c = 22.0
            p.setBrush(QColor(15, 15, 19, 225))
            p.setPen(QPen(self._accent, 2.2))
            p.drawEllipse(c_center, rad_c, rad_c)

            if self._check_progress > 0.01:
                chk_path = QPainterPath()
                p1 = QPointF(c_center.x() - 9.0, c_center.y() + 0.5)
                p2 = QPointF(c_center.x() - 2.5, c_center.y() + 7.5)
                p3 = QPointF(c_center.x() + 10.5, c_center.y() - 7.5)
                chk_path.moveTo(p1)
                chk_path.lineTo(p2)
                chk_path.lineTo(p3)

                # Vẽ theo phần trăm đường cong (Stroke Animation mượt)
                sub = QPainterPath()
                steps = max(4, int(28 * self._check_progress))
                sub.moveTo(chk_path.pointAtPercent(0.0))
                for s in range(1, steps + 1):
                    pct = min(1.0, (s / 28.0))
                    if pct <= self._check_progress:
                        sub.lineTo(chk_path.pointAtPercent(pct))
                sub.lineTo(chk_path.pointAtPercent(min(1.0, self._check_progress)))

                pen_chk = QPen(QColor("#FFFFFF"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen_chk)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(sub)

        # Điểm kết nối phát sáng đỏ nhẹ trong 300ms
        if self._seam_flash_alpha > 0.02 and 0 <= self._seam_flash_idx < len(clip_rects) - 1:
            sx = (clip_rects[self._seam_flash_idx].right() + clip_rects[self._seam_flash_idx + 1].left()) / 2.0
            glow = QRadialGradient(QPointF(sx, y0 + strip_h / 2.0), strip_h * 0.65)
            gc = QColor(self._accent)
            gc.setAlpha(int(180 * self._seam_flash_alpha))
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(sx - 28, y0 - 8, 56, strip_h + 16), glow)
            p.setPen(QPen(gc, 2.5))
            p.drawLine(QPointF(sx, y0 - 2), QPointF(sx, y0 + strip_h + 2))

        # Đường quét ánh sáng đỏ bám sát tiến trình FFmpeg thực tế
        if self._state in ("merging", "paused"):
            scan_grad = QLinearGradient(scan_x - 22, 0, scan_x + 8, 0)
            sc0 = QColor(self._accent)
            sc0.setAlpha(0)
            sc1 = QColor(self._accent)
            sc1.setAlpha(120 if self._state == "merging" else 65)
            scan_grad.setColorAt(0.0, sc0)
            scan_grad.setColorAt(0.8, sc1)
            scan_grad.setColorAt(1.0, sc0)
            p.fillRect(QRectF(scan_x - 22, y0 - 6, 30, strip_h + 12), scan_grad)

            p.setPen(QPen(self._accent, 2.2))
            p.drawLine(QPointF(scan_x, y0 - 8), QPointF(scan_x, y0 + strip_h + 8))
            # Đầu tam giác đỏ phía trên đường quét
            p.setBrush(self._accent)
            p.setPen(Qt.PenStyle.NoPen)
            head = QPolygonF([
                QPointF(scan_x - 5.5, y0 - 14),
                QPointF(scan_x + 5.5, y0 - 14),
                QPointF(scan_x, y0 - 6),
            ])
            p.drawPolygon(head)
