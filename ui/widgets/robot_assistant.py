from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFont,
    QMouseEvent,
    QMovie,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.ai_assistant_service import (
    AntigravityCLIConnector,
    ApiKeyCheckResult,
    EditProposal,
    check_chatgpt_connection_status,
    delete_key_from_os_store,
    load_saved_key,
    save_key_to_os_store,
    verify_api_key_lightweight,
)
from ui.icons import make_svg_icon

_C_BG = "#121319"
_C_FIELD = "#0B0C10"
_C_CARD = "#1A1B24"
_C_BORDER = "#292B36"
_C_RED = "#FF1744"
_C_RED_HOVER = "#FF3A60"
_C_GREEN = "#26D7A0"
_C_WARN = "#FFB84D"
_C_TEXT = "#F5F6FA"
_C_MUTED = "#A9ACB8"


class RobotAvatarWidget(QWidget):
    """Biểu tượng Robot Trợ lý AI (§3.1):
    - Tự động dùng assets/branding/02_robot.gif nếu có; mặc định vẽ vector sắc nét (vỏ trắng, tai đỏ, mắt xanh sáng, má hồng, ăng-ten trái tim).
    - 6 trạng thái theo thứ tự ưu tiên chặt: error > connecting/responding > unread > hover > idle.
    - Chỉ 1 QTimer duy nhất, dừng khi ẩn hoặc bật giảm chuyển động.
    """

    def __init__(self, size_px: int = 44, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size_px, size_px)
        self._state: str = "idle"
        self._unread_count: int = 0
        self._reduced_motion: bool = False
        self._tick: int = 0
        self._movie: QMovie | None = None

        gif_path = Path(__file__).resolve().parent.parent.parent / "assets" / "branding" / "02_robot.gif"
        if gif_path.is_file():
            mv = QMovie(str(gif_path))
            if mv.isValid():
                mv.setScaledSize(QSize(size_px, size_px))
                mv.frameChanged.connect(self.update)
                self._movie = mv

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._on_tick)

    def set_visual_state(self, state: str, unread_count: int = 0) -> None:
        self._state = state
        self._unread_count = max(0, int(unread_count))
        self._sync_timer()
        self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        should_anim = (not self._reduced_motion) and self.isVisible() and self._state in ("hover", "connecting", "responding")
        if should_anim:
            if not self._timer.isActive():
                self._timer.start()
            if self._movie is not None and self._movie.state() != QMovie.MovieState.Running:
                self._movie.start()
        else:
            if self._timer.isActive():
                self._timer.stop()
            if self._movie is not None and self._movie.state() == QMovie.MovieState.Running:
                self._movie.stop()

    def _on_tick(self) -> None:
        self._tick = (self._tick + 1) % 12
        if self._state == "hover" and self._tick == 0:
            self._state = "idle"
            self._sync_timer()
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        if self._movie is not None:
            pm = self._movie.currentPixmap()
            if not pm.isNull():
                p.drawPixmap(0, 0, w, h, pm)
        else:
            cx, cy = w / 2.0, h * 0.56
            if self._state == "connecting":
                p.setPen(QPen(QColor("#38BDF8"), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawArc(QRectF(2, 2, w - 4, h - 4), (self._tick * 30) * 16, 120 * 16)

            p.setPen(QPen(QColor(_C_RED), max(1.5, w * 0.036)))
            p.drawLine(QPointF(cx, h * 0.24), QPointF(cx, h * 0.12))
            p.setPen(Qt.PenStyle.NoPen)
            heart_alpha = 255 if (self._state != "responding" or self._tick % 2 == 0) else 130
            p.setBrush(QColor(255, 23, 68, heart_alpha))
            hr = max(2.2, w * 0.055)
            p.drawEllipse(QPointF(cx - hr * 0.9, h * 0.11), hr, hr)
            p.drawEllipse(QPointF(cx + hr * 0.9, h * 0.11), hr, hr)

            p.setBrush(QColor(_C_RED))
            ear_w = max(5.0, w * 0.12)
            ear_h = max(11.0, h * 0.26)
            p.drawRoundedRect(QRectF(w * 0.10, cy - ear_h / 2, ear_w, ear_h), 3.0, 3.0)
            p.drawRoundedRect(QRectF(w * 0.90 - ear_w, cy - ear_h / 2, ear_w, ear_h), 3.0, 3.0)

            head = QRectF(w * 0.18, h * 0.24, w * 0.64, h * 0.56)
            p.setBrush(QColor(_C_TEXT))
            p.drawRoundedRect(head, max(8.0, w * 0.19), max(8.0, w * 0.19))

            pad = max(3.5, w * 0.08)
            face = head.adjusted(pad, pad, -pad, -pad)
            p.setBrush(QColor("#11131A"))
            p.drawRoundedRect(face, max(5.5, w * 0.13), max(5.5, w * 0.13))

            eye_y = face.center().y() - 1.0
            dx = max(4.5, face.width() * 0.22)
            left_x = face.center().x() - dx
            right_x = face.center().x() + dx
            er = max(2.2, w * 0.055)
            if self._state == "error":
                p.setPen(QPen(QColor(_C_WARN), 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(left_x, eye_y), er, er)
                p.drawEllipse(QPointF(right_x, eye_y), er, er)
            elif self._state == "unread":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FF4D8D"))
                p.drawEllipse(QPointF(left_x, eye_y), er, er)
                p.drawEllipse(QPointF(right_x, eye_y), er, er)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#38BDF8"))
                p.drawEllipse(QPointF(left_x, eye_y), er, er)
                p.drawEllipse(QPointF(right_x, eye_y), er, er)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 128, 171, 150))
            p.drawEllipse(QPointF(left_x - er, eye_y + er * 1.7), er * 0.85, er * 0.55)
            p.drawEllipse(QPointF(right_x + er, eye_y + er * 1.7), er * 0.85, er * 0.55)

        if self._state == "error":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(_C_WARN))
            p.drawEllipse(QRectF(w - 14, 1, 13, 13))
            p.setPen(QColor("#090A0E"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.drawText(QRectF(w - 14, 1, 13, 13), Qt.AlignmentFlag.AlignCenter, "!")
        elif self._unread_count > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(_C_RED))
            p.drawEllipse(QRectF(w - 15, 1, 14, 14))
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
            p.drawText(QRectF(w - 15, 1, 14, 14), Qt.AlignmentFlag.AlignCenter, str(min(9, self._unread_count)))
        p.end()


class _MaskedApiKeyEdit(QLineEdit):
    """Ô nhập API key luôn che kín ngay khi gõ/dán; tự động che lại khi mất tiêu điểm."""

    masked_on_blur = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setEchoMode(QLineEdit.EchoMode.Password)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # type: ignore[override]
        if self.echoMode() != QLineEdit.EchoMode.Password:
            self.setEchoMode(QLineEdit.EchoMode.Password)
            self.masked_on_blur.emit()
        super().focusOutEvent(event)


class AIAssistantPanel(QFrame):
    """Bảng Trợ lý AI tích hợp trực tiếp 2 tab Đăng nhập & Nhập API key (không mở hộp thoại kết nối riêng)."""

    prompt_submitted = Signal(str, str, str)  # (provider_id, scope_mode, prompt_text)
    stop_requested = Signal()
    proposal_applied = Signal(object)  # EditProposal
    jump_to_cue_requested = Signal(str)  # cue_id
    suggest_video_name_accepted = Signal(str)
    closed_or_minimized = Signal()

    _check_done_sig = Signal(int, int, object, bool)  # (req_id, cfg_ver, ApiKeyCheckResult, auto_connect)

    QUICK_PROMPTS: tuple[str, ...] = (
        "Dịch tự nhiên hơn",
        "Kiểm tra xưng hô",
        "Rút gọn cho khớp giọng",
    )

    def __init__(self, secrets: Any = None, config: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_AIAssistantPanel")
        self._secrets = secrets
        self._config = config
        self._agy = AntigravityCLIConnector(enabled=True)
        self._pinned = False
        self._drag_origin: QPoint | None = None
        self._dragging = False
        self._proposals: list[EditProposal] = []
        self._scope_count: int = 1

        # Trạng thái kết nối hiện tại (session-only hoặc đã lưu trong kho bảo mật OS)
        self._session_keys: dict[str, str] = {}
        self._active_provider_id: str = ""  # "" | "gemini" | "openai" | "antigravity"
        self._active_provider_label: str = ""
        self._active_models: list[str] = []
        self._active_capability: str = ""

        # Bộ đếm chống phản hồi kiểm tra khóa đến muộn
        self._check_req_id: int = 0
        self._config_version: int = 0
        self._check_cancel_event: threading.Event | None = None
        self._is_checking: bool = False
        self._last_verified: ApiKeyCheckResult | None = None
        self._last_verified_key: str = ""

        self.setMinimumSize(300, 280)
        self.resize(360, 360)
        self.setStyleSheet(
            f"QFrame#DM_AIAssistantPanel {{ background-color: {_C_BG}; border: 1px solid {_C_RED}; border-radius: 12px; }}"
        )

        self._check_done_sig.connect(self._on_check_finished, Qt.ConnectionType.QueuedConnection)
        self._build_ui()
        self._detect_existing_connection_on_boot()

    # ------------------------------------------------------------------
    # XÂY DỰNG GIAO DIỆN: HEADER + STACK (0=SETUP 2 TAB | 1=HỘI THOẠI)
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # 1) Header (tay nắm 6 chấm, robot nhỏ, Trợ lý AI, ghim, thu nhỏ, đóng)
        self.header_bar = QFrame()
        self.header_bar.setFixedHeight(32)
        self.header_bar.setStyleSheet(f"background: transparent; border-bottom: 1px solid {_C_BORDER};")
        hl = QHBoxLayout(self.header_bar)
        hl.setContentsMargins(2, 0, 2, 4)
        hl.setSpacing(6)

        lbl_grip = QLabel("⋮⋮")
        lbl_grip.setStyleSheet(f"color: {_C_MUTED}; font-size: 13px; font-weight: 700; border: none;")
        self.mini_robot = RobotAvatarWidget(size_px=24)
        lbl_name = QLabel("Trợ lý AI")
        lbl_name.setStyleSheet(f"color: {_C_TEXT}; font-size: 13.5px; font-weight: 700; border: none;")

        btn_qss = (
            f"QPushButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; "
            f"color: {_C_MUTED}; font-size: 12px; font-weight: 700; }}"
            "QPushButton:hover { background-color: #232530; color: #FFFFFF; }"
            f"QPushButton:checked {{ background-color: rgba(255, 23, 68, 0.22); border-color: {_C_RED}; color: #FFFFFF; }}"
        )
        self.btn_pin = QPushButton("📌")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setFixedSize(24, 24)
        self.btn_pin.setToolTip("Ghim vị trí bảng Trợ lý AI")
        self.btn_pin.setStyleSheet(btn_qss)
        self.btn_pin.toggled.connect(self.set_pinned)

        self.btn_min = QPushButton("−")
        self.btn_min.setFixedSize(24, 24)
        self.btn_min.setToolTip("Thu nhỏ bảng Trợ lý AI")
        self.btn_min.setStyleSheet(btn_qss)
        self.btn_min.clicked.connect(self._minimize_panel)

        self.btn_close = QPushButton("×")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setToolTip("Ẩn bảng (giữ bản nháp & lịch sử)")
        self.btn_close.setStyleSheet(btn_qss)
        self.btn_close.clicked.connect(self._minimize_panel)

        for w in (lbl_grip, self.mini_robot, lbl_name):
            hl.addWidget(w)
        hl.addStretch()
        for w in (self.btn_pin, self.btn_min, self.btn_close):
            hl.addWidget(w)
        root.addWidget(self.header_bar)

        # 2) Stack chính: 0 = Kết nối 2 tab (Đăng nhập | Nhập API key), 1 = Hội thoại
        self.main_stack = QStackedWidget()
        root.addWidget(self.main_stack, 1)

        self._build_setup_page()
        self._build_chat_page()

    def _build_setup_page(self) -> None:
        setup_wrap = QWidget()
        sl = QVBoxLayout(setup_wrap)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)

        # Nút quay về hội thoại (chỉ hiện khi đã có kết nối và mở từ 'Quản lý kết nối')
        self.btn_back_to_chat = QPushButton("← Trở về hội thoại")
        self.btn_back_to_chat.setVisible(False)
        self.btn_back_to_chat.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back_to_chat.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_MUTED}; border: none; text-align: left; font-size: 11.5px; font-weight: 600; padding: 0 2px; }}"
            f"QPushButton:hover {{ color: {_C_TEXT}; }}"
        )
        self.btn_back_to_chat.clicked.connect(self._show_chat_view)
        sl.addWidget(self.btn_back_to_chat)

        # Thanh 2 tab phân đoạn: Đăng nhập | Nhập API key (chỉ 1 tab hiển thị tại 1 thời điểm)
        seg = QFrame()
        seg.setStyleSheet(f"QFrame {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 8px; }}")
        segl = QHBoxLayout(seg)
        segl.setContentsMargins(3, 3, 3, 3)
        segl.setSpacing(4)

        self.btn_tab_login = QPushButton("Đăng nhập")
        self.btn_tab_login.setCheckable(True)
        self.btn_tab_login.setFixedHeight(28)
        self.btn_tab_login.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_login.clicked.connect(lambda: self.select_setup_tab(0))

        self.btn_tab_apikey = QPushButton("Nhập API key")
        self.btn_tab_apikey.setCheckable(True)
        self.btn_tab_apikey.setFixedHeight(28)
        self.btn_tab_apikey.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_apikey.clicked.connect(lambda: self.select_setup_tab(1))

        segl.addWidget(self.btn_tab_login, 1)
        segl.addWidget(self.btn_tab_apikey, 1)
        sl.addWidget(seg)

        # Vùng cuộn dọc cho nội dung tab (hỗ trợ DPI cao)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        self.setup_tabs = QStackedWidget()
        scroll.setWidget(self.setup_tabs)
        sl.addWidget(scroll, 1)

        # --- TAB 0: ĐĂNG NHẬP (ChatGPT & Antigravity) ---
        tab_login = QWidget()
        tl = QVBoxLayout(tab_login)
        tl.setContentsMargins(4, 8, 4, 6)
        tl.setSpacing(8)

        rob_row = QHBoxLayout()
        rob_row.addStretch()
        self.hero_robot = RobotAvatarWidget(size_px=64)
        rob_row.addWidget(self.hero_robot)
        rob_row.addStretch()
        tl.addLayout(rob_row)

        lbl_ct = QLabel("Kết nối tài khoản")
        lbl_ct.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_ct.setStyleSheet(f"color: {_C_TEXT}; font-size: 15px; font-weight: 800; background: transparent;")
        tl.addWidget(lbl_ct)

        login_btn_qss = (
            f"QPushButton {{ background-color: {_C_CARD}; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; "
            "border-radius: 9px; font-size: 12.5px; font-weight: 700; padding: 0 12px; }"
            f"QPushButton:hover {{ border-color: {_C_RED}; background-color: #212330; }}"
        )
        self.btn_login_chatgpt = QPushButton("  Đăng nhập ChatGPT  ↗")
        self.btn_login_chatgpt.setIcon(make_svg_icon("sparkles", "#FFFFFF", 16))
        self.btn_login_chatgpt.setFixedHeight(38)
        self.btn_login_chatgpt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_chatgpt.setStyleSheet(login_btn_qss)
        self.btn_login_chatgpt.clicked.connect(self._on_login_chatgpt_clicked)
        tl.addWidget(self.btn_login_chatgpt)

        self.btn_login_agy = QPushButton("  Kết nối Antigravity  ↗")
        self.btn_login_agy.setIcon(make_svg_icon("bot", "#38BDF8", 16))
        self.btn_login_agy.setFixedHeight(38)
        self.btn_login_agy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_agy.setStyleSheet(login_btn_qss)
        self.btn_login_agy.clicked.connect(self._on_login_antigravity_clicked)
        tl.addWidget(self.btn_login_agy)

        self.lbl_login_status = QLabel("Xác thực qua trình duyệt · Không nhập mật khẩu vào DM Tool")
        self.lbl_login_status.setWordWrap(True)
        self.lbl_login_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_login_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px; background: transparent;")
        tl.addWidget(self.lbl_login_status)

        self.btn_login_fallback_key = QPushButton("Chuyển sang Nhập API key (OpenAI / Gemini) →")
        self.btn_login_fallback_key.setVisible(False)
        self.btn_login_fallback_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_fallback_key.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_RED}; border: none; font-size: 11.5px; font-weight: 700; }}"
            "QPushButton:hover { text-decoration: underline; }"
        )
        self.btn_login_fallback_key.clicked.connect(lambda: self.open_api_key_tab("openai"))
        tl.addWidget(self.btn_login_fallback_key)

        self.btn_agy_recheck = QPushButton("Kiểm tra lại trạng thái Antigravity")
        self.btn_agy_recheck.setVisible(False)
        self.btn_agy_recheck.setFixedHeight(28)
        self.btn_agy_recheck.setStyleSheet(login_btn_qss)
        self.btn_agy_recheck.clicked.connect(self._recheck_antigravity)
        tl.addWidget(self.btn_agy_recheck)

        tl.addStretch(1)
        self.setup_tabs.addWidget(tab_login)

        # --- TAB 1: NHẬP API KEY (Gemini API / OpenAI API) ---
        tab_key = QWidget()
        kl = QVBoxLayout(tab_key)
        kl.setContentsMargins(4, 4, 4, 6)
        kl.setSpacing(8)

        lbl_p = QLabel("Nhà cung cấp")
        lbl_p.setStyleSheet(f"color: {_C_MUTED}; font-size: 11.5px; font-weight: 600;")
        kl.addWidget(lbl_p)

        self.cmb_key_provider = QComboBox()
        self.cmb_key_provider.addItem("Gemini API", "gemini")
        self.cmb_key_provider.addItem("OpenAI API", "openai")
        self.cmb_key_provider.setFixedHeight(34)
        self.cmb_key_provider.setStyleSheet(
            f"QComboBox {{ background-color: {_C_FIELD}; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; "
            "border-radius: 8px; padding: 0 10px; font-size: 12.5px; font-weight: 600; }"
            f"QComboBox:hover {{ border-color: {_C_RED}; }}"
        )
        self.cmb_key_provider.currentIndexChanged.connect(self._on_key_provider_changed)
        kl.addWidget(self.cmb_key_provider)

        lbl_k = QLabel("API key")
        lbl_k.setStyleSheet(f"color: {_C_MUTED}; font-size: 11.5px; font-weight: 600;")
        kl.addWidget(lbl_k)

        key_frame = QFrame()
        key_frame.setStyleSheet(
            f"QFrame {{ background-color: {_C_FIELD}; border: 1.5px solid {_C_RED}; border-radius: 8px; }}"
        )
        kfl = QHBoxLayout(key_frame)
        kfl.setContentsMargins(8, 2, 4, 2)
        kfl.setSpacing(4)

        self.edt_api_key = _MaskedApiKeyEdit()
        self.edt_api_key.setPlaceholderText("Dán hoặc nhập API key (luôn che kín)...")
        self.edt_api_key.setFixedHeight(30)
        self.edt_api_key.setStyleSheet(f"QLineEdit {{ background: transparent; border: none; color: {_C_TEXT}; font-size: 12px; }}")
        self.edt_api_key.textChanged.connect(self._on_key_text_changed)
        self.edt_api_key.masked_on_blur.connect(self._on_key_masked_on_blur)

        self.btn_eye = QPushButton()
        self.btn_eye.setFixedSize(26, 26)
        self.btn_eye.setCheckable(True)
        self.btn_eye.setIcon(make_svg_icon("eye", _C_MUTED, 15))
        self.btn_eye.setToolTip("Hiện tạm thời (tự che lại khi rời ô nhập)")
        self.btn_eye.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_eye.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 5px; } QPushButton:hover { background: #232534; }")
        self.btn_eye.toggled.connect(self._toggle_key_visibility)

        self.btn_paste = QPushButton()
        self.btn_paste.setFixedSize(26, 26)
        self.btn_paste.setIcon(make_svg_icon("copy", _C_MUTED, 14))
        self.btn_paste.setToolTip("Dán từ khay nhớ tạm (chỉ đọc clipboard khi nhấn)")
        self.btn_paste.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_paste.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 5px; } QPushButton:hover { background: #232534; }")
        self.btn_paste.clicked.connect(self._paste_key_from_clipboard)

        kfl.addWidget(self.edt_api_key, 1)
        kfl.addWidget(self.btn_eye)
        kfl.addWidget(self.btn_paste)
        kl.addWidget(key_frame)

        # Ghi nhớ trên máy này (MẶC ĐỊNH BỎ CHỌN!)
        self.chk_remember = QCheckBox("Ghi nhớ trên máy này (kho bảo mật hệ điều hành)")
        self.chk_remember.setChecked(False)
        self.chk_remember.setStyleSheet(f"color: {_C_TEXT}; font-size: 11.5px;")
        kl.addWidget(self.chk_remember)

        # Chọn model khả dụng (hiện sau khi xác thực thành công)
        self.cmb_key_model = QComboBox()
        self.cmb_key_model.setVisible(False)
        self.cmb_key_model.setFixedHeight(30)
        self.cmb_key_model.setStyleSheet(
            f"QComboBox {{ background-color: {_C_FIELD}; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; border-radius: 7px; padding: 0 8px; font-size: 11.5px; }}"
        )
        kl.addWidget(self.cmb_key_model)

        # Trạng thái kiểm tra & thông báo chi phí riêng
        self.lbl_key_status = QLabel("Chưa kiểm tra kết nối · API có thể tính phí riêng.")
        self.lbl_key_status.setWordWrap(True)
        self.lbl_key_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px;")
        kl.addWidget(self.lbl_key_status)

        # Hàng nút phụ khi có kết nối / khóa đã lưu: Ngắt kết nối & Xóa khóa đã lưu
        mgmt_row = QHBoxLayout()
        mgmt_row.setSpacing(6)
        self.btn_disconnect = QPushButton("Ngắt kết nối")
        self.btn_disconnect.setVisible(False)
        self.btn_disconnect.setFixedHeight(26)
        self.btn_disconnect.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_MUTED}; border: 1px solid {_C_BORDER}; border-radius: 6px; font-size: 11px; padding: 0 8px; }}"
            f"QPushButton:hover {{ color: {_C_TEXT}; border-color: {_C_WARN}; }}"
        )
        self.btn_disconnect.clicked.connect(self._disconnect_active)

        self.btn_delete_saved = QPushButton("Xóa khóa đã lưu")
        self.btn_delete_saved.setVisible(False)
        self.btn_delete_saved.setFixedHeight(26)
        self.btn_delete_saved.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_WARN}; border: 1px solid {_C_BORDER}; border-radius: 6px; font-size: 11px; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {_C_RED}; color: {_C_RED}; }}"
        )
        self.btn_delete_saved.clicked.connect(self._delete_saved_key)
        mgmt_row.addWidget(self.btn_disconnect)
        mgmt_row.addWidget(self.btn_delete_saved)
        mgmt_row.addStretch()
        kl.addLayout(mgmt_row)

        kl.addStretch(1)
        self.setup_tabs.addWidget(tab_key)

        # Hàng nút chính luôn thấy ở đáy khi ở Tab Nhập API key: Kiểm tra (/Hủy) + Kết nối
        self.key_action_bar = QWidget()
        kal = QHBoxLayout(self.key_action_bar)
        kal.setContentsMargins(0, 2, 0, 0)
        kal.setSpacing(8)

        self.btn_test_key = QPushButton("Kiểm tra")
        self.btn_test_key.setFixedHeight(34)
        self.btn_test_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test_key.setStyleSheet(
            f"QPushButton {{ background-color: {_C_CARD}; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; border-radius: 8px; font-size: 12.5px; font-weight: 700; }}"
            f"QPushButton:hover {{ border-color: {_C_RED}; }}"
        )
        self.btn_test_key.clicked.connect(self._on_test_or_cancel_clicked)

        self.btn_connect_key = QPushButton("Kết nối")
        self.btn_connect_key.setFixedHeight(34)
        self.btn_connect_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_connect_key.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 8px; font-size: 12.5px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_connect_key.clicked.connect(self._on_connect_key_clicked)

        kal.addWidget(self.btn_test_key, 1)
        kal.addWidget(self.btn_connect_key, 1)
        sl.addWidget(self.key_action_bar)

        self.main_stack.addWidget(setup_wrap)

    def _build_chat_page(self) -> None:
        chat_wrap = QWidget()
        cl = QVBoxLayout(chat_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)

        # Dòng trên ghi rõ nhà cung cấp + trạng thái + Quản lý kết nối (mở lại 2 tab inline)
        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.lbl_active_conn = QLabel("Chưa kết nối")
        self.lbl_active_conn.setStyleSheet(f"color: {_C_GREEN}; font-size: 11px; font-weight: 700;")
        self.btn_manage_conn = QPushButton("Quản lý kết nối")
        self.btn_manage_conn.setFixedHeight(24)
        self.btn_manage_conn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_manage_conn.setStyleSheet(
            f"QPushButton {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 6px; color: {_C_MUTED}; font-size: 10.5px; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {_C_RED}; color: {_C_TEXT}; }}"
        )
        self.btn_manage_conn.clicked.connect(self.open_connection_setup)
        top_row.addWidget(self.lbl_active_conn, 1)
        top_row.addWidget(self.btn_manage_conn)
        cl.addLayout(top_row)

        # 3 lệnh nhanh
        chips_lay = QHBoxLayout()
        chips_lay.setSpacing(4)
        for chip_txt in self.QUICK_PROMPTS:
            b = QPushButton(chip_txt)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 9px; color: #D4D4D8; font-size: 10px; padding: 3px 6px; }}"
                f"QPushButton:hover {{ border-color: {_C_RED}; color: #FFFFFF; }}"
            )
            b.clicked.connect(lambda _=False, t=chip_txt: self._trigger_quick_prompt(t))
            chips_lay.addWidget(b)
        cl.addLayout(chips_lay)

        # Vùng hội thoại cuộn
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setStyleSheet(f"QScrollArea, QScrollArea > QWidget > QWidget {{ background: {_C_FIELD}; border-radius: 8px; }}")
        self.chat_body = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setContentsMargins(8, 8, 8, 8)
        self.chat_layout.setSpacing(6)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_body)
        cl.addWidget(self.chat_scroll, 1)

        # Phạm vi gửi + số câu
        scope_row = QHBoxLayout()
        scope_row.setSpacing(6)
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("Câu đang chọn", "selected")
        self.cmb_scope.addItem("Vùng đã đánh dấu", "marked")
        self.cmb_scope.addItem("Toàn bộ phụ đề", "all")
        self.cmb_scope.setStyleSheet(
            f"QComboBox {{ background-color: {_C_FIELD}; border: 1px solid {_C_BORDER}; border-radius: 6px; color: {_C_MUTED}; padding: 2px 6px; font-size: 10.5px; }}"
        )
        self.lbl_scope_count = QLabel("Sẽ gửi: 1 câu")
        self.lbl_scope_count.setStyleSheet(f"color: {_C_MUTED}; font-size: 10.5px;")
        scope_row.addWidget(self.cmb_scope)
        scope_row.addWidget(self.lbl_scope_count)
        scope_row.addStretch()
        cl.addLayout(scope_row)

        # Ô nhập + Gửi + SizeGrip
        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.edt_prompt = QLineEdit()
        self.edt_prompt.setPlaceholderText("Nhập yêu cầu biên tập...")
        self.edt_prompt.setFixedHeight(32)
        self.edt_prompt.setStyleSheet(
            f"QLineEdit {{ background-color: {_C_FIELD}; border: 1px solid {_C_BORDER}; border-radius: 7px; color: {_C_TEXT}; padding: 0 8px; font-size: 11.5px; }}"
            f"QLineEdit:focus {{ border-color: {_C_RED}; }}"
        )
        self.edt_prompt.returnPressed.connect(self._on_send_clicked)

        self.btn_send = QPushButton("Gửi")
        self.btn_send.setFixedHeight(32)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; border: none; border-radius: 7px; color: #FFFFFF; font-size: 11.5px; font-weight: 700; padding: 0 12px; }}"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_send.clicked.connect(self._on_send_clicked)

        self.size_grip = QSizeGrip(self)
        input_row.addWidget(self.edt_prompt, 1)
        input_row.addWidget(self.btn_send)
        input_row.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        cl.addLayout(input_row)

        self.main_stack.addWidget(chat_wrap)

    # ------------------------------------------------------------------
    # ĐIỀU PHỐI TAB KẾT NỐI & TRẠNG THÁI MỞ LẦN ĐẦU (Mục 1)
    # ------------------------------------------------------------------
    def _detect_existing_connection_on_boot(self) -> None:
        """Kiểm tra kết nối đã lưu hợp lệ (nếu có) để quyết định mở Hội thoại hay 2 tab Kết nối."""
        gem_key = load_saved_key(self._secrets, "gemini")
        oai_key = load_saved_key(self._secrets, "openai")
        default_prov = str(self._config.get("default_translate_provider", "") or "").lower() if self._config is not None else ""

        if gem_key:
            self._set_active_connection("gemini", "Gemini API", ["Nhà cung cấp tự chọn"], "Đã nạp khóa đã lưu từ kho bảo mật OS.")
            self._show_chat_view()
            return
        if oai_key:
            self._set_active_connection("openai", "OpenAI API", ["Nhà cung cấp tự chọn"], "Đã nạp khóa đã lưu từ kho bảo mật OS.")
            self._show_chat_view()
            return

        # Chưa có kết nối sử dụng được:
        # Nếu người dùng đang chọn Gemini API nhưng thiếu khóa -> mở thẳng Nhập API key và chọn Gemini API
        if default_prov == "gemini":
            self.open_api_key_tab("gemini")
        else:
            self.main_stack.setCurrentIndex(0)
            self.select_setup_tab(0)

    def select_setup_tab(self, tab_index: int) -> None:
        # Đổi tab hủy yêu cầu kiểm tra đang chờ nếu rời tab API key
        if tab_index != 1 and self._is_checking:
            self._cancel_active_check()
        idx = 1 if tab_index == 1 else 0
        self.setup_tabs.setCurrentIndex(idx)
        self.key_action_bar.setVisible(idx == 1)

        act_qss = (
            f"QPushButton {{ background-color: rgba(255, 23, 68, 0.24); color: #FFFFFF; "
            f"border: none; border-bottom: 2px solid {_C_RED}; border-radius: 6px; font-size: 12px; font-weight: 700; }}"
        )
        idle_qss = (
            f"QPushButton {{ background: transparent; color: {_C_MUTED}; border: none; border-radius: 6px; font-size: 12px; font-weight: 600; }}"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        self.btn_tab_login.setChecked(idx == 0)
        self.btn_tab_apikey.setChecked(idx == 1)
        self.btn_tab_login.setStyleSheet(act_qss if idx == 0 else idle_qss)
        self.btn_tab_apikey.setStyleSheet(act_qss if idx == 1 else idle_qss)
        self._refresh_saved_key_buttons()

    def open_connection_setup(self) -> None:
        self.btn_back_to_chat.setVisible(bool(self._active_provider_id))
        self.main_stack.setCurrentIndex(0)
        if self._active_provider_id in ("gemini", "openai"):
            self.open_api_key_tab(self._active_provider_id)
        else:
            self.select_setup_tab(0)

    def open_api_key_tab(self, provider_id: str = "gemini") -> None:
        self.btn_back_to_chat.setVisible(bool(self._active_provider_id))
        self.main_stack.setCurrentIndex(0)
        idx = self.cmb_key_provider.findData(provider_id)
        if idx >= 0:
            self.cmb_key_provider.setCurrentIndex(idx)
        self.select_setup_tab(1)

    def _show_chat_view(self) -> None:
        if not self._active_provider_id:
            return
        self.main_stack.setCurrentIndex(1)

    def _set_active_connection(self, provider_id: str, label: str, models: list[str], capability: str) -> None:
        self._active_provider_id = provider_id
        self._active_provider_label = label
        self._active_models = list(models) if models else ["Nhà cung cấp tự chọn"]
        self._active_capability = capability
        self.lbl_active_conn.setText(f"● {label} · Sẵn sàng")
        self.lbl_active_conn.setToolTip(capability)
        self._refresh_saved_key_buttons()

    def _refresh_saved_key_buttons(self) -> None:
        pid = str(self.cmb_key_provider.currentData() or "gemini")
        has_saved = bool(load_saved_key(self._secrets, pid))
        self.btn_disconnect.setVisible(bool(self._active_provider_id))
        self.btn_delete_saved.setVisible(has_saved)

    # ------------------------------------------------------------------
    # TAB 0: ĐĂNG NHẬP (ChatGPT & Antigravity — Mục 2)
    # ------------------------------------------------------------------
    def _on_login_chatgpt_clicked(self) -> None:
        st = check_chatgpt_connection_status(self._secrets)
        self.lbl_login_status.setText(st.message)
        self.lbl_login_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
        self.btn_login_fallback_key.setVisible(True)

    def _on_login_antigravity_clicked(self) -> None:
        st = self._agy.check_status()
        if st.can_send:
            # Phiên hiện tại còn hiệu lực -> không ép đăng nhập lại
            self._set_active_connection("antigravity", "Google Antigravity", st.models, st.message)
            self._show_chat_view()
            return
        launched = self._agy.launch_login()
        self.btn_agy_recheck.setVisible(True)
        if not launched:
            self.lbl_login_status.setText(
                f"Chưa cài Antigravity CLI (agy). Hướng dẫn cài: {AntigravityCLIConnector.INSTALL_URL}"
            )
            self.lbl_login_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
        else:
            self.lbl_login_status.setText("Đang xác thực qua trình duyệt hệ thống (agy login). Hủy sẽ quay về tab này; sau khi xong bấm 'Kiểm tra lại'.")
            self.lbl_login_status.setStyleSheet(f"color: {_C_TEXT}; font-size: 11px;")

    def _recheck_antigravity(self) -> None:
        st = self._agy.check_status()
        if st.can_send:
            self._set_active_connection("antigravity", "Google Antigravity", st.models, st.message)
            self._show_chat_view()
        else:
            self.lbl_login_status.setText(st.message)
            self.lbl_login_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")

    # ------------------------------------------------------------------
    # TAB 1: NHẬP API KEY (Mục 3.1 – 3.7)
    # ------------------------------------------------------------------
    def _on_key_provider_changed(self, _idx: int) -> None:
        # Đổi nhà cung cấp -> xóa nội dung ô khóa đang nhập & vô hiệu mọi kết quả/yêu cầu cũ!
        self._cancel_active_check()
        self._config_version += 1
        self._last_verified = None
        self._last_verified_key = ""
        self.edt_api_key.blockSignals(True)
        self.edt_api_key.clear()
        self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_api_key.blockSignals(False)
        self.btn_eye.setChecked(False)
        self.cmb_key_model.setVisible(False)
        self.cmb_key_model.clear()
        self.lbl_key_status.setText("Chưa kiểm tra kết nối · API có thể tính phí riêng.")
        self.lbl_key_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px;")
        self._refresh_saved_key_buttons()

    def _on_key_text_changed(self, _txt: str) -> None:
        if self._is_checking:
            self._cancel_active_check()
        self._config_version += 1
        self._last_verified = None
        self._last_verified_key = ""
        self.cmb_key_model.setVisible(False)

    def _toggle_key_visibility(self, checked: bool) -> None:
        self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)

    def _on_key_masked_on_blur(self) -> None:
        self.btn_eye.blockSignals(True)
        self.btn_eye.setChecked(False)
        self.btn_eye.blockSignals(False)

    def _paste_key_from_clipboard(self) -> None:
        # Chỉ đọc clipboard khi người dùng nhấn nút Dán
        cb = QApplication.clipboard()
        txt = (cb.text() if cb is not None else "").strip()
        if not txt:
            self.lbl_key_status.setText("Khay nhớ tạm hiện đang trống.")
            self.lbl_key_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
            return
        self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.btn_eye.setChecked(False)
        self.edt_api_key.setText(txt)

    def _cancel_active_check(self) -> None:
        self._check_req_id += 1
        if self._check_cancel_event is not None:
            self._check_cancel_event.set()
        self._is_checking = False
        self.btn_test_key.setText("Kiểm tra")
        self.btn_connect_key.setEnabled(True)
        self.mini_robot.set_visual_state("idle")

    def _start_key_check(self, *, auto_connect: bool) -> None:
        key = self.edt_api_key.text().strip()
        pid = str(self.cmb_key_provider.currentData() or "gemini")
        if not key:
            self.lbl_key_status.setText("Vui lòng nhập API key (không được để trống).")
            self.lbl_key_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
            return

        self._cancel_active_check()
        req_id = self._check_req_id
        cfg_ver = self._config_version
        cancel_ev = threading.Event()
        self._check_cancel_event = cancel_ev
        self._is_checking = True
        self.btn_test_key.setText("Hủy")
        self.btn_connect_key.setEnabled(False)
        self.mini_robot.set_visual_state("connecting")
        self.lbl_key_status.setText("Đang xác thực khóa với nhà cung cấp (chỉ kiểm tra metadata)...")
        self.lbl_key_status.setStyleSheet(f"color: {_C_TEXT}; font-size: 11px;")

        def _worker() -> None:
            res = verify_api_key_lightweight(pid, key, timeout_sec=12.0, cancel_event=cancel_ev)
            try:
                self._check_done_sig.emit(req_id, cfg_ver, res, auto_connect)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name=f"dm-ai-keycheck-{req_id}", daemon=True).start()

    def _on_test_or_cancel_clicked(self) -> None:
        if self._is_checking:
            self._cancel_active_check()
            self.lbl_key_status.setText("Đã hủy kiểm tra kết nối.")
            self.lbl_key_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px;")
        else:
            self._start_key_check(auto_connect=False)

    def _on_connect_key_clicked(self) -> None:
        key = self.edt_api_key.text().strip()
        pid = str(self.cmb_key_provider.currentData() or "gemini")
        if not key:
            self.lbl_key_status.setText("Vui lòng nhập API key trước khi kết nối.")
            self.lbl_key_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
            return
        if self._last_verified is not None and self._last_verified.ok and self._last_verified.provider_id == pid and self._last_verified_key == key:
            self._finalize_key_connection(pid, key, self._last_verified)
        else:
            # Tự kiểm tra nếu chưa kiểm tra
            self._start_key_check(auto_connect=True)

    def _on_check_finished(self, req_id: int, cfg_ver: int, res: ApiKeyCheckResult, auto_connect: bool) -> None:
        # Bỏ phản hồi đến muộn nếu người dùng đã thay khóa, đổi nhà cung cấp, đổi tab hoặc hủy
        if req_id != self._check_req_id or cfg_ver != self._config_version:
            return
        self._is_checking = False
        self.btn_test_key.setText("Kiểm tra")
        self.btn_connect_key.setEnabled(True)

        if res.ok:
            self._last_verified = res
            self._last_verified_key = self.edt_api_key.text().strip()
            self.mini_robot.set_visual_state("idle")
            self.cmb_key_model.clear()
            for m in res.models:
                self.cmb_key_model.addItem(m, m)
            self.cmb_key_model.setVisible(True)
            self.lbl_key_status.setText(f"✔ {res.message}")
            self.lbl_key_status.setStyleSheet(f"color: {_C_GREEN}; font-size: 11px;")
            if auto_connect:
                self._finalize_key_connection(res.provider_id, self._last_verified_key, res)
        else:
            # Đổi kết nối thất bại KHÔNG xóa kết nối trước đó!
            self._last_verified = None
            self.mini_robot.set_visual_state("error")
            self.lbl_key_status.setText(f"⚠ [{res.error_code}] {res.message}")
            self.lbl_key_status.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")

    def _finalize_key_connection(self, pid: str, key: str, res: ApiKeyCheckResult) -> None:
        self._session_keys[pid] = key
        note = "Chỉ giữ khóa trong phiên hiện tại."
        if self.chk_remember.isChecked():
            ok_save, save_msg = save_key_to_os_store(self._secrets, pid, key)
            note = save_msg if ok_save else save_msg
        label = "Gemini API" if pid == "gemini" else "OpenAI API"
        chosen_model = str(self.cmb_key_model.currentData() or (res.models[0] if res.models else "Nhà cung cấp tự chọn"))
        self._set_active_connection(pid, f"{label} ({chosen_model})", res.models, f"{res.verified_capability} {note}")
        # Không tự gửi câu hỏi khi vừa kết nối — chuyển sang hội thoại và giữ nguyên bản nháp
        self._show_chat_view()

    def _disconnect_active(self) -> None:
        self._active_provider_id = ""
        self._active_provider_label = ""
        self._active_models = []
        self._session_keys.clear()
        self.lbl_active_conn.setText("Chưa kết nối")
        self.btn_back_to_chat.setVisible(False)
        self.lbl_key_status.setText("Đã ngắt kết nối phiên hiện tại.")
        self.lbl_key_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px;")
        self._refresh_saved_key_buttons()

    def _delete_saved_key(self) -> None:
        pid = str(self.cmb_key_provider.currentData() or "gemini")
        ans = QMessageBox.question(
            self,
            "Xóa khóa đã lưu cục bộ",
            "Xóa API key đã lưu trên máy này?\n(Lưu ý: thao tác này không thu hồi khóa trên hệ thống nhà cung cấp.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        delete_key_from_os_store(self._secrets, pid)
        self._session_keys.pop(pid, None)
        if self._active_provider_id == pid:
            self._disconnect_active()
        self.edt_api_key.clear()
        self.lbl_key_status.setText("Đã xóa khóa đã lưu trên máy (khóa phía nhà cung cấp không bị thu hồi).")
        self.lbl_key_status.setStyleSheet(f"color: {_C_MUTED}; font-size: 11px;")
        self._refresh_saved_key_buttons()

    # ------------------------------------------------------------------
    # HỘI THOẠI & KÉO/GHIM BẢNG (GIỮ NGUYÊN TƯƠNG THÍCH)
    # ------------------------------------------------------------------
    def set_pinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        if self.btn_pin.isChecked() != self._pinned:
            self.btn_pin.setChecked(self._pinned)

    @property
    def is_pinned(self) -> bool:
        return self._pinned

    def _minimize_panel(self) -> None:
        self.setVisible(False)
        self.closed_or_minimized.emit()

    def _trigger_quick_prompt(self, text: str) -> None:
        self.edt_prompt.setText(text)
        self._on_send_clicked()

    def _on_send_clicked(self) -> None:
        txt = self.edt_prompt.text().strip()
        if not txt:
            return
        if not self._active_provider_id:
            self.open_connection_setup()
            return
        self.append_message("Bạn", txt)
        self.edt_prompt.clear()
        scope = str(self.cmb_scope.currentData() or "selected")
        self.prompt_submitted.emit(self._active_provider_id, scope, txt)

    def append_message(self, sender: str, text: str) -> None:
        lbl = QLabel(f"<b>{sender}:</b> {text}")
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {_C_TEXT}; font-size: 11.5px; background-color: {_C_CARD}; border-radius: 6px; padding: 6px;")
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, lbl)

    def show_proposal_card(self, prop: EditProposal) -> None:
        card = QFrame()
        card.setStyleSheet(f"QFrame {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 8px; }}")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(8, 6, 8, 6)
        cl.setSpacing(4)
        cl.addWidget(QLabel(f"<b style='color:#FF85A1;'>Câu {prop.cue_id} ({prop.field})</b>"))
        cl.addWidget(QLabel(f"<span style='color:{_C_MUTED};'>Trước:</span> {prop.before}"))
        cl.addWidget(QLabel(f"<span style='color:{_C_GREEN};'>Sau:</span> {prop.after}"))
        if prop.reason:
            cl.addWidget(QLabel(f"<i style='color:{_C_MUTED}; font-size:10.5px;'>{prop.reason}</i>"))
        row = QHBoxLayout()
        btn_apply = QPushButton("Áp dụng")
        btn_apply.setStyleSheet(f"background-color:{_C_GREEN}; color:#090A0E; font-weight:700; border-radius:5px; padding:3px 8px;")
        btn_apply.clicked.connect(lambda: self.proposal_applied.emit(prop))
        btn_skip = QPushButton("Bỏ qua")
        btn_skip.clicked.connect(lambda: card.setVisible(False))
        btn_jump = QPushButton("Tới câu")
        btn_jump.clicked.connect(lambda: self.jump_to_cue_requested.emit(prop.cue_id))
        for b in (btn_apply, btn_skip, btn_jump):
            row.addWidget(b)
        cl.addLayout(row)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if not self._pinned and event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 40:
            self._drag_origin = event.globalPosition().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._drag_origin is not None and not self._pinned:
            cur = event.globalPosition().toPoint()
            delta = cur - self._drag_origin
            if not self._dragging and delta.manhattanLength() >= 5:
                self._dragging = True
            if self._dragging and self.parentWidget() is not None:
                pw = self.parentWidget()
                nx = max(0, min(pw.width() - self.width(), self.x() + delta.x()))
                ny = max(0, min(pw.height() - self.height(), self.y() + delta.y()))
                if nx <= 12:
                    nx = 0
                elif pw.width() - (nx + self.width()) <= 12:
                    nx = pw.width() - self.width()
                if ny <= 12:
                    ny = 0
                elif pw.height() - (ny + self.height()) <= 12:
                    ny = pw.height() - self.height()
                self.move(nx, ny)
                self._drag_origin = cur
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self._drag_origin = None
        self._dragging = False
        super().mouseReleaseEvent(event)
