from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from core.branding import get_branding, render_brand_logo_pixmap


class Demo98PixelSplashScreen(QWidget):
    """Màn hình khởi động DEMO98 / D98 TECHNOLOGY với lá bài Át cơ (A ♥) lơ lửng,
    thanh loading công nghệ có tia năng lượng chạy & lá bài mini xoay 3D ở đầu thanh tiến trình."""

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._brand = get_branding()
        self._version = app_version
        self._progress: float = 0.0
        self._target_progress: float = 15.0
        self._status: str = "INITIALIZING SYSTEM..."
        self._custom_status: str = ""
        self._phase: float = 0.0  # Bộ đếm pha hoạt ảnh 60fps

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.SplashScreen
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(760, 420)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(25)  # ~40fps mượt mà, cực nhẹ CPU
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def _tick(self) -> None:
        self._phase += 0.06
        if self._progress < self._target_progress:
            self._progress = min(self._target_progress, self._progress + max(1.2, (self._target_progress - self._progress) * 0.25))
        self.update()

    def set_progress(self, pct: int, status: str = "") -> None:
        val = max(0, min(100, int(pct)))
        self._target_progress = float(val)
        if val >= self._progress:
            self._progress = float(val)
        if status:
            self._custom_status = status
        else:
            self._custom_status = ""
        self._status = self._status_for(val)
        self.update()

    def _status_for(self, value: int) -> str:
        if self._custom_status:
            return self._custom_status
        if value < 25:
            return "INITIALIZING SYSTEM..."
        if value < 50:
            return "LOADING MODULES..."
        if value < 75:
            return "OPTIMIZING ENGINE..."
        if value < 100:
            return "STARTING APPLICATION..."
        return "SYSTEM READY"

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._anim_timer.stop()
        super().closeEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        card_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

        # 1. Nền khung bo góc 18px + Gradient 125deg (#080808 -> #1c080d -> #450b16)
        clip = QPainterPath()
        clip.addRoundedRect(card_rect, 18.0, 18.0)
        p.setClipPath(clip)

        bg = QLinearGradient(0.0, 0.0, w * 0.88, h)
        bg.setColorAt(0.15, QColor("#080808"))
        bg.setColorAt(0.60, QColor("#1c080d"))
        bg.setColorAt(1.00, QColor("#450b16"))
        p.fillRect(card_rect, bg)

        # Ánh sáng nền mờ phía sau lá bài Át cơ
        glow = QRadialGradient(QPointF(w - 160.0, 152.0), 170.0)
        glow.setColorAt(0.0, QColor(255, 22, 59, 52))
        glow.setColorAt(1.0, QColor(255, 22, 59, 0))
        p.fillRect(card_rect, glow)

        # 2. Nhãn thương hiệu + Logo vector D98 trên cùng bên trái
        d98_pm = render_brand_logo_pixmap(36, "#FF174D", "#00D9FF", variant="icon")
        p.drawPixmap(40, 24, d98_pm)
        f_brand = QFont("Segoe UI", 10, QFont.Weight.Bold)
        f_brand.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4.5)
        p.setFont(f_brand)
        p.setPen(QColor("#00D9FF"))
        p.drawText(QRectF(86.0, 30.0, 380.0, 24.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "D98 / TECHNOLOGY")

        # 3. Tiêu đề lớn: DEMO (trắng) + 98 (#ed1638) + phụ đề PROFESSIONAL TOOL SYSTEM
        f_hero = QFont("Segoe UI", 56, QFont.Weight.Black)
        f_hero.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -3.0)
        p.setFont(f_hero)
        fm_hero = p.fontMetrics()
        demo_w = fm_hero.horizontalAdvance("DEMO")
        p.setPen(QColor("#F5F7FA"))
        p.drawText(QPointF(40.0, 178.0), "DEMO")
        p.setPen(QColor("#FF174D"))
        p.drawText(QPointF(40.0 + demo_w - 2.0, 178.0), "98")

        f_sub = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        f_sub.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4.5)
        p.setFont(f_sub)
        p.setPen(QColor("#9CA3AF"))
        p.drawText(
            QRectF(42.0, 192.0, 480.0, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"VIETSUB  •  PROFESSIONAL TOOL SYSTEM  •  v{self._version}",
        )

        # 4. Lá bài Át cơ (A ♥) lơ lửng bên phải (floating Y + tilt 14°..18°)
        float_t = math.sin(self._phase * 0.9)
        float_y = -4.5 + float_t * 4.5
        tilt_deg = 16.0 - float_t * 2.0
        self._paint_ace_card(p, center=QPointF(w - 160.0, 152.0 + float_y), tilt_deg=tilt_deg)

        # 5. Khu vực thanh Loading công nghệ (bottom: 72px, left/right: 40px)
        bar_left = 40.0
        bar_w = w - 80.0
        bar_y = h - 78.0
        pct_int = int(round(self._progress))

        f_info = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        f_info.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(f_info)
        p.setPen(QColor("#f1f1f5"))
        p.drawText(QRectF(bar_left, bar_y - 26.0, bar_w - 70.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._status_for(pct_int))
        p.setPen(QColor("#ff405b"))
        p.drawText(QRectF(bar_left + bar_w - 70.0, bar_y - 26.0, 70.0, 20.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct_int}%")

        # Track 6px
        track_rect = QRectF(bar_left, bar_y, bar_w, 6.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 26))
        p.drawRoundedRect(track_rect, 3.0, 3.0)

        # Fill phát sáng + tia năng lượng chạy dọc thanh tiến trình
        fill_w = max(0.0, bar_w * (self._progress / 100.0))
        if fill_w > 1.0:
            fill_rect = QRectF(bar_left, bar_y, fill_w, 6.0)
            # Glow nhẹ quanh thanh fill
            p.setBrush(QColor(255, 20, 61, 65))
            p.drawRoundedRect(fill_rect.adjusted(-2.0, -3.0, 2.0, 3.0), 5.0, 5.0)

            fg = QLinearGradient(bar_left, bar_y, bar_left + fill_w, bar_y)
            fg.setColorAt(0.0, QColor("#740719"))
            fg.setColorAt(0.75, QColor("#ff1239"))
            fg.setColorAt(1.0, QColor("#ffffff"))
            p.setBrush(fg)
            p.drawRoundedRect(fill_rect, 3.0, 3.0)

            # Tia sáng energy chạy qua vùng fill
            p.save()
            ep = QPainterPath()
            ep.addRoundedRect(fill_rect, 3.0, 3.0)
            p.setClipPath(ep)
            sweep_pos = ((self._phase * 38.0) % (fill_w + 80.0)) - 60.0
            shimmer = QLinearGradient(bar_left + sweep_pos, bar_y, bar_left + sweep_pos + 60.0, bar_y)
            shimmer.setColorAt(0.0, QColor(255, 255, 255, 0))
            shimmer.setColorAt(0.5, QColor(255, 255, 255, 220))
            shimmer.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(shimmer)
            p.drawRect(QRectF(bar_left + sweep_pos, bar_y, 60.0, 6.0))
            p.restore()

        # Lá bài mini xoay 3D (rotateY) ở đầu thanh tiến trình (dừng xoay khi đạt 100%)
        self._paint_mini_loading_card(p, tip_x=bar_left + fill_w, tip_y=bar_y + 3.0, spinning=(pct_int < 100))

        # 6. Dòng cảm ơn dưới cùng
        f_thx = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        f_thx.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3.0)
        p.setFont(f_thx)
        p.setPen(QColor("#dddddd"))
        p.drawText(QRectF(0.0, h - 42.0, w, 24.0), Qt.AlignmentFlag.AlignCenter, "CẢM ƠN BẠN ĐÃ SỬ DỤNG TOOL")

        # Viền ngoài 1px #66202c
        p.setClipping(False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#66202c"), 1.2))
        p.drawRoundedRect(card_rect, 18.0, 18.0)
        p.end()

    def _paint_ace_card(self, p: QPainter, center: QPointF, tilt_deg: float) -> None:
        p.save()
        p.translate(center)
        p.rotate(tilt_deg)
        p.setOpacity(0.72)

        cw, ch = 150.0, 215.0
        r = QRectF(-cw / 2.0, -ch / 2.0, cw, ch)

        cg = QLinearGradient(r.topLeft(), r.bottomRight())
        cg.setColorAt(0.0, QColor("#42111c"))
        cg.setColorAt(1.0, QColor("#10080a"))
        p.setBrush(cg)
        p.setPen(QPen(QColor("#ff526a"), 1.3))
        p.drawRoundedRect(r, 13.0, 13.0)

        # Góc trên trái: A ♥
        p.setPen(QColor("#f62c48"))
        p.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        p.drawText(QRectF(r.left() + 10.0, r.top() + 8.0, 34.0, 52.0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "A\n♥")

        # Biểu tượng ♥ lớn chính giữa
        p.setFont(QFont("Segoe UI", 64, QFont.Weight.Bold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "♥")

        # Góc dưới phải xoay 180°: A ♥
        p.save()
        p.rotate(180.0)
        p.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        p.drawText(QRectF(r.left() + 10.0, r.top() + 8.0, 34.0, 52.0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "A\n♥")
        p.restore()
        p.restore()

    def _paint_mini_loading_card(self, p: QPainter, tip_x: float, tip_y: float, spinning: bool) -> None:
        p.save()
        p.translate(tip_x, tip_y)
        # Giả lập xoay 3D quanh trục Y bằng cos(phase)
        scale_x = math.cos(self._phase * 2.2) if spinning else 1.0
        if abs(scale_x) < 0.14:
            scale_x = 0.14 if scale_x >= 0 else -0.14
        p.scale(scale_x, 1.0)

        mw, mh = 24.0, 34.0
        mr = QRectF(-mw / 2.0, -mh / 2.0, mw, mh)
        # Glow hồng đỏ phía sau lá bài mini
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 51, 93, 90))
        p.drawRoundedRect(mr.adjusted(-3.0, -3.0, 3.0, 3.0), 6.0, 6.0)

        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(mr, 4.0, 4.0)
        p.setPen(QColor("#d90d2d"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Black))
        p.drawText(mr, Qt.AlignmentFlag.AlignCenter, "A\n♥")
        p.restore()
