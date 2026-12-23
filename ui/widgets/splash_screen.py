from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from core.branding import get_branding, render_brand_logo_pixmap
from ui.theme import get_theme_manager


class Demo98PixelSplashScreen(QWidget):
    """Màn hình khởi động Splash Screen phong cách Pixel Art cho Demo98 VietSub,
    tự động đồng bộ màu Theme Đen Cam / Đen Đỏ."""

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._brand = get_branding()
        self._version = app_version
        self._progress = 15
        self._status = f"Đang khởi tạo {self._brand.app_name}..."

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.SplashScreen
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setFixedSize(460, 260)

    def set_progress(self, pct: int, status: str = "") -> None:
        self._progress = max(0, min(100, int(pct)))
        if status:
            self._status = status
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        tok = get_theme_manager().tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        w, h = self.width(), self.height()

        # Nền Gradient tối + lưới chấm Pixel Art tinh tế
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor(tok.bg_grad_start or tok.bg_main))
        grad.setColorAt(0.55, QColor(tok.bg_grad_mid or tok.bg_sidebar))
        grad.setColorAt(1.0, QColor(tok.bg_grad_end or tok.bg_main))
        p.fillRect(0, 0, w, h, grad)

        # Lưới pixel art 8px mờ
        grid_c = QColor(tok.accent)
        grid_c.setAlpha(18)
        p.setPen(QPen(grid_c, 1))
        for gx in range(8, w, 16):
            for gy in range(8, h, 16):
                p.drawPoint(gx, gy)

        # Khung viền bậc thang kiểu Pixel Art 2 lớp
        acc = QColor(tok.accent)
        p.setPen(QPen(acc, 2))
        p.drawRect(3, 3, w - 7, h - 7)
        # Các ô pixel trang trí ở 4 góc
        p.fillRect(QRect(6, 6, 8, 8), acc)
        p.fillRect(QRect(w - 14, 6, 8, 8), acc)
        p.fillRect(QRect(6, h - 14, 8, 8), acc)
        p.fillRect(QRect(w - 14, h - 14, 8, 8), acc)

        # Logo D-V lồng ghép Demo98 (nền trong suốt, đổi màu theo Theme)
        pm = render_brand_logo_pixmap(76, tok.accent, tok.accent_hover)
        p.drawPixmap((w - 76) // 2, 26, pm)

        # Tên thương hiệu & Slogan
        p.setPen(QColor("#F5F5F5"))
        p.setFont(QFont("Consolas", 18, QFont.Weight.Bold))
        p.drawText(QRect(16, 108, w - 32, 30), Qt.AlignmentFlag.AlignCenter, self._brand.app_name)

        p.setPen(QColor(tok.accent_hover))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        p.drawText(QRect(16, 140, w - 32, 22), Qt.AlignmentFlag.AlignCenter, self._brand.slogan)

        p.setPen(QColor("#A1A1AA"))
        p.setFont(QFont("Consolas", 9))
        p.drawText(QRect(16, 164, w - 32, 18), Qt.AlignmentFlag.AlignCenter, f"v{self._version}  •  by {self._brand.developer}")

        # Thanh tiến trình khối Pixel Art
        bar_x, bar_y, bar_w, bar_h = 46, 198, w - 92, 16
        p.fillRect(QRect(bar_x, bar_y, bar_w, bar_h), QColor("#181920"))
        p.setPen(QPen(QColor("#34353E"), 1))
        p.drawRect(bar_x, bar_y, bar_w, bar_h)

        blocks = 24
        filled = int(round((self._progress / 100.0) * blocks))
        gap = 3
        bw = max(4, (bar_w - 6 - (blocks - 1) * gap) // blocks)
        for i in range(filled):
            bx = bar_x + 3 + i * (bw + gap)
            c = QColor(tok.accent if i < filled - 2 else tok.accent_hover)
            p.fillRect(QRect(bx, bar_y + 3, bw, bar_h - 6), c)

        # Dòng trạng thái
        p.setPen(QColor("#A1A1AA"))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(QRect(16, 222, w - 32, 20), Qt.AlignmentFlag.AlignCenter, self._status)
        p.end()
