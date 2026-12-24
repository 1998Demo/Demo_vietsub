from __future__ import annotations

import math
import time
from core.branding import get_app_icon, render_brand_logo_pixmap

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget


def _ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


class Demo98LauncherSplash(QWidget):
    """
    Trình khởi động mới Demo98 VietSub — 620x360 Premium Minimalist AI Splash Screen.

    - Nền đặc 100% (#0B101A / #121C2C, alpha=255), bo góc 20px — KHÔNG trong suốt xuyên Desktop.
    - Góc trên phải: Nút thu nhỏ (—) và Nút đóng (×) hủy khởi động an toàn.
    - Trung tâm: Logo Demo98 VietSub (cache tĩnh) + ánh sáng xanh nhẹ #3478FF/#00D5FF + tiêu đề & mô tả.
    - Phía dưới: Trạng thái tác vụ, phần trăm thực tế, thanh loading 6px (#2563EB -> #22D3EE) mượt 60 FPS
      (hỗ trợ cả chế độ Determinate nội suy lẫn Indeterminate khi tác vụ chưa xác định thời gian).
    """

    cancel_requested = Signal()

    SPLASH_W = 620
    SPLASH_H = 380
    RADIUS = 20.0

    BG_DARK = "#080709"
    SURFACE = "#210910"
    PRIMARY = "#FF1744"
    ACCENT = "#FB7185"
    LOAD_START = "#E11D48"
    LOAD_END = "#FB7185"
    TRACK_BG = "#2D1820"
    TEXT_PRI = "#FFFFFF"
    TEXT_SEC = "#CBD5E1"

    def __init__(
        self,
        app_version: str = "2.4.0",
        low_power_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_version = app_version
        self._low_power = bool(low_power_mode)
        self._target_progress: float = 0.0
        self._display_progress: float = 0.0
        self._indeterminate: bool = False
        self._status_text: str = "Đang khởi tạo hệ thống..."
        self._conn_badge: str = "Sẵn sàng"
        self._t0: float = time.monotonic()
        self._frame_count: int = 0
        self._frame_times_ms: list[float] = []
        self._cancelled: bool = False
        self._finishing: bool = False
        self._fade_anim: QPropertyAnimation | None = None

        self.setWindowTitle("Demo98 VietSub")
        self.setWindowIcon(get_app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.SplashScreen
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.SPLASH_W, self.SPLASH_H)

        # Nút thu nhỏ & đóng ở góc trên bên phải
        btn_style = (
            "QPushButton { background-color: rgba(28, 13, 18, 215); color: #CBD5E1; "
            "border: 1px solid #3D1C26; border-radius: 7px; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #361520; color: #FFFFFF; border-color: #FF1744; }"
        )
        close_style = (
            "QPushButton { background-color: rgba(28, 13, 18, 215); color: #CBD5E1; "
            "border: 1px solid #3D1C26; border-radius: 7px; font-size: 14px; font-weight: 700; }"
            "QPushButton:hover { background-color: #E11D48; color: #FFFFFF; border-color: #E11D48; }"
        )

        self.btn_minimize = QPushButton("—", self)
        self.btn_minimize.setGeometry(self.SPLASH_W - 76, 14, 28, 26)
        self.btn_minimize.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_minimize.setToolTip("Thu nhỏ trình khởi động")
        self.btn_minimize.setStyleSheet(btn_style)
        self.btn_minimize.clicked.connect(self.showMinimized)

        self.btn_close = QPushButton("×", self)
        self.btn_close.setGeometry(self.SPLASH_W - 42, 14, 28, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Hủy khởi động an toàn")
        self.btn_close.setStyleSheet(close_style)
        self.btn_close.clicked.connect(self._on_cancel_clicked)

        # Cache logo DM Tool (124px chuẩn 110-140px) & nền tĩnh 1 lần duy nhất -> mượt 60 FPS
        self._logo_pixmap: QPixmap = self._load_logo_pixmap(124)
        self._static_bg_cache: QPixmap = self._build_static_bg_cache()
        self._fade_in_anim: QPropertyAnimation | None = None

        # Căn chính giữa màn hình hiện tại (hỗ trợ DPI Windows)
        self._center_on_screen()

        # Hiệu ứng Fade In nhẹ khi mở Splash (không tăng thời gian khởi động)
        if not self._low_power:
            self.setWindowOpacity(0.0)
            fin = QPropertyAnimation(self, b"windowOpacity", self)
            fin.setDuration(220)
            fin.setStartValue(0.0)
            fin.setEndValue(1.0)
            fin.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_in_anim = fin
            QTimer.singleShot(0, fin.start)

        # Timer animation: 60 FPS (16ms) mặc định hoặc 30 FPS (33ms) cho máy cấu hình thấp
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(33 if self._low_power else 16)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def measured_fps(self) -> float:
        elapsed = max(0.05, time.monotonic() - self._t0)
        return self._frame_count / elapsed

    @property
    def avg_frame_time_ms(self) -> float:
        return (sum(self._frame_times_ms) / len(self._frame_times_ms)) if self._frame_times_ms else 0.0

    @property
    def p95_frame_time_ms(self) -> float:
        if not self._frame_times_ms:
            return 0.0
        s = sorted(self._frame_times_ms)
        return s[min(len(s) - 1, int(len(s) * 0.95))]

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def _center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(
                geo.x() + (geo.width() - self.SPLASH_W) // 2,
                geo.y() + (geo.height() - self.SPLASH_H) // 2,
            )

    @staticmethod
    def _load_logo_pixmap(size: int) -> QPixmap:
        try:
            pm = render_brand_logo_pixmap(size, dpr=2.0)
            if pm and not pm.isNull():
                return pm
        except Exception:
            pass
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        return pm

    def _build_static_bg_cache(self) -> QPixmap:
        """Render nền đặc 100% đen phối đỏ + ánh sáng đỏ nhẹ sau logo DM Tool vào QPixmap cache."""
        pm = QPixmap(self.SPLASH_W, self.SPLASH_H)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.5, 0.5, self.SPLASH_W - 1.0, self.SPLASH_H - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.setClipPath(clip)

        # 1. Nền đặc 100% đen phối đỏ (#080709 -> #14080C -> #210910) — alpha = 255 tuyệt đối
        bg_grad = QLinearGradient(0, 0, self.SPLASH_W, self.SPLASH_H)
        bg_grad.setColorAt(0.0, QColor(self.BG_DARK))
        bg_grad.setColorAt(0.55, QColor("#14080C"))
        bg_grad.setColorAt(1.0, QColor(self.SURFACE))
        p.fillRect(rect, bg_grad)

        # 2. Ánh sáng đỏ nhẹ phía sau logo trung tâm
        glow = QRadialGradient(QPointF(self.SPLASH_W * 0.5, 118.0), 175.0)
        glow.setColorAt(0.0, QColor(255, 23, 68, 66))
        glow.setColorAt(0.5, QColor(225, 29, 72, 24))
        glow.setColorAt(1.0, QColor(8, 7, 9, 0))
        p.fillRect(rect, glow)

        # 3. Logo DM Tool nguyên bản căn giữa (124x124px, giữ Alpha & tỷ lệ 1:1)
        if not self._logo_pixmap.isNull():
            lw = int(round(self._logo_pixmap.width() / max(1.0, self._logo_pixmap.devicePixelRatio())))
            p.drawPixmap(int((self.SPLASH_W - lw) / 2), 42, self._logo_pixmap)

        # 4. Tên thương hiệu & mô tả gọn sạch
        p.setPen(QColor(self.TEXT_PRI))
        p.setFont(QFont("Segoe UI", 21, QFont.Weight.Bold))
        p.drawText(QRectF(0, 178, self.SPLASH_W, 34), Qt.AlignmentFlag.AlignCenter, "Demo98 VietSub")

        p.setPen(QColor(self.TEXT_SEC))
        p.setFont(QFont("Segoe UI", 10.5, QFont.Weight.DemiBold))
        p.drawText(
            QRectF(0, 212, self.SPLASH_W, 22),
            Qt.AlignmentFlag.AlignCenter,
            "Dịch phim • Lồng tiếng • AI Review",
        )

        # 5. Viền bo góc đỏ trầm tinh tế
        p.setClipping(False)
        p.setPen(QPen(QColor("#3D1C26"), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.end()
        return pm

    # ------------------------------------------------------------------
    # API công khai cập nhật tiến trình & chuyển cảnh mượt
    # ------------------------------------------------------------------
    def set_progress(self, percent: int | float, status_text: str = "", indeterminate: bool = False) -> None:
        self._indeterminate = bool(indeterminate)
        if not self._indeterminate:
            self._target_progress = max(0.0, min(100.0, float(percent)))
        if status_text:
            self._status_text = status_text
        self.update()

    def set_connection_status(self, text: str) -> None:
        self._conn_badge = text
        self.update()

    def _on_cancel_clicked(self) -> None:
        self._cancelled = True
        self._status_text = "Đang hủy khởi động an toàn..."
        self.stop_and_cleanup()
        self.cancel_requested.emit()
        self.close()

    def _tick(self) -> None:
        self._frame_count += 1
        # Nội suy mượt về tiến trình thật (không nhảy cục, không dùng sleep)
        if not self._indeterminate:
            diff = self._target_progress - self._display_progress
            if abs(diff) > 0.15:
                self._display_progress += diff * 0.22
            else:
                self._display_progress = self._target_progress
        self.update()

    def stop_and_cleanup(self) -> None:
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        if self._fade_anim is not None:
            try:
                self._fade_anim.stop()
            except Exception:
                pass

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 180) -> None:
        """Đạt 100% khi giao diện chính thực sự sẵn sàng, hiển thị Main Window đặc 100% rồi Fade Out Splash."""
        if self._finishing:
            return
        self._finishing = True
        self._indeterminate = False
        self._target_progress = 100.0
        self._display_progress = 100.0
        self._status_text = "Sẵn sàng!"
        self.update()

        # Hiện cửa sổ chính ở opacity=1.0 ngay lập tức (KHÔNG ép main_window về 0.0 gây mất hình!)
        main_window.setWindowOpacity(1.0)
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()

        if fade_ms <= 0 or self._low_power:
            self.stop_and_cleanup()
            self.close()
            self.deleteLater()
            return

        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(max(120, min(250, int(fade_ms))))
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _done() -> None:
            self.stop_and_cleanup()
            self.close()
            self.deleteLater()

        anim.finished.connect(_done)
        self._fade_anim = anim
        anim.start()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop_and_cleanup()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t_paint = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setOpacity(1.0)

        # 1. Vẽ nền tĩnh & logo đã cache (nhanh ~0.2ms)
        p.drawPixmap(0, 0, self._static_bg_cache)

        # 2. Vòng ánh sáng đỏ thở siêu nhẹ quanh logo DM Tool
        elapsed = time.monotonic() - self._t0
        pulse = 0.5 + 0.5 * math.sin(elapsed * 2.4)
        halo = QRadialGradient(QPointF(self.SPLASH_W * 0.5, 104.0), 82.0 + pulse * 8.0)
        halo.setColorAt(0.0, QColor(255, 23, 68, int(22 + pulse * 16)))
        halo.setColorAt(1.0, QColor(255, 23, 68, 0))
        p.setBrush(halo)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(self.SPLASH_W * 0.5, 104.0), 82.0 + pulse * 8.0, 82.0 + pulse * 8.0)

        # 3. Khu vực phía dưới: Trạng thái + Phần trăm + Thanh Loading 6px
        margin_x = 44.0
        bar_w = self.SPLASH_W - margin_x * 2.0
        bar_y = 304.0
        bar_h = 6.0

        # Nội dung tác vụ bên trái (chữ trắng)
        p.setPen(QColor(self.TEXT_PRI))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        p.drawText(QRectF(margin_x, 276, bar_w - 70, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._status_text)

        # Phần trăm bên phải (hoặc "..." khi indeterminate)
        pct_txt = "•••" if self._indeterminate else f"{int(round(self._display_progress))}%"
        p.setPen(QColor(self.ACCENT))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        p.drawText(QRectF(margin_x + bar_w - 65, 276, 65, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, pct_txt)

        # Track nền thanh loading
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.TRACK_BG))
        p.drawRoundedRect(QRectF(margin_x, bar_y, bar_w, bar_h), bar_h / 2.0, bar_h / 2.0)

        # Fill thanh loading gradient đỏ sang hồng đỏ (#E11D48 -> #FB7185) + ánh sáng chạy nhẹ
        clip_bar = QPainterPath()
        clip_bar.addRoundedRect(QRectF(margin_x, bar_y, bar_w, bar_h), bar_h / 2.0, bar_h / 2.0)
        p.setClipPath(clip_bar)

        if self._indeterminate:
            seg_w = bar_w * 0.34
            pos = ((elapsed * 0.85) % 1.35) - 0.35
            sx = margin_x + pos * bar_w
            grad = QLinearGradient(sx, bar_y, sx + seg_w, bar_y)
            grad.setColorAt(0.0, QColor(225, 29, 72, 0))
            grad.setColorAt(0.35, QColor(self.LOAD_START))
            grad.setColorAt(0.70, QColor(self.LOAD_END))
            grad.setColorAt(1.0, QColor(251, 113, 133, 0))
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(sx, bar_y, seg_w, bar_h), bar_h / 2.0, bar_h / 2.0)
        else:
            fill_w = max(0.0, bar_w * (self._display_progress / 100.0))
            if fill_w > 1.0:
                grad = QLinearGradient(margin_x, bar_y, margin_x + fill_w, bar_y)
                grad.setColorAt(0.0, QColor(self.LOAD_START))
                grad.setColorAt(1.0, QColor(self.LOAD_END))
                p.setBrush(grad)
                p.drawRoundedRect(QRectF(margin_x, bar_y, fill_w, bar_h), bar_h / 2.0, bar_h / 2.0)

                # Ánh sáng shimmer mượt chạy dọc thanh
                shim_pos = ((elapsed * 0.75) % 1.4) - 0.2
                sh_x = margin_x + fill_w * shim_pos
                sh_w = max(36.0, fill_w * 0.25)
                sgrad = QLinearGradient(sh_x, bar_y, sh_x + sh_w, bar_y)
                sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sgrad.setColorAt(0.5, QColor(255, 255, 255, 115))
                sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.setBrush(sgrad)
                p.drawRoundedRect(QRectF(sh_x, bar_y, sh_w, bar_h), bar_h / 2.0, bar_h / 2.0)

        p.setClipping(False)

        # 4. Chân trang: Phiên bản & trạng thái kết nối
        p.setPen(QColor(self.TEXT_SEC))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(
            QRectF(margin_x, 332, bar_w * 0.5, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"Phiên bản v{self.app_version}",
        )
        p.drawText(
            QRectF(margin_x + bar_w * 0.5, 332, bar_w * 0.5, 20),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._conn_badge,
        )
        p.end()
        dt_ms = (time.perf_counter() - t_paint) * 1000.0
        self._frame_times_ms.append(dt_ms)
        if len(self._frame_times_ms) > 120:
            self._frame_times_ms.pop(0)
Demo98PixelSplashScreen = Demo98LauncherSplash


class SafeSimpleSplashScreen(QWidget):
    """Splash Screen siêu nhẹ dự phòng tuyệt đối (--safe-mode): nền đặc, không hiệu ứng, không lỗi đồ họa."""

    cancel_requested = Signal()

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowIcon(get_app_icon())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedSize(480, 230)
        self.setStyleSheet("QWidget { background-color: #0E080A; color: #FFFFFF; border: 1px solid #3D1C26; border-radius: 12px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        lbl_ic = QLabel()
        lbl_ic.setStyleSheet("border: none; background: transparent;")
        lbl_ic.setPixmap(render_brand_logo_pixmap(52))
        lbl_t = QLabel(f"<b style='font-size:20px;'>Demo98 VietSub</b><br><span style='color:#CBD5E1; font-size:12px;'>v{app_version} · Safe Mode</span>")
        lbl_t.setStyleSheet("border: none; background: transparent;")
        top.addWidget(lbl_ic)
        top.addWidget(lbl_t, 1)
        lay.addLayout(top)

        self.lbl_status = QLabel("Đang khởi động an toàn...")
        self.lbl_status.setStyleSheet("color: #FFFFFF; font-size: 13px; border: none;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            "QProgressBar { background: #2D1820; border: none; border-radius: 4px; } "
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #E11D48, stop:1 #FB7185); border-radius: 4px; }"
        )

        lay.addWidget(self.lbl_status)
        lay.addWidget(self.bar)
        lay.addStretch(1)

        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + (geo.height() - self.height()) // 2)

    def set_progress(self, percent: int | float, status_text: str = "", indeterminate: bool = False) -> None:
        self.bar.setValue(max(0, min(100, int(percent))))
        if status_text:
            self.lbl_status.setText(status_text)

    def set_connection_status(self, text: str) -> None:
        pass

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 0) -> None:
        main_window.setWindowOpacity(1.0)
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
        self.close()
        self.deleteLater()
