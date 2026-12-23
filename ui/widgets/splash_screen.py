from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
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
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from core.branding import (
    BRAND_BACKGROUND,
    BRAND_RED,
    BRAND_WHITE,
    get_branding,
    render_brand_logo_pixmap,
)


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def _ease_out_cubic(t: float) -> float:
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 3


class Demo98PixelSplashScreen(QWidget):
    """Trình khởi động Premium 60 FPS của Demo98 VietSub.

    - 800x450px, không viền Windows, căn giữa màn hình, tự thích ứng DPI.
    - Animation dựa trên thời gian thực (time.monotonic()), tách hoàn toàn khỏi tiến trình backend:
      kể cả khi % đang giữ ở 15%, 30%, 50%, toàn bộ hiệu ứng Logo, Lá bài Át Cơ 3D,
      Shimmer thanh loading, Equalizer sóng âm và dấu 3 chấm vẫn chạy mượt 60 FPS.
    - Chuyển cảnh mượt Fade Out 300ms đồng thời Main Window Fade In 300ms khi đạt 100%.
    """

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

        self._target_progress: float = 0.0
        self._display_progress: float = 0.0
        self._status_text: str = "Đang khởi động hệ thống..."
        self._is_ready: bool = False
        self._fade_anim: QPropertyAnimation | None = None
        self._win_fade_anim: QPropertyAnimation | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.SplashScreen
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(800, 450)
        self._center_on_screen()

        # Cache logo D98 & nền tĩnh bo góc đúng 1 lần duy nhất (Texture Cache tối ưu 60 FPS)
        self._logo_pm: QPixmap = render_brand_logo_pixmap(54, variant="icon")
        self._bg_cache_pm: QPixmap = self._build_static_bg_cache()

        # Timer 60 FPS (16ms), tự hạ xuống 30 FPS (33ms) nếu máy yếu có frame chậm liên tiếp
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def _build_static_bg_cache(self) -> QPixmap:
        pm = QPixmap(self.width(), self.height())
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        card_rect = QRectF(1.5, 1.5, w - 3.0, h - 3.0)
        clip = QPainterPath()
        clip.addRoundedRect(card_rect, 20.0, 20.0)
        p.setClipPath(clip)
        bg_grad = QLinearGradient(0.0, 0.0, w, h)
        bg_grad.setColorAt(0.0, QColor(BRAND_BACKGROUND))
        bg_grad.setColorAt(0.58, QColor("#14070B"))
        bg_grad.setColorAt(1.0, QColor("#2D0610"))
        p.fillRect(card_rect, bg_grad)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 0, 51, 95), 1.4))
        p.drawRoundedRect(card_rect, 20.0, 20.0)
        p.end()
        return pm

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

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + (geo.height() - self.height()) // 2
            self.move(x, y)

    @property
    def measured_fps(self) -> float:
        return self._measured_fps

    @property
    def frame_count(self) -> int:
        return self._frame_count

    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, now - self._last_frame_t)
        self._last_frame_t = now
        self._frame_count += 1

        # Đo FPS thực tế (EMA mượt) & tự động giảm về 30 FPS nếu máy yếu kéo dài > 40ms/frame
        inst_fps = min(120.0, 1.0 / dt)
        self._measured_fps = self._measured_fps * 0.85 + inst_fps * 0.15
        if dt > 0.042 and self._anim_timer.interval() < 33:
            self._slow_frame_streak += 1
            if self._slow_frame_streak >= 10:
                self._anim_timer.setInterval(33)
        else:
            self._slow_frame_streak = 0

        # Nội suy phần trăm mềm mại theo thời gian thực (không nhảy giật cục)
        diff = self._target_progress - self._display_progress
        if abs(diff) > 0.05:
            step = diff * min(1.0, dt * 8.5)
            if abs(step) < 0.15 and abs(diff) > 0.15:
                step = 0.15 if diff > 0 else -0.15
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

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 300) -> None:
        """Đạt 100% -> hiện SYSTEM READY! -> Splash Fade Out 300ms đồng thời Main Window Fade In 300ms."""
        self.set_progress(100, "SYSTEM READY!")
        self._display_progress = 100.0
        self.update()

        # Chuẩn bị Main Window Fade In mượt mà không nháy
        main_window.setWindowOpacity(0.0)
        main_window.show()

        self._win_fade_anim = QPropertyAnimation(main_window, b"windowOpacity", main_window)
        self._win_fade_anim.setDuration(fade_ms)
        self._win_fade_anim.setStartValue(0.0)
        self._win_fade_anim.setEndValue(1.0)
        self._win_fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._win_fade_anim.start()

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(fade_ms)
        self._fade_anim.setStartValue(1.0)
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.finished.connect(self._cleanup_after_fade)
        self._fade_anim.start()

    def _cleanup_after_fade(self) -> None:
        self._anim_timer.stop()
        self.close()
        self.deleteLater()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._anim_timer.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Vẽ toàn bộ hoạt ảnh 60 FPS dựa trên thời gian thực (time.monotonic)
    # ------------------------------------------------------------------
    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        elapsed_ms = (time.monotonic() - self._t0) * 1000.0
        t_sec = elapsed_ms / 1000.0

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = float(self.width()), float(self.height())
        card_rect = QRectF(1.5, 1.5, w - 3.0, h - 3.0)

        # 0–300ms: Nền đen sâu (từ Texture Cache) + ánh sáng đỏ gradient động
        paint_t0 = time.monotonic()
        bg_alpha = _ease_out_cubic(elapsed_ms / 300.0)
        p.setOpacity(bg_alpha)

        clip = QPainterPath()
        clip.addRoundedRect(card_rect, 20.0, 20.0)
        p.setClipPath(clip)
        p.drawPixmap(0, 0, self._bg_cache_pm)

        # Hai vùng ánh sáng đỏ chuyển động chậm phía sau (không chói, không che chữ)
        g1 = QRadialGradient(QPointF(w * (0.20 + 0.04 * math.sin(t_sec * 0.7)), h * 0.25), w * 0.42)
        g1.setColorAt(0.0, QColor(255, 0, 51, 32))
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(card_rect, g1)

        g2 = QRadialGradient(QPointF(w * 0.80, h * (0.48 + 0.05 * math.cos(t_sec * 0.9))), w * 0.36)
        g2.setColorAt(0.0, QColor(255, 0, 51, 42))
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(card_rect, g2)

        # ===== 200–800ms: LOGO DEMO98 VIETSUB (Fade In + Scale 95%->100% + Slide nhẹ + Sweep + Breath 98) =====
        logo_t = _ease_out_cubic((elapsed_ms - 200.0) / 600.0)
        if logo_t > 0.01:
            p.save()
            p.setOpacity(logo_t)
            logo_scale = 0.95 + 0.05 * logo_t
            logo_dx = -16.0 * (1.0 - logo_t)
            p.translate(44.0 + logo_dx, 32.0)
            p.scale(logo_scale, logo_scale)

            # Icon D98 đã cache + nút Play pulse nhẹ
            p.drawPixmap(0, 0, self._logo_pm)
            play_pulse = 0.5 + 0.5 * math.sin(t_sec * 3.6)
            pulse_col = QColor(255, 0, 51, int(35 + 55 * play_pulse))
            p.setBrush(pulse_col)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(19.0, 27.0), 6.0 + 2.5 * play_pulse, 6.0 + 2.5 * play_pulse)

            # Nhãn thương hiệu phía trên
            f_brand = QFont("Segoe UI", 10, QFont.Weight.Bold)
            f_brand.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4.2)
            p.setFont(f_brand)
            p.setPen(QColor(BRAND_RED))
            p.drawText(QRectF(66.0, 14.0, 340.0, 24.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "D98 / STUDIO EDITION")

            # Tiêu đề lớn DEMO (trắng) + 98 (đỏ phát sáng nhịp thở)
            f_hero = QFont("Segoe UI", 56, QFont.Weight.Black)
            f_hero.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -2.5)
            p.setFont(f_hero)
            fm = p.fontMetrics()
            demo_w = fm.horizontalAdvance("DEMO")

            p.setPen(QColor(BRAND_WHITE))
            p.drawText(QPointF(0.0, 152.0), "DEMO")

            # Nhịp thở nhẹ trên số 98 (InOutSine)
            breath = 0.5 + 0.5 * math.sin(t_sec * 2.2)
            glow_98 = QRadialGradient(QPointF(demo_w + 46.0, 126.0), 62.0)
            glow_98.setColorAt(0.0, QColor(255, 0, 51, int(38 + 42 * breath)))
            glow_98.setColorAt(1.0, QColor(255, 0, 51, 0))
            p.fillRect(QRectF(demo_w - 10.0, 68.0, 140.0, 108.0), glow_98)

            p.setPen(QColor(BRAND_RED))
            p.drawText(QPointF(demo_w - 2.0, 152.0), "98")

            # Tia sáng trắng-đỏ quét mềm qua bề mặt logo (chu kỳ 3.8s)
            sweep_phase = (t_sec % 3.8) / 3.8
            if sweep_phase < 0.35:
                sw_x = -40.0 + (sweep_phase / 0.35) * 420.0
                sw_grad = QLinearGradient(sw_x - 36.0, 88.0, sw_x + 36.0, 158.0)
                sw_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sw_grad.setColorAt(0.5, QColor(255, 235, 240, 48))
                sw_grad.setColorAt(1.0, QColor(255, 0, 51, 0))
                p.fillRect(QRectF(0.0, 88.0, 380.0, 74.0), sw_grad)

            # Phụ đề VIETSUB + Slogan
            f_sub = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
            f_sub.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 5.0)
            p.setFont(f_sub)
            p.setPen(QColor("#E4E4E7"))
            p.drawText(QPointF(2.0, 180.0), f"VIETSUB  ·  v{self._version}")

            f_tag = QFont("Segoe UI", 9)
            p.setFont(f_tag)
            p.setPen(QColor("#A1A1AA"))
            p.drawText(QPointF(2.0, 206.0), "Dịch phim AI · Tách âm UVR · Lồng tiếng · Ghép video chuẩn điện ảnh")
            p.restore()

        # ===== 400–1000ms: LÁ BÀI ÁT CƠ (A ♥) lơ lửng 8–12px, nghiêng 10°–18°, chu kỳ 4.0s, tim đập =====
        ace_t = _ease_out_cubic((elapsed_ms - 400.0) / 600.0)
        if ace_t > 0.01:
            self._draw_floating_ace_card(p, w, h, t_sec, ace_t)

        # ===== 600–1100ms: THANH LOADING + LÁ BÀI MINI + EQUALIZER SÓNG ÂM + DẤU 3 CHẤM ĐỘNG =====
        bar_t = _ease_out_cubic((elapsed_ms - 600.0) / 500.0)
        if bar_t > 0.01:
            self._draw_loading_and_equalizer(p, w, h, t_sec, bar_t)

        ft_ms = (time.monotonic() - paint_t0) * 1000.0
        self._frame_times_ms.append(ft_ms)
        if len(self._frame_times_ms) > 300:
            self._frame_times_ms.pop(0)

    def _draw_floating_ace_card(self, p: QPainter, w: float, h: float, t_sec: float, enter_t: float) -> None:
        # Chu kỳ 4.0 giây lặp vô hạn mượt mà
        cyc = (t_sec * (2.0 * math.pi)) / 4.0
        float_dy = math.sin(cyc) * 10.0  # lơ lửng ±10px
        tilt_deg = 14.0 + math.sin(cyc * 0.85) * 4.0  # dao động 10°–18°
        scale_3d_x = 0.94 + 0.06 * math.cos(cyc)  # hiệu ứng xoay trục 3D nhẹ

        cx = w - 165.0 + (1.0 - enter_t) * 65.0
        cy = 165.0 + float_dy

        p.save()
        p.setOpacity(enter_t)

        # Bóng đổ dưới lá bài thay đổi theo độ cao lơ lửng
        shadow_scale = 1.0 - (float_dy / 55.0)
        sh_grad = QRadialGradient(QPointF(cx, 298.0), 74.0 * shadow_scale)
        sh_grad.setColorAt(0.0, QColor(0, 0, 0, int(135 * shadow_scale)))
        sh_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(cx - 85.0, 278.0, 170.0, 42.0), sh_grad)

        p.translate(cx, cy)
        p.rotate(tilt_deg + (1.0 - enter_t) * 14.0)
        p.scale(scale_3d_x, 1.0)

        cw, ch = 146.0, 206.0
        cr = QRectF(-cw / 2.0, -ch / 2.0, cw, ch)

        # Hào quang đỏ dịu phía sau lá bài
        aura = QRadialGradient(QPointF(0.0, 0.0), cw * 0.95)
        aura.setColorAt(0.0, QColor(255, 0, 51, 55))
        aura.setColorAt(1.0, QColor(255, 0, 51, 0))
        p.fillRect(cr.adjusted(-28, -28, 28, 28), aura)

        # Thân lá bài gradient đen-đỏ rượu vang
        cgrad = QLinearGradient(cr.topLeft(), cr.bottomRight())
        cgrad.setColorAt(0.0, QColor("#3A0D18"))
        cgrad.setColorAt(0.55, QColor("#16080C"))
        cgrad.setColorAt(1.0, QColor("#0B0709"))
        p.setBrush(cgrad)
        border_glow = int(155 + 75 * (0.5 + 0.5 * math.sin(cyc)))
        p.setPen(QPen(QColor(255, 65, 95, border_glow), 1.6))
        p.drawRoundedRect(cr, 14.0, 14.0)

        # Ánh sáng đỏ phản chiếu lướt trên mặt bài
        ref_x = -cw / 2.0 + ((t_sec % 4.0) / 4.0) * (cw * 1.6) - cw * 0.3
        rgrad = QLinearGradient(ref_x - 25, -ch / 2.0, ref_x + 25, ch / 2.0)
        rgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
        rgrad.setColorAt(0.5, QColor(255, 80, 110, 36))
        rgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
        cpath = QPainterPath()
        cpath.addRoundedRect(cr, 14.0, 14.0)
        p.save()
        p.setClipPath(cpath)
        p.fillRect(cr, rgrad)
        p.restore()

        # Góc trên trái & dưới phải: A ♥
        f_corner = QFont("Segoe UI", 16, QFont.Weight.Bold)
        p.setFont(f_corner)
        p.setPen(QColor("#FF2A4F"))
        p.drawText(QRectF(cr.left() + 10, cr.top() + 8, 30, 42), Qt.AlignmentFlag.AlignCenter, "A\n♥")

        p.save()
        p.rotate(180.0)
        p.drawText(QRectF(cr.left() + 10, cr.top() + 8, 30, 42), Qt.AlignmentFlag.AlignCenter, "A\n♥")
        p.restore()

        # Biểu tượng trái tim trung tâm có nhịp đập tự nhiên (double-beat)
        beat = abs(math.sin(t_sec * 3.14)) ** 6
        h_scale = 1.0 + 0.10 * beat
        p.save()
        p.scale(h_scale, h_scale)
        f_heart = QFont("Segoe UI Symbol", 44, QFont.Weight.Bold)
        p.setFont(f_heart)
        p.setPen(QColor("#FF0033"))
        p.drawText(QRectF(-40, -40, 80, 80), Qt.AlignmentFlag.AlignCenter, "♥")
        p.restore()

        p.restore()

    def _draw_loading_and_equalizer(self, p: QPainter, w: float, h: float, t_sec: float, enter_t: float) -> None:
        p.save()
        p.setOpacity(enter_t)

        bar_x = 44.0
        bar_w = w - 88.0
        bar_y = h - 78.0
        bar_h = 12.0

        # Sóng âm thanh Equalizer 18 cột chạy liên tục (tách hoàn toàn khỏi %)
        eq_x0 = bar_x
        eq_y_base = bar_y - 16.0
        n_bars = 18
        for i in range(n_bars):
            wave_v = 0.25 + 0.75 * abs(math.sin(t_sec * 4.2 + i * 0.48) * math.cos(t_sec * 1.9 - i * 0.22))
            bh = 4.0 + 18.0 * wave_v
            bx = eq_x0 + i * 7.0
            col = QColor(255, 0, 51, int(140 + 110 * wave_v))
            p.setBrush(col)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(bx, eq_y_base - bh, 4.0, bh), 2.0, 2.0)

        # Trạng thái văn bản + dấu 3 chấm động (khi chưa đạt 100%)
        dots = "" if self._is_ready else "." * ((int(t_sec * 3.0) % 3) + 1)
        clean_status = self._status_text.rstrip(".")
        disp_status = "SYSTEM READY!" if self._is_ready else f"{clean_status}{dots}"

        f_st = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        p.setFont(f_st)
        p.setPen(QColor("#FFFFFF") if self._is_ready else QColor("#D4D4D8"))
        p.drawText(QRectF(bar_x + n_bars * 7.0 + 12.0, bar_y - 34.0, bar_w - 220.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, disp_status)

        # Phần trăm bên phải
        f_pct = QFont("Segoe UI", 11, QFont.Weight.Bold)
        p.setFont(f_pct)
        p.setPen(QColor(BRAND_RED))
        p.drawText(QRectF(bar_x, bar_y - 34.0, bar_w, 22.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(self._display_progress))}%")

        # Track nền thanh loading bo tròn 2 đầu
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

            # Gradient đỏ tươi
            grad = QLinearGradient(bar_x, bar_y, bar_x + fill_w, bar_y)
            grad.setColorAt(0.0, QColor("#CC0029"))
            grad.setColorAt(0.6, QColor("#FF0033"))
            grad.setColorAt(1.0, QColor("#FF4D6D"))
            p.fillRect(fill_r, grad)

            # Ánh sáng Shimmer chạy liên tục trên thanh loading (kể cả khi giữ 15%)
            sh_pos = (t_sec * 0.75) % 1.4 - 0.2
            sx = bar_x + sh_pos * fill_w
            sw = max(36.0, fill_w * 0.28)
            sgrad = QLinearGradient(sx - sw, bar_y, sx + sw, bar_y)
            sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
            sgrad.setColorAt(0.5, QColor(255, 255, 255, 130))
            sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(fill_r, sgrad)
            p.restore()

            # Glow tại đầu thanh loading
            tip_x = bar_x + fill_w
            tip_y = bar_y + bar_h / 2.0
            tg = QRadialGradient(QPointF(tip_x, tip_y), 18.0)
            tg.setColorAt(0.0, QColor(255, 40, 80, 190))
            tg.setColorAt(1.0, QColor(255, 0, 51, 0))
            p.fillRect(QRectF(tip_x - 18.0, tip_y - 18.0, 36.0, 36.0), tg)

            # Lá bài nhỏ di chuyển theo đúng phần trăm, nhún nhẹ và nghiêng tự nhiên
            mini_y = tip_y - 2.0 + math.sin(t_sec * 6.0) * 2.5
            mini_tilt = math.sin(t_sec * 4.5) * 9.0
            p.save()
            p.translate(tip_x, mini_y)
            p.rotate(mini_tilt)
            mr = QRectF(-9.0, -12.5, 18.0, 25.0)
            p.setBrush(QColor("#1A070D"))
            p.setPen(QPen(QColor("#FF3355"), 1.2))
            p.drawRoundedRect(mr, 3.5, 3.5)
            f_mini = QFont("Segoe UI Symbol", 8, QFont.Weight.Bold)
            p.setFont(f_mini)
            p.setPen(QColor("#FF1744"))
            p.drawText(mr, Qt.AlignmentFlag.AlignCenter, "♥")
            p.restore()

        # Footer nhỏ gọn phía dưới thanh loading
        f_ft = QFont("Segoe UI", 8)
        p.setFont(f_ft)
        p.setPen(QColor("#71717A"))
        p.drawText(
            QRectF(bar_x, h - 38.0, bar_w, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"Demo98 VietSub © {self._brand.developer}  ·  Offline Ready",
        )
        p.restore()
