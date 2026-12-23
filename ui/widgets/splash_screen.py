from __future__ import annotations

import math
import time

from PySide6.QtCore import (
    QPointF,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget

from core.branding import (
    BRAND_RED,
    BRAND_WHITE,
    get_branding,
    render_brand_logo_pixmap,
)


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


class SafeSimpleSplashScreen(QWidget):
    """Splash Screen dự phòng an toàn (--safe-mode): nền đen đặc 100%, không hiệu ứng GPU phức tạp."""

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedSize(640, 320)
        self.setStyleSheet(
            "QWidget { background-color: #09090B; color: #FFFFFF; border: 1px solid #FF003C; }"
            "QProgressBar { background-color: #1C1C22; border: none; height: 10px; border-radius: 5px; }"
            "QProgressBar::chunk { background-color: #FF003C; border-radius: 5px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 24)
        lay.setSpacing(12)

        lbl_title = QLabel(f"<span style='font-size:34px; font-weight:900; color:#FFFFFF;'>DEMO</span><span style='font-size:34px; font-weight:900; color:#FF003C;'>98</span> <span style='font-size:16px; color:#E4E4E7;'>VIETSUB v{app_version}</span>")
        lbl_title.setStyleSheet("border: none;")
        lay.addWidget(lbl_title)
        lay.addStretch(1)

        self.lbl_status = QLabel("Đang khởi động hệ thống (Chế độ an toàn)...")
        self.lbl_status.setStyleSheet("border: none; color: #D4D4D8; font-size: 13px;")
        lay.addWidget(self.lbl_status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(10)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)

        lbl_thanks = QLabel("Cảm ơn bạn đã sử dụng Demo98 VietSub!")
        lbl_thanks.setStyleSheet("border: none; color: #A1A1AA; font-size: 11px;")
        lay.addWidget(lbl_thanks)

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + (geo.height() - self.height()) // 2)

    def set_progress(self, pct: int, status: str = "") -> None:
        self.bar.setValue(max(0, min(100, int(pct))))
        if status:
            self.lbl_status.setText(status)

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 0) -> None:
        self.set_progress(100, "Sẵn sàng!")
        main_window.setWindowOpacity(1.0)
        main_window.show()
        self.close()
        self.deleteLater()


class Demo98PixelSplashScreen(QWidget):
    """Trình khởi động Premium 60 FPS của Demo98 VietSub — Nền đen đặc 100% (alpha=255), hiện đủ 11 layer ngay từ frame đầu tiên."""

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._brand = get_branding()
        self._version = app_version

        self._t0: float = time.monotonic()
        self._last_frame_t: float = self._t0
        self._frame_count: int = 0
        self._measured_fps: float = 60.0
        self._frame_times_ms: list[float] = []
        self._slow_frame_streak: int = 0

        self._target_progress: float = 10.0
        self._display_progress: float = 10.0
        self._status_text: str = "Đang khởi động hệ thống..."
        self._is_ready: bool = False

        # Dùng nền đặc 100% bên trong, chỉ trong suốt ở 4 góc bo ngoài — KHÔNG đặt opacity < 1.0!
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.SplashScreen
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowOpacity(1.0)
        self.setFixedSize(800, 450)
        self._center_on_screen()

        # Cache tài nguyên đúng 1 lần duy nhất
        try:
            self._logo_pm: QPixmap = render_brand_logo_pixmap(54, variant="icon")
        except Exception:
            self._logo_pm = QPixmap()
        self._bg_cache_pm: QPixmap = self._build_static_bg_cache()

        # Timer 60 FPS (16ms), tự giảm 30 FPS trên máy yếu
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + (geo.height() - self.height()) // 2
            self.move(x, y)

    def _build_static_bg_cache(self) -> QPixmap:
        """Layer 01 & 02: Nền đen đặc hoàn toàn (#09090B -> #16090D, alpha = 255) chỉ bo góc ở viền ngoài."""
        pm = QPixmap(self.width(), self.height())
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        card_rect = QRectF(1.5, 1.5, w - 3.0, h - 3.0)
        clip = QPainterPath()
        clip.addRoundedRect(card_rect, 20.0, 20.0)
        p.setClipPath(clip)

        # Layer 01: Nền đen đặc hoàn toàn (alpha = 255, tuyệt đối không xuyên Desktop!)
        p.fillRect(card_rect, QColor("#09090B"))

        # Layer 02: Gradient đỏ nhẹ phủ đặc (alpha = 255)
        bg_grad = QLinearGradient(0.0, 0.0, w, h)
        bg_grad.setColorAt(0.0, QColor(9, 9, 11, 255))      # #09090B
        bg_grad.setColorAt(0.60, QColor(22, 9, 13, 255))    # #16090D
        bg_grad.setColorAt(1.0, QColor(42, 8, 18, 255))     # Đỏ rượu đậm đặc
        p.fillRect(card_rect, bg_grad)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#FF003C"), 1.5))
        p.drawRoundedRect(card_rect, 20.0, 20.0)
        p.end()
        return pm

    @property
    def measured_fps(self) -> float:
        return self._measured_fps

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def avg_frame_time_ms(self) -> float:
        if not self._frame_times_ms:
            return 0.0
        return round(sum(self._frame_times_ms) / len(self._frame_times_ms), 2)

    @property
    def p95_frame_time_ms(self) -> float:
        if not self._frame_times_ms:
            return 0.0
        s = sorted(self._frame_times_ms)
        idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
        return round(s[idx], 2)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, now - self._last_frame_t)
        self._last_frame_t = now
        self._frame_count += 1

        inst_fps = min(120.0, 1.0 / dt)
        self._measured_fps = self._measured_fps * 0.85 + inst_fps * 0.15
        if dt > 0.042 and self._anim_timer.interval() < 33:
            self._slow_frame_streak += 1
            if self._slow_frame_streak >= 10:
                self._anim_timer.setInterval(33)
        else:
            self._slow_frame_streak = 0

        diff = self._target_progress - self._display_progress
        if abs(diff) > 0.05:
            step = diff * min(1.0, dt * 9.0)
            if abs(step) < 0.2 and abs(diff) > 0.2:
                step = 0.2 if diff > 0 else -0.2
            self._display_progress = _clamp(self._display_progress + step, 0.0, 100.0)
        else:
            self._display_progress = self._target_progress

        self.update()

    def set_progress(self, pct: int, status: str = "") -> None:
        val = max(0, min(100, int(pct)))
        self._target_progress = float(val)
        if status:
            self._status_text = status
        elif val >= 100:
            self._status_text = "SYSTEM READY!"
        if val >= 100:
            self._is_ready = True
        self.update()

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 200) -> None:
        """Hiển thị giao diện chính ở opacity 1.0 ngay lập tức rồi đóng Splash sạch sẽ (không nháy/kẹt opacity=0)."""
        self.set_progress(100, "SYSTEM READY!")
        self._display_progress = 100.0
        self.update()

        main_window.setWindowOpacity(1.0)
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()

        def _close_now() -> None:
            self._anim_timer.stop()
            self.close()
            self.deleteLater()

        if fade_ms > 0:
            QTimer.singleShot(fade_ms, _close_now)
        else:
            _close_now()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._anim_timer.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Vẽ đủ 11 Layer với opacity = 1.0 ngay từ frame đầu tiên (t = 0)
    # ------------------------------------------------------------------
    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        paint_t0 = time.monotonic()
        t_sec = paint_t0 - self._t0

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(1.0)  # Tuyệt đối luôn đặc 100%, không để nền trong suốt!

        w, h = float(self.width()), float(self.height())
        card_rect = QRectF(1.5, 1.5, w - 3.0, h - 3.0)
        clip = QPainterPath()
        clip.addRoundedRect(card_rect, 20.0, 20.0)
        p.setClipPath(clip)

        # Layer 01 & 02: Nền đen đặc + Gradient đỏ nhẹ từ Texture Cache
        p.drawPixmap(0, 0, self._bg_cache_pm)

        # Layer 03: Ánh sáng trang trí đỏ dịu chuyển động chậm
        g1 = QRadialGradient(QPointF(w * (0.20 + 0.04 * math.sin(t_sec * 0.7)), h * 0.28), w * 0.40)
        g1.setColorAt(0.0, QColor(255, 0, 60, 34))
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(card_rect, g1)

        g2 = QRadialGradient(QPointF(w * 0.80, h * (0.46 + 0.05 * math.cos(t_sec * 0.9))), w * 0.35)
        g2.setColorAt(0.0, QColor(255, 0, 60, 44))
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(card_rect, g2)

        # Layer 04 & 06: Logo Demo98 VietSub trắng đỏ + Nội dung chữ (hiển thị đầy đủ ngay từ t = 0!)
        self._draw_logo_and_text(p, t_sec)

        # Layer 05: Lá bài Át Cơ lơ lửng ±10px, nghiêng 10°–18°, chu kỳ 4s (hiển thị ngay từ t = 0!)
        self._draw_floating_ace_card(p, w, t_sec)

        # Layer 07–11: Trạng thái khởi động + Thanh tiến trình + Lá bài nhỏ + Phần trăm + Dòng cảm ơn
        self._draw_loading_and_footer(p, w, h, t_sec)

        ft_ms = (time.monotonic() - paint_t0) * 1000.0
        self._frame_times_ms.append(ft_ms)
        if len(self._frame_times_ms) > 300:
            self._frame_times_ms.pop(0)

    def _draw_logo_and_text(self, p: QPainter, t_sec: float) -> None:
        p.save()
        p.translate(44.0, 32.0)

        # Layer 04: Icon D98 (fallback chữ hệ thống nếu pixmap rỗng)
        if not self._logo_pm.isNull():
            p.drawPixmap(0, 0, self._logo_pm)
            play_pulse = 0.5 + 0.5 * math.sin(t_sec * 3.6)
            p.setBrush(QColor(255, 0, 60, int(30 + 50 * play_pulse)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(19.0, 27.0), 6.0 + 2.0 * play_pulse, 6.0 + 2.0 * play_pulse)
        else:
            p.setBrush(QColor("#141418"))
            p.setPen(QPen(QColor("#FF003C"), 1.5))
            p.drawRoundedRect(QRectF(0, 0, 52, 52), 10, 10)
            p.setFont(QFont("Segoe UI", 16, QFont.Weight.Black))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QRectF(0, 0, 52, 52), Qt.AlignmentFlag.AlignCenter, "D98")

        f_brand = QFont("Segoe UI", 10, QFont.Weight.Bold)
        f_brand.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4.0)
        p.setFont(f_brand)
        p.setPen(QColor("#FF003C"))
        p.drawText(QRectF(66.0, 14.0, 340.0, 24.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "D98 / STUDIO EDITION")

        # Layer 06: Tiêu đề DEMO (trắng) + 98 (đỏ phát sáng nhịp thở)
        f_hero = QFont("Segoe UI", 54, QFont.Weight.Black)
        f_hero.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -2.5)
        p.setFont(f_hero)
        fm = p.fontMetrics()
        demo_w = fm.horizontalAdvance("DEMO")

        p.setPen(QColor(BRAND_WHITE))
        p.drawText(QPointF(0.0, 152.0), "DEMO")

        breath = 0.5 + 0.5 * math.sin(t_sec * 2.2)
        glow_98 = QRadialGradient(QPointF(demo_w + 46.0, 126.0), 60.0)
        glow_98.setColorAt(0.0, QColor(255, 0, 60, int(35 + 40 * breath)))
        glow_98.setColorAt(1.0, QColor(255, 0, 60, 0))
        p.fillRect(QRectF(demo_w - 10.0, 68.0, 140.0, 108.0), glow_98)

        p.setPen(QColor(BRAND_RED))
        p.drawText(QPointF(demo_w - 2.0, 152.0), "98")

        # Tia sáng trắng-đỏ quét mềm qua bề mặt logo
        sweep_phase = (t_sec % 3.8) / 3.8
        if sweep_phase < 0.35:
            sw_x = -40.0 + (sweep_phase / 0.35) * 420.0
            sw_grad = QLinearGradient(sw_x - 36.0, 88.0, sw_x + 36.0, 158.0)
            sw_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            sw_grad.setColorAt(0.5, QColor(255, 235, 240, 44))
            sw_grad.setColorAt(1.0, QColor(255, 0, 60, 0))
            p.fillRect(QRectF(0.0, 88.0, 380.0, 74.0), sw_grad)

        f_sub = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        f_sub.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 5.0)
        p.setFont(f_sub)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QPointF(2.0, 180.0), f"VIETSUB  ·  v{self._version}")

        f_tag = QFont("Segoe UI", 9)
        p.setFont(f_tag)
        p.setPen(QColor("#A1A1AA"))
        p.drawText(QPointF(2.0, 206.0), "Dịch phim AI · Tách âm UVR · Lồng tiếng · Ghép video chuẩn điện ảnh")
        p.restore()

    def _draw_floating_ace_card(self, p: QPainter, w: float, t_sec: float) -> None:
        cyc = (t_sec * (2.0 * math.pi)) / 4.0
        float_dy = math.sin(cyc) * 10.0
        tilt_deg = 14.0 + math.sin(cyc * 0.85) * 4.0
        scale_3d_x = 0.94 + 0.06 * math.cos(cyc)

        cx = w - 165.0
        cy = 165.0 + float_dy

        p.save()
        shadow_scale = 1.0 - (float_dy / 55.0)
        sh_grad = QRadialGradient(QPointF(cx, 298.0), 74.0 * shadow_scale)
        sh_grad.setColorAt(0.0, QColor(0, 0, 0, int(140 * shadow_scale)))
        sh_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(cx - 85.0, 278.0, 170.0, 42.0), sh_grad)

        p.translate(cx, cy)
        p.rotate(tilt_deg)
        p.scale(scale_3d_x, 1.0)

        cw, ch = 146.0, 206.0
        cr = QRectF(-cw / 2.0, -ch / 2.0, cw, ch)

        aura = QRadialGradient(QPointF(0.0, 0.0), cw * 0.95)
        aura.setColorAt(0.0, QColor(255, 0, 60, 52))
        aura.setColorAt(1.0, QColor(255, 0, 60, 0))
        p.fillRect(cr.adjusted(-26, -26, 26, 26), aura)

        cgrad = QLinearGradient(cr.topLeft(), cr.bottomRight())
        cgrad.setColorAt(0.0, QColor("#3A0D18"))
        cgrad.setColorAt(0.55, QColor("#16080C"))
        cgrad.setColorAt(1.0, QColor("#0B0709"))
        p.setBrush(cgrad)
        border_glow = int(165 + 75 * (0.5 + 0.5 * math.sin(cyc)))
        p.setPen(QPen(QColor(255, 65, 95, border_glow), 1.6))
        p.drawRoundedRect(cr, 14.0, 14.0)

        f_corner = QFont("Segoe UI", 16, QFont.Weight.Bold)
        p.setFont(f_corner)
        p.setPen(QColor("#FF2A4F"))
        p.drawText(QRectF(cr.left() + 10, cr.top() + 8, 30, 42), Qt.AlignmentFlag.AlignCenter, "A\n♥")

        p.save()
        p.rotate(180.0)
        p.drawText(QRectF(cr.left() + 10, cr.top() + 8, 30, 42), Qt.AlignmentFlag.AlignCenter, "A\n♥")
        p.restore()

        beat = abs(math.sin(t_sec * 3.14)) ** 6
        h_scale = 1.0 + 0.10 * beat
        p.save()
        p.scale(h_scale, h_scale)
        p.setFont(QFont("Segoe UI Symbol", 44, QFont.Weight.Bold))
        p.setPen(QColor("#FF003C"))
        p.drawText(QRectF(-40, -40, 80, 80), Qt.AlignmentFlag.AlignCenter, "♥")
        p.restore()
        p.restore()

    def _draw_loading_and_footer(self, p: QPainter, w: float, h: float, t_sec: float) -> None:
        bar_x = 44.0
        bar_w = w - 88.0
        bar_y = h - 78.0
        bar_h = 12.0

        # Sóng âm Equalizer 18 cột chạy liên tục
        eq_y_base = bar_y - 16.0
        n_bars = 18
        for i in range(n_bars):
            wave_v = 0.25 + 0.75 * abs(math.sin(t_sec * 4.2 + i * 0.48) * math.cos(t_sec * 1.9 - i * 0.22))
            bh = 4.0 + 18.0 * wave_v
            bx = bar_x + i * 7.0
            p.setBrush(QColor(255, 0, 60, int(145 + 105 * wave_v)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(bx, eq_y_base - bh, 4.0, bh), 2.0, 2.0)

        # Layer 07: Trạng thái khởi động + dấu 3 chấm động
        dots = "" if self._is_ready else "." * ((int(t_sec * 3.0) % 3) + 1)
        clean_status = self._status_text.rstrip(".")
        disp_status = "SYSTEM READY!" if self._is_ready else f"{clean_status}{dots}"
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        p.setPen(QColor("#FFFFFF") if self._is_ready else QColor("#E4E4E7"))
        p.drawText(QRectF(bar_x + n_bars * 7.0 + 12.0, bar_y - 34.0, bar_w - 220.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, disp_status)

        # Layer 10: Phần trăm Loading
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        p.setPen(QColor("#FF003C"))
        p.drawText(QRectF(bar_x, bar_y - 34.0, bar_w, 22.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(self._display_progress))}%")

        # Layer 08: Thanh tiến trình gradient đỏ tươi + Shimmer
        track_r = QRectF(bar_x, bar_y, bar_w, bar_h)
        p.setBrush(QColor("#1E1E24"))
        p.setPen(QPen(QColor("#32323C"), 1.0))
        p.drawRoundedRect(track_r, 6.0, 6.0)

        fill_w = max(0.0, bar_w * (self._display_progress / 100.0))
        if fill_w > 2.0:
            fill_r = QRectF(bar_x, bar_y, fill_w, bar_h)
            fpath = QPainterPath()
            fpath.addRoundedRect(fill_r, 6.0, 6.0)
            p.save()
            p.setClipPath(fpath)

            grad = QLinearGradient(bar_x, bar_y, bar_x + fill_w, bar_y)
            grad.setColorAt(0.0, QColor("#CC0029"))
            grad.setColorAt(0.6, QColor("#FF003C"))
            grad.setColorAt(1.0, QColor("#FF4D6D"))
            p.fillRect(fill_r, grad)

            sh_pos = (t_sec * 0.75) % 1.4 - 0.2
            sx = bar_x + sh_pos * fill_w
            sw = max(36.0, fill_w * 0.28)
            sgrad = QLinearGradient(sx - sw, bar_y, sx + sw, bar_y)
            sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
            sgrad.setColorAt(0.5, QColor(255, 255, 255, 130))
            sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(fill_r, sgrad)
            p.restore()

            # Glow đầu thanh loading
            tip_x = bar_x + fill_w
            tip_y = bar_y + bar_h / 2.0
            tg = QRadialGradient(QPointF(tip_x, tip_y), 18.0)
            tg.setColorAt(0.0, QColor(255, 40, 80, 190))
            tg.setColorAt(1.0, QColor(255, 0, 60, 0))
            p.fillRect(QRectF(tip_x - 18.0, tip_y - 18.0, 36.0, 36.0), tg)

            # Layer 09: Lá bài nhỏ di chuyển theo đúng phần trăm
            mini_y = tip_y - 2.0 + math.sin(t_sec * 6.0) * 2.5
            mini_tilt = math.sin(t_sec * 4.5) * 9.0
            p.save()
            p.translate(tip_x, mini_y)
            p.rotate(mini_tilt)
            mr = QRectF(-9.0, -12.5, 18.0, 25.0)
            p.setBrush(QColor("#1A070D"))
            p.setPen(QPen(QColor("#FF3355"), 1.2))
            p.drawRoundedRect(mr, 3.5, 3.5)
            p.setFont(QFont("Segoe UI Symbol", 8, QFont.Weight.Bold))
            p.setPen(QColor("#FF003C"))
            p.drawText(mr, Qt.AlignmentFlag.AlignCenter, "♥")
            p.restore()

        # Layer 11: Dòng cảm ơn
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#A1A1AA"))
        p.drawText(
            QRectF(bar_x, h - 38.0, bar_w, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"Cảm ơn bạn đã sử dụng Demo98 VietSub © {self._brand.developer}  ·  Offline Ready",
        )
