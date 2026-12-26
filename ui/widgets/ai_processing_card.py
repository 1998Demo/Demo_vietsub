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

from core.ai_progress_controller import DMProgressController, STAGE_STATUS_LABELS
from core.dubbing.cue_audit import CueAuditSummary, CueIssue, sanitize_log_text
from ui.icons import make_svg_icon

HOTLINE_BANNER_TEXT: str = "DM Tool / Hotline: 0899 360 678"

# 7 công đoạn chuẩn DM Tool theo thứ tự bắt buộc (§2, §11.4)
SEVEN_STAGES: tuple[tuple[str, str, str, str], ...] = (
    ("read_video", "01", "Đọc video", "film"),
    ("extract_sub", "02", "Tách phụ đề", "subtitles"),
    ("translate", "03", "Dịch", "languages"),
    ("review_translation", "04", "Quét lại bản dịch chi tiết", "search"),
    ("dubbing", "05", "Lồng tiếng chuẩn", "mic"),
    ("retry_errors", "06", "Chạy lại bản lỗi", "refresh-cw"),
    ("render", "07", "Render", "clapperboard"),
)

# Ánh xạ tương thích ngược các mã bước cũ (stt / tts) sang mã 7 bước mới
_LEGACY_STEP_ALIAS: dict[str, str] = {
    "stt": "extract_sub",
    "tts": "dubbing",
}


class _HotlineMarqueeBanner(QWidget):
    """Banner thương hiệu duy nhất trên đầu bảng Xử lý AI (§11.2):
    - Đúng chuỗi: 'DM Tool / Hotline: 0899 360 678' (KHÔNG có biểu tượng ngôi sao).
    - Nền đỏ rượu bo tròn, chữ chuyển sắc trắng–đỏ có ánh sáng quét nhẹ, chạy phải → trái với nhịp dừng ngắn ở giữa.
    - Tự co cỡ chữ theo chiều rộng panel để không cắt chữ khi kéo panel hoặc đổi Windows Scaling.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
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

        bg_path = QPainterPath()
        bg_path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 10.0, 10.0)
        p.setClipPath(bg_path)

        bg = QLinearGradient(0, 0, rect.width(), 0)
        bg.setColorAt(0.0, QColor("#2A0812"))
        bg.setColorAt(0.5, QColor("#3D0B1B"))
        bg.setColorAt(1.0, QColor("#260710"))
        p.fillPath(bg_path, bg)
        p.setPen(QPen(QColor(255, 23, 68, 125), 1.0))
        p.drawPath(bg_path)

        # Tự co cỡ chữ phù hợp chiều rộng panel
        pt_size = 9.5
        font = QFont("Segoe UI", int(pt_size), QFont.Weight.Bold)
        font.setPointSizeF(pt_size)
        fm = QFontMetrics(font)
        while fm.horizontalAdvance(self._text) > max(120, self.width() - 18) and pt_size > 7.5:
            pt_size -= 0.5
            font.setPointSizeF(pt_size)
            fm = QFontMetrics(font)
        p.setFont(font)

        tw = fm.horizontalAdvance(self._text)
        ty = (self.height() + fm.ascent() - fm.descent()) / 2.0

        # Chu kỳ 9 giây: dừng ở giữa 2.6s -> trượt mượt phải sang trái 5.2s -> dừng ở giữa 1.2s
        if not self._scrolling:
            tx = (self.width() - tw) / 2.0
        else:
            cycle = self._anim_t % 9.0
            if cycle < 2.6 or cycle >= 7.8:
                tx = (self.width() - tw) / 2.0
            else:
                u = (cycle - 2.6) / 5.2
                eased = 4 * u * u * u if u < 0.5 else 1 - pow(-2 * u + 2, 3) / 2
                start_x = float(self.width()) + 16.0
                end_x = -float(tw) - 16.0
                tx = start_x + (end_x - start_x) * eased

        # Gradient chữ trắng -> đỏ hồng + ánh sáng quét nhẹ
        shimmer_u = (self._anim_t * 0.35) % 1.0
        txt_grad = QLinearGradient(tx, 0, tx + max(1.0, float(tw)), 0)
        txt_grad.setColorAt(0.0, QColor("#FFD1DC"))
        txt_grad.setColorAt(max(0.05, min(0.95, shimmer_u)), QColor("#FFFFFF"))
        txt_grad.setColorAt(1.0, QColor("#FF6B8B"))
        p.setPen(QPen(txt_grad, 1.0))
        p.drawText(QPointF(tx, ty), self._text)
        p.end()


class _CrimsonWaveRingWidget(QWidget):
    """Vòng tiến độ kỹ thuật số 48 phân đoạn theo ảnh tham chiếu (§11.3):
    - 48 phân đoạn đỏ Crimson / tối xoay theo chiều kim đồng hồ từ 12 giờ.
    - Hiệu ứng Particle Wave đỏ phát sáng hai bên + chấm hạt lấp lánh + quỹ đạo ánh sáng.
    - Số % chính giữa dùng phông chữ Tabular Numbers sắc nét.
    """

    NUM_TICKS = 48

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(156)
        self._percent: float | None = 0.0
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
        active = self._mode in ("running", "retrying", "preparing")

        # 1) Ánh sáng nền đỏ dịu
        rad = QRadialGradient(cx, cy, max(w, h) * 0.52)
        rad.setColorAt(0.0, QColor(255, 23, 68, 52 if active else 24))
        rad.setColorAt(0.55, QColor(159, 18, 57, 18 if active else 8))
        rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, rad)

        # 2) Particle Wave đỏ hai bên (dải sóng kép + hạt sáng)
        phase = (self._anim_t * 2.1) % math.tau
        wave_specs = (
            (18.0, 0.032, 0.0, 125, 1.6),
            (13.0, 0.044, 1.3, 85, 1.2),
            (9.0, 0.060, 2.5, 55, 1.0),
        )
        for amp, freq, shift, alpha, width in wave_specs:
            path = QPainterPath()
            first = True
            for x in range(4, w - 4, 4):
                nx = (x - cx) / max(1.0, cx)
                env = max(0.18, 1.0 - 0.35 * nx * nx)
                y = cy + math.sin(x * freq + phase + shift) * amp * env
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
            a_use = alpha if active else int(alpha * 0.55)
            p.setPen(QPen(QColor(255, 23, 68, a_use), width))
            p.drawPath(path)

        # Hạt phát sáng Particle dots hai bên vòng
        p.setPen(Qt.PenStyle.NoPen)
        for k in range(28):
            side = -1 if (k % 2 == 0) else 1
            dist_frac = 0.25 + ((k * 0.137) % 0.72)
            px = cx + side * (w * 0.48 * dist_frac)
            py = cy + math.sin(px * 0.042 + phase + k * 0.6) * (16.0 * (1.0 - 0.25 * dist_frac)) + math.cos(k * 1.9 + phase * 0.5) * 6.0
            dot_r = 1.1 + (k % 3) * 0.45
            dot_alpha = int((145 if active else 75) * (0.45 + 0.55 * abs(math.sin(phase + k))))
            p.setBrush(QColor(255, 70, 110, dot_alpha))
            p.drawEllipse(QPointF(px, py), dot_r, dot_r)

        # 3) Đĩa trung tâm tối + vòng phản chiếu quỹ đạo ánh sáng
        outer_r = min(w, h) * 0.41
        inner_r = outer_r - 13.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 13, 18, 244))
        p.drawEllipse(QPointF(cx, cy), inner_r - 2.0, inner_r - 2.0)

        p.setPen(QPen(QColor(255, 23, 68, 45 if active else 22), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), outer_r + 3.0, outer_r + 3.0)

        # 4) Vòng 48 phân đoạn bắt đầu từ 12 giờ (-90°)
        if self._percent is None:
            lead_idx = int((self._anim_t * 20.0) % self.NUM_TICKS)
            for i in range(self.NUM_TICKS):
                angle = math.radians(-90.0 + i * (360.0 / self.NUM_TICKS))
                dist = (lead_idx - i) % self.NUM_TICKS
                is_lit = dist < 12
                alpha = max(40, 255 - dist * 18) if is_lit else 50
                col = QColor(255, 23, 68, alpha) if is_lit else QColor("#2A2B35")
                p.setPen(QPen(col, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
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
                    if self._mode == "complete":
                        col = QColor("#28D7A3")
                    elif self._mode == "error":
                        col = QColor("#FF455D")
                    elif self._mode in ("warning", "needs_check"):
                        col = QColor("#FFB84D")
                    elif active and abs(i - sweep_pos) <= 2:
                        col = QColor("#FF85A1")
                    else:
                        col = QColor("#FF1744")
                    width = 3.0 if (active and i == lit_count - 1) else 2.6
                else:
                    col = QColor("#2A2B35")
                    width = 2.0
                p.setPen(QPen(col, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(
                    QPointF(cx + math.cos(angle) * inner_r, cy + math.sin(angle) * inner_r),
                    QPointF(cx + math.cos(angle) * outer_r, cy + math.sin(angle) * outer_r),
                )

        # 5) Số phần trăm chính giữa (Tabular)
        p.setPen(QColor("#F5F6FA"))
        font = QFont("Segoe UI", 22, QFont.Weight.Bold)
        font.setStyleHint(QFont.StyleHint.SansSerif)
        p.setFont(font)
        center_rect = QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2)
        label_txt = "..." if self._percent is None else f"{int(round(self._percent))}%"
        p.drawText(center_rect, Qt.AlignmentFlag.AlignCenter, label_txt)
        p.end()


class _AudioSpectrumWidget(QWidget):
    """Hiệu ứng Audio Spectrum 6 cột đỏ chuyển động cho công đoạn đang chạy (§11.4)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(28, 18)
        self._phase: float = 0.0
        self._active: bool = False

    def set_anim(self, anim_t: float, active: bool) -> None:
        self._phase = float(anim_t) * 6.5
        self._active = bool(active)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        bars = 6
        bw = 2.6
        gap = 1.8
        total_w = bars * bw + (bars - 1) * gap
        x0 = (self.width() - total_w) / 2.0
        for i in range(bars):
            if self._active:
                h_frac = 0.28 + 0.72 * (0.5 + 0.5 * math.sin(self._phase + i * 0.85))
            else:
                h_frac = 0.22 + (i % 3) * 0.14
            bh = max(3.0, h_frac * (self.height() - 2.0))
            p.setBrush(QColor("#FF1744" if self._active else "#525563"))
            p.drawRoundedRect(QRectF(x0 + i * (bw + gap), self.height() - bh - 1.0, bw, bh), 1.2, 1.2)
        p.end()


class _StepNodeIcon(QWidget):
    """Nút tròn dọc bên trái của Vertical Stepper (có đường nối trên/dưới giống ảnh tham chiếu)."""

    def __init__(self, is_first: bool = False, is_last: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(20, 38)
        self._state = "pending"
        self._is_first = is_first
        self._is_last = is_last

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        # Đường nối dọc trên & dưới
        line_top_col = QColor("#28D7A3") if self._state in ("done", "skipped", "active", "running", "retrying", "done_warning", "needs_check") else QColor("#2A2B35")
        line_bot_col = QColor("#28D7A3") if self._state in ("done", "skipped") else QColor("#2A2B35")
        if not self._is_first:
            p.setPen(QPen(line_top_col, 2.0))
            p.drawLine(QPointF(cx, 0.0), QPointF(cx, cy - 8.0))
        if not self._is_last:
            p.setPen(QPen(line_bot_col, 2.0))
            p.drawLine(QPointF(cx, cy + 8.0), QPointF(cx, float(self.height())))

        if self._state in ("done", "skipped"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#28D7A3"))
            p.drawEllipse(QPointF(cx, cy), 7.5, 7.5)
            p.setPen(QPen(QColor("#0C0D12"), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx - 3.0, cy + 0.2), QPointF(cx - 0.8, cy + 2.6))
            p.drawLine(QPointF(cx - 0.8, cy + 2.6), QPointF(cx + 3.4, cy - 2.5))
        elif self._state in ("active", "running", "retrying", "preparing"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 23, 68, 75))
            p.drawEllipse(QPointF(cx, cy), 9.0, 9.0)
            p.setBrush(QColor("#FF1744"))
            p.drawEllipse(QPointF(cx, cy), 6.2, 6.2)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
        elif self._state in ("done_warning", "needs_check", "paused"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFB84D"))
            p.drawEllipse(QPointF(cx, cy), 7.2, 7.2)
            p.setPen(QPen(QColor("#0C0D12"), 1.8))
            p.drawLine(QPointF(cx, cy - 3.0), QPointF(cx, cy + 0.8))
            p.drawPoint(QPointF(cx, cy + 3.0))
        elif self._state in ("failed", "error"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FF455D"))
            p.drawEllipse(QPointF(cx, cy), 7.2, 7.2)
            p.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx - 2.6, cy - 2.6), QPointF(cx + 2.6, cy + 2.6))
            p.drawLine(QPointF(cx + 2.6, cy - 2.6), QPointF(cx - 2.6, cy + 2.6))
        else:
            p.setPen(QPen(QColor("#525563"), 1.6))
            p.setBrush(QColor("#15161C"))
            p.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
        p.end()


class _StageRightBadgeWidget(QWidget):
    """Biểu tượng vector sắc nét bên phải mỗi công đoạn (tích xanh / đồng hồ xám / cảnh báo vàng / lỗi đỏ)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self._state = "pending"

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._state in ("done", "skipped"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#28D7A3"))
            p.drawEllipse(QPointF(cx, cy), 7.5, 7.5)
            p.setPen(QPen(QColor("#0C0D12"), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx - 3.0, cy + 0.2), QPointF(cx - 0.8, cy + 2.6))
            p.drawLine(QPointF(cx - 0.8, cy + 2.6), QPointF(cx + 3.4, cy - 2.5))
        elif self._state in ("done_warning", "needs_check", "paused"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFB84D"))
            p.drawEllipse(QPointF(cx, cy), 7.2, 7.2)
            p.setPen(QPen(QColor("#0C0D12"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx, cy - 3.0), QPointF(cx, cy + 0.7))
            p.drawPoint(QPointF(cx, cy + 3.0))
        elif self._state in ("failed", "error"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FF455D"))
            p.drawEllipse(QPointF(cx, cy), 7.2, 7.2)
            p.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx - 2.6, cy - 2.6), QPointF(cx + 2.6, cy + 2.6))
            p.drawLine(QPointF(cx + 2.6, cy - 2.6), QPointF(cx - 2.6, cy + 2.6))
        else:
            # Đồng hồ chờ xử lý (vector sắc nét giống ảnh tham chiếu)
            p.setPen(QPen(QColor("#8E92A4"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 6.8, 6.8)
            p.setPen(QPen(QColor("#8E92A4"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx, cy - 3.6), QPointF(cx, cy + 0.2))
            p.drawLine(QPointF(cx, cy + 0.2), QPointF(cx + 2.6, cy + 1.8))
        p.end()


class _StageRowWidget(QFrame):
    """Một dòng công đoạn trong Vertical Stepper 7 bước (§01 & §11.4): có nút 'Mở' chạy độc lập từng bước."""

    toggled = Signal(str)
    run_stage_clicked = Signal(str)

    def __init__(
        self,
        code: str,
        num_str: str,
        title: str,
        is_first: bool,
        is_last: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.code = code
        self._state = "pending"
        self._expanded = False
        self._logs: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.row_frame = QFrame()
        self.row_frame.setObjectName("DM_StageRowFrame")
        self.row_frame.setFixedHeight(38)
        self.row_frame.setCursor(Qt.CursorShape.PointingHandCursor)
        rl = QHBoxLayout(self.row_frame)
        rl.setContentsMargins(6, 0, 8, 0)
        rl.setSpacing(8)

        self.node = _StepNodeIcon(is_first=is_first, is_last=is_last)
        self.lbl_num = QLabel(num_str)
        self.lbl_num.setFixedWidth(20)
        self.lbl_num.setStyleSheet("color: #A0A3B1; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")

        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #A0A3B1; font-size: 12px; font-weight: 500; border: none; background: transparent;")

        self.lbl_sub = QLabel("")
        self.lbl_sub.setStyleSheet("color: #8E92A4; font-family: Consolas, monospace; font-size: 10px; border: none; background: transparent;")

        self.spectrum = _AudioSpectrumWidget()
        self.spectrum.setVisible(False)

        self.right_badge = _StageRightBadgeWidget()

        self.btn_open_step = QPushButton("Mở")
        self.btn_open_step.setFixedSize(36, 22)
        self.btn_open_step.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_step.setToolTip(f"Mở cửa sổ cấu hình độc lập: {title}")
        self.btn_open_step.setStyleSheet(
            "QPushButton { background-color: #1B1D26; border: 1px solid #2E3242; border-radius: 5px; "
            "color: #E4E4EE; font-size: 10px; font-weight: 700; padding: 0; }"
            "QPushButton:hover { background-color: rgba(255,23,68,0.22); border-color: #FF486D; color: #FFFFFF; }"
        )
        self.btn_open_step.clicked.connect(lambda: self.run_stage_clicked.emit(self.code))

        rl.addWidget(self.node)
        rl.addWidget(self.lbl_num)
        rl.addWidget(self.lbl_title, 1)
        rl.addWidget(self.lbl_sub)
        rl.addWidget(self.btn_open_step)
        rl.addWidget(self.spectrum)
        rl.addWidget(self.right_badge)
        outer.addWidget(self.row_frame)

        # Drawer chi tiết & nhật ký thu gọn khi nhấn vào công đoạn
        self.detail_box = QLabel("Chờ xử lý.")
        self.detail_box.setWordWrap(True)
        self.detail_box.setVisible(False)
        self.detail_box.setStyleSheet(
            "color: #A0A3B1; font-size: 10px; padding: 5px 10px 6px 32px; "
            "background-color: #101116; border: none; border-left: 2px solid #2A2B35;"
        )
        outer.addWidget(self.detail_box)

        self.row_frame.mousePressEvent = self._on_row_clicked  # type: ignore[method-assign]
        self.set_state("pending")

    def _on_row_clicked(self, _ev) -> None:
        self._expanded = not self._expanded
        self.detail_box.setVisible(self._expanded)
        self.toggled.emit(self.code)

    def append_log(self, msg: str) -> None:
        if msg:
            self._logs.append(msg)
            if len(self._logs) > 8:
                self._logs = self._logs[-8:]
            self.detail_box.setText("\n".join(self._logs))

    def set_sub_text(self, text: str) -> None:
        self.lbl_sub.setText(text or "")

    def set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        self.node.set_state(state)
        self.right_badge.set_state(state)
        if detail:
            self.append_log(detail)
        elif not self._logs:
            self.detail_box.setText(STAGE_STATUS_LABELS.get(state, state))

        is_running = state in ("active", "running", "retrying", "preparing")
        self.spectrum.setVisible(is_running)
        self.right_badge.setVisible(not is_running)

        if state in ("done", "skipped"):
            self.row_frame.setStyleSheet("QFrame#DM_StageRowFrame { background: transparent; border: none; border-radius: 8px; }")
            self.lbl_num.setStyleSheet("color: #F5F6FA; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self.lbl_title.setStyleSheet("color: #F5F6FA; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        elif is_running:
            self.row_frame.setStyleSheet(
                "QFrame#DM_StageRowFrame { background-color: rgba(255, 23, 68, 0.14); border: 1px solid rgba(255, 23, 68, 0.45); border-radius: 9px; }"
            )
            self.lbl_num.setStyleSheet("color: #FFFFFF; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self.lbl_title.setStyleSheet("color: #FFFFFF; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        elif state in ("done_warning", "needs_check", "paused"):
            self.row_frame.setStyleSheet(
                "QFrame#DM_StageRowFrame { background-color: rgba(255, 184, 77, 0.10); border: 1px solid rgba(255, 184, 77, 0.35); border-radius: 9px; }"
            )
            self.lbl_num.setStyleSheet("color: #FFB84D; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self.lbl_title.setStyleSheet("color: #FFB84D; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        elif state in ("failed", "error"):
            self.row_frame.setStyleSheet(
                "QFrame#DM_StageRowFrame { background-color: rgba(255, 69, 93, 0.12); border: 1px solid rgba(255, 69, 93, 0.45); border-radius: 9px; }"
            )
            self.lbl_num.setStyleSheet("color: #FF455D; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self.lbl_title.setStyleSheet("color: #FF455D; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        else:
            self.row_frame.setStyleSheet("QFrame#DM_StageRowFrame { background: transparent; border: none; border-radius: 8px; }")
            self.lbl_num.setStyleSheet("color: #6B6E7D; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self.lbl_title.setStyleSheet("color: #7D8090; font-size: 12px; font-weight: 500; border: none; background: transparent;")


class AIProcessingCard(QFrame):
    """Bảng Xử lý AI 7 công đoạn chuẩn công nghệ DM Tool (§11.1–§11.5):
    - Bám sát ảnh tham chiếu: Hotline marquee -> Tên video & thông số -> Vòng 48 vạch + Particle Wave +
      Thanh tiến độ ngang -> Vertical Stepper 7 công đoạn (01 Đọc video .. 07 Render) -> Danh sách câu cần xử lý ->
      Nút ghim đáy [Tạm dừng / Chạy] + [Mở Preview] + [Render video].
    - Tích hợp kiểm định 10 thông số thực tế, chọn 3 chế độ dịch & 11 nút hiệu đính thật.
    - Một QTimer duy nhất (tối đa 30–40 FPS, tự dừng khi ẩn/tạm dừng/hoàn thành), nội suy tiến độ mượt.
    """

    run_requested = Signal()
    manual_stage_requested = Signal(str)  # read_video | extract_sub | translate | review_translation | dubbing | retry_errors | render
    pause_toggled = Signal(bool)
    stop_requested = Signal()
    retry_failed_requested = Signal()
    collapse_toggled = Signal(bool)
    preview_play_requested = Signal()
    reopen_review_requested = Signal()
    reinit_preview_requested = Signal()
    reaudit_requested = Signal()
    render_requested = Signal()
    issue_goto_requested = Signal(int, int)  # (cue_index, start_ms)
    issue_preview_requested = Signal(int)
    issue_edit_requested = Signal(int)
    issue_retry_requested = Signal(int)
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

    STEPS: tuple[tuple[str, str, str], ...] = tuple((code, title, icon) for code, _n, title, icon in SEVEN_STAGES)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_AIProcessingCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(290)

        self.controller = DMProgressController()
        self._running = False
        self._paused = False
        self._collapsed = False
        self._ring_collapsed = False
        self._reduced_motion = False
        self._started_at: float = 0.0
        self._anim_elapsed_s: float = 0.0
        self._last_tick_mono: float = 0.0
        self._target_pct: float | None = 0.0
        self._display_pct: float = 0.0
        self._step_states: dict[str, str] = {code: "pending" for code, _, _, _ in SEVEN_STAGES}
        self._audit_summary: CueAuditSummary | None = None
        self._ignored_issue_ids: set[str] = set()
        self._confirmed_issue_ids: set[str] = set()
        self._preview_ready: bool = False
        self._preview_ready_msg: str = "Chưa nạp audio lồng"
        self._render_unlocked: bool = False
        self._ui_state: str = "idle"

        # Một timer duy nhất (~33 FPS) cho tất cả animation, tự ngắt khi không chạy/ẩn
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(30)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self.setStyleSheet(
            "QFrame#DM_AIProcessingCard {"
            "  background-color: #0C0D12;"
            "  border: none;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(8)

        # 02) Banner thương hiệu Hotline (KHÔNG có sao)
        self.hotline_banner = _HotlineMarqueeBanner()
        root.addWidget(self.hotline_banner)

        # 03) Hàng tên video & thông số (VD: S01E431.mp4 | 00:55 · 28 câu · 4 vai)
        vid_row = QHBoxLayout()
        vid_row.setContentsMargins(2, 0, 2, 0)
        vid_row.setSpacing(6)
        vid_ic = QLabel()
        vid_ic.setPixmap(make_svg_icon("film", "#FF1744", 16).pixmap(16, 16))
        self.lbl_video_name = QLabel("Chưa chọn video")
        self.lbl_video_name.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 700; background: transparent;")
        self.lbl_video_stats = QLabel("00:00 · 0 câu")
        self.lbl_video_stats.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_video_stats.setStyleSheet("color: #A0A3B1; font-family: Consolas, monospace; font-size: 11px; background: transparent;")
        vid_row.addWidget(vid_ic)
        vid_row.addWidget(self.lbl_video_name, 1)
        vid_row.addWidget(self.lbl_video_stats)
        root.addLayout(vid_row)

        # Vùng giữa cuộn mượt khi cửa sổ thấp / Windows Scaling 125–150%
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { width: 5px; background: transparent; }"
            "QScrollBar::handle:vertical { background: #2A2B35; border-radius: 2px; min-height: 24px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )

        self.body_widget = QWidget()
        self.body_widget.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(self.body_widget)
        bl.setContentsMargins(0, 0, 2, 0)
        bl.setSpacing(7)

        # 04) Vòng tiến độ kỹ thuật số 48 phân đoạn + Particle Wave
        self.ring = _CrimsonWaveRingWidget()
        bl.addWidget(self.ring)

        # Nhãn ý nghĩa phần trăm thực tế (VD: "26 / 28 câu đạt", "Đã dịch 18 / 28 câu")
        self.lbl_stage_counter = QLabel("Sẵn sàng xử lý AI")
        self.lbl_stage_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_stage_counter.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 700; background: transparent;")
        bl.addWidget(self.lbl_stage_counter)

        # 05) Thanh tiến độ ngang đồng bộ
        self.hbar = QProgressBar()
        self.hbar.setRange(0, 100)
        self.hbar.setValue(0)
        self.hbar.setTextVisible(False)
        self.hbar.setFixedHeight(7)
        self.hbar.setStyleSheet(
            "QProgressBar { background-color: #252632; border: none; border-radius: 3.5px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF1744, stop:1 #FF365F); border-radius: 3.5px; }"
        )
        bl.addWidget(self.hbar)

        # 06) Vertical Stepper 7 công đoạn (01 Đọc video .. 07 Render)
        self._stage_rows: dict[str, _StageRowWidget] = {}
        stepper_box = QVBoxLayout()
        stepper_box.setContentsMargins(0, 2, 0, 2)
        stepper_box.setSpacing(0)
        for i_st, (code, num_s, title_s, _icon) in enumerate(SEVEN_STAGES):
            row_w = _StageRowWidget(
                code=code,
                num_str=num_s,
                title=title_s,
                is_first=(i_st == 0),
                is_last=(i_st == len(SEVEN_STAGES) - 1),
            )
            row_w.run_stage_clicked.connect(self.manual_stage_requested.emit)
            stepper_box.addWidget(row_w)
            self._stage_rows[code] = row_w
        bl.addLayout(stepper_box)

        # 07 & 08) Thẻ danh sách câu cần xử lý (giống khung "2 câu cần xử lý" trong ảnh tham chiếu)
        self._issues_card = QFrame()
        self._issues_card.setStyleSheet(
            "QFrame { background-color: #15161C; border: 1px solid #2A2B35; border-radius: 10px; }"
        )
        icl = QVBoxLayout(self._issues_card)
        icl.setContentsMargins(10, 8, 10, 8)
        icl.setSpacing(6)

        iss_hdr = QHBoxLayout()
        iss_hdr.setSpacing(6)
        self.lbl_issues_title = QLabel("0 câu cần xử lý")
        self.lbl_issues_title.setStyleSheet("color: #F5F6FA; font-size: 12.5px; font-weight: 700; border: none; background: transparent;")
        self.lbl_mode_badge = QLabel("Sẵn sàng")
        self.lbl_mode_badge.setStyleSheet(
            "color: #A0A3B1; font-size: 10px; font-weight: 600; padding: 2px 7px; "
            "background-color: #1B1C24; border: 1px solid #2A2B35; border-radius: 8px;"
        )
        iss_hdr.addWidget(self.lbl_issues_title, 1)
        iss_hdr.addWidget(self.lbl_mode_badge)
        icl.addLayout(iss_hdr)

        self._issues_list_layout = QVBoxLayout()
        self._issues_list_layout.setContentsMargins(0, 0, 0, 0)
        self._issues_list_layout.setSpacing(5)
        icl.addLayout(self._issues_list_layout)

        self.btn_retry_all_errors = QPushButton(" ↻  Chạy lại tất cả câu lỗi")
        self.btn_retry_all_errors.setVisible(False)
        self.btn_retry_all_errors.setFixedHeight(28)
        self.btn_retry_all_errors.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_retry_all_errors.setStyleSheet(
            "QPushButton { background-color: #2A121B; border: 1px solid #FF1744; border-radius: 7px; color: #FFFFFF; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background-color: #3D1625; }"
        )
        self.btn_retry_all_errors.clicked.connect(self.retry_failed_requested.emit)
        icl.addWidget(self.btn_retry_all_errors)
        bl.addWidget(self._issues_card)

        # Khối Kiểm định & Hiệu đính AI có thể thu/mở (gọn gàng, không tạo khoảng trống thừa)
        self.btn_toggle_qa = QPushButton("▸ Chi tiết kiểm định AI & công cụ sửa nhanh")
        self.btn_toggle_qa.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_qa.setFixedHeight(26)
        self.btn_toggle_qa.setStyleSheet(
            "QPushButton { text-align: left; padding: 2px 8px; font-size: 10.5px; font-weight: 600; "
            "color: #A0A3B1; background: #15161C; border: 1px solid #2A2B35; border-radius: 7px; }"
            "QPushButton:hover { color: #F5F6FA; border-color: #FF1744; }"
        )
        self.btn_toggle_qa.clicked.connect(self._toggle_qa_drawer)
        bl.addWidget(self.btn_toggle_qa)

        self._qa_drawer = QFrame()
        self._qa_drawer.setVisible(False)
        self._qa_drawer.setStyleSheet("QFrame { background-color: #15161C; border: 1px solid #2A2B35; border-radius: 9px; }")
        qdl = QVBoxLayout(self._qa_drawer)
        qdl.setContentsMargins(8, 7, 8, 7)
        qdl.setSpacing(6)

        # Chế độ dịch & Model OpenAI đang chạy
        qm_row = QHBoxLayout()
        qm_row.setSpacing(6)
        lbl_qm = QLabel("Chế độ:")
        lbl_qm.setStyleSheet("color: #A0A3B1; font-size: 10.5px; font-weight: 600; border: none; background: transparent;")
        self.cmb_quality_mode = QComboBox()
        self.cmb_quality_mode.addItem("Nhanh", "fast")
        self.cmb_quality_mode.addItem("Chất lượng cao", "high")
        self.cmb_quality_mode.addItem("Chuyên sâu", "deep")
        self.cmb_quality_mode.setCurrentIndex(1)
        self.cmb_quality_mode.setFixedHeight(23)
        self.cmb_quality_mode.setStyleSheet(
            "QComboBox { font-size: 10.5px; padding: 1px 6px; background: #1B1C24; border: 1px solid #2A2B35; border-radius: 5px; color: #F5F6FA; }"
        )
        self.cmb_quality_mode.currentIndexChanged.connect(lambda: self.quality_mode_changed.emit(self.current_quality_mode()))
        qm_row.addWidget(lbl_qm)
        qm_row.addWidget(self.cmb_quality_mode, 1)
        qdl.addLayout(qm_row)

        self.lbl_active_model = QLabel("Model OpenAI: gpt-4.1 · Chất lượng cao")
        self.lbl_active_model.setWordWrap(True)
        self.lbl_active_model.setStyleSheet("color: #28D7A3; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        qdl.addWidget(self.lbl_active_model)

        self.lbl_video_meta = QLabel("Video: Chưa có")
        self.lbl_video_meta.setWordWrap(True)
        self.lbl_video_meta.setStyleSheet("color: #D4D4DC; font-size: 10px; border: none; background: transparent;")
        qdl.addWidget(self.lbl_video_meta)

        self.lbl_health_summary = QLabel("Kiểm định: Chưa chạy")
        self.lbl_health_summary.setWordWrap(True)
        self.lbl_health_summary.setStyleSheet("color: #A0A3B1; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        qdl.addWidget(self.lbl_health_summary)

        self.lbl_preview_audio_status = QLabel("Preview giọng AI: Chưa nạp")
        self.lbl_preview_audio_status.setWordWrap(True)
        self.lbl_preview_audio_status.setStyleSheet("color: #A0A3B1; font-size: 10px; border: none; background: transparent;")
        qdl.addWidget(self.lbl_preview_audio_status)

        self.lbl_detail = QLabel("Chọn video rồi bấm Bắt đầu xử lý AI để chạy 7 công đoạn.")
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setStyleSheet("color: #A0A3B1; font-size: 10px; border: none; background: transparent;")
        qdl.addWidget(self.lbl_detail)

        # 10 thông số kiểm định thực tế
        metrics_grid = QGridLayout()
        metrics_grid.setContentsMargins(0, 2, 0, 2)
        metrics_grid.setHorizontalSpacing(6)
        metrics_grid.setVerticalSpacing(2)
        self._qa_metric_labels: dict[str, QLabel] = {}
        metric_specs = (
            ("total_src", "Tổng câu gốc"),
            ("tr_ok", "Đã dịch chuẩn"),
            ("tr_miss", "Thiếu bản dịch"),
            ("zh_left", "Sót chữ Trung"),
            ("ctx_sus", "Nghi sai nghĩa"),
            ("pronoun", "Kiểm tra xưng hô"),
            ("voiced", "Đã tạo giọng"),
            ("drift", "Lệch thời gian"),
            ("overlap", "Chồng tiếng"),
            ("s1_cov", "Độ phủ S1"),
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
        qdl.addLayout(metrics_grid)

        # 11 nút thao tác thật
        qa_btn_grid = QGridLayout()
        qa_btn_grid.setContentsMargins(0, 2, 0, 2)
        qa_btn_grid.setSpacing(3)
        qa_btn_qss = (
            "QPushButton { font-size: 9.5px; padding: 2px 4px; min-height: 22px; "
            "background: #1B1C24; border: 1px solid #2A2B35; border-radius: 5px; color: #E4E4EC; }"
            "QPushButton:hover { border-color: #FF1744; background: #2A121B; color: #FFFFFF; }"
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
        qdl.addLayout(qa_btn_grid)

        # Lọc lỗi & nút phụ
        filt_row = QHBoxLayout()
        filt_row.setSpacing(4)
        self.cmb_issue_filter = QComboBox()
        self.cmb_issue_filter.addItem("Tất cả vấn đề", "all")
        self.cmb_issue_filter.addItem("Chỉ Lỗi", "error")
        self.cmb_issue_filter.addItem("Chỉ Cảnh báo", "warning")
        self.cmb_issue_filter.addItem("Bước: Dịch", "translate")
        self.cmb_issue_filter.addItem("Bước: Lồng tiếng", "tts")
        self.cmb_issue_filter.addItem("Bước: Đồng bộ", "sync")
        self.cmb_issue_filter.setFixedHeight(23)
        self.cmb_issue_filter.setStyleSheet("QComboBox { font-size: 10px; padding: 1px 5px; background: #1B1C24; border: 1px solid #2A2B35; border-radius: 5px; color: #F5F6FA; }")
        self.cmb_issue_filter.currentIndexChanged.connect(self._rebuild_issue_cards)

        self.edt_issue_search = QLineEdit()
        self.edt_issue_search.setPlaceholderText("Lọc lỗi...")
        self.edt_issue_search.setFixedHeight(23)
        self.edt_issue_search.setStyleSheet("QLineEdit { font-size: 10px; padding: 1px 6px; background: #1B1C24; border: 1px solid #2A2B35; border-radius: 5px; color: #F5F6FA; }")
        self.edt_issue_search.textChanged.connect(self._rebuild_issue_cards)
        filt_row.addWidget(self.cmb_issue_filter, 1)
        filt_row.addWidget(self.edt_issue_search, 1)
        qdl.addLayout(filt_row)

        aux_row = QHBoxLayout()
        aux_row.setSpacing(4)
        self.btn_reaudit = QPushButton("Kiểm tra lại")
        self.btn_reaudit.setFixedHeight(22)
        self.btn_reaudit.setStyleSheet(qa_btn_qss)
        self.btn_reaudit.clicked.connect(self.reaudit_requested.emit)
        self.btn_reinit_preview = QPushButton("Nạp lại Preview")
        self.btn_reinit_preview.setFixedHeight(22)
        self.btn_reinit_preview.setStyleSheet(qa_btn_qss)
        self.btn_reinit_preview.clicked.connect(self.reinit_preview_requested.emit)
        self.btn_reopen_review = QPushButton("Mở Review AI")
        self.btn_reopen_review.setVisible(False)
        self.btn_reopen_review.setFixedHeight(22)
        self.btn_reopen_review.setStyleSheet(qa_btn_qss)
        self.btn_reopen_review.clicked.connect(self.reopen_review_requested.emit)
        aux_row.addWidget(self.btn_reaudit)
        aux_row.addWidget(self.btn_reinit_preview)
        aux_row.addWidget(self.btn_reopen_review)
        qdl.addLayout(aux_row)

        bl.addWidget(self._qa_drawer)

        # Giữ thuộc tính tương thích ngược
        self.lbl_count = QLabel("0 / 0 câu")
        self.lbl_count.setVisible(False)
        self.lbl_eta = QLabel("Sẵn sàng")
        self.lbl_eta.setVisible(False)
        bl.addStretch(1)

        scroll.setWidget(self.body_widget)
        self._scroll_area = scroll
        root.addWidget(scroll, 1)

        # 09) Điều khiển xử lý ghim đáy (2 nút ngang: Tạm dừng/Chạy | Mở Preview + nút dừng nhỏ)
        ctl_row = QHBoxLayout()
        ctl_row.setSpacing(6)
        self.btn_primary = QPushButton(" ▶  Bắt đầu xử lý AI")
        self.btn_primary.setFixedHeight(36)
        self.btn_primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_primary.clicked.connect(self._on_primary_clicked)

        self.btn_open_preview = QPushButton(" ↗  Mở Preview")
        self.btn_open_preview.setFixedHeight(36)
        self.btn_open_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_preview.setStyleSheet(
            "QPushButton { background-color: #15161C; border: 1.5px solid #FF1744; border-radius: 9px; "
            "color: #F5F6FA; font-size: 12px; font-weight: 700; padding: 0 10px; }"
            "QPushButton:hover { background-color: #2A111A; color: #FFFFFF; }"
        )
        self.btn_open_preview.clicked.connect(self.preview_play_requested.emit)

        self.btn_stop = QPushButton("■")
        self.btn_stop.setFixedSize(34, 36)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.setToolTip("Hủy tác vụ AI đang chạy")
        self.btn_stop.setStyleSheet(
            "QPushButton { background-color: #1B1C24; border: 1px solid #2A2B35; border-radius: 9px; color: #F5F6FA; font-size: 12px; }"
            "QPushButton:hover { border-color: #FF1744; background-color: #2A121B; }"
            "QPushButton:disabled { color: #525563; }"
        )
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_requested.emit)

        ctl_row.addWidget(self.btn_primary, 1)
        ctl_row.addWidget(self.btn_open_preview, 1)
        ctl_row.addWidget(self.btn_stop)
        root.addLayout(ctl_row)

        # 10) Nút Render video ghim sát đáy (khóa xám khi chưa sẵn sàng / còn lỗi bắt buộc; sáng đỏ khi sẵn sàng)
        self.btn_render_video = QPushButton(" 🔒  Render video")
        self.btn_render_video.setFixedHeight(38)
        self.btn_render_video.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_render_video.clicked.connect(self._on_render_clicked)
        root.addWidget(self.btn_render_video)

        self._apply_button_style()

    def _toggle_qa_drawer(self) -> None:
        vis = not self._qa_drawer.isVisible()
        self._qa_drawer.setVisible(vis)
        self.btn_toggle_qa.setText(("▾ " if vis else "▸ ") + "Chi tiết kiểm định AI & công cụ sửa nhanh")

    def _on_render_clicked(self) -> None:
        # Chế độ Manual AI Editor (§14): luôn cho phép người dùng chủ động mở hộp Xuất Video (VD: xuất Vietsub không cần TTS)
        self.render_requested.emit()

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
            for row in self._stage_rows.values():
                row.spectrum.set_anim(self._anim_elapsed_s, False)

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        if self._last_tick_mono > 0:
            dt = min(0.06, max(0.0, now - self._last_tick_mono))
            self._anim_elapsed_s += dt
        self._last_tick_mono = now

        # Nội suy tiến độ mượt giữa các giá trị thực tế (§11.5)
        if self._target_pct is not None:
            diff = self._target_pct - self._display_pct
            if abs(diff) < 0.25:
                self._display_pct = self._target_pct
            else:
                self._display_pct += diff * 0.22
            shown_pct: float | None = self._display_pct
            self.hbar.setValue(int(round(self._display_pct)))
        else:
            shown_pct = None

        st_mode = self.controller.state.mode
        self.ring.set_state(shown_pct, self._anim_elapsed_s, st_mode)
        self.hotline_banner.set_anim_state(self._anim_elapsed_s, True)
        for code, row in self._stage_rows.items():
            if self._step_states.get(code) in ("active", "running", "retrying", "preparing"):
                row.spectrum.set_anim(self._anim_elapsed_s, True)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self._sync_anim_timer()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_anim_timer()

    def _apply_button_style(self) -> None:
        if self._running:
            self.btn_primary.setText(" ▶  Tiếp tục" if self._paused else " ❚❚  Tạm dừng")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #15161C; border: 1px solid #3A3D4D; border-radius: 9px; "
                "color: #F5F6FA; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { border-color: #FF1744; background-color: #241118; }"
            )
            self.btn_stop.setEnabled(True)
        elif self._ui_state == "partial_error":
            err_n = self._audit_summary.error_count if self._audit_summary else 0
            self.btn_primary.setText(f" ↻  Chạy lại {err_n} lỗi" if err_n > 0 else " ↻  Chạy lại lỗi")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #B45309; border: 1px solid #FFB84D; border-radius: 9px; "
                "color: #FFFFFF; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { background-color: #D97706; }"
            )
            self.btn_stop.setEnabled(False)
        else:
            self.btn_primary.setText(" ▶  Chạy xử lý AI")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #FF1744; border: 1px solid #FF365F; border-radius: 9px; "
                "color: #FFFFFF; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { background-color: #FF365F; }"
            )
            self.btn_stop.setEnabled(False)

        if self._render_unlocked and not self._running:
            self.btn_render_video.setText(" 🎬  Render video")
            self.btn_render_video.setStyleSheet(
                "QPushButton { background-color: #FF1744; border: 1px solid #FF365F; border-radius: 9px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #FF365F; }"
            )
        else:
            self.btn_render_video.setText(" 🔒  Render video")
            self.btn_render_video.setStyleSheet(
                "QPushButton { background-color: #1B1C24; border: 1px solid #2A2B35; border-radius: 9px; "
                "color: #7D8090; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { border-color: #3E4152; }"
            )

    def _on_primary_clicked(self) -> None:
        if self._running:
            self._paused = not self._paused
            self.controller.state.mode = "paused" if self._paused else "running"
            self._apply_button_style()
            self._sync_anim_timer()
            self.pause_toggled.emit(self._paused)
        elif self._ui_state == "partial_error":
            self.retry_failed_requested.emit()
        else:
            self.run_requested.emit()

    def set_reopen_review_visible(self, visible: bool) -> None:
        self.btn_reopen_review.setVisible(bool(visible))

    def set_video_summary(self, info_text: str) -> None:
        raw = (info_text or "").strip()
        self.lbl_video_meta.setText(raw or "Video: Chưa có")
        if not raw or "chưa có" in raw.lower():
            self.lbl_video_name.setText("Chưa chọn video")
            self.lbl_video_stats.setText("00:00 · 0 câu")
            return
        # Tách gọn tên file và thông số cho hàng tiêu đề giống ảnh tham chiếu (S01E431.mp4 | 00:55 · 28 câu · 4 vai)
        clean = raw.replace("Video:", "").strip()
        parts = [p.strip() for p in clean.split("·") if p.strip()]
        if parts:
            self.lbl_video_name.setText(parts[0])
            self.lbl_video_stats.setText(" · ".join(parts[1:]) if len(parts) > 1 else "")

    def set_video_context(
        self,
        filename: str,
        duration_ms: int = 0,
        cue_count: int = 0,
        speaker_count: int = 0,
    ) -> None:
        """Đồng bộ trực tiếp tên video, thời lượng & số câu thực tế từ phiên đang mở (§03)."""
        name = (filename or "").strip()
        if not name:
            self.lbl_video_name.setText("Chưa chọn video")
            self.lbl_video_stats.setText("00:00 · 0 câu")
            return
        self.lbl_video_name.setText(name)
        mm, ss = divmod(max(0, int(round(max(0, int(duration_ms)) / 1000.0))), 60)
        stats_parts = [f"{mm:02d}:{ss:02d}", f"{max(0, int(cue_count))} câu"]
        if speaker_count > 0:
            stats_parts.append(f"{speaker_count} vai")
        self.lbl_video_stats.setText(" · ".join(stats_parts))

    def pause_for_api_error(
        self,
        detail: str,
        *,
        stage_code: str = "translate",
        is_quota: bool = True,
        done_count: int = 0,
        total_count: int = 0,
    ) -> None:
        """Tạm dừng an toàn khi OpenAI hết credit/lỗi API: dừng vòng quay, giữ nguyên kết quả đã đạt (§02 & §14)."""
        self._running = False
        self._paused = True
        self._render_unlocked = False
        self.controller.state.mode = "paused" if is_quota else "error"
        self.set_step_state(stage_code, "paused" if is_quota else "failed", detail=detail)
        pct = min(96.0, max(0.0, float(self._display_pct)))
        self._target_pct = pct
        self.ring.set_state(pct, self._anim_elapsed_s, "paused" if is_quota else "error")
        self.hbar.setValue(int(round(pct)))
        headline = "Tạm dừng – OpenAI API không đủ hạn mức." if is_quota else "Tạm dừng xử lý AI"
        self.lbl_mode_badge.setText("Tạm dừng" if is_quota else "Cần xử lý")
        self.lbl_stage_counter.setText(
            f"Đã xong {done_count}/{total_count} câu" if total_count > 0 else headline
        )
        self.lbl_detail.setText(detail or headline)
        self._apply_button_style()
        self._sync_anim_timer()

    def set_preview_audio_status(self, ready: bool, detail: str) -> None:
        self._preview_ready = bool(ready)
        self._preview_ready_msg = detail or ("Đã nạp" if ready else "Chưa nạp")
        col = "#28D7A3" if ready else "#FFB84D"
        ico = "✔" if ready else "⚠"
        self.lbl_preview_audio_status.setText(f"{ico} Preview giọng AI: {self._preview_ready_msg}")
        self.lbl_preview_audio_status.setStyleSheet(f"color: {col}; font-size: 10px; font-weight: 600; border: none; background: transparent;")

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

    def set_audit_summary(self, summary: CueAuditSummary) -> None:
        """Cập nhật bảng 10 chỉ số kiểm định thực tế và danh sách câu cần xử lý."""
        self._audit_summary = summary
        if summary.total <= 0:
            self.lbl_health_summary.setText("Kiểm định: Chưa có câu thoại")
            self.lbl_health_summary.setStyleSheet("color: #A0A3B1; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        else:
            col = "#FF455D" if summary.error_count > 0 else ("#FFB84D" if summary.warning_count > 0 else "#28D7A3")
            self.lbl_health_summary.setText(summary.status_line)
            self.lbl_health_summary.setStyleSheet(f"color: {col}; font-size: 10px; font-weight: 700; border: none; background: transparent;")

        def _set_m(k: str, val: str, bad: bool = False, warn: bool = False) -> None:
            lb = self._qa_metric_labels.get(k)
            if lb is None:
                return
            lb.setText(val)
            c = "#FF455D" if bad else ("#FFB84D" if warn else "#28D7A3" if k in ("tr_ok", "voiced", "s1_cov") else "#F5F6FA")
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

        active_issue_cues = len({it.cue_id for it in summary.issues if not it.ignored and it.issue_id not in self._confirmed_issue_ids})
        self.lbl_issues_title.setText(
            f"{active_issue_cues} câu cần xử lý" if active_issue_cues > 0 else "0 câu cần xử lý"
        )
        self.btn_retry_all_errors.setVisible(active_issue_cues > 0)
        if active_issue_cues > 0:
            self.btn_retry_all_errors.setText(f" ↻  Chạy lại {active_issue_cues} câu lỗi")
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
                ok_lbl = QLabel("✔ Tất cả câu thoại và giọng lồng đều đạt chuẩn.")
                ok_lbl.setWordWrap(True)
                ok_lbl.setStyleSheet("color: #28D7A3; font-size: 11px; padding: 5px 8px; background: rgba(40,215,163,0.08); border-radius: 7px; border: none;")
                self._issues_list_layout.addWidget(ok_lbl)
            return

        flt = str(self.cmb_issue_filter.currentData() or "all")
        kw = self.edt_issue_search.text().strip().lower()

        shown = 0
        for iss in summary.issues:
            if flt in ("error", "warning") and iss.severity != flt:
                continue
            if flt in ("stt", "translate", "tts", "sync") and iss.step != flt:
                continue
            if kw and kw not in (f"{iss.reason} {iss.source_text} {iss.translated_text} {iss.speaker_id} {iss.code}").lower():
                continue

            is_confirmed = iss.issue_id in self._confirmed_issue_ids
            # Thẻ gọn 1 hàng theo đúng ảnh tham chiếu: [Câu 08]  00:14  |  Thiếu ý   >
            row_card = QFrame()
            row_card.setCursor(Qt.CursorShape.PointingHandCursor)
            b_col = "#28D7A3" if is_confirmed else ("#3F1E28" if iss.severity == "error" else "#3B311E")
            row_card.setStyleSheet(
                f"QFrame {{ background-color: #1B1C24; border: 1px solid {b_col}; border-radius: 8px; }}"
                "QFrame:hover { border-color: #FF1744; background-color: #23161E; }"
            )
            rl = QHBoxLayout(row_card)
            rl.setContentsMargins(7, 5, 7, 5)
            rl.setSpacing(6)

            badge = QLabel(f"Câu {iss.index + 1:02d}")
            badge.setStyleSheet(
                "color: #F5F6FA; font-family: Consolas, monospace; font-size: 10.5px; font-weight: 700; "
                "padding: 2px 7px; background-color: #36131E; border: 1px solid rgba(255,23,68,0.4); border-radius: 6px;"
            )

            mm, ss = divmod(max(0, iss.start_ms // 1000), 60)
            ts_lbl = QLabel(f"{mm:02d}:{ss:02d}")
            ts_lbl.setStyleSheet("color: #A0A3B1; font-family: Consolas, monospace; font-size: 10.5px; border: none; background: transparent;")

            div = QLabel("|")
            div.setStyleSheet("color: #3A3D4D; border: none; background: transparent;")

            desc_lbl = QLabel(("✔ " if is_confirmed else "") + iss.short_label)
            desc_lbl.setStyleSheet(
                f"color: {'#28D7A3' if is_confirmed else '#F5F6FA'}; font-size: 11px; font-weight: 500; border: none; background: transparent;"
            )

            btn_retry_one = QPushButton("↻")
            btn_retry_one.setFixedSize(20, 20)
            btn_retry_one.setToolTip("Chạy lại riêng câu này")
            btn_retry_one.setStyleSheet(
                "QPushButton { background: transparent; border: none; color: #A0A3B1; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { color: #FF1744; }"
            )
            btn_retry_one.clicked.connect(lambda _=False, i=iss.index: self.issue_retry_requested.emit(i))

            btn_ok_one = QPushButton("✓")
            btn_ok_one.setFixedSize(20, 20)
            btn_ok_one.setToolTip("Xác nhận đã kiểm tra câu này")
            btn_ok_one.setStyleSheet(
                "QPushButton { background: transparent; border: none; color: #28D7A3; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { color: #FFFFFF; }"
            )
            btn_ok_one.clicked.connect(lambda _=False, iid=iss.issue_id: self._toggle_confirm_issue(iid))

            chev = QLabel("›")
            chev.setStyleSheet("color: #A0A3B1; font-size: 15px; font-weight: 700; border: none; background: transparent;")

            rl.addWidget(badge)
            rl.addWidget(ts_lbl)
            rl.addWidget(div)
            rl.addWidget(desc_lbl, 1)
            rl.addWidget(btn_retry_one)
            rl.addWidget(btn_ok_one)
            rl.addWidget(chev)

            row_card.setToolTip(f"{iss.reason}\nHướng xử lý: {iss.fix_hint}\nNhấn để nhảy Preview tới đúng câu & chỉnh sửa ngay.")
            row_card.mousePressEvent = (  # type: ignore[method-assign]
                lambda _ev, i=iss.index, ms=iss.start_ms: (
                    self.issue_goto_requested.emit(i, ms),
                    self.issue_edit_requested.emit(i),
                )
            )

            self._issues_list_layout.addWidget(row_card)
            shown += 1
            if shown >= 30:
                more = QLabel(f"... và {len(summary.issues) - shown} câu khác (dùng ô lọc trong Chi tiết kiểm định).")
                more.setStyleSheet("color: #A0A3B1; font-size: 10px; border: none; background: transparent;")
                self._issues_list_layout.addWidget(more)
                break

    def _toggle_confirm_issue(self, issue_id: str) -> None:
        if issue_id in self._confirmed_issue_ids:
            self._confirmed_issue_ids.remove(issue_id)
        else:
            self._confirmed_issue_ids.add(issue_id)
        if self._audit_summary is not None:
            self.set_audit_summary(self._audit_summary)

    def _toggle_ignore_issue(self, issue_id: str) -> None:
        if issue_id in self._ignored_issue_ids:
            self._ignored_issue_ids.remove(issue_id)
        else:
            self._ignored_issue_ids.add(issue_id)
        self.reaudit_requested.emit()

    # ------------------------------------------------------------------
    # API 7 CÔNG ĐOẠN & TƯƠNG THÍCH NGƯỢC TOÀN BỘ CALLER CŨ
    # ------------------------------------------------------------------
    def bind_session(self, video_id: str, generation: int) -> None:
        self.controller.bind(video_id, generation)
        self._anim_elapsed_s = 0.0
        self._display_pct = 0.0
        self._target_pct = 0.0
        self._confirmed_issue_ids.clear()
        self._sync_anim_timer()

    def set_stage_status(self, stage_idx: int, status: str, percent: int, detail: str = "") -> None:
        """Cập nhật trực tiếp 1 trong 7 công đoạn theo thời gian thực từ worker nền.
        TUYỆT ĐỐI không tự gán tích xanh 'done' cho các công đoạn trước đó khi chưa được xác thực đầu ra (§04 & §13)!"""
        if 0 <= stage_idx < len(SEVEN_STAGES):
            code = SEVEN_STAGES[stage_idx][0]
            self.set_step_state(code, status, detail=detail)
            # Không hiển thị 100% toàn bộ video trước khi Công đoạn 07 Render hoàn thành (§11.3)
            shown_pct = min(96, int(percent)) if stage_idx < 6 else min(100, int(percent))
            self._target_pct = float(shown_pct)
            if status in ("paused", "failed", "error", "cancelled"):
                self._running = False
                self._paused = status == "paused"
                self.controller.state.mode = "paused" if status == "paused" else "error"
                self.ring.set_state(float(shown_pct), self._anim_elapsed_s, self.controller.state.mode)
                self._apply_button_style()
                self._sync_anim_timer()
            elif not self._running and status in ("running", "active", "retrying", "preparing"):
                self._running = True
                self._paused = False
                self.controller.state.mode = "retrying" if status == "retrying" else "running"
                self._apply_button_style()
                self._sync_anim_timer()
            if detail:
                self.lbl_detail.setText(detail)
                self.lbl_stage_counter.setText(detail[:46])

    def apply_progress_event(self, event: dict[str, Any]) -> bool:
        if not self.controller.update(event):
            return False
        st = self.controller.state
        idx = min(st.stage, len(SEVEN_STAGES) - 1)
        stage_name = SEVEN_STAGES[idx][2]
        self._running = st.mode in ("running", "paused", "retrying", "preparing")
        self._paused = st.mode == "paused"

        for i, (k, _, _, _) in enumerate(SEVEN_STAGES):
            if st.mode == "complete":
                self.set_step_state(k, "done")
            elif st.mode == "review":
                self.set_step_state(k, "done" if i < 6 else "pending")
            elif i < idx:
                self.set_step_state(k, "done")
            elif i == idx:
                self.set_step_state(k, "failed" if st.mode == "error" else ("retrying" if st.mode == "retrying" else "running"))
            else:
                self.set_step_state(k, "pending")

        pct = st.percent
        if pct is not None and idx < 6 and st.mode != "complete":
            pct = min(96, pct)
        self._target_pct = None if pct is None else float(pct)
        self._display_pct = 0.0 if pct is None else float(pct)
        self.ring.set_state(pct, self._anim_elapsed_s, st.mode)
        self.hbar.setValue(0 if pct is None else pct)
        self.lbl_stage_counter.setText(f"{stage_name} · {st.done} / {st.total} {st.unit}")
        self.lbl_count.setText(f"{st.done} / {st.total} {st.unit}")
        if st.detail:
            self.lbl_detail.setText(st.detail)
        self._apply_button_style()
        self._sync_anim_timer()
        return True

    def start_pipeline(self, total_cues: int = 0) -> None:
        self._running = True
        self._paused = False
        self._render_unlocked = False
        self._started_at = time.monotonic()
        self._target_pct = None if total_cues <= 0 else 2.0
        self._display_pct = 0.0
        self.controller.state.mode = "running"
        for code, _, _, _ in SEVEN_STAGES:
            self._stage_rows[code]._logs.clear()
            self.set_step_state(code, "pending")
        self.set_step_state("read_video", "running", detail="Đang đọc video...")
        self.ring.set_state(None if total_cues <= 0 else 2.0, self._anim_elapsed_s, "running")
        self.hbar.setValue(2)
        self.lbl_stage_counter.setText("01 · Đang đọc video...")
        self.lbl_mode_badge.setText("Đang xử lý")
        self.lbl_detail.setText("Đang chạy quy trình AI 7 công đoạn...")
        self._apply_button_style()
        self._sync_anim_timer()

    def set_step_state(self, step_key: str, state: str, _sub_ratio: float = 0.0, detail: str = "") -> None:
        key = _LEGACY_STEP_ALIAS.get(step_key, step_key)
        if key not in self._stage_rows:
            return
        self._step_states[key] = state
        self._stage_rows[key].set_state(state, detail=detail)

    def update_live_progress(
        self,
        *,
        step_key: str,
        percent: float,
        done_items: int = 0,
        total_items: int = 0,
        detail: str = "",
    ) -> None:
        key = _LEGACY_STEP_ALIAS.get(step_key, step_key)
        order = [c for c, _, _, _ in SEVEN_STAGES]
        stage_name = "Xử lý AI"
        idx = 0
        if key in order:
            idx = order.index(key)
            stage_name = SEVEN_STAGES[idx][2]
            for i, k in enumerate(order):
                if i < idx:
                    self.set_step_state(k, "done")
                elif i == idx:
                    self.set_step_state(k, "running", detail=detail)
                else:
                    self.set_step_state(k, "pending")

        pct = max(0.0, min(100.0, float(percent)))
        if idx < 6:
            pct = min(96.0, pct)
        if not self._running and pct < 100.0:
            self._running = True
            self._started_at = self._started_at or time.monotonic()
            self.controller.state.mode = "running"
            self._apply_button_style()
            self._sync_anim_timer()

        self._target_pct = pct
        self.controller.state.done = done_items
        self.controller.state.total = total_items
        self.ring.set_state(pct if total_items > 0 or pct > 0 else None, self._anim_elapsed_s, "paused" if self._paused else "running")
        self.hbar.setValue(int(round(pct)))
        if total_items > 0:
            if key == "translate":
                self.lbl_stage_counter.setText(f"Đã dịch {done_items} / {total_items} câu")
            elif key == "review_translation":
                self.lbl_stage_counter.setText(f"Đã kiểm duyệt {done_items} / {total_items} câu")
            elif key == "dubbing":
                self.lbl_stage_counter.setText(f"Đã tạo giọng {done_items} / {total_items} câu")
            else:
                self.lbl_stage_counter.setText(f"{stage_name} · {done_items} / {total_items} câu")
        else:
            self.lbl_stage_counter.setText(f"{stage_name} · {int(round(pct))}%")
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
        """Sau Công đoạn 06: hiển thị đúng tỷ lệ câu đạt (KHÔNG báo giả 100% hoàn tất video khi chưa Render!)."""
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

        for c in ("read_video", "extract_sub"):
            self.set_step_state(c, "done")

        if mandatory_errs > 0:
            self._ui_state = "partial_error"
            self._render_unlocked = False
            self.controller.state.mode = "needs_check"
            self.set_step_state("translate", "needs_check" if (miss_tr + zh_left) > 0 else "done")
            self.set_step_state("review_translation", "needs_check" if (miss_tr + zh_left) > 0 else "done")
            self.set_step_state("dubbing", "done")
            self.set_step_state("retry_errors", "needs_check", detail=f"Còn {mandatory_errs} câu cần xử lý thủ công.")
            self.set_step_state("render", "pending")
            pct = round((ok_cnt / max(1, tot)) * 100.0, 1) if tot > 0 else 0.0
            self._target_pct = pct
            self._display_pct = pct
            self.ring.set_state(pct, self._anim_elapsed_s, "needs_check")
            self.hbar.setValue(int(round(pct)))
            self.lbl_stage_counter.setText(f"{ok_cnt} / {tot} câu đạt")
            self.lbl_mode_badge.setText(f"{mandatory_errs} lỗi")
            self.lbl_detail.setText("Còn lỗi bắt buộc — hãy sửa trực tiếp hoặc bấm [Chạy lại] trước khi Render.")
        else:
            self._ui_state = "review"
            self._render_unlocked = bool(preview_ready)
            self.controller.state.mode = "review"
            for c in ("translate", "review_translation", "dubbing"):
                self.set_step_state(c, "done")
            warn_n = audit_summary.warning_count if audit_summary is not None else 0
            self.set_step_state("retry_errors", "done_warning" if warn_n > 0 else "done")
            self.set_step_state("render", "pending")
            # Trước Render: hiển thị đúng tỷ lệ chuẩn bị / độ phủ (tối đa 96% đến khi Render xong, hoặc tỷ lệ đạt thực tế)
            prep_pct = min(96.0, round((ok_cnt / max(1, tot)) * 100.0, 1)) if tot > 0 else 95.0
            self._target_pct = prep_pct
            self._display_pct = prep_pct
            self.ring.set_state(prep_pct, self._anim_elapsed_s, "review")
            self.hbar.setValue(int(round(prep_pct)))
            self.lbl_stage_counter.setText(f"{ok_cnt} / {tot} câu đạt · Sẵn sàng Render" if tot > 0 else "Sẵn sàng mở Preview")
            self.lbl_mode_badge.setText("Sẵn sàng Preview")
            self.lbl_detail.setText("Đã bàn giao đầy đủ về Preview chính. Chỉnh sửa tùy ý rồi bấm [Render video].")
        self._apply_button_style()
        self._sync_anim_timer()

    def finish_pipeline(self, ok: bool = True, detail: str = "") -> None:
        self._running = False
        self._paused = False
        self._ui_state = "complete" if ok else "idle"
        self.controller.state.mode = "complete" if ok else "error"
        if ok:
            self._render_unlocked = True
            for code, _, _, _ in SEVEN_STAGES:
                self.set_step_state(code, "done")
            self._target_pct = 100.0
            self._display_pct = 100.0
            self.ring.set_state(100.0, self._anim_elapsed_s, "complete")
            self.hbar.setValue(100)
            self.lbl_stage_counter.setText("Hoàn tất Render 100%")
            self.lbl_mode_badge.setText("Hoàn tất")
            self.lbl_detail.setText(detail or "Đã hoàn thành Render video.")
        else:
            self._render_unlocked = False
            self.ring.set_state(self._display_pct, self._anim_elapsed_s, "error")
            self.lbl_mode_badge.setText("Đã dừng")
            self.lbl_detail.setText(detail or "Quy trình AI đã dừng.")
        self._apply_button_style()
        self._sync_anim_timer()
