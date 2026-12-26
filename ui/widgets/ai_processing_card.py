from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.ai_progress_controller import DMProgressController
from core.dubbing.cue_audit import CueAuditSummary, CueIssue, sanitize_log_text
from ui.icons import make_svg_icon

HOTLINE_BANNER_TEXT: str = "DM Tool / Hotline: 0899 360 678"


class _HotlineMarqueeBanner(QWidget):
    """Dòng chữ Hotline duy nhất ở đầu cột Xử lý AI (§6.1):
    - Đúng từng ký tự: 'DM Tool / Hotline: 0899 360 678'
    - Chữ gradient hồng -> trắng trên nền đỏ rượu tối, cắt trong vùng riêng.
    - Chu kỳ 8 giây: đứng yên 1.6s -> trượt phải sang trái 4.8s (ease-in-out) -> đứng yên 1.6s.
    - Khi paused / error / review / complete / idle / reduced_motion: căn giữa tĩnh hiện trọn số.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(28)
        self._text: str = HOTLINE_BANNER_TEXT
        self._anim_t: float = 0.0
        self._scrolling: bool = False

    def set_anim_state(self, anim_t: float, scrolling: bool) -> None:
        self._anim_t = float(anim_t)
        self._scrolling = bool(scrolling)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, self.width(), self.height())

        # Nền đỏ rượu tối bo góc 8px
        bg_path = QPainterPath()
        bg_path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 8.0, 8.0)
        p.setClipPath(bg_path)
        bg = QLinearGradient(0, 0, rect.width(), 0)
        bg.setColorAt(0.0, QColor("#290711"))
        bg.setColorAt(0.5, QColor("#3A0A18"))
        bg.setColorAt(1.0, QColor("#24060F"))
        p.fillPath(bg_path, bg)
        p.setPen(QPen(QColor(255, 23, 68, 95), 1.0))
        p.drawPath(bg_path)

        font = QFont("Segoe UI", 9, QFont.Weight.Bold)
        p.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(self._text)
        ty = (self.height() + fm.ascent() - fm.descent()) / 2.0

        # Tính tọa độ x theo chu kỳ 8s (1.6s nghỉ -> 4.8s trượt -> 1.6s nghỉ)
        if not self._scrolling:
            tx = (self.width() - tw) / 2.0
        else:
            cycle = self._anim_t % 8.0
            if cycle < 1.6 or cycle >= 6.4:
                tx = (self.width() - tw) / 2.0
            else:
                u = (cycle - 1.6) / 4.8
                # Ease-in-out cubic
                eased = 4 * u * u * u if u < 0.5 else 1 - pow(-2 * u + 2, 3) / 2
                start_x = float(self.width()) + 12.0
                end_x = -float(tw) - 12.0
                tx = start_x + (end_x - start_x) * eased

        # Gradient chữ hồng -> trắng
        txt_grad = QLinearGradient(tx, 0, tx + max(1, tw), 0)
        txt_grad.setColorAt(0.0, QColor("#FF85A1"))
        txt_grad.setColorAt(0.45, QColor("#FFD6E0"))
        txt_grad.setColorAt(1.0, QColor("#FFFFFF"))
        p.setPen(QPen(txt_grad, 1.0))
        p.drawText(QPointF(tx, ty), self._text)
        p.end()


class _CrimsonWaveRingWidget(QWidget):
    """Vòng tiến độ 48 vạch bắt đầu từ 12 giờ theo chiều kim đồng hồ (§6.1) + sóng chấm đỏ + số % rộng đều."""

    NUM_TICKS = 48

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(152)
        self._percent: float | None = 0.0  # None = indeterminate (total == 0)
        self._anim_t: float = 0.0
        self._mode: str = "idle"

    def set_state(self, percent: float | None, anim_t: float, mode: str) -> None:
        self._percent = None if percent is None else max(0.0, min(100.0, float(percent)))
        self._anim_t = float(anim_t)
        self._mode = mode
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        active = self._mode == "running"

        # 1) Ánh sáng nền đỏ dịu
        rad = QRadialGradient(cx, cy, max(w, h) * 0.50)
        rad.setColorAt(0.0, QColor(255, 23, 68, 42 if active else 18))
        rad.setColorAt(0.6, QColor(159, 18, 57, 14 if active else 6))
        rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, rad)

        # 2) Sóng hạt đỏ trang trí (tắt chuyển động khi không running)
        phase = (self._anim_t * 1.8) % math.tau
        for layer, (amp, freq, alpha) in enumerate(((14.0, 0.036, 85), (9.0, 0.055, 55))):
            path = QPainterPath()
            first = True
            for x in range(6, w - 6, 4):
                nx = (x - cx) / max(1.0, cx)
                env = max(0.15, 1.0 - 0.55 * nx * nx)
                y = cy + math.sin(x * freq + phase + layer * 1.2) * amp * env
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
            p.setPen(QPen(QColor(255, 23, 68, alpha if active else alpha // 2), 1.3))
            p.drawPath(path)

        # 3) Đĩa tròn đen trung tâm (tỷ lệ 1:1 không kéo méo)
        outer_r = min(w, h) * 0.42
        inner_r = outer_r - 12.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(11, 11, 16, 238))
        p.drawEllipse(QPointF(cx, cy), inner_r - 2.0, inner_r - 2.0)

        # 4) Vòng 48 vạch bắt đầu từ 12 giờ (-90°), tăng theo chiều kim đồng hồ
        if self._percent is None:
            # Vòng chờ không định trước tổng (total == 0)
            lead_idx = int((self._anim_t * 18.0) % self.NUM_TICKS)
            for i in range(self.NUM_TICKS):
                angle = math.radians(-90.0 + i * (360.0 / self.NUM_TICKS))
                dist = (lead_idx - i) % self.NUM_TICKS
                is_lit = dist < 10
                alpha = max(35, 255 - dist * 22) if is_lit else 55
                col = QColor(255, 23, 68, alpha) if is_lit else QColor("#2D2F3A")
                p.setPen(QPen(col, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(
                    QPointF(cx + math.cos(angle) * inner_r, cy + math.sin(angle) * inner_r),
                    QPointF(cx + math.cos(angle) * outer_r, cy + math.sin(angle) * outer_r),
                )
        else:
            lit_count = int(round((self._percent / 100.0) * self.NUM_TICKS))
            sweep_pos = ((self._anim_t * 24.0) % max(1, lit_count)) if (active and lit_count > 0) else -1
            for i in range(self.NUM_TICKS):
                angle = math.radians(-90.0 + i * (360.0 / self.NUM_TICKS))
                if i < lit_count:
                    # Chỉ ánh sáng chạy trên vùng đã làm xong
                    if self._mode == "complete":
                        col = QColor("#26D7A0")
                    elif self._mode == "error":
                        col = QColor("#FFB84D")
                    elif active and abs(i - sweep_pos) <= 2:
                        col = QColor("#FF85A1")
                    else:
                        col = QColor("#FF1744")
                    width = 2.8 if (active and i == lit_count - 1) else 2.2
                else:
                    col = QColor("#292B34")
                    width = 1.8
                p.setPen(QPen(col, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(
                    QPointF(cx + math.cos(angle) * inner_r, cy + math.sin(angle) * inner_r),
                    QPointF(cx + math.cos(angle) * outer_r, cy + math.sin(angle) * outer_r),
                )

        # 5) Số phần trăm cố định độ rộng (monospace) ở giữa
        p.setPen(QColor("#F5F6FA"))
        font = QFont("Consolas", 21, QFont.Weight.Bold)
        p.setFont(font)
        center_rect = QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2)
        label_txt = "..." if self._percent is None else f"{int(round(self._percent))}%"
        p.drawText(center_rect, Qt.AlignmentFlag.AlignCenter, label_txt)
        p.end()


class _StepDot(QWidget):
    """Chấm trạng thái bước: pending, active (#FF1744), done (#26D7A0), error (#FFB84D)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self._state = "pending"

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._state == "done":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#26D7A0"))
            p.drawEllipse(QPointF(cx, cy), 7.5, 7.5)
            p.setPen(QPen(QColor("#090A0E"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx - 3.2, cy + 0.2), QPointF(cx - 0.8, cy + 2.8))
            p.drawLine(QPointF(cx - 0.8, cy + 2.8), QPointF(cx + 3.6, cy - 2.6))
        elif self._state == "active":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 23, 68, 70))
            p.drawEllipse(QPointF(cx, cy), 8.5, 8.5)
            p.setPen(QPen(QColor("#FF1744"), 2.0))
            p.setBrush(QColor("#1A0D12"))
            p.drawEllipse(QPointF(cx, cy), 6.2, 6.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FF85A1"))
            p.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
        elif self._state == "error":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFB84D"))
            p.drawEllipse(QPointF(cx, cy), 7.0, 7.0)
        else:
            p.setPen(QPen(QColor("#52525B"), 1.6))
            p.setBrush(QColor("#15161C"))
            p.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
        p.end()


class AIProcessingCard(QFrame):
    """Cột 'Xử lý AI' kéo dài hết chiều cao cột phải (§6, §6.1, §6.2):
    - Dòng Hotline chuẩn 'DM Tool / Hotline: 0899 360 678' ở trên cùng (marquee 8s khi chạy, tĩnh căn giữa khi dừng).
    - Vòng tiến độ 48 vạch + thanh tiến độ ngang đồng bộ 1-1 + đồng hồ hoạt ảnh tối đa 30 FPS (bỏ qua thời gian dừng).
    - 4 bước duy nhất: Tách phụ đề -> Dịch -> Lồng tiếng -> Render.
    - Tích hợp DMProgressController (bind/update/dispose) lọc sự kiện lặp/sai phiên.
    """

    run_requested = Signal()
    pause_toggled = Signal(bool)
    stop_requested = Signal()
    retry_failed_requested = Signal()
    collapse_toggled = Signal(bool)
    preview_play_requested = Signal()
    reopen_review_requested = Signal()
    reinit_preview_requested = Signal()
    reaudit_requested = Signal()
    issue_goto_requested = Signal(int, int)  # (cue_index, start_ms)
    issue_preview_requested = Signal(int)  # (cue_index)
    issue_edit_requested = Signal(int)  # (cue_index)
    issue_retry_requested = Signal(int)  # (cue_index)
    # Chế độ chất lượng dịch & 11 thao tác kiểm định chất lượng AI trực tiếp (§10, §13)
    quality_mode_changed = Signal(str)  # fast | high | deep
    rescan_speech_requested = Signal()
    fill_missing_trans_requested = Signal()
    retranslate_selected_requested = Signal()
    polish_natural_requested = Signal()
    check_pronouns_requested = Signal()
    check_meaning_requested = Signal()
    regen_voice_requested = Signal()
    align_timing_requested = Signal()
    preview_selected_requested = Signal()
    goto_next_error_requested = Signal()
    undo_edit_requested = Signal()

    STEPS: tuple[tuple[str, str, str], ...] = (
        ("stt", "Tách phụ đề", "subtitles"),
        ("translate", "Dịch", "languages"),
        ("tts", "Lồng tiếng", "mic"),
        ("render", "Render", "film"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_AIProcessingCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(260)

        self.controller = DMProgressController()
        self._running = False
        self._paused = False
        self._collapsed = False
        self._ring_collapsed = False
        self._reduced_motion = False
        self._started_at: float = 0.0
        self._anim_elapsed_s: float = 0.0
        self._last_tick_mono: float = 0.0
        self._step_states: dict[str, str] = {k: "pending" for k, _, _ in self.STEPS}
        self._audit_summary: CueAuditSummary | None = None
        self._ignored_issue_ids: set[str] = set()
        self._preview_ready: bool = False
        self._preview_ready_msg: str = "Chưa nạp audio lồng"
        self._ui_state: str = "idle"  # idle | running | paused | review | partial_error | preview_error | complete

        # Một bộ hẹn giờ duy nhất tối đa 30 FPS (33ms), CHỈ chạy khi mode == 'running' & visible
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self.setStyleSheet(
            "QFrame#DM_AIProcessingCard {"
            "  background-color: #15161C;"
            "  border: 1px solid #292B34;"
            "  border-radius: 12px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # 1) Banner Hotline duy nhất ở đầu cột (thay ngôi sao cũ)
        self.hotline_banner = _HotlineMarqueeBanner()
        root.addWidget(self.hotline_banner)

        # 2) Header Xử lý AI + trạng thái + thu gọn
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        ic_lbl = QLabel()
        ic_lbl.setPixmap(make_svg_icon("activity", "#FF1744", 16).pixmap(16, 16))
        self.lbl_title = QLabel("Xử lý AI")
        self.lbl_title.setStyleSheet("color: #F5F6FA; font-size: 14px; font-weight: 700; background: transparent;")
        self.lbl_mode_badge = QLabel("Sẵn sàng")
        self.lbl_mode_badge.setStyleSheet(
            "color: #A9ACB8; font-size: 10.5px; font-weight: 600; padding: 2px 7px; "
            "background-color: #1D1F28; border: 1px solid #292B34; border-radius: 8px;"
        )
        self.btn_collapse = QPushButton("⌄")
        self.btn_collapse.setFixedSize(24, 24)
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.setToolTip("Thu gọn / mở rộng phần tiến độ (không hủy tác vụ)")
        self.btn_collapse.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #A9ACB8; font-size: 16px; font-weight: 700; }"
            "QPushButton:hover { color: #F5F6FA; }"
        )
        self.btn_collapse.clicked.connect(self._toggle_collapse)
        hdr.addWidget(ic_lbl)
        hdr.addWidget(self.lbl_title)
        hdr.addStretch()
        hdr.addWidget(self.lbl_mode_badge)
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # 3) Phần giữa có thể cuộn khi màn hình thấp (giữ nút hành động dưới luôn thấy)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")

        self.body_widget = QWidget()
        self.body_widget.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(self.body_widget)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)

        self.ring = _CrimsonWaveRingWidget()
        bl.addWidget(self.ring)

        # Nhãn giai đoạn & bộ đếm câu (VD: "Lồng tiếng · 16 / 21 câu")
        self.lbl_stage_counter = QLabel("Chờ bắt đầu · 0 / 0 câu")
        self.lbl_stage_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_stage_counter.setStyleSheet("color: #F5F6FA; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700;")
        bl.addWidget(self.lbl_stage_counter)

        # Thanh tiến độ ngang đồng bộ 1-1 với vòng 48 vạch
        self.hbar = QProgressBar()
        self.hbar.setRange(0, 100)
        self.hbar.setValue(0)
        self.hbar.setTextVisible(False)
        self.hbar.setFixedHeight(6)
        self.hbar.setStyleSheet(
            "QProgressBar { background-color: #22242E; border: none; border-radius: 3px; }"
            "QProgressBar::chunk { background-color: #FF1744; border-radius: 3px; }"
        )
        bl.addWidget(self.hbar)

        # 4 bước nối dọc duy nhất
        self._step_dots: dict[str, _StepDot] = {}
        self._step_labels: dict[str, QLabel] = {}
        step_box = QVBoxLayout()
        step_box.setSpacing(7)
        for key, label, icon_name in self.STEPS:
            row = QHBoxLayout()
            row.setContentsMargins(2, 0, 2, 0)
            row.setSpacing(8)
            dot = _StepDot()
            ic = QLabel()
            ic.setPixmap(make_svg_icon(icon_name, "#A9ACB8", 14).pixmap(14, 14))
            lbl = QLabel(label)
            lbl.setStyleSheet("color: #A9ACB8; font-size: 12.5px; font-weight: 500; background: transparent;")
            row.addWidget(dot)
            row.addWidget(ic)
            row.addWidget(lbl, 1)
            step_box.addLayout(row)
            self._step_dots[key] = dot
            self._step_labels[key] = lbl
        bl.addLayout(step_box)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background-color: #292B34;")
        bl.addWidget(sep)

        # Stats row: "16 / 21 câu | Còn 00:18"
        stats_row = QHBoxLayout()
        stats_row.setSpacing(6)
        self.lbl_count = QLabel("0 / 0 câu")
        self.lbl_count.setStyleSheet("color: #F5F6FA; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 600;")
        vdiv = QLabel("|")
        vdiv.setStyleSheet("color: #292B34;")
        self.lbl_eta = QLabel("Sẵn sàng")
        self.lbl_eta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_eta.setStyleSheet("color: #A9ACB8; font-family: Consolas, monospace; font-size: 11.5px;")
        stats_row.addWidget(self.lbl_count)
        stats_row.addWidget(vdiv)
        stats_row.addWidget(self.lbl_eta, 1)
        bl.addLayout(stats_row)

        self.lbl_detail = QLabel("Chọn video mới rồi bấm Chạy xử lý AI để tách, dịch và lồng tiếng.")
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setStyleSheet("color: #A9ACB8; font-size: 11px; background: transparent;")
        bl.addWidget(self.lbl_detail)

        # --- CHẾ ĐỘ DỊCH CHẤT LƯỢNG CAO & MODEL OPENAI ĐANG XỬ LÝ (§9, §10) ---
        qmode_box = QFrame()
        qmode_box.setStyleSheet("QFrame { background-color: #101116; border: 1px solid #262834; border-radius: 8px; }")
        qml = QVBoxLayout(qmode_box)
        qml.setContentsMargins(8, 6, 8, 6)
        qml.setSpacing(4)

        qm_top = QHBoxLayout()
        qm_top.setSpacing(6)
        lbl_qm = QLabel("Chế độ dịch:")
        lbl_qm.setStyleSheet("color: #A9ACB8; font-size: 10.5px; font-weight: 600; border: none; background: transparent;")
        self.cmb_quality_mode = QComboBox()
        self.cmb_quality_mode.addItem("Nhanh", "fast")
        self.cmb_quality_mode.addItem("Chất lượng cao", "high")
        self.cmb_quality_mode.addItem("Chuyên sâu", "deep")
        self.cmb_quality_mode.setCurrentIndex(1)  # Mặc định: Chất lượng cao (§10)
        self.cmb_quality_mode.setFixedHeight(23)
        self.cmb_quality_mode.setStyleSheet(
            "QComboBox { font-size: 10.5px; padding: 1px 6px; background: #181A22; border: 1px solid #2E3140; border-radius: 5px; color: #F5F6FA; }"
        )
        self.cmb_quality_mode.currentIndexChanged.connect(self._on_quality_mode_changed)
        qm_top.addWidget(lbl_qm)
        qm_top.addWidget(self.cmb_quality_mode, 1)
        qml.addLayout(qm_top)

        self.lbl_active_model = QLabel("Model OpenAI: gpt-4.1 · Chất lượng cao (5 lượt)")
        self.lbl_active_model.setWordWrap(True)
        self.lbl_active_model.setStyleSheet("color: #22D3EE; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        qml.addWidget(self.lbl_active_model)
        bl.addWidget(qmode_box)

        # --- TÓM TẮT VIDEO & BẢNG KIỂM ĐỊNH CHẤT LƯỢNG AI 10 CHỈ SỐ THỰC TẾ (§13) ---
        self._diag_frame = QFrame()
        self._diag_frame.setStyleSheet(
            "QFrame { background-color: #101116; border: 1px solid #262834; border-radius: 8px; }"
        )
        dfl = QVBoxLayout(self._diag_frame)
        dfl.setContentsMargins(8, 6, 8, 6)
        dfl.setSpacing(4)

        self.lbl_video_meta = QLabel("Video: Chưa có")
        self.lbl_video_meta.setWordWrap(True)
        self.lbl_video_meta.setStyleSheet("color: #D4D4DC; font-size: 10.5px; border: none; background: transparent;")
        dfl.addWidget(self.lbl_video_meta)

        self.lbl_health_summary = QLabel("Kiểm định: Chưa chạy")
        self.lbl_health_summary.setWordWrap(True)
        self.lbl_health_summary.setStyleSheet("color: #A9ACB8; font-size: 10.5px; font-weight: 600; border: none; background: transparent;")
        dfl.addWidget(self.lbl_health_summary)

        self.lbl_preview_audio_status = QLabel("Preview giọng AI: Chưa nạp")
        self.lbl_preview_audio_status.setWordWrap(True)
        self.lbl_preview_audio_status.setStyleSheet("color: #A9ACB8; font-size: 10.5px; border: none; background: transparent;")
        dfl.addWidget(self.lbl_preview_audio_status)

        # Bảng 10 thông số kiểm định chất lượng trực tiếp (tính từ dữ liệu thật, không giả lập)
        metrics_grid = QGridLayout()
        metrics_grid.setContentsMargins(0, 3, 0, 3)
        metrics_grid.setHorizontalSpacing(6)
        metrics_grid.setVerticalSpacing(2)
        self._qa_metric_labels: dict[str, QLabel] = {}
        metric_specs = (
            ("total_src", "Tổng phụ đề gốc"),
            ("tr_ok", "Đã dịch thành công"),
            ("tr_miss", "Còn thiếu bản dịch"),
            ("zh_left", "Còn sót tiếng Trung"),
            ("ctx_sus", "Nghi sai ngữ cảnh"),
            ("pronoun", "Kiểm tra xưng hô"),
            ("voiced", "Đã tạo giọng"),
            ("drift", "Lệch thời gian"),
            ("overlap", "Chồng tiếng"),
            ("s1_cov", "Độ phủ theo S1"),
        )
        for idx_m, (m_key, m_title) in enumerate(metric_specs):
            r_i, c_i = divmod(idx_m, 2)
            cell = QHBoxLayout()
            cell.setSpacing(3)
            k_lbl = QLabel(f"{m_title}:")
            k_lbl.setStyleSheet("color: #8E92A4; font-size: 9.5px; border: none; background: transparent;")
            v_lbl = QLabel("0")
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            v_lbl.setStyleSheet("color: #F5F6FA; font-family: Consolas, monospace; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            cell.addWidget(k_lbl, 1)
            cell.addWidget(v_lbl)
            metrics_grid.addLayout(cell, r_i, c_i)
            self._qa_metric_labels[m_key] = v_lbl
        dfl.addLayout(metrics_grid)

        # 11 nút chức năng kiểm định & hiệu đính thực tế (§13)
        qa_btn_grid = QGridLayout()
        qa_btn_grid.setContentsMargins(0, 2, 0, 2)
        qa_btn_grid.setSpacing(3)
        qa_btn_qss = (
            "QPushButton { font-size: 9.5px; padding: 2px 4px; min-height: 21px; "
            "background: #171923; border: 1px solid #2A2D3C; border-radius: 5px; color: #E4E4EC; }"
            "QPushButton:hover { border-color: #FF1744; background: #29151E; color: #FFFFFF; }"
        )
        qa_actions = (
            ("Quét lại lời thoại", self.rescan_speech_requested),
            ("Dịch bù câu thiếu", self.fill_missing_trans_requested),
            ("Dịch lại câu chọn", self.retranslate_selected_requested),
            ("Biên tập tự nhiên", self.polish_natural_requested),
            ("Kiểm tra xưng hô", self.check_pronouns_requested),
            ("Kiểm tra sai nghĩa", self.check_meaning_requested),
            ("Tạo lại giọng", self.regen_voice_requested),
            ("Căn chỉnh thời lượng", self.align_timing_requested),
            ("Nghe thử", self.preview_selected_requested),
            ("Tới câu lỗi", self.goto_next_error_requested),
            ("Hoàn tác sửa", self.undo_edit_requested),
        )
        self._qa_action_buttons: dict[str, QPushButton] = {}
        for idx_a, (lbl_a, sig_a) in enumerate(qa_actions):
            btn_a = QPushButton(lbl_a)
            btn_a.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_a.setStyleSheet(qa_btn_qss)
            btn_a.clicked.connect(sig_a.emit)
            qa_btn_grid.addWidget(btn_a, idx_a // 2, idx_a % 2)
            self._qa_action_buttons[lbl_a] = btn_a
        dfl.addLayout(qa_btn_grid)

        quick_diag_row = QHBoxLayout()
        quick_diag_row.setSpacing(4)
        self.btn_toggle_ring = QPushButton("Thu gọn vòng")
        self.btn_toggle_ring.setFixedHeight(22)
        self.btn_toggle_ring.setStyleSheet("QPushButton { font-size: 10px; padding: 1px 6px; background: #1A1C24; border: 1px solid #2C2F3D; border-radius: 5px; color: #D4D4DC; }")
        self.btn_toggle_ring.clicked.connect(self._toggle_ring_compact)

        self.btn_reaudit = QPushButton("Kiểm tra lại")
        self.btn_reaudit.setFixedHeight(22)
        self.btn_reaudit.setStyleSheet("QPushButton { font-size: 10px; padding: 1px 6px; background: #1A1C24; border: 1px solid #2C2F3D; border-radius: 5px; color: #D4D4DC; }")
        self.btn_reaudit.clicked.connect(self.reaudit_requested.emit)

        self.btn_reinit_preview = QPushButton("Mở lại Preview")
        self.btn_reinit_preview.setFixedHeight(22)
        self.btn_reinit_preview.setStyleSheet("QPushButton { font-size: 10px; padding: 1px 6px; background: #1A1C24; border: 1px solid #2C2F3D; border-radius: 5px; color: #22D3EE; }")
        self.btn_reinit_preview.clicked.connect(self.reinit_preview_requested.emit)

        for b in (self.btn_toggle_ring, self.btn_reaudit, self.btn_reinit_preview):
            quick_diag_row.addWidget(b)
        dfl.addLayout(quick_diag_row)
        bl.addWidget(self._diag_frame)

        # --- BẢNG DANH SÁCH LỖI & CẢNH BÁO TƯƠNG TÁC TỪNG CÂU ---
        self._issues_section = QFrame()
        self._issues_section.setStyleSheet("QFrame { background: transparent; border: none; }")
        isl = QVBoxLayout(self._issues_section)
        isl.setContentsMargins(0, 2, 0, 0)
        isl.setSpacing(5)

        filt_row = QHBoxLayout()
        filt_row.setSpacing(4)
        self.cmb_issue_filter = QComboBox()
        self.cmb_issue_filter.addItem("Tất cả vấn đề", "all")
        self.cmb_issue_filter.addItem("Chỉ Lỗi", "error")
        self.cmb_issue_filter.addItem("Chỉ Cảnh báo", "warning")
        self.cmb_issue_filter.addItem("Bước: Dịch", "translate")
        self.cmb_issue_filter.addItem("Bước: Lồng tiếng", "tts")
        self.cmb_issue_filter.addItem("Bước: Đồng bộ", "sync")
        self.cmb_issue_filter.setFixedHeight(24)
        self.cmb_issue_filter.setStyleSheet("QComboBox { font-size: 10.5px; padding: 1px 5px; background: #101116; border: 1px solid #292B34; border-radius: 5px; color: #F5F6FA; }")
        self.cmb_issue_filter.currentIndexChanged.connect(self._rebuild_issue_cards)

        self.edt_issue_search = QLineEdit()
        self.edt_issue_search.setPlaceholderText("Lọc từ khóa...")
        self.edt_issue_search.setFixedHeight(24)
        self.edt_issue_search.setStyleSheet("QLineEdit { font-size: 10.5px; padding: 1px 6px; background: #101116; border: 1px solid #292B34; border-radius: 5px; color: #F5F6FA; }")
        self.edt_issue_search.textChanged.connect(self._rebuild_issue_cards)

        filt_row.addWidget(self.cmb_issue_filter, 1)
        filt_row.addWidget(self.edt_issue_search, 1)
        isl.addLayout(filt_row)

        self._issues_list_layout = QVBoxLayout()
        self._issues_list_layout.setContentsMargins(0, 0, 0, 0)
        self._issues_list_layout.setSpacing(5)
        isl.addLayout(self._issues_list_layout)

        self.btn_retry_all_errors = QPushButton(" ↻  Chạy lại tất cả câu lỗi")
        self.btn_retry_all_errors.setVisible(False)
        self.btn_retry_all_errors.setFixedHeight(28)
        self.btn_retry_all_errors.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_retry_all_errors.setStyleSheet(
            "QPushButton { background-color: #2A161C; border: 1px solid #FF1744; border-radius: 6px; color: #FFFFFF; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background-color: #3D1A25; }"
        )
        self.btn_retry_all_errors.clicked.connect(self.retry_failed_requested.emit)
        isl.addWidget(self.btn_retry_all_errors)

        self.btn_reopen_review = QPushButton(" ↗  Mở lại Review phim AI")
        self.btn_reopen_review.setVisible(False)
        self.btn_reopen_review.setFixedHeight(28)
        self.btn_reopen_review.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reopen_review.setStyleSheet(
            "QPushButton { background-color: #13252C; border: 1px solid #22D3EE; border-radius: 6px; color: #FFFFFF; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background-color: #1A3742; }"
        )
        self.btn_reopen_review.clicked.connect(self.reopen_review_requested.emit)
        isl.addWidget(self.btn_reopen_review)

        bl.addWidget(self._issues_section)
        bl.addStretch(1)

        scroll.setWidget(self.body_widget)
        self._scroll_area = scroll
        root.addWidget(scroll, 1)

        # 4) Nhóm nút hành động luôn ghim ở đáy cột
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_primary = QPushButton(" ▶  Chạy xử lý AI")
        self.btn_primary.setFixedHeight(36)
        self.btn_primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_primary.clicked.connect(self._on_primary_clicked)

        self.btn_stop = QPushButton("■")
        self.btn_stop.setFixedSize(36, 36)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.setToolTip("Dừng tác vụ AI đang chạy")
        self.btn_stop.setStyleSheet(
            "QPushButton { background-color: #1D1F28; border: 1px solid #292B34; border-radius: 8px; "
            "color: #F5F6FA; font-size: 13px; }"
            "QPushButton:hover { border-color: #FF1744; background-color: #2C1219; }"
            "QPushButton:disabled { color: #525563; }"
        )
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_requested.emit)

        btn_row.addWidget(self.btn_primary, 1)
        btn_row.addWidget(self.btn_stop)
        root.addLayout(btn_row)

        self._apply_button_style()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_anim_timer()

    def _sync_anim_timer(self) -> None:
        should_run = (
            self._running
            and not self._paused
            and not self._collapsed
            and not self._reduced_motion
            and self.isVisible()
        )
        if should_run:
            if not self._anim_timer.isActive():
                self._last_tick_mono = time.monotonic()
                self._anim_timer.start()
        else:
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            self.hotline_banner.set_anim_state(self._anim_elapsed_s, False)

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        if self._last_tick_mono > 0:
            # Giới hạn dt để khi resume sau tạm dừng KHÔNG chạy bù khoảng thời gian đã dừng
            dt = min(0.06, max(0.0, now - self._last_tick_mono))
            self._anim_elapsed_s += dt
        self._last_tick_mono = now
        st = self.controller.state
        pct = st.percent if st.total > 0 else (None if st.mode == "running" else 0)
        self.ring.set_state(pct, self._anim_elapsed_s, st.mode)
        self.hotline_banner.set_anim_state(self._anim_elapsed_s, True)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self._sync_anim_timer()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_anim_timer()

    def _apply_button_style(self) -> None:
        if self._running:
            label = " ▶  Tiếp tục" if self._paused else " ❚❚  Tạm dừng"
            self.btn_primary.setText(label)
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #1F1217; border: 1px solid #FF1744; border-radius: 8px; "
                "color: #F5F6FA; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #2E151E; }"
            )
            self.btn_stop.setEnabled(True)
        elif self._ui_state == "partial_error":
            err_n = self._audit_summary.error_count if self._audit_summary else 0
            self.btn_primary.setText(f" ↻  Chạy lại {err_n} lỗi" if err_n > 0 else " ↻  Chạy lại lỗi")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #B45309; border: 1px solid #F59E0B; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #D97706; }"
            )
            self.btn_stop.setEnabled(False)
        elif self._ui_state == "preview_error":
            self.btn_primary.setText(" ↻  Mở lại Preview")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #0E7490; border: 1px solid #22D3EE; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #0891B2; }"
            )
            self.btn_stop.setEnabled(False)
        elif self._ui_state in ("review", "complete"):
            self.btn_primary.setText(" ▶  Xem trước lồng tiếng")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #059669; border: 1px solid #26D7A0; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #10B981; }"
            )
            self.btn_stop.setEnabled(False)
        else:
            self.btn_primary.setText(" ▶  Chạy xử lý AI")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #FF1744; border: 1px solid #FF4565; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #FF4565; }"
            )
            self.btn_stop.setEnabled(False)

    def _on_primary_clicked(self) -> None:
        if self._running:
            self._paused = not self._paused
            self.controller.state.mode = "paused" if self._paused else "running"
            self._apply_button_style()
            self._sync_anim_timer()
            self.pause_toggled.emit(self._paused)
        elif self._ui_state == "partial_error":
            self.retry_failed_requested.emit()
        elif self._ui_state == "preview_error":
            self.reinit_preview_requested.emit()
        elif self._ui_state in ("review", "complete"):
            self.preview_play_requested.emit()
        else:
            self.run_requested.emit()

    def _toggle_ring_compact(self) -> None:
        self._ring_collapsed = not self._ring_collapsed
        self.ring.setVisible(not self._ring_collapsed)
        self.btn_toggle_ring.setText("Hiện vòng" if self._ring_collapsed else "Thu gọn vòng")

    def set_reopen_review_visible(self, visible: bool) -> None:
        self.btn_reopen_review.setVisible(bool(visible))

    def set_video_summary(self, info_text: str) -> None:
        self.lbl_video_meta.setText(info_text or "Video: Chưa có")

    def set_preview_audio_status(self, ready: bool, detail: str) -> None:
        self._preview_ready = bool(ready)
        self._preview_ready_msg = detail or ("Đã nạp" if ready else "Chưa nạp")
        col = "#26D7A0" if ready else "#FFB84D"
        ico = "✔" if ready else "⚠"
        self.lbl_preview_audio_status.setText(f"{ico} Preview giọng AI: {self._preview_ready_msg}")
        self.lbl_preview_audio_status.setStyleSheet(f"color: {col}; font-size: 10.5px; font-weight: 600; border: none; background: transparent;")
        if not ready and self._ui_state == "review":
            self._ui_state = "preview_error"
            self._apply_button_style()

    def ignored_issue_ids(self) -> set[str]:
        return set(self._ignored_issue_ids)

    def current_quality_mode(self) -> str:
        return str(self.cmb_quality_mode.currentData() or "high")

    def set_quality_mode(self, mode: str) -> None:
        idx = self.cmb_quality_mode.findData(mode)
        if idx >= 0:
            self.cmb_quality_mode.blockSignals(True)
            self.cmb_quality_mode.setCurrentIndex(idx)
            self.cmb_quality_mode.blockSignals(False)

    def set_active_model_label(self, text: str) -> None:
        self.lbl_active_model.setText(text or "Model OpenAI: gpt-4.1")

    def _on_quality_mode_changed(self) -> None:
        mode = self.current_quality_mode()
        self.quality_mode_changed.emit(mode)

    def set_audit_summary(self, summary: CueAuditSummary) -> None:
        """Cập nhật bảng thống kê 10 chỉ số & danh sách lỗi thực tế (không bao giờ báo giả 100% khi còn lỗi)."""
        self._audit_summary = summary
        if summary.total <= 0:
            self.lbl_health_summary.setText("Kiểm định: Chưa có câu thoại")
            self.lbl_health_summary.setStyleSheet("color: #A9ACB8; font-size: 10.5px; font-weight: 600; border: none; background: transparent;")
        else:
            col = "#FF4565" if summary.error_count > 0 else ("#FFB84D" if summary.warning_count > 0 else "#26D7A0")
            self.lbl_health_summary.setText(summary.status_line)
            self.lbl_health_summary.setStyleSheet(f"color: {col}; font-size: 10.5px; font-weight: 700; border: none; background: transparent;")

        # Cập nhật đủ 10 thông số kiểm định trực tiếp (§13)
        def _set_m(k: str, val: str, bad: bool = False, warn: bool = False) -> None:
            lb = self._qa_metric_labels.get(k)
            if lb is None:
                return
            lb.setText(val)
            c = "#FF4565" if bad else ("#FFB84D" if warn else "#26D7A0" if k in ("tr_ok", "voiced", "s1_cov") else "#F5F6FA")
            lb.setStyleSheet(f"color: {c}; font-family: Consolas, monospace; font-size: 10px; font-weight: 700; border: none; background: transparent;")

        _set_m("total_src", str(summary.total_source_subtitles))
        _set_m("tr_ok", str(summary.translated_ok_count))
        _set_m("tr_miss", str(summary.missing_translation_count), bad=summary.missing_translation_count > 0)
        _set_m("zh_left", str(summary.chinese_remaining_count), bad=summary.chinese_remaining_count > 0)
        _set_m("ctx_sus", str(summary.context_suspect_count), warn=summary.context_suspect_count > 0)
        _set_m("pronoun", str(summary.pronoun_check_count), warn=summary.pronoun_check_count > 0)
        _set_m("voiced", str(summary.valid_audio_count))
        _set_m("drift", str(summary.timing_drift_count), warn=summary.timing_drift_count > 0)
        _set_m("overlap", str(summary.overlap_count), warn=summary.overlap_count > 0)
        _set_m("s1_cov", f"{summary.s1_coverage_pct:.1f}%", bad=summary.s1_coverage_pct < 100.0 and summary.total_source_subtitles > 0)

        self.btn_retry_all_errors.setVisible(summary.error_count > 0)
        if summary.error_count > 0:
            self.btn_retry_all_errors.setText(f" ↻  Chạy lại {summary.error_count} câu lỗi")
        self._rebuild_issue_cards()

    def _clear_issues_layout(self) -> None:
        while self._issues_list_layout.count():
            item = self._issues_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _rebuild_issue_cards(self) -> None:
        self._clear_issues_layout()
        summary = self._audit_summary
        if summary is None or not summary.issues:
            if summary is not None and summary.total > 0:
                ok_lbl = QLabel("✔ Tất cả câu thoại và audio hợp lệ — không có lỗi cần xử lý.")
                ok_lbl.setWordWrap(True)
                ok_lbl.setStyleSheet("color: #26D7A0; font-size: 10.5px; padding: 4px; background: rgba(38,215,160,0.08); border-radius: 6px;")
                self._issues_list_layout.addWidget(ok_lbl)
            return

        flt = str(self.cmb_issue_filter.currentData() or "all")
        kw = self.edt_issue_search.text().strip().lower()
        step_vn = {"stt": "Tách", "translate": "Dịch", "tts": "Lồng tiếng", "sync": "Đồng bộ", "preview": "Preview"}

        shown = 0
        for iss in summary.issues:
            if flt in ("error", "warning") and iss.severity != flt:
                continue
            if flt in ("stt", "translate", "tts", "sync") and iss.step != flt:
                continue
            if kw and kw not in (f"{iss.reason} {iss.source_text} {iss.translated_text} {iss.speaker_id} {iss.code}").lower():
                continue

            card = QFrame()
            border_c = "#52525B" if iss.ignored else ("#FF4565" if iss.severity == "error" else "#FFB84D")
            card.setStyleSheet(
                f"QFrame {{ background-color: #111218; border: 1px solid {border_c}; border-radius: 7px; }}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(7, 5, 7, 5)
            cl.setSpacing(3)

            mm, ss = divmod(max(0, iss.start_ms // 1000), 60)
            tag_col = "#A1A1AA" if iss.ignored else ("#FF4565" if iss.severity == "error" else "#FFB84D")
            tag_txt = "ĐÃ BỎ QUA" if iss.ignored else ("LỖI" if iss.severity == "error" else "CẢNH BÁO")
            hdr = QLabel(
                f"<b style='color:{tag_col};'>[{tag_txt}]</b> "
                f"<span style='color:#F5F6FA;'>Câu #{iss.index + 1}</span> · "
                f"<span style='color:#22D3EE;'>{mm:02d}:{ss:02d}</span> · "
                f"<span style='color:#A9ACB8;'>{step_vn.get(iss.step, iss.step)}</span>"
                + (" · <span style='color:#C084FC;'>Sửa tay</span>" if iss.manual_edited else "")
            )
            hdr.setWordWrap(True)
            hdr.setStyleSheet("font-size: 10.5px; border: none; background: transparent;")
            cl.addWidget(hdr)

            rsn = QLabel(iss.reason)
            rsn.setWordWrap(True)
            rsn.setStyleSheet("color: #D4D4DC; font-size: 10px; border: none; background: transparent;")
            cl.addWidget(rsn)

            act_row = QHBoxLayout()
            act_row.setSpacing(3)
            mini_qss = (
                "QPushButton { font-size: 9.5px; padding: 1px 5px; min-height: 20px; "
                "background: #1B1D27; border: 1px solid #2E3140; border-radius: 4px; color: #F5F6FA; }"
                "QPushButton:hover { border-color: #FF1744; background: #2A1620; }"
            )

            b_go = QPushButton("Đi tới")
            b_go.setStyleSheet(mini_qss)
            b_go.clicked.connect(lambda _=False, i=iss.index, ms=iss.start_ms: self.issue_goto_requested.emit(i, ms))

            b_play = QPushButton("Nghe")
            b_play.setStyleSheet(mini_qss)
            b_play.clicked.connect(lambda _=False, i=iss.index: self.issue_preview_requested.emit(i))

            b_edit = QPushButton("Sửa")
            b_edit.setStyleSheet(mini_qss)
            b_edit.clicked.connect(lambda _=False, i=iss.index: self.issue_edit_requested.emit(i))

            b_retry = QPushButton("Chạy lại")
            b_retry.setStyleSheet(mini_qss)
            b_retry.clicked.connect(lambda _=False, i=iss.index: self.issue_retry_requested.emit(i))

            b_ign = QPushButton("Khôi phục" if iss.ignored else "Bỏ qua")
            b_ign.setStyleSheet(mini_qss)
            b_ign.clicked.connect(lambda _=False, iid=iss.issue_id: self._toggle_ignore_issue(iid))

            b_log = QPushButton("Log")
            b_log.setStyleSheet(mini_qss)
            b_log.clicked.connect(lambda _=False, item=iss: self._show_issue_log(item))

            for b in (b_go, b_play, b_edit, b_retry, b_ign, b_log):
                act_row.addWidget(b)
            cl.addLayout(act_row)

            self._issues_list_layout.addWidget(card)
            shown += 1
            if shown >= 40:
                more = QLabel(f"... và {len(summary.issues) - shown} vấn đề khác (dùng ô lọc để thu hẹp).")
                more.setStyleSheet("color: #A9ACB8; font-size: 10px;")
                self._issues_list_layout.addWidget(more)
                break

    def _toggle_ignore_issue(self, issue_id: str) -> None:
        if issue_id in self._ignored_issue_ids:
            self._ignored_issue_ids.remove(issue_id)
        else:
            self._ignored_issue_ids.add(issue_id)
        self.reaudit_requested.emit()

    def _show_issue_log(self, iss: CueIssue) -> None:
        lines = [
            f"Câu #{iss.index + 1} (ID: {iss.cue_id}) · Bước: {iss.step} · Mã: {iss.code}",
            f"Mốc: {iss.start_ms} ms → {iss.end_ms} ms · Nhân vật: {iss.speaker_id} · Giọng: {iss.voice_id or 'Chưa có'}",
            f"Nguyên nhân: {iss.reason}",
            f"Hướng xử lý: {iss.fix_hint}",
            f"Chữ gốc: {iss.source_text or '(Trống)'}",
            f"Bản dịch: {iss.translated_text or '(Trống)'}",
        ]
        if iss.tech_log:
            lines.append(f"\nChi tiết kỹ thuật (đã lọc khóa):\n{sanitize_log_text(iss.tech_log)}")
        QMessageBox.information(self, f"Chi tiết vấn đề — Câu #{iss.index + 1}", "\n".join(lines))

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self._scroll_area.setVisible(not self._collapsed)
        self.btn_collapse.setText("⌃" if self._collapsed else "⌄")
        self._sync_anim_timer()
        self.collapse_toggled.emit(self._collapsed)

    # ------------------------------------------------------------------
    # §6.2 STRUCTURED EVENT API + BACKWARD-COMPATIBLE METHODS
    # ------------------------------------------------------------------
    def bind_session(self, video_id: str, generation: int) -> None:
        self.controller.bind(video_id, generation)
        self._anim_elapsed_s = 0.0
        self._sync_anim_timer()

    def apply_progress_event(self, event: dict[str, Any]) -> bool:
        """Nhận sự kiện chuẩn {videoId, epoch, seq, stage, mode, done, total, unit}."""
        if not self.controller.update(event):
            return False
        st = self.controller.state
        stage_key = self.STEPS[st.stage][0]
        stage_name = self.STEPS[st.stage][1]
        self._running = st.mode in ("running", "paused")
        self._paused = st.mode == "paused"

        order = [k for k, _, _ in self.STEPS]
        for i, k in enumerate(order):
            if st.mode == "complete":
                self.set_step_state(k, "done")
            elif st.mode == "review":
                self.set_step_state(k, "done" if i < 3 else "pending")
            elif i < st.stage:
                self.set_step_state(k, "done")
            elif i == st.stage:
                self.set_step_state(k, "error" if st.mode == "error" else "active")
            else:
                self.set_step_state(k, "pending")

        pct = st.percent
        self.ring.set_state(pct, self._anim_elapsed_s, st.mode)
        self.hbar.setValue(0 if pct is None else pct)
        self.lbl_stage_counter.setText(f"{stage_name} · {st.done} / {st.total} {st.unit}")
        self.lbl_count.setText(f"{st.done} / {st.total} {st.unit}")

        badge_map = {
            "running": ("Đang chạy", "#FF1744"),
            "paused": ("Tạm dừng", "#FFB84D"),
            "error": ("Lỗi", "#FFB84D"),
            "review": ("Sẵn sàng chỉnh sửa", "#26D7A0"),
            "complete": ("Hoàn tất", "#26D7A0"),
            "idle": ("Sẵn sàng", "#A9ACB8"),
        }
        btxt, bcol = badge_map.get(st.mode, ("Sẵn sàng", "#A9ACB8"))
        self.lbl_mode_badge.setText(btxt)
        self.lbl_mode_badge.setStyleSheet(
            f"color: {bcol}; font-size: 10.5px; font-weight: 700; padding: 2px 7px; "
            f"background-color: #1D1F28; border: 1px solid {bcol}; border-radius: 8px;"
        )
        if st.detail:
            self.lbl_detail.setText(st.detail)
        self._apply_button_style()
        self._sync_anim_timer()
        return True

    def start_pipeline(self, total_cues: int = 0) -> None:
        self._running = True
        self._paused = False
        self._started_at = time.monotonic()
        self.controller.state.mode = "running"
        for k in self._step_states:
            self._step_states[k] = "pending"
        self.set_step_state("stt", "active")
        self.ring.set_state(None if total_cues <= 0 else 0.0, self._anim_elapsed_s, "running")
        self.hbar.setValue(0)
        self.lbl_count.setText(f"0 / {max(0, int(total_cues))} câu")
        self.lbl_stage_counter.setText(f"Tách phụ đề · 0 / {max(0, int(total_cues))} câu")
        self.lbl_eta.setText("Đang ước tính")
        self.lbl_mode_badge.setText("Đang chạy")
        self.lbl_detail.setText("Đang khởi chạy quy trình AI 4 bước...")
        self._apply_button_style()
        self._sync_anim_timer()

    def set_step_state(self, step_key: str, state: str, _sub_ratio: float = 0.0) -> None:
        if step_key not in self._step_dots:
            return
        self._step_states[step_key] = state
        self._step_dots[step_key].set_state(state)
        lbl = self._step_labels[step_key]
        if state == "done":
            lbl.setStyleSheet("color: #F5F6FA; font-size: 12.5px; font-weight: 600; background: transparent;")
        elif state == "active":
            lbl.setStyleSheet("color: #FFFFFF; font-size: 12.5px; font-weight: 700; background: transparent;")
        elif state == "error":
            lbl.setStyleSheet("color: #FFB84D; font-size: 12.5px; font-weight: 700; background: transparent;")
        else:
            lbl.setStyleSheet("color: #71717A; font-size: 12.5px; font-weight: 500; background: transparent;")

    def update_live_progress(
        self,
        *,
        step_key: str,
        percent: float,
        done_items: int = 0,
        total_items: int = 0,
        detail: str = "",
    ) -> None:
        order = [k for k, _, _ in self.STEPS]
        stage_name = "Xử lý AI"
        if step_key in order:
            idx = order.index(step_key)
            stage_name = self.STEPS[idx][1]
            for i, k in enumerate(order):
                if i < idx:
                    self.set_step_state(k, "done")
                elif i == idx:
                    self.set_step_state(k, "active")
                else:
                    self.set_step_state(k, "pending")

        pct = max(0.0, min(100.0, float(percent)))
        if not self._running and pct < 100.0:
            self._running = True
            self._started_at = self._started_at or time.monotonic()
            self.controller.state.mode = "running"
            self._apply_button_style()
            self._sync_anim_timer()

        self.controller.state.done = done_items
        self.controller.state.total = total_items
        self.ring.set_state(pct if total_items > 0 or pct > 0 else None, self._anim_elapsed_s, "paused" if self._paused else "running")
        self.hbar.setValue(int(round(pct)))
        if total_items > 0:
            self.lbl_count.setText(f"{done_items} / {total_items} câu")
            self.lbl_stage_counter.setText(f"{stage_name} · {done_items} / {total_items} câu")
        else:
            self.lbl_stage_counter.setText(f"{stage_name} · {int(round(pct))}%")
        if self._started_at > 0 and pct > 3.0 and pct < 100.0:
            elapsed = max(0.1, time.monotonic() - self._started_at)
            rem = int(round(elapsed * (100.0 - pct) / pct))
            mm, ss = divmod(max(0, rem), 60)
            self.lbl_eta.setText(f"Còn {mm:02d}:{ss:02d}")
        else:
            self.lbl_eta.setText("Đang ước tính")
        if detail:
            self.lbl_detail.setText(detail)

    def mark_ready_for_editing(
        self,
        total_cues: int = 0,
        *,
        audit_summary: CueAuditSummary | None = None,
        preview_ready: bool = True,
        preview_msg: str = "",
    ) -> None:
        """Trạng thái sau TTS: kiểm tra kết quả thực tế (không báo giả 100% khi còn lỗi hoặc Preview chưa có tiếng)."""
        self._running = False
        self._paused = False
        if audit_summary is not None:
            self.set_audit_summary(audit_summary)
        self.set_preview_audio_status(preview_ready, preview_msg or ("Đã nạp giọng AI vào Preview" if preview_ready else "Chưa nạp được audio lồng"))

        err_cnt = audit_summary.error_count if audit_summary is not None else 0
        miss_tr = audit_summary.missing_translation_count if audit_summary is not None else 0
        zh_left = audit_summary.chinese_remaining_count if audit_summary is not None else 0
        mandatory_errs = max(err_cnt, miss_tr + zh_left)
        ok_cnt = audit_summary.ok_count if audit_summary is not None else total_cues
        tot = audit_summary.total if audit_summary is not None else total_cues

        if mandatory_errs > 0:
            self._ui_state = "partial_error"
            self.controller.state.mode = "error"
            self.set_step_state("stt", "done")
            self.set_step_state("translate", "error" if (miss_tr + zh_left) > 0 else "done")
            self.set_step_state("tts", "error" if err_cnt > (miss_tr + zh_left) else "pending")
            self.set_step_state("render", "pending")
            pct = round((ok_cnt / max(1, tot)) * 100.0, 1) if tot > 0 else 0.0
            self.ring.set_state(pct, self._anim_elapsed_s, "error")
            self.hbar.setValue(int(round(pct)))
            self.lbl_count.setText(f"{ok_cnt} / {tot} câu")
            self.lbl_stage_counter.setText(f"Đã xử lý {tot}/{tot} · {ok_cnt} OK · {mandatory_errs} lỗi")
            self.lbl_mode_badge.setText(f"Có {mandatory_errs} lỗi")
            self.lbl_eta.setText(f"Cần xử lý {mandatory_errs} câu")
            self.lbl_detail.setText("Còn câu thiếu bản dịch / sót chữ Trung hoặc lỗi giọng — bấm [Dịch bù câu thiếu] hoặc [Chạy lại].")
        elif not preview_ready:
            self._ui_state = "preview_error"
            self.controller.state.mode = "error"
            for k in ("stt", "translate", "tts"):
                self.set_step_state(k, "done")
            self.set_step_state("render", "pending")
            self.ring.set_state(100.0, self._anim_elapsed_s, "error")
            self.hbar.setValue(100)
            self.lbl_mode_badge.setText("Preview lỗi")
            self.lbl_eta.setText("Cần mở lại Preview")
            self.lbl_detail.setText(preview_msg or "Không nạp được giọng AI vào Preview. Bấm 'Mở lại Preview' mà không cần chạy lại AI.")
        else:
            self._ui_state = "review"
            self.controller.state.mode = "review"
            for k in ("stt", "translate", "tts"):
                self.set_step_state(k, "done")
            self.set_step_state("render", "pending")
            self.ring.set_state(100.0, self._anim_elapsed_s, "review")
            self.hbar.setValue(100)
            if tot > 0:
                self.lbl_count.setText(f"{ok_cnt} / {tot} câu")
                self.lbl_stage_counter.setText(f"Lồng tiếng · {ok_cnt} / {tot} câu đạt")
            self.lbl_mode_badge.setText("Sẵn sàng chỉnh sửa")
            self.lbl_eta.setText("Sẵn sàng chỉnh sửa")
            self.lbl_detail.setText("Đã kiểm định audio & bàn giao về Preview. Bấm 'Xem trước lồng tiếng' hoặc chỉnh sửa rồi 'Xuất video'.")
        self._apply_button_style()
        self._sync_anim_timer()

    def finish_pipeline(self, ok: bool = True, detail: str = "") -> None:
        self._running = False
        self._paused = False
        self._ui_state = "complete" if ok else "idle"
        self.controller.state.mode = "complete" if ok else "error"
        if ok:
            for k, _, _ in self.STEPS:
                self.set_step_state(k, "done")
            self.ring.set_state(100.0, self._anim_elapsed_s, "complete")
            self.hbar.setValue(100)
            self.lbl_mode_badge.setText("Hoàn tất")
            self.lbl_eta.setText("Hoàn tất")
            self.lbl_detail.setText(detail or "Đã hoàn thành xử lý AI.")
        else:
            self.ring.set_state(self.ring._percent, self._anim_elapsed_s, "error")
            self.lbl_mode_badge.setText("Đã dừng")
            self.lbl_eta.setText("Đã dừng")
            self.lbl_detail.setText(detail or "Quy trình AI đã dừng.")
        self._apply_button_style()
        self._sync_anim_timer()
