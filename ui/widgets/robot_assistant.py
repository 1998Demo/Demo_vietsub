from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QMouseEvent,
    QMovie,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from core.ai_assistant_service import (
    AntigravityCLIConnector,
    EditProposal,
    check_chatgpt_connection_status,
)
from ui.icons import make_svg_icon


class RobotAvatarWidget(QWidget):
    """Biểu tượng Robot Trợ lý AI (§3.1):
    - Tự động dùng assets/branding/02_robot.gif nếu có; mặc định vẽ vector sắc nét (vỏ trắng, tai đỏ, mắt xanh sáng, má hồng, ăng-ten trái tim).
    - 6 trạng thái theo thứ tự ưu tiên chặt: error > connecting/responding > unread > hover > idle.
    - Chỉ 1 QTimer duy nhất, dừng khi ẩn hoặc bật giảm chuyển động.
    """

    def __init__(self, size_px: int = 44, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size_px, size_px)
        self._state: str = "idle"  # idle | hover | connecting | responding | unread | error
        self._unread_count: int = 0
        self._reduced_motion: bool = False
        self._tick: int = 0
        self._movie: QMovie | None = None

        # Tự nạp 02_robot.gif nếu người dùng đặt trong assets/branding/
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
            # Phát đúng 1 chu kỳ vẫy tay rồi nghỉ, không lặp liên tục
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
            # Vẽ Robot vector: ăng-ten trái tim, tai đỏ, vỏ trắng, mặt tối, mắt xanh sáng, má hồng
            cx, cy = w / 2.0, h * 0.56
            # Vòng mảnh khi đang kết nối
            if self._state == "connecting":
                p.setPen(QPen(QColor("#38BDF8"), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawArc(QRectF(2, 2, w - 4, h - 4), (self._tick * 30) * 16, 120 * 16)

            # Ăng-ten trái tim
            p.setPen(QPen(QColor("#FF1744"), 1.6))
            p.drawLine(QPointF(cx, h * 0.24), QPointF(cx, h * 0.12))
            p.setPen(Qt.PenStyle.NoPen)
            heart_alpha = 255 if (self._state != "responding" or self._tick % 2 == 0) else 130
            p.setBrush(QColor(255, 23, 68, heart_alpha))
            p.drawEllipse(QPointF(cx - 2.2, h * 0.11), 2.4, 2.4)
            p.drawEllipse(QPointF(cx + 2.2, h * 0.11), 2.4, 2.4)

            # Tai đỏ 2 bên
            p.setBrush(QColor("#FF1744"))
            p.drawRoundedRect(QRectF(w * 0.10, cy - 6, 5.5, 12), 2.5, 2.5)
            p.drawRoundedRect(QRectF(w * 0.90 - 5.5, cy - 6, 5.5, 12), 2.5, 2.5)

            # Đầu vỏ trắng
            head = QRectF(w * 0.18, h * 0.24, w * 0.64, h * 0.56)
            p.setBrush(QColor("#F5F6FA"))
            p.drawRoundedRect(head, 9.0, 9.0)

            # Mặt màn hình tối bên trong
            face = head.adjusted(3.5, 4.0, -3.5, -4.0)
            p.setBrush(QColor("#11131A"))
            p.drawRoundedRect(face, 6.0, 6.0)

            # Mắt theo trạng thái
            eye_y = face.center().y() - 1.0
            left_x = face.center().x() - 5.0
            right_x = face.center().x() + 5.0
            if self._state == "error":
                p.setPen(QPen(QColor("#FFB84D"), 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(left_x, eye_y), 2.5, 2.5)
                p.drawEllipse(QPointF(right_x, eye_y), 2.5, 2.5)
            elif self._state == "unread":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FF4D8D"))
                p.drawEllipse(QPointF(left_x, eye_y), 2.5, 2.5)
                p.drawEllipse(QPointF(right_x, eye_y), 2.5, 2.5)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#38BDF8"))
                p.drawEllipse(QPointF(left_x, eye_y), 2.4, 2.4)
                p.drawEllipse(QPointF(right_x, eye_y), 2.4, 2.4)

            # Má hồng
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 128, 171, 150))
            p.drawEllipse(QPointF(left_x - 2.5, eye_y + 4.2), 2.0, 1.3)
            p.drawEllipse(QPointF(right_x + 2.5, eye_y + 4.2), 2.0, 1.3)

        # Huy hiệu số khi có kết quả chưa xem hoặc dấu cảnh báo khi lỗi
        if self._state == "error":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFB84D"))
            p.drawEllipse(QRectF(w - 14, 1, 13, 13))
            p.setPen(QColor("#090A0E"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.drawText(QRectF(w - 14, 1, 13, 13), Qt.AlignmentFlag.AlignCenter, "!")
        elif self._unread_count > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FF1744"))
            p.drawEllipse(QRectF(w - 15, 1, 14, 14))
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
            p.drawText(QRectF(w - 15, 1, 14, 14), Qt.AlignmentFlag.AlignCenter, str(min(9, self._unread_count)))
        p.end()


class _ConnectionsManagerDialog(QDialog):
    """Hộp thoại Quản lý kết nối ChatGPT & Google Antigravity độc lập (§4)."""

    def __init__(self, secrets: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quản lý kết nối Trợ lý AI")
        self.setMinimumWidth(460)
        self.setStyleSheet("QDialog { background-color: #090A0E; color: #F5F6FA; }")
        self._secrets = secrets
        self._agy = AntigravityCLIConnector(enabled=True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        # 1) ChatGPT / OpenAI API card
        c1 = QFrame()
        c1.setStyleSheet("QFrame { background-color: #15161C; border: 1px solid #292B34; border-radius: 10px; }")
        l1 = QVBoxLayout(c1)
        l1.setContentsMargins(12, 10, 12, 10)
        l1.addWidget(QLabel("<b>ChatGPT / OpenAI API</b>"))
        self.lbl_cgpt = QLabel()
        self.lbl_cgpt.setWordWrap(True)
        self.lbl_cgpt.setStyleSheet("color: #A9ACB8; font-size: 11.5px;")
        l1.addWidget(self.lbl_cgpt)
        lay.addWidget(c1)

        # 2) Google Antigravity CLI card
        c2 = QFrame()
        c2.setStyleSheet("QFrame { background-color: #15161C; border: 1px solid #292B34; border-radius: 10px; }")
        l2 = QVBoxLayout(c2)
        l2.setContentsMargins(12, 10, 12, 10)
        l2.addWidget(QLabel("<b>Google Antigravity (CLI trên máy)</b>"))
        self.lbl_agy = QLabel()
        self.lbl_agy.setWordWrap(True)
        self.lbl_agy.setStyleSheet("color: #A9ACB8; font-size: 11.5px;")
        l2.addWidget(self.lbl_agy)

        btn_row = QHBoxLayout()
        btn_connect = QPushButton("Kết nối Antigravity")
        btn_connect.clicked.connect(self._on_agy_login)
        btn_recheck = QPushButton("Kiểm tra lại")
        btn_recheck.clicked.connect(self._refresh)
        btn_row.addWidget(btn_connect)
        btn_row.addWidget(btn_recheck)
        l2.addLayout(btn_row)
        lay.addWidget(c2)

        btn_close = QPushButton("Đóng")
        btn_close.clicked.connect(self.accept)
        lay.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)
        self._refresh()

    def _refresh(self) -> None:
        st_cg = check_chatgpt_connection_status(self._secrets)
        self.lbl_cgpt.setText(f"Trạng thái: {st_cg.message}")
        st_ag = self._agy.check_status()
        self.lbl_agy.setText(f"Trạng thái: {st_ag.message}\nHướng dẫn cài đặt: {AntigravityCLIConnector.INSTALL_URL}")

    def _on_agy_login(self) -> None:
        if not self._agy.launch_login():
            QMessageBox.information(
                self,
                "Thiếu Antigravity CLI",
                f"Chưa tìm thấy lệnh 'agy' trên máy.\nVui lòng cài đặt tại: {AntigravityCLIConnector.INSTALL_URL}",
            )
        else:
            QMessageBox.information(self, "Antigravity CLI", "Đã mở trình xác thực 'agy login'. Sau khi hoàn tất, bấm 'Kiểm tra lại'.")


class AIAssistantPanel(QFrame):
    """Cửa sổ nổi Trợ lý AI có thể kéo, ghim, đổi kích thước (360×360, min 300×280) (§3.2, §3.3, §5)."""

    prompt_submitted = Signal(str, str, str)  # (provider_id, scope_mode, prompt_text)
    stop_requested = Signal()
    proposal_applied = Signal(object)  # EditProposal
    jump_to_cue_requested = Signal(str)  # cue_id
    suggest_video_name_accepted = Signal(str)
    closed_or_minimized = Signal()

    QUICK_PROMPTS: tuple[str, ...] = (
        "Dịch tự nhiên hơn",
        "Kiểm tra xưng hô",
        "Rút gọn cho khớp giọng",
        "Tìm câu lệch thời gian",
        "Đề xuất tên video",
    )

    def __init__(self, secrets: Any = None, config: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_AIAssistantPanel")
        self._secrets = secrets
        self._config = config
        self._pinned = False
        self._drag_origin: QPoint | None = None
        self._dragging = False
        self._proposals: list[EditProposal] = []
        self._scope_count: int = 1

        self.setMinimumSize(300, 280)
        self.resize(360, 360)
        self.setStyleSheet(
            "QFrame#DM_AIAssistantPanel {"
            "  background-color: #15161C;"
            "  border: 1px solid #FF1744;"
            "  border-radius: 12px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # 1) Header có tay nắm 6 chấm, robot nhỏ, tên Trợ lý AI, nút ghim, thu nhỏ, đóng
        self.header_bar = QFrame()
        self.header_bar.setFixedHeight(34)
        self.header_bar.setStyleSheet("background: transparent; border-bottom: 1px solid #292B34;")
        hl = QHBoxLayout(self.header_bar)
        hl.setContentsMargins(2, 0, 2, 4)
        hl.setSpacing(6)

        lbl_grip = QLabel("⋮⋮")
        lbl_grip.setStyleSheet("color: #A9ACB8; font-size: 13px; font-weight: 700; border: none;")
        self.mini_robot = RobotAvatarWidget(size_px=24)
        lbl_name = QLabel("Trợ lý AI")
        lbl_name.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 700; border: none;")

        btn_qss = (
            "QPushButton { background: transparent; border: 1px solid transparent; border-radius: 6px; "
            "color: #A9ACB8; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: #232530; color: #FFFFFF; }"
            "QPushButton:checked { background-color: rgba(255, 23, 68, 0.2); border-color: #FF1744; color: #FFFFFF; }"
        )
        self.btn_pin = QPushButton("📌")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setFixedSize(26, 26)
        self.btn_pin.setToolTip("Ghim vị trí bảng Trợ lý AI")
        self.btn_pin.setStyleSheet(btn_qss)
        self.btn_pin.toggled.connect(self.set_pinned)

        self.btn_min = QPushButton("−")
        self.btn_min.setFixedSize(26, 26)
        self.btn_min.setToolTip("Thu nhỏ về biểu tượng Robot")
        self.btn_min.setStyleSheet(btn_qss)
        self.btn_min.clicked.connect(self._minimize_panel)

        self.btn_close = QPushButton("×")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setToolTip("Ẩn bảng (giữ nguyên lịch sử và không hủy tác vụ)")
        self.btn_close.setStyleSheet(btn_qss)
        self.btn_close.clicked.connect(self._minimize_panel)

        for w in (lbl_grip, self.mini_robot, lbl_name):
            hl.addWidget(w)
        hl.addStretch()
        for w in (self.btn_pin, self.btn_min, self.btn_close):
            hl.addWidget(w)
        root.addWidget(self.header_bar)

        # 2) Thanh chọn nhà cung cấp + Quản lý kết nối
        prov_row = QHBoxLayout()
        prov_row.setSpacing(6)
        self.cmb_provider = QComboBox()
        self.cmb_provider.addItem("Gemini API", "gemini")
        self.cmb_provider.addItem("Google Antigravity", "antigravity")
        self.cmb_provider.addItem("OpenAI / ChatGPT", "openai")
        self.cmb_provider.setStyleSheet(
            "QComboBox { background-color: #090A0E; border: 1px solid #292B34; border-radius: 6px; "
            "color: #F5F6FA; padding: 3px 8px; font-size: 11px; }"
        )
        self.btn_manage_conn = QPushButton("Quản lý kết nối")
        self.btn_manage_conn.setFixedHeight(26)
        self.btn_manage_conn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_manage_conn.setStyleSheet(
            "QPushButton { background-color: #1D1F28; border: 1px solid #292B34; border-radius: 6px; "
            "color: #A9ACB8; font-size: 11px; padding: 0 8px; }"
            "QPushButton:hover { border-color: #FF1744; color: #F5F6FA; }"
        )
        self.btn_manage_conn.clicked.connect(self._open_connections_dialog)
        prov_row.addWidget(self.cmb_provider, 1)
        prov_row.addWidget(self.btn_manage_conn)
        root.addLayout(prov_row)

        # 3) Gợi ý nhanh 5 chip
        chips_wrap = QWidget()
        chips_lay = QHBoxLayout(chips_wrap)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(4)
        for chip_txt in self.QUICK_PROMPTS[:3]:
            b = QPushButton(chip_txt)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #1D1F28; border: 1px solid #292B34; border-radius: 10px; "
                "color: #D4D4D8; font-size: 10px; padding: 3px 6px; }"
                "QPushButton:hover { border-color: #FF1744; color: #FFFFFF; }"
            )
            b.clicked.connect(lambda _=False, t=chip_txt: self._trigger_quick_prompt(t))
            chips_lay.addWidget(b)
        root.addWidget(chips_wrap)

        # 4) Vùng cuộn hội thoại & thẻ đề xuất Trước/Sau
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.chat_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: #090A0E; border-radius: 8px; }")
        self.chat_body = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setContentsMargins(8, 8, 8, 8)
        self.chat_layout.setSpacing(6)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_body)
        root.addWidget(self.chat_scroll, 1)

        # 5) Phạm vi gửi + ô nhập + Gửi / Dừng + góc kéo đổi kích thước
        scope_row = QHBoxLayout()
        scope_row.setSpacing(6)
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("Câu đang chọn", "selected")
        self.cmb_scope.addItem("Vùng đã đánh dấu", "marked")
        self.cmb_scope.addItem("Toàn bộ phụ đề", "all")
        self.cmb_scope.setStyleSheet(
            "QComboBox { background-color: #090A0E; border: 1px solid #292B34; border-radius: 6px; "
            "color: #A9ACB8; padding: 2px 6px; font-size: 10.5px; }"
        )
        self.lbl_scope_count = QLabel("Sẽ gửi: 1 câu")
        self.lbl_scope_count.setStyleSheet("color: #A9ACB8; font-size: 10.5px;")
        scope_row.addWidget(self.cmb_scope)
        scope_row.addWidget(self.lbl_scope_count)
        scope_row.addStretch()
        root.addLayout(scope_row)

        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.edt_prompt = QLineEdit()
        self.edt_prompt.setPlaceholderText("Nhập yêu cầu biên tập (VD: Sửa câu này tự nhiên hơn)...")
        self.edt_prompt.setFixedHeight(32)
        self.edt_prompt.setStyleSheet(
            "QLineEdit { background-color: #090A0E; border: 1px solid #292B34; border-radius: 7px; "
            "color: #F5F6FA; padding: 0 8px; font-size: 11.5px; }"
            "QLineEdit:focus { border-color: #FF1744; }"
        )
        self.edt_prompt.returnPressed.connect(self._on_send_clicked)

        self.btn_send = QPushButton("Gửi")
        self.btn_send.setFixedHeight(32)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 7px; "
            "color: #FFFFFF; font-size: 11.5px; font-weight: 700; padding: 0 12px; }"
            "QPushButton:hover { background-color: #FF4565; }"
        )
        self.btn_send.clicked.connect(self._on_send_clicked)

        self.size_grip = QSizeGrip(self)
        input_row.addWidget(self.edt_prompt, 1)
        input_row.addWidget(self.btn_send)
        input_row.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(input_row)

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

    def _open_connections_dialog(self) -> None:
        dlg = _ConnectionsManagerDialog(secrets=self._secrets, parent=self)
        dlg.exec()

    def _trigger_quick_prompt(self, text: str) -> None:
        self.edt_prompt.setText(text)
        self._on_send_clicked()

    def _on_send_clicked(self) -> None:
        txt = self.edt_prompt.text().strip()
        if not txt:
            return
        self.append_message("Bạn", txt)
        self.edt_prompt.clear()
        pid = str(self.cmb_provider.currentData() or "gemini")
        scope = str(self.cmb_scope.currentData() or "selected")
        self.prompt_submitted.emit(pid, scope, txt)

    def append_message(self, sender: str, text: str) -> None:
        lbl = QLabel(f"<b>{sender}:</b> {text}")
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #F5F6FA; font-size: 11.5px; background-color: #15161C; border-radius: 6px; padding: 6px;")
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, lbl)

    def show_proposal_card(self, prop: EditProposal) -> None:
        card = QFrame()
        card.setStyleSheet("QFrame { background-color: #1A1C24; border: 1px solid #292B34; border-radius: 8px; }")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(8, 6, 8, 6)
        cl.setSpacing(4)
        cl.addWidget(QLabel(f"<b style='color:#FF85A1;'>Câu {prop.cue_id} ({prop.field})</b>"))
        cl.addWidget(QLabel(f"<span style='color:#A9ACB8;'>Trước:</span> {prop.before}"))
        cl.addWidget(QLabel(f"<span style='color:#26D7A0;'>Sau:</span> {prop.after}"))
        if prop.reason:
            cl.addWidget(QLabel(f"<i style='color:#A9ACB8; font-size:10.5px;'>{prop.reason}</i>"))
        row = QHBoxLayout()
        btn_apply = QPushButton("Áp dụng")
        btn_apply.setStyleSheet("background-color:#26D7A0; color:#090A0E; font-weight:700; border-radius:5px; padding:3px 8px;")
        btn_apply.clicked.connect(lambda: self.proposal_applied.emit(prop))
        btn_skip = QPushButton("Bỏ qua")
        btn_skip.clicked.connect(lambda: card.setVisible(False))
        btn_jump = QPushButton("Tới câu")
        btn_jump.clicked.connect(lambda: self.jump_to_cue_requested.emit(prop.cue_id))
        for b in (btn_apply, btn_skip, btn_jump):
            row.addWidget(b)
        cl.addLayout(row)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)

    # Kéo bảng bằng tiêu đề (ngưỡng 5px, hít biên 12px, khóa kéo khi đang ghim)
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
                # Hít biên trong khoảng 12px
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
