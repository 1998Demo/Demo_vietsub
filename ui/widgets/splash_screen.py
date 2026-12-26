from __future__ import annotations

import math
import time
from typing import Any, Callable

from core.branding import get_app_icon, render_brand_logo_pixmap

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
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
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


def _ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


_STATUS_META: dict[str, tuple[str, str]] = {
    "pending": ("○", "#71717A"),
    "running": ("◉", "#FF1744"),
    "done": ("✓", "#26D7A0"),
    "warning": ("▲", "#FFB648"),
    "error": ("✕", "#FF465D"),
    "skipped": ("–", "#71717A"),
}


class Demo98LauncherSplash(QWidget):
    """
    Trình khởi động nâng cấp toàn diện DM Tool – Demo98 VietSub (720×440 · 60 FPS GPU-light).

    - Giữ nguyên Logo DM Tool nguyên bản + nhận diện Demo98 VietSub / Hotline: 0899 360 678.
    - Nền đặc 100% (#09090D -> #130A10), bo góc 22px, viền tinh tế — không trong suốt xuyên desktop.
    - Hiệu ứng công nghệ nhẹ GPU: quầng sáng đỏ thở (2.8s), vệt sáng lướt qua logo, vòng sáng mảnh,
      14 hạt sáng chuyển động chậm và sóng âm kỹ thuật số đối xứng 2 bên.
    - Bộ điều khiển tiến độ chuẩn: tách biệt tiến độ thật và tiến độ hiển thị nội suy mượt (220ms),
      không bao giờ giả lập 100% hay hiển thị "Sẵn sàng" ở 38%.
    - Thanh thông tin phần cứng gọn (CPU · RAM · GPU · FFmpeg · Kết nối).
    - Nút "Xem chi tiết khởi động" mở rộng ngay trong Splash hiển thị đủ 11 công đoạn + "Sao chép báo cáo chẩn đoán".
    - Vùng xử lý lỗi xác thực/mạng trực tiếp: [Thử lại], [Kiểm tra kết nối], [Thoát].
    """

    cancel_requested = Signal()
    retry_requested = Signal()
    check_connection_requested = Signal()

    SPLASH_W = 720
    SPLASH_H = 440
    SPLASH_H_EXPANDED = 648
    RADIUS = 22.0

    BG_DARK = "#09090D"
    SURFACE = "#130A10"
    PRIMARY = "#FF1744"
    ACCENT = "#FF486D"
    TEXT_PRI = "#F5F5FA"
    TEXT_SEC = "#A5A5B3"
    COLOR_OK = "#26D7A0"
    COLOR_WARN = "#FFB648"
    COLOR_ERR = "#FF465D"
    TRACK_BG = "#23121A"

    # Hạt sáng xác định trước (x_norm, y_norm, radius, speed, phase) — không cấp phát trong paintEvent
    _PARTICLES: tuple[tuple[float, float, float, float, float], ...] = (
        (0.11, 0.20, 1.5, 0.45, 0.2),
        (0.18, 0.48, 1.8, 0.35, 1.1),
        (0.24, 0.14, 1.2, 0.55, 2.0),
        (0.31, 0.56, 1.6, 0.40, 2.8),
        (0.39, 0.18, 1.3, 0.50, 3.6),
        (0.46, 0.10, 1.1, 0.60, 4.4),
        (0.54, 0.12, 1.4, 0.48, 5.1),
        (0.62, 0.20, 1.7, 0.38, 0.7),
        (0.69, 0.52, 1.3, 0.52, 1.9),
        (0.76, 0.16, 1.6, 0.42, 2.5),
        (0.83, 0.45, 1.9, 0.34, 3.3),
        (0.89, 0.24, 1.2, 0.58, 4.1),
        (0.15, 0.34, 1.3, 0.44, 5.5),
        (0.85, 0.36, 1.4, 0.46, 1.5),
    )

    def __init__(
        self,
        app_version: str = "2.4.0",
        low_power_mode: bool = False,
        stage_specs: list[tuple[str, int, str, int, int, bool, str]] | None = None,
        report_provider: Callable[[], str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_version = app_version
        self._low_power = bool(low_power_mode)
        self._report_provider = report_provider

        # Bộ điều khiển tiến độ tách biệt: tiến độ thật vs tiến độ nội suy hiển thị (§IX)
        self._real_progress: float = 0.0
        self._display_progress: float = 0.0
        self._indeterminate: bool = False
        self._current_stage_id: str = "ui_init"
        self._status_text: str = "Đang khởi tạo DM Tool..."
        # KHÔNG BAO GIỜ gán "Sẵn sàng" ở 0% hay 38%! Chỉ chuyển "Sẵn sàng" khi đạt 100% (§I & §IV)
        self._conn_badge: str = "Đang khởi động..."
        self._conn_state: str = "running"  # running | warning | error | ready
        self._hw_info: dict[str, str] = {
            "cpu": "Đang nhận diện...",
            "ram": "Đang đo...",
            "gpu": "Đang kiểm tra...",
            "ffmpeg": "Đang kiểm tra...",
            "conn": "Đang chờ...",
        }

        self._t0: float = time.monotonic()
        self._frame_count: int = 0
        self._frame_times_ms: list[float] = []
        self._cancelled: bool = False
        self._finishing: bool = False
        self._expanded: bool = False
        self._error_visible: bool = False
        self._error_title: str = ""
        self._error_message: str = ""
        self._fade_anim: QPropertyAnimation | None = None
        self._fade_in_anim: QPropertyAnimation | None = None

        self._stage_rows: dict[str, dict[str, Any]] = {}
        self._stage_widgets: dict[str, tuple[QLabel, QLabel, QLabel]] = {}

        self.setWindowTitle("Demo98 VietSub — DM Tool")
        self.setWindowIcon(get_app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.SplashScreen
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.SPLASH_W, self.SPLASH_H)

        # Nút thu nhỏ & đóng an toàn ở góc trên phải
        btn_min_qss = (
            "QPushButton { background-color: rgba(26, 14, 20, 220); color: #A5A5B3; "
            "border: 1px solid rgba(255,255,255,0.10); border-radius: 8px; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #2B131D; color: #F5F5FA; border-color: #FF1744; }"
        )
        btn_cls_qss = (
            "QPushButton { background-color: rgba(26, 14, 20, 220); color: #A5A5B3; "
            "border: 1px solid rgba(255,255,255,0.10); border-radius: 8px; font-size: 14px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FF1744; color: #FFFFFF; border-color: #FF1744; }"
        )
        self.btn_minimize = QPushButton("—", self)
        self.btn_minimize.setGeometry(self.SPLASH_W - 80, 16, 30, 26)
        self.btn_minimize.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_minimize.setToolTip("Thu nhỏ trình khởi động")
        self.btn_minimize.setStyleSheet(btn_min_qss)
        self.btn_minimize.clicked.connect(self.showMinimized)

        self.btn_close = QPushButton("×", self)
        self.btn_close.setGeometry(self.SPLASH_W - 44, 16, 30, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Hủy khởi động an toàn")
        self.btn_close.setStyleSheet(btn_cls_qss)
        self.btn_close.clicked.connect(self._on_cancel_clicked)

        # Nút mở rộng "Xem chi tiết khởi động" ở chân trang (§VII & §XII)
        self.btn_details = QPushButton("Xem chi tiết khởi động ▾", self)
        self.btn_details.setGeometry(self.SPLASH_W - 216, 398, 172, 26)
        self.btn_details.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_details.setStyleSheet(
            "QPushButton { background-color: rgba(255, 23, 68, 0.12); color: #F5F5FA; "
            "border: 1px solid rgba(255, 72, 109, 0.32); border-radius: 8px; "
            "font-size: 11px; font-weight: 600; padding: 0 10px; }"
            "QPushButton:hover { background-color: rgba(255, 23, 68, 0.25); border-color: #FF486D; }"
        )
        self.btn_details.clicked.connect(self.toggle_details)

        # Vùng khôi phục lỗi xác thực / mạng (ẩn mặc định, hiện khi lỗi 38% · §IV)
        self._build_error_bar()

        # Vùng chi tiết 11 công đoạn (ẩn mặc định, hiện khi bấm "Xem chi tiết khởi động" · §XII)
        self._build_details_drawer(stage_specs or [])

        # Cache logo DM Tool nguyên bản (120px, DPR=2.0) & nền tĩnh 1 lần duy nhất
        self._logo_pixmap: QPixmap = self._load_logo_pixmap(120)
        self._static_bg_cache: QPixmap = self._build_static_bg_cache(self.SPLASH_H)

        self._center_on_screen()

        if not self._low_power:
            self.setWindowOpacity(0.0)
            fin = QPropertyAnimation(self, b"windowOpacity", self)
            fin.setDuration(200)
            fin.setStartValue(0.0)
            fin.setEndValue(1.0)
            fin.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_in_anim = fin
            QTimer.singleShot(0, fin.start)

        # Timer animation: 60 FPS (16ms) mặc định, 30 FPS (33ms) khi máy cấu hình thấp
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(33 if self._low_power else 16)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def _build_error_bar(self) -> None:
        self._err_frame = QFrame(self)
        self._err_frame.setGeometry(44, 302, self.SPLASH_W - 88, 86)
        self._err_frame.setStyleSheet(
            "QFrame { background-color: rgba(38, 12, 20, 240); border: 1px solid #FF465D; border-radius: 12px; }"
        )
        el = QVBoxLayout(self._err_frame)
        el.setContentsMargins(14, 8, 14, 8)
        el.setSpacing(6)

        self._lbl_err_msg = QLabel("")
        self._lbl_err_msg.setWordWrap(True)
        self._lbl_err_msg.setStyleSheet("color: #FFE4E6; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")
        el.addWidget(self._lbl_err_msg)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_retry = QPushButton("Thử lại")
        btn_retry.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_retry.setStyleSheet(
            "QPushButton { background-color: #FF1744; color: #FFFFFF; border: none; border-radius: 7px; "
            "font-size: 11.5px; font-weight: 700; padding: 5px 14px; }"
            "QPushButton:hover { background-color: #FF486D; }"
        )
        btn_retry.clicked.connect(self._on_retry_clicked)

        btn_check = QPushButton("Kiểm tra kết nối")
        btn_check.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_check.setStyleSheet(
            "QPushButton { background-color: #1F1218; color: #F5F5FA; border: 1px solid #4A2433; border-radius: 7px; "
            "font-size: 11.5px; font-weight: 600; padding: 5px 12px; }"
            "QPushButton:hover { border-color: #FF486D; }"
        )
        btn_check.clicked.connect(self.check_connection_requested.emit)

        btn_exit = QPushButton("Thoát")
        btn_exit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_exit.setStyleSheet(
            "QPushButton { background-color: transparent; color: #A5A5B3; border: 1px solid #35212A; border-radius: 7px; "
            "font-size: 11.5px; font-weight: 600; padding: 5px 12px; }"
            "QPushButton:hover { color: #FFFFFF; border-color: #FF465D; }"
        )
        btn_exit.clicked.connect(self._on_cancel_clicked)

        self.btn_auth_retry = btn_retry
        self.btn_auth_check = btn_check
        self.btn_auth_exit = btn_exit
        row.addWidget(btn_retry)
        row.addWidget(btn_check)
        row.addStretch(1)
        row.addWidget(btn_exit)
        el.addLayout(row)
        self._err_frame.setVisible(False)

    def _build_details_drawer(self, stage_specs: list[tuple[str, int, str, int, int, bool, str]]) -> None:
        self._drawer = QFrame(self)
        self._drawer.setGeometry(44, self.SPLASH_H - 4, self.SPLASH_W - 88, self.SPLASH_H_EXPANDED - self.SPLASH_H - 12)
        self._drawer.setStyleSheet(
            "QFrame { background-color: #0E090D; border: 1px solid rgba(255,255,255,0.09); border-radius: 12px; }"
        )
        dl = QVBoxLayout(self._drawer)
        dl.setContentsMargins(12, 8, 12, 8)
        dl.setSpacing(6)

        hdr = QHBoxLayout()
        lbl_h = QLabel("Chi tiết tiến trình khởi động (11 công đoạn)")
        lbl_h.setStyleSheet("color: #F5F5FA; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        self.btn_copy_diag = QPushButton("Sao chép báo cáo chẩn đoán")
        self.btn_copy_diag.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_diag.setStyleSheet(
            "QPushButton { background-color: #1B1016; color: #F5F5FA; border: 1px solid rgba(255,72,109,0.35); "
            "border-radius: 7px; font-size: 10.5px; font-weight: 600; padding: 3px 10px; }"
            "QPushButton:hover { background-color: #2B131E; border-color: #FF486D; }"
        )
        self.btn_copy_diag.clicked.connect(self.copy_diagnostics_report)
        hdr.addWidget(lbl_h)
        hdr.addStretch(1)
        hdr.addWidget(self.btn_copy_diag)
        dl.addLayout(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollBar:vertical { background: #140B10; width: 6px; border-radius: 3px; margin: 2px 0; }"
            "QScrollBar::handle:vertical { background: #4D2130; border-radius: 3px; min-height: 24px; }"
            "QScrollBar::handle:vertical:hover { background: #FF486D; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 4, 0)
        bl.setSpacing(3)

        for spec in stage_specs:
            sid, idx, title, _w0, _w1, _mand, _rtxt = spec
            self._stage_rows[sid] = {"index": idx, "title": title, "status": "pending", "dur_ms": 0.0, "detail": ""}
            rw = QWidget()
            rl = QHBoxLayout(rw)
            rl.setContentsMargins(4, 1, 4, 1)
            rl.setSpacing(6)

            l_ic = QLabel("○")
            l_ic.setFixedWidth(16)
            l_ic.setStyleSheet("color: #71717A; font-size: 11px; font-weight: 700; border: none;")

            l_name = QLabel(f"{idx:02d}. {title}")
            l_name.setStyleSheet("color: #D4D4DD; font-size: 11px; font-weight: 600; border: none;")

            l_meta = QLabel("Chờ xử lý")
            l_meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            l_meta.setStyleSheet("color: #71717A; font-size: 10.5px; border: none;")

            rl.addWidget(l_ic)
            rl.addWidget(l_name, 1)
            rl.addWidget(l_meta)
            bl.addWidget(rw)
            self._stage_widgets[sid] = (l_ic, l_name, l_meta)

        bl.addStretch(1)
        scroll.setWidget(body)
        dl.addWidget(scroll, 1)
        self._drawer.setVisible(False)

    # ------------------------------------------------------------------
    # Properties & Metrics
    # ------------------------------------------------------------------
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

    @property
    def real_progress(self) -> float:
        return self._real_progress

    @property
    def connection_badge(self) -> str:
        return self._conn_badge

    def _center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            w = self.width()
            h = self.height()
            x = geo.x() + max(0, (geo.width() - w) // 2)
            y = geo.y() + max(0, (geo.height() - h) // 2)
            self.move(x, y)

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

    def _build_static_bg_cache(self, height: int) -> QPixmap:
        """Render nền đặc 100% đen phối đỏ đậm (#09090D -> #130A10) & typography chuẩn DM Tool vào cache."""
        pm = QPixmap(self.SPLASH_W, height)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.5, 0.5, self.SPLASH_W - 1.0, height - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.setClipPath(clip)

        # 1. Nền đặc 100% (#09090D -> #130A10)
        bg_grad = QLinearGradient(0, 0, self.SPLASH_W, height)
        bg_grad.setColorAt(0.0, QColor(self.BG_DARK))
        bg_grad.setColorAt(0.55, QColor("#0E080D"))
        bg_grad.setColorAt(1.0, QColor(self.SURFACE))
        p.fillRect(rect, bg_grad)

        # 2. Luồng sáng đỏ thẫm nền phía trên
        glow = QRadialGradient(QPointF(self.SPLASH_W * 0.5, 112.0), 230.0)
        glow.setColorAt(0.0, QColor(255, 23, 68, 52))
        glow.setColorAt(0.5, QColor(255, 72, 109, 18))
        glow.setColorAt(1.0, QColor(9, 9, 13, 0))
        p.fillRect(rect, glow)

        # 3. Tên sản phẩm, mô tả & Hotline thương hiệu (§VII)
        p.setPen(QColor(self.TEXT_PRI))
        p.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        p.drawText(QRectF(0, 186, self.SPLASH_W, 32), Qt.AlignmentFlag.AlignCenter, "DEMO98 VIETSUB")

        p.setPen(QColor(self.TEXT_SEC))
        p.setFont(QFont("Segoe UI", 10.5, QFont.Weight.DemiBold))
        p.drawText(
            QRectF(0, 218, self.SPLASH_W, 20),
            Qt.AlignmentFlag.AlignCenter,
            "Dịch phim • Lồng tiếng • AI Review",
        )

        p.setPen(QColor("#8E8E9E"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
        p.drawText(
            QRectF(0, 239, self.SPLASH_W, 18),
            Qt.AlignmentFlag.AlignCenter,
            "DM Tool  /  Hotline: 0899 360 678",
        )

        # 4. Viền tinh tế 1px bo góc 22px
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 24), 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.end()
        return pm

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def set_progress(
        self,
        percent: int | float,
        status_text: str = "",
        indeterminate: bool = False,
        stage_id: str = "",
    ) -> None:
        self._indeterminate = bool(indeterminate)
        if stage_id:
            self._current_stage_id = stage_id
        # Không bao giờ tụt phần trăm thật và không chạm 100% trước khi gọi finish_and_transition
        val = max(0.0, min(99.5 if not self._finishing else 100.0, float(percent)))
        if val >= self._real_progress:
            self._real_progress = val
        if status_text:
            self._status_text = status_text
        self.update()

    def reset_for_retry(self) -> None:
        """Đặt lại trạng thái hiển thị khi người dùng nhấn [Thử lại] sau lỗi mạng/xác thực."""
        self._error_visible = False
        self._err_frame.setVisible(False)
        self._conn_state = "running"
        self._conn_badge = "Đang thử lại xác thực..."
        self._real_progress = 32.0
        self._display_progress = 32.0
        self._indeterminate = True
        self._status_text = "Đang kết nối lại máy chủ xác thực..."
        self.update()

    def set_connection_status(self, text: str, state: str = "running") -> None:
        # Chống triệt để lỗi hiển thị "Sẵn sàng" khi chưa hoàn tất 100% (§I)
        cleaned = (text or "").strip()
        if not self._finishing and self._real_progress < 99.5 and cleaned.lower() == "sẵn sàng":
            cleaned = "Đang nạp hệ thống..."
        self._conn_badge = cleaned or "Đang khởi động..."
        self._conn_state = state
        self.update()

    def set_hardware_info(self, info: dict[str, Any]) -> None:
        for key in ("cpu", "ram", "gpu", "ffmpeg", "conn"):
            if key in info and info[key]:
                self._hw_info[key] = str(info[key])
        self.update()

    def update_stage(
        self,
        stage_id: str,
        status: str,
        dur_ms: float = 0.0,
        detail: str = "",
        error: str = "",
    ) -> None:
        row = self._stage_rows.get(stage_id)
        if row is not None:
            row["status"] = status
            row["dur_ms"] = dur_ms
            row["detail"] = error or detail
        widgets = self._stage_widgets.get(stage_id)
        if widgets is not None:
            l_ic, l_name, l_meta = widgets
            icon_ch, color_hex = _STATUS_META.get(status, ("○", "#71717A"))
            l_ic.setText(icon_ch)
            l_ic.setStyleSheet(f"color: {color_hex}; font-size: 11px; font-weight: 700; border: none;")
            if status == "running":
                l_name.setStyleSheet("color: #FFFFFF; font-size: 11px; font-weight: 700; border: none;")
                l_meta.setText(detail or "Đang chạy...")
                l_meta.setStyleSheet("color: #FF486D; font-size: 10.5px; border: none;")
            elif status == "done":
                l_name.setStyleSheet("color: #E4E4EE; font-size: 11px; font-weight: 600; border: none;")
                l_meta.setText(f"{dur_ms:.0f} ms · {detail}" if detail else f"{dur_ms:.0f} ms")
                l_meta.setStyleSheet("color: #26D7A0; font-size: 10.5px; border: none;")
            elif status == "warning":
                l_name.setStyleSheet("color: #FDE68A; font-size: 11px; font-weight: 600; border: none;")
                l_meta.setText(f"{dur_ms:.0f} ms · {error or detail}")
                l_meta.setStyleSheet("color: #FFB648; font-size: 10.5px; border: none;")
            elif status == "error":
                l_name.setStyleSheet("color: #FECDD3; font-size: 11px; font-weight: 700; border: none;")
                l_meta.setText(error or detail or "Lỗi")
                l_meta.setStyleSheet("color: #FF465D; font-size: 10.5px; border: none;")

    def show_auth_error(self, title: str, message: str) -> None:
        self._error_visible = True
        self._error_title = title
        self._error_message = message
        self._indeterminate = False
        self._conn_state = "error"
        self._conn_badge = "Lỗi xác thực / kết nối"
        self._status_text = title or "Không thể xác minh tài khoản"
        self._lbl_err_msg.setText(message)
        self._err_frame.setVisible(True)
        self._err_frame.raise_()
        self.update()

    def toggle_details(self) -> None:
        self._expanded = not self._expanded
        screen = QApplication.primaryScreen()
        max_h = screen.availableGeometry().height() - 40 if screen is not None else self.SPLASH_H_EXPANDED
        target_h = min(self.SPLASH_H_EXPANDED, max(self.SPLASH_H + 140, max_h)) if self._expanded else self.SPLASH_H
        self.setFixedSize(self.SPLASH_W, target_h)
        self._static_bg_cache = self._build_static_bg_cache(target_h)
        if self._expanded:
            self._drawer.setGeometry(44, self.SPLASH_H - 4, self.SPLASH_W - 88, target_h - self.SPLASH_H - 10)
        self._drawer.setVisible(self._expanded)
        self.btn_details.setText("Thu gọn chi tiết ▴" if self._expanded else "Xem chi tiết khởi động ▾")
        self._center_on_screen()
        self.update()

    def copy_diagnostics_report(self) -> str:
        text = ""
        if self._report_provider is not None:
            try:
                text = self._report_provider()
            except Exception:
                text = ""
        if not text:
            lines = [f"Demo98 VietSub v{self.app_version} — Báo cáo khởi động ({time.monotonic() - self._t0:.1f}s)"]
            for sid, r in sorted(self._stage_rows.items(), key=lambda kv: kv[1]["index"]):
                lines.append(f"  {r['index']:02d}. {r['title']} [{r['status']}] {r['dur_ms']:.0f}ms {r['detail']}")
            text = "\n".join(lines)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self.btn_copy_diag.setText("✓ Đã sao chép")
        QTimer.singleShot(1800, lambda: self.btn_copy_diag.setText("Sao chép báo cáo chẩn đoán"))
        return text

    def _on_retry_clicked(self) -> None:
        self.reset_for_retry()
        self.retry_requested.emit()

    def _on_cancel_clicked(self) -> None:
        self._cancelled = True
        self._status_text = "Đang hủy khởi động an toàn..."
        self.stop_and_cleanup()
        self.cancel_requested.emit()
        self.close()

    def _tick(self) -> None:
        self._frame_count += 1
        # Nội suy tiến độ mượt (easing ~220ms) từ _display_progress tới _real_progress
        diff = self._real_progress - self._display_progress
        if abs(diff) > 0.12:
            self._display_progress += diff * 0.18
        else:
            self._display_progress = self._real_progress
        self.update()

    def stop_and_cleanup(self) -> None:
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        if self._fade_anim is not None:
            try:
                self._fade_anim.stop()
            except Exception:
                pass
        if self._fade_in_anim is not None:
            try:
                self._fade_in_anim.stop()
            except Exception:
                pass

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 220) -> None:
        """Đạt 100% khi MainWindow sẵn sàng, hiển thị MainWindow trước (opacity=1.0) rồi Fade Out Splash (220ms · §XIII)."""
        if self._finishing:
            return
        self._finishing = True
        self._indeterminate = False
        self._real_progress = 100.0
        self._display_progress = 100.0
        self._status_text = "DM Tool đã sẵn sàng."
        self._conn_badge = "Sẵn sàng"
        self._conn_state = "ready"
        self.update()

        # Hiện cửa sổ chính đặc 100% trước -> tuyệt đối không chớp trắng hoặc chớp đen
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
        anim.setDuration(max(180, min(280, int(fade_ms))))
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
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 1. Nền tĩnh & tiêu đề đã cache (~0.15ms)
        p.drawPixmap(0, 0, self._static_bg_cache)

        elapsed = time.monotonic() - self._t0
        cx = self.SPLASH_W * 0.5
        cy = 108.0

        # 2. Các hạt sáng chuyển động chậm (GPU-light · §VIII)
        if not self._low_power:
            p.setPen(Qt.PenStyle.NoPen)
            for xn, yn, rad, spd, ph in self._PARTICLES:
                px = xn * self.SPLASH_W + math.sin(elapsed * spd + ph) * 8.0
                py = yn * 260.0 + math.cos(elapsed * spd * 0.8 + ph) * 6.0
                alpha = int(38 + 48 * (0.5 + 0.5 * math.sin(elapsed * 1.4 + ph)))
                p.setBrush(QColor(255, 72, 109, alpha))
                p.drawEllipse(QPointF(px, py), rad, rad)

        # 3. Sóng âm thanh kỹ thuật số đối xứng 2 bên logo (§VIII)
        bar_count = 11
        for side in (-1, 1):
            for i in range(bar_count):
                dist = i / float(bar_count)
                bx = cx + side * (86.0 + i * 11.0)
                amp = (1.0 - dist * 0.72) * (0.35 + 0.65 * (0.5 + 0.5 * math.sin(elapsed * 3.2 - i * 0.55)))
                bh = 6.0 + amp * 30.0
                al = int(115 * (1.0 - dist * 0.65))
                p.setBrush(QColor(255, 23, 68, al) if i % 2 == 0 else QColor(255, 72, 109, al))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(bx - 1.8, cy - bh * 0.5, 3.6, bh), 1.8, 1.8)

        # 4. Quầng sáng đỏ thở nhẹ quanh logo (chu kỳ 2.8s)
        breath = 0.5 + 0.5 * math.sin((elapsed / 2.8) * math.tau)
        halo_r = 78.0 + breath * 10.0
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        halo.setColorAt(0.0, QColor(255, 23, 68, int(36 + breath * 26)))
        halo.setColorAt(0.6, QColor(255, 72, 109, int(14 + breath * 10)))
        halo.setColorAt(1.0, QColor(255, 23, 68, 0))
        p.setBrush(halo)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        # 5. Vòng ánh sáng mảnh bao quanh logo với cung sáng quay mượt
        ring_r = 66.0
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 72, 109, 55), 1.2))
        p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        if not self._low_power:
            arc_pen = QPen(QColor(255, 23, 68, 185), 2.0)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            start_deg = int((elapsed * 65.0) % 360.0)
            p.drawArc(QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2), -start_deg * 16, 68 * 16)

        # 6. Logo DM Tool nguyên bản + vệt sáng lướt qua tinh tế
        if not self._logo_pixmap.isNull():
            lw = int(round(self._logo_pixmap.width() / max(1.0, self._logo_pixmap.devicePixelRatio())))
            lh = int(round(self._logo_pixmap.height() / max(1.0, self._logo_pixmap.devicePixelRatio())))
            lx = int(cx - lw / 2)
            ly = int(cy - lh / 2)
            p.drawPixmap(lx, ly, self._logo_pixmap)

            if not self._low_power:
                sweep_phase = (elapsed % 3.4) / 3.4
                if sweep_phase < 0.45:
                    t_s = sweep_phase / 0.45
                    sx = lx - 40 + t_s * (lw + 80)
                    logo_clip = QPainterPath()
                    logo_clip.addEllipse(QPointF(cx, cy), lw * 0.48, lh * 0.48)
                    p.save()
                    p.setClipPath(logo_clip)
                    sw = QLinearGradient(sx - 24, ly, sx + 24, ly + lh)
                    sw.setColorAt(0.0, QColor(255, 255, 255, 0))
                    sw.setColorAt(0.5, QColor(255, 255, 255, 58))
                    sw.setColorAt(1.0, QColor(255, 255, 255, 0))
                    p.fillRect(QRectF(lx, ly, lw, lh), sw)
                    p.restore()

        # 7. Thanh thông tin phần cứng & hệ thống gọn (§VII)
        margin_x = 44.0
        content_w = self.SPLASH_W - margin_x * 2.0
        hw_rect = QRectF(margin_x, 266.0, content_w, 26.0)
        p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
        p.setBrush(QColor(20, 12, 17, 210))
        p.drawRoundedRect(hw_rect, 8.0, 8.0)

        hw_text = (
            f"GPU: {self._hw_info['gpu']}   ·   RAM: {self._hw_info['ram']}   ·   "
            f"{self._hw_info['ffmpeg']}   ·   {self._hw_info['conn']}"
        )
        p.setPen(QColor("#B6B6C4"))
        p.setFont(QFont("Segoe UI", 8.5, QFont.Weight.Medium))
        p.drawText(
            hw_rect.adjusted(10, 0, -10, 0),
            Qt.AlignmentFlag.AlignCenter,
            p.fontMetrics().elidedText(hw_text, Qt.TextElideMode.ElideRight, int(content_w - 20)),
        )

        # 8. Khu vực Loading (ẩn khi hộp lỗi xác thực đang hiện để không chồng lấp)
        if not self._error_visible:
            # Dòng trạng thái công đoạn bên trái + đồng hồ & % bên phải
            p.setPen(QColor(self.TEXT_PRI))
            p.setFont(QFont("Segoe UI", 10.5, QFont.Weight.DemiBold))
            p.drawText(
                QRectF(margin_x, 310, content_w - 130, 22),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._status_text,
            )

            pct_str = f"{elapsed:.1f}s  ·  {int(round(self._display_progress))}%"
            p.setPen(QColor(self.ACCENT))
            p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            p.drawText(
                QRectF(margin_x + content_w - 128, 310, 128, 22),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                pct_str,
            )

            # Thanh Loading 8px bo tròn + shimmer mượt (1.8s)
            bar_y = 342.0
            bar_h = 8.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.TRACK_BG))
            p.drawRoundedRect(QRectF(margin_x, bar_y, content_w, bar_h), 4.0, 4.0)

            clip_bar = QPainterPath()
            clip_bar.addRoundedRect(QRectF(margin_x, bar_y, content_w, bar_h), 4.0, 4.0)
            p.save()
            p.setClipPath(clip_bar)

            fill_w = max(0.0, content_w * (self._display_progress / 100.0))
            if fill_w > 1.0:
                grad = QLinearGradient(margin_x, bar_y, margin_x + max(fill_w, 40.0), bar_y)
                grad.setColorAt(0.0, QColor(self.PRIMARY))
                grad.setColorAt(1.0, QColor(self.ACCENT))
                p.setBrush(grad)
                p.drawRoundedRect(QRectF(margin_x, bar_y, fill_w, bar_h), 4.0, 4.0)

            if self._indeterminate:
                # Vệt chạy nhẹ trên nền khi đang chờ mạng/xác thực
                seg_w = content_w * 0.28
                pos = ((elapsed / 1.6) % 1.35) - 0.35
                sx = margin_x + pos * content_w
                igrad = QLinearGradient(sx, bar_y, sx + seg_w, bar_y)
                igrad.setColorAt(0.0, QColor(255, 72, 109, 0))
                igrad.setColorAt(0.5, QColor(255, 255, 255, 130))
                igrad.setColorAt(1.0, QColor(255, 72, 109, 0))
                p.setBrush(igrad)
                p.drawRoundedRect(QRectF(sx, bar_y, seg_w, bar_h), 4.0, 4.0)
            elif fill_w > 18.0:
                shim_pos = ((elapsed / 1.8) % 1.4) - 0.2
                sh_x = margin_x + fill_w * shim_pos
                sh_w = max(44.0, fill_w * 0.24)
                sgrad = QLinearGradient(sh_x, bar_y, sh_x + sh_w, bar_y)
                sgrad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sgrad.setColorAt(0.5, QColor(255, 255, 255, 120))
                sgrad.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.setBrush(sgrad)
                p.drawRoundedRect(QRectF(sh_x, bar_y, sh_w, bar_h), 4.0, 4.0)

            p.restore()

        # 9. Chân trang: Phiên bản thật · Trạng thái hệ thống (màu chuẩn) · Nút Xem chi tiết
        p.setPen(QColor(self.TEXT_SEC))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(
            QRectF(margin_x, 400, 150, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"Phiên bản v{self.app_version}",
        )

        badge_color = {
            "ready": self.COLOR_OK,
            "warning": self.COLOR_WARN,
            "error": self.COLOR_ERR,
        }.get(self._conn_state, self.TEXT_SEC)
        p.setPen(QColor(badge_color))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.drawText(
            QRectF(margin_x + 150, 400, content_w - 335, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"● {self._conn_badge}",
        )

        p.end()
        dt_ms = (time.perf_counter() - t_paint) * 1000.0
        self._frame_times_ms.append(dt_ms)
        if len(self._frame_times_ms) > 150:
            self._frame_times_ms.pop(0)


Demo98PixelSplashScreen = Demo98LauncherSplash


class SafeSimpleSplashScreen(QWidget):
    """Splash Screen siêu nhẹ dự phòng tuyệt đối (--safe-mode): nền đặc, không hiệu ứng, không lỗi đồ họa."""

    cancel_requested = Signal()
    retry_requested = Signal()
    check_connection_requested = Signal()

    def __init__(self, app_version: str = "2.4.0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app_version = app_version
        self._cancelled = False
        self.setWindowIcon(get_app_icon())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedSize(480, 230)
        self.setStyleSheet("QWidget { background-color: #09090D; color: #F5F5FA; border: 1px solid #3D1C26; border-radius: 14px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        lbl_ic = QLabel()
        lbl_ic.setStyleSheet("border: none; background: transparent;")
        lbl_ic.setPixmap(render_brand_logo_pixmap(52))
        lbl_t = QLabel(f"<b style='font-size:20px;'>Demo98 VietSub</b><br><span style='color:#A5A5B3; font-size:12px;'>v{app_version} · Safe Mode</span>")
        lbl_t.setStyleSheet("border: none; background: transparent;")
        top.addWidget(lbl_ic)
        top.addWidget(lbl_t, 1)
        lay.addLayout(top)

        self.lbl_status = QLabel("Đang khởi động an toàn...")
        self.lbl_status.setStyleSheet("color: #F5F5FA; font-size: 13px; border: none;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            "QProgressBar { background: #23121A; border: none; border-radius: 4px; } "
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF1744, stop:1 #FF486D); border-radius: 4px; }"
        )

        lay.addWidget(self.lbl_status)
        lay.addWidget(self.bar)
        lay.addStretch(1)

        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + (geo.height() - self.height()) // 2)

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    @property
    def measured_fps(self) -> float:
        return 0.0

    @property
    def p95_frame_time_ms(self) -> float:
        return 0.0

    def set_progress(self, percent: int | float, status_text: str = "", indeterminate: bool = False, stage_id: str = "") -> None:
        self.bar.setValue(max(0, min(100, int(percent))))
        if status_text:
            self.lbl_status.setText(status_text)

    def set_connection_status(self, text: str, state: str = "running") -> None:
        pass

    def set_hardware_info(self, info: dict[str, Any]) -> None:
        pass

    def update_stage(self, stage_id: str, status: str, dur_ms: float = 0.0, detail: str = "", error: str = "") -> None:
        pass

    def show_auth_error(self, title: str, message: str) -> None:
        self.lbl_status.setText(f"{title}: {message}")

    def finish_and_transition(self, main_window: QWidget, fade_ms: int = 0) -> None:
        main_window.setWindowOpacity(1.0)
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
        self.close()
        self.deleteLater()
