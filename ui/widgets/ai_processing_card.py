from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.ai_progress_controller import DMProgressController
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
    continue_tts_requested = Signal()
    edit_srt_requested = Signal()
    pause_toggled = Signal(bool)
    stop_requested = Signal()
    retry_failed_requested = Signal()
    collapse_toggled = Signal(bool)
    output_dir_changed = Signal(str)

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
        self._awaiting_srt_edit = False
        self._collapsed = False
        self._reduced_motion = False
        self._started_at: float = 0.0
        self._anim_elapsed_s: float = 0.0
        self._last_tick_mono: float = 0.0
        self._step_states: dict[str, str] = {k: "pending" for k, _, _ in self.STEPS}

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
        bl.addStretch(1)

        scroll.setWidget(self.body_widget)
        self._scroll_area = scroll
        root.addWidget(scroll, 1)

        # 4) Tùy chọn tự động xóa sub gốc + chọn thư mục lưu xuất + dừng sửa SRT
        self.chk_auto_erase_sub = QCheckBox("Tự động xóa sub gốc (AI)")
        self.chk_auto_erase_sub.setChecked(True)
        self.chk_auto_erase_sub.setToolTip(
            "Khi bấm Chạy xử lý AI / Bắt đầu xử lý, tự động dùng RapidOCR dò vùng sub cứng và xóa nền bằng model AI đã chọn."
        )
        self.chk_auto_erase_sub.setStyleSheet("QCheckBox { color: #FDE68A; font-size: 11px; font-weight: 600; spacing: 5px; }")
        root.addWidget(self.chk_auto_erase_sub)

        self.cmb_erase_model = QComboBox()
        self.cmb_erase_model.setFixedHeight(26)
        self.cmb_erase_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_erase_model.setMinimumContentsLength(10)
        self.cmb_erase_model.setToolTip("Chọn model AI xóa phụ đề gốc tự động")
        self.cmb_erase_model.addItem("VSR STTN Auto (CUDA · Liên khung mượt)", "sttn_cuda")
        self.cmb_erase_model.addItem("LaMa FP32 AI (Xóa kỹ · Rất mịn)", "lama")
        self.cmb_erase_model.addItem("MI-GAN AI (Nhẹ · Nhanh CPU/GPU)", "migan")
        self.cmb_erase_model.addItem("Blur mờ (FFmpeg · Siêu nhanh)", "fast_blur")
        self.cmb_erase_model.addItem("Lấp nền lân cận (Nhanh · Không AI)", "fast_clone")
        try:
            from core.sub_mask import get_inpaint_model_status

            st_inp = get_inpaint_model_status()
            if st_inp.get("sttn_cuda", (False, ""))[0]:
                self.cmb_erase_model.setCurrentIndex(0)
            elif st_inp.get("lama", (False, ""))[0]:
                self.cmb_erase_model.setCurrentIndex(1)
            else:
                self.cmb_erase_model.setCurrentIndex(2)
        except Exception:
            pass
        self.chk_auto_erase_sub.toggled.connect(self.cmb_erase_model.setEnabled)
        root.addWidget(self.cmb_erase_model)

        self.chk_auto_export_folder = QCheckBox("Tự xuất MP4 vào thư mục:")
        self.chk_auto_export_folder.setChecked(True)
        self.chk_auto_export_folder.setToolTip(
            "Khi hoàn tất tạo giọng lồng tiếng, tự động xóa sub gốc (nếu bật), ghi phụ đề Việt và lưu MP4 vào thư mục bên dưới."
        )
        self.chk_auto_export_folder.setStyleSheet("QCheckBox { color: #D4D4DC; font-size: 11px; spacing: 5px; }")
        root.addWidget(self.chk_auto_export_folder)

        out_row = QHBoxLayout()
        out_row.setSpacing(4)
        self.edt_output_dir = QLineEdit()
        self.edt_output_dir.setPlaceholderText("Chọn thư mục lưu video xuất...")
        self.edt_output_dir.setFixedHeight(26)
        self.edt_output_dir.setStyleSheet(
            "QLineEdit { background-color: #101116; border: 1px solid #292B34; border-radius: 6px; "
            "color: #E4E4EC; font-size: 11px; padding: 0 6px; }"
            "QLineEdit:focus { border-color: #FF1744; }"
        )
        self.edt_output_dir.editingFinished.connect(
            lambda: self.output_dir_changed.emit(self.edt_output_dir.text().strip())
        )
        btn_pick_dir = QPushButton("📁")
        btn_pick_dir.setFixedSize(28, 26)
        btn_pick_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_dir.setToolTip("Chọn thư mục lưu video xuất")
        btn_pick_dir.clicked.connect(self._pick_output_dir)

        btn_open_dir = QPushButton("📂")
        btn_open_dir.setFixedSize(28, 26)
        btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open_dir.setToolTip("Mở thư mục lưu video xuất")
        btn_open_dir.clicked.connect(self._open_output_dir)

        out_row.addWidget(self.edt_output_dir, 1)
        out_row.addWidget(btn_pick_dir)
        out_row.addWidget(btn_open_dir)
        root.addLayout(out_row)

        self.chk_pause_before_tts = QCheckBox("Dừng sửa SRT trước tạo giọng")
        self.chk_pause_before_tts.setChecked(True)
        self.chk_pause_before_tts.setToolTip(
            "Sau khi tách phụ đề và dịch xong, tạm dừng để bạn kiểm tra & chỉnh sửa lời thoại SRT trước khi tạo giọng đọc AI."
        )
        self.chk_pause_before_tts.setStyleSheet("QCheckBox { color: #D4D4DC; font-size: 11px; spacing: 5px; }")
        root.addWidget(self.chk_pause_before_tts)

        self.btn_edit_srt = QPushButton(" ✎  Mở bảng sửa SRT")
        self.btn_edit_srt.setFixedHeight(30)
        self.btn_edit_srt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_srt.setStyleSheet(
            "QPushButton { background-color: #1D1F28; border: 1px solid #FFB84D; border-radius: 7px; "
            "color: #FDE68A; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #2B2418; color: #FFFFFF; }"
        )
        self.btn_edit_srt.setVisible(False)
        self.btn_edit_srt.clicked.connect(self.edit_srt_requested.emit)
        root.addWidget(self.btn_edit_srt)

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

    def set_output_dir(self, path: str | Path) -> None:
        txt = str(path or "").strip()
        if txt:
            self.edt_output_dir.setText(txt)

    def output_dir_path(self) -> Path | None:
        txt = self.edt_output_dir.text().strip()
        return Path(txt) if txt else None

    def selected_erase_model(self) -> str:
        return str(self.cmb_erase_model.currentData() or "sttn_cuda")

    def is_auto_erase_enabled(self) -> bool:
        return bool(self.chk_auto_erase_sub.isChecked())

    def is_auto_export_enabled(self) -> bool:
        return bool(self.chk_auto_export_folder.isChecked())

    def _pick_output_dir(self) -> None:
        start = self.edt_output_dir.text().strip() or str(Path.cwd())
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu video xuất", start)
        if folder:
            self.edt_output_dir.setText(folder)
            self.output_dir_changed.emit(folder)

    def _open_output_dir(self) -> None:
        p = self.output_dir_path()
        if p is None:
            return
        p.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            try:
                os.startfile(str(p))
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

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
            self.btn_edit_srt.setVisible(False)
        elif self._awaiting_srt_edit:
            self.btn_primary.setText(" ▶  Tiếp tục tạo giọng")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #16A34A; border: 1px solid #22C55E; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #22C55E; }"
            )
            self.btn_stop.setEnabled(False)
            self.btn_edit_srt.setVisible(True)
        else:
            self.btn_primary.setText(" ▶  Chạy xử lý AI")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #FF1744; border: 1px solid #FF4565; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #FF4565; }"
            )
            self.btn_stop.setEnabled(False)
            self.btn_edit_srt.setVisible(False)

    def _on_primary_clicked(self) -> None:
        if not self._running:
            if self._awaiting_srt_edit:
                self._awaiting_srt_edit = False
                self._apply_button_style()
                self.continue_tts_requested.emit()
            else:
                self.run_requested.emit()
        else:
            self._paused = not self._paused
            self.controller.state.mode = "paused" if self._paused else "running"
            self._apply_button_style()
            self._sync_anim_timer()
            self.pause_toggled.emit(self._paused)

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
        self._awaiting_srt_edit = False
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

    def mark_paused_for_srt_edit(self, total_cues: int = 0) -> None:
        """Tạm dừng sau khi Tách phụ đề + Dịch xong để người dùng chỉnh sửa SRT trước khi tạo giọng AI."""
        self._running = False
        self._paused = False
        self._awaiting_srt_edit = True
        self.controller.state.mode = "paused"
        self.set_step_state("stt", "done")
        self.set_step_state("translate", "done")
        self.set_step_state("tts", "pending")
        self.set_step_state("render", "pending")
        self.ring.set_state(50.0, self._anim_elapsed_s, "paused")
        self.hbar.setValue(50)
        if total_cues > 0:
            self.lbl_count.setText(f"{total_cues} / {total_cues} câu")
            self.lbl_stage_counter.setText(f"Chờ sửa SRT · {total_cues} câu")
        self.lbl_mode_badge.setText("Chờ sửa SRT")
        self.lbl_mode_badge.setStyleSheet(
            "color: #FFB84D; font-size: 10.5px; font-weight: 700; padding: 2px 7px; "
            "background-color: #1D1F28; border: 1px solid #FFB84D; border-radius: 8px;"
        )
        self.lbl_eta.setText("Đang chờ bạn sửa SRT")
        self.lbl_detail.setText(
            "Đã tách & dịch xong SRT. Hãy chỉnh sửa lời thoại/thời gian rồi bấm 'Tiếp tục tạo giọng'."
        )
        self._apply_button_style()
        self._sync_anim_timer()

    def mark_ready_for_editing(self, total_cues: int = 0) -> None:
        """Trạng thái 'review' sau TTS: tắt hoạt ảnh, giữ bước Render ở trạng thái chờ duyệt Xuất video."""
        self._running = False
        self._paused = False
        self._awaiting_srt_edit = False
        self.controller.state.mode = "review"
        for k in ("stt", "translate", "tts"):
            self.set_step_state(k, "done")
        self.set_step_state("render", "pending")
        self.ring.set_state(100.0, self._anim_elapsed_s, "review")
        self.hbar.setValue(100)
        if total_cues > 0:
            self.lbl_count.setText(f"{total_cues} / {total_cues} câu")
            self.lbl_stage_counter.setText(f"Lồng tiếng · {total_cues} / {total_cues} câu")
        self.lbl_mode_badge.setText("Sẵn sàng chỉnh sửa")
        self.lbl_eta.setText("Sẵn sàng chỉnh sửa")
        self.lbl_detail.setText("Đã bàn giao lời thoại & giọng AI về Preview. Chỉnh sửa xong bấm 'Xuất video' để Render.")
        self._apply_button_style()
        self._sync_anim_timer()

    def finish_pipeline(self, ok: bool = True, detail: str = "") -> None:
        self._running = False
        self._paused = False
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
