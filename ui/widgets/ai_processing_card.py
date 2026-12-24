from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon


class _CrimsonWaveRingWidget(QWidget):
    """Vòng tròn tiến độ % đỏ thẫm kèm nền sóng chấm kỹ thuật số chuyển động mượt (60ms timer chỉ chạy khi đang xử lý)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(148)
        self._percent: float = 0.0
        self._phase: float = 0.0
        self._active: bool = False
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)

    def set_progress(self, percent: float, active: bool) -> None:
        self._percent = max(0.0, min(100.0, float(percent)))
        self._active = bool(active)
        if self._active and not self._timer.isActive():
            self._timer.start()
        elif not self._active and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.14) % (math.tau * 10)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0

        # 1) Ánh sáng nền đỏ dịu tỏa từ trung tâm
        rad = QRadialGradient(cx, cy, max(w, h) * 0.52)
        rad.setColorAt(0.0, QColor(225, 29, 72, 46 if self._active else 22))
        rad.setColorAt(0.55, QColor(159, 18, 57, 18 if self._active else 8))
        rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, rad)

        # 2) Lưới sóng đỏ kỹ thuật số 3 lớp chạy ngang qua sau vòng tròn
        for layer, (amp, freq, alpha) in enumerate(((16.0, 0.036, 95), (11.0, 0.052, 65), (7.0, 0.070, 45))):
            path = QPainterPath()
            first = True
            for x in range(4, w - 4, 4):
                nx = (x - cx) / max(1.0, cx)
                env = max(0.15, 1.0 - 0.55 * (nx * nx))
                y = cy + math.sin(x * freq + self._phase + layer * 1.1) * amp * env
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
            pen = QPen(QColor(244, 63, 94, alpha if self._active else alpha // 2), 1.4)
            p.setPen(pen)
            p.drawPath(path)

            # Chấm hạt sáng nhỏ dọc theo sóng
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(251, 113, 133, alpha if self._active else alpha // 2))
            for x in range(8, w - 8, 12):
                nx = (x - cx) / max(1.0, cx)
                env = max(0.15, 1.0 - 0.55 * (nx * nx))
                y = cy + math.sin(x * freq + self._phase + layer * 1.1) * amp * env
                p.drawEllipse(QPointF(x, y), 1.1, 1.1)

        # 3) Vòng tròn trung tâm đen mịn + rãnh nền
        radius = min(w, h) * 0.37
        ring_rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(14, 11, 15, 232))
        p.drawEllipse(ring_rect)

        # Rãnh vòng ngoài
        p.setPen(QPen(QColor(52, 44, 54, 190), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(ring_rect)

        # Cung tiến độ đỏ rực phát sáng
        if self._percent > 0.0:
            span = -int(round((self._percent / 100.0) * 360.0 * 16.0))
            # Lớp glow ngoài
            p.setPen(QPen(QColor(225, 29, 72, 90), 12.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring_rect, 90 * 16, span)
            # Cung chính
            grad = QConicalGradient(cx, cy, 90)
            grad.setColorAt(0.0, QColor("#FB7185"))
            grad.setColorAt(0.5, QColor("#E11D48"))
            grad.setColorAt(1.0, QColor("#9F1239"))
            p.setPen(QPen(grad, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring_rect, 90 * 16, span)

        # Vạch chia nhỏ bên trong vòng tròn
        p.setPen(QPen(QColor(244, 63, 94, 70), 1.2))
        inner_r1 = radius - 10.0
        inner_r2 = radius - 6.0
        for deg in range(0, 360, 10):
            rad_a = math.radians(deg)
            p.drawLine(
                QPointF(cx + math.cos(rad_a) * inner_r1, cy + math.sin(rad_a) * inner_r1),
                QPointF(cx + math.cos(rad_a) * inner_r2, cy + math.sin(rad_a) * inner_r2),
            )

        # 4) Số phần trăm trắng sắc nét ở chính giữa
        p.setPen(QColor("#FAFAFA"))
        font = QFont("Segoe UI", 22, QFont.Weight.Bold)
        p.setFont(font)
        p.drawText(ring_rect, Qt.AlignmentFlag.AlignCenter, f"{int(round(self._percent))}%")
        p.end()


class _MiniSegmentedMeter(QWidget):
    """Thanh vạch sáng đỏ dạng equalizer bên cạnh bước đang xử lý."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(62, 12)
        self._ratio: float = 0.0
        self._active: bool = False

    def set_level(self, ratio: float, active: bool) -> None:
        self._ratio = max(0.0, min(1.0, float(ratio)))
        self._active = bool(active)
        self.setVisible(self._active)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        if not self._active:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bars = 10
        filled = max(1, int(round(self._ratio * bars)))
        bw = 4.0
        gap = 2.0
        for i in range(bars):
            x = i * (bw + gap)
            color = QColor("#F43F5E") if i < filled else QColor("#2D2630")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, 1.0, bw, 10.0), 1.5, 1.5)
        p.end()


class _StepDot(QWidget):
    """Chấm trạng thái bước: pending (xám rỗng), active (vòng đỏ phát sáng), done (xanh lá tick)."""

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
            p.setBrush(QColor("#10B981"))
            p.drawEllipse(QPointF(cx, cy), 7.5, 7.5)
            p.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx - 3.2, cy + 0.2), QPointF(cx - 0.8, cy + 2.8))
            p.drawLine(QPointF(cx - 0.8, cy + 2.8), QPointF(cx + 3.6, cy - 2.6))
        elif self._state == "active":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(225, 29, 72, 70))
            p.drawEllipse(QPointF(cx, cy), 8.5, 8.5)
            p.setPen(QPen(QColor("#F43F5E"), 2.0))
            p.setBrush(QColor("#1A0D12"))
            p.drawEllipse(QPointF(cx, cy), 6.2, 6.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FB7185"))
            p.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
        else:
            p.setPen(QPen(QColor("#52525B"), 1.6))
            p.setBrush(QColor("#141418"))
            p.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
        p.end()


class AIProcessingCard(QFrame):
    """Thẻ 'Xử lý AI' nổi bên phải vùng Preview — bám sát thiết kế tham chiếu DM Tool.

    - Hiển thị tiến độ thật 4 bước: 1) Tách phụ đề  2) Dịch  3) Lồng tiếng  4) Render.
    - Nối trực tiếp tới luồng xử lý thật (không dữ liệu giả):
      * run_requested: phát khi người dùng bấm Chạy xử lý AI
      * pause_toggled(bool): tạm dừng / tiếp tục TaskControl thật
      * stop_requested: hủy tác vụ đang chạy
      * collapse_toggled(bool): thu gọn / mở rộng thẻ
    """

    run_requested = Signal()
    pause_toggled = Signal(bool)
    stop_requested = Signal()
    collapse_toggled = Signal(bool)

    STEPS: tuple[tuple[str, str, str], ...] = (
        ("stt", "Tách phụ đề", "subtitles"),
        ("translate", "Dịch", "languages"),
        ("tts", "Lồng tiếng", "mic"),
        ("render", "Render", "film"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_AIProcessingCard")
        self.setFixedWidth(262)
        self._running = False
        self._paused = False
        self._collapsed = False
        self._started_at: float = 0.0
        self._step_states: dict[str, str] = {k: "pending" for k, _, _ in self.STEPS}

        self.setStyleSheet(
            "QFrame#DM_AIProcessingCard {"
            "  background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #170E13, stop:0.45 #110E13, stop:1 #0F0D12);"
            "  border: 1px solid rgba(225, 29, 72, 0.48);"
            "  border-radius: 14px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ic_lbl = QLabel()
        ic_lbl.setPixmap(make_svg_icon("activity", "#F43F5E", 16).pixmap(16, 16))
        self.lbl_title = QLabel("Xử lý AI")
        self.lbl_title.setStyleSheet("color: #FAFAFA; font-size: 14px; font-weight: 700; background: transparent;")
        self.btn_collapse = QPushButton("⌄")
        self.btn_collapse.setFixedSize(24, 24)
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.setToolTip("Thu gọn / mở rộng thẻ Xử lý AI")
        self.btn_collapse.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #A1A1AA; font-size: 16px; font-weight: 700; }"
            "QPushButton:hover { color: #FAFAFA; }"
        )
        self.btn_collapse.clicked.connect(self._toggle_collapse)
        hdr.addWidget(ic_lbl)
        hdr.addWidget(self.lbl_title)
        hdr.addStretch()
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # Body (có thể thu gọn)
        self.body_widget = QWidget()
        self.body_widget.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(self.body_widget)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)

        self.ring = _CrimsonWaveRingWidget()
        bl.addWidget(self.ring)

        # 4-Step Vertical Stepper
        self._step_dots: dict[str, _StepDot] = {}
        self._step_labels: dict[str, QLabel] = {}
        self._step_meters: dict[str, _MiniSegmentedMeter] = {}

        step_box = QVBoxLayout()
        step_box.setSpacing(8)
        for key, label, icon_name in self.STEPS:
            row = QHBoxLayout()
            row.setContentsMargins(2, 0, 2, 0)
            row.setSpacing(8)
            dot = _StepDot()
            ic = QLabel()
            ic.setPixmap(make_svg_icon(icon_name, "#A1A1AA", 14).pixmap(14, 14))
            lbl = QLabel(label)
            lbl.setStyleSheet("color: #A1A1AA; font-size: 12.5px; font-weight: 500; background: transparent;")
            meter = _MiniSegmentedMeter()
            meter.setVisible(False)
            row.addWidget(dot)
            row.addWidget(ic)
            row.addWidget(lbl, 1)
            row.addWidget(meter)
            step_box.addLayout(row)
            self._step_dots[key] = dot
            self._step_labels[key] = lbl
            self._step_meters[key] = meter
        bl.addLayout(step_box)

        # Divider
        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background-color: rgba(255,255,255,0.08);")
        bl.addWidget(sep)

        # Stats row: "26 / 35 câu | Còn 00:18"
        stats_row = QHBoxLayout()
        stats_row.setSpacing(6)
        self.lbl_count = QLabel("0 / 0 câu")
        self.lbl_count.setStyleSheet("color: #D4D4D8; font-size: 11.5px; font-weight: 600; background: transparent;")
        vdiv = QLabel("|")
        vdiv.setStyleSheet("color: #3F3F46; background: transparent;")
        self.lbl_eta = QLabel("Sẵn sàng")
        self.lbl_eta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_eta.setStyleSheet("color: #A1A1AA; font-size: 11.5px; background: transparent;")
        stats_row.addWidget(self.lbl_count)
        stats_row.addWidget(vdiv)
        stats_row.addWidget(self.lbl_eta, 1)
        bl.addLayout(stats_row)

        # Status detail line (1 dòng gọn)
        self.lbl_detail = QLabel("Chọn video để bắt đầu quy trình AI 4 bước.")
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setStyleSheet("color: #71717A; font-size: 10.5px; background: transparent;")
        bl.addWidget(self.lbl_detail)

        # Action buttons row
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
            "QPushButton { background-color: #1A1418; border: 1px solid #3F2A32; border-radius: 8px; "
            "color: #E4E4E7; font-size: 13px; }"
            "QPushButton:hover { border-color: #E11D48; color: #FFFFFF; background-color: #2A1219; }"
            "QPushButton:disabled { color: #52525B; border-color: #27272A; }"
        )
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_requested.emit)

        btn_row.addWidget(self.btn_primary, 1)
        btn_row.addWidget(self.btn_stop)
        bl.addLayout(btn_row)

        root.addWidget(self.body_widget)
        self._apply_button_style()

    def _apply_button_style(self) -> None:
        if self._running:
            label = " ▶  Tiếp tục" if self._paused else " ❚❚  Tạm dừng"
            self.btn_primary.setText(label)
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #1F1217; border: 1px solid #E11D48; border-radius: 8px; "
                "color: #FAFAFA; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #2E151E; border-color: #F43F5E; }"
            )
            self.btn_stop.setEnabled(True)
        else:
            self.btn_primary.setText(" ▶  Chạy xử lý AI")
            self.btn_primary.setStyleSheet(
                "QPushButton { background-color: #E11D48; border: 1px solid #F43F5E; border-radius: 8px; "
                "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
                "QPushButton:hover { background-color: #F43F5E; }"
            )
            self.btn_stop.setEnabled(False)

    def _on_primary_clicked(self) -> None:
        if not self._running:
            self.run_requested.emit()
        else:
            self._paused = not self._paused
            self._apply_button_style()
            self.pause_toggled.emit(self._paused)

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.body_widget.setVisible(not self._collapsed)
        self.btn_collapse.setText("⌃" if self._collapsed else "⌄")
        self.collapse_toggled.emit(self._collapsed)

    # ------------------------------------------------------------------
    # PUBLIC LIVE STATE API (gắn trực tiếp với pipeline thật)
    # ------------------------------------------------------------------
    def start_pipeline(self, total_cues: int = 0) -> None:
        self._running = True
        self._paused = False
        self._started_at = time.monotonic()
        for k in self._step_states:
            self._step_states[k] = "pending"
        self.set_step_state("stt", "active", 0.05)
        self.ring.set_progress(2.0, True)
        self.lbl_count.setText(f"0 / {max(0, int(total_cues))} câu")
        self.lbl_eta.setText("Đang tính...")
        self.lbl_detail.setText("Đang khởi chạy quy trình AI...")
        self._apply_button_style()

    def set_step_state(self, step_key: str, state: str, sub_ratio: float = 0.0) -> None:
        if step_key not in self._step_dots:
            return
        self._step_states[step_key] = state
        self._step_dots[step_key].set_state(state)
        lbl = self._step_labels[step_key]
        if state == "done":
            lbl.setStyleSheet("color: #E4E4E7; font-size: 12.5px; font-weight: 600; background: transparent;")
        elif state == "active":
            lbl.setStyleSheet("color: #FFFFFF; font-size: 12.5px; font-weight: 700; background: transparent;")
        else:
            lbl.setStyleSheet("color: #71717A; font-size: 12.5px; font-weight: 500; background: transparent;")
        self._step_meters[step_key].set_level(sub_ratio, state == "active")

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
        if step_key in order:
            idx = order.index(step_key)
            for i, k in enumerate(order):
                if i < idx:
                    self.set_step_state(k, "done", 1.0)
                elif i == idx:
                    sub = (done_items / total_items) if total_items > 0 else max(0.15, (percent % 25.0) / 25.0)
                    self.set_step_state(k, "active", sub)
                else:
                    self.set_step_state(k, "pending", 0.0)

        pct = max(0.0, min(100.0, float(percent)))
        if not self._running and pct < 100.0:
            self._running = True
            self._started_at = self._started_at or time.monotonic()
            self._apply_button_style()

        self.ring.set_progress(pct, self._running and not self._paused)
        if total_items > 0:
            self.lbl_count.setText(f"{done_items} / {total_items} câu")
        if self._started_at > 0 and pct > 2.0 and pct < 100.0:
            elapsed = max(0.1, time.monotonic() - self._started_at)
            rem = int(round(elapsed * (100.0 - pct) / pct))
            mm, ss = divmod(max(0, rem), 60)
            self.lbl_eta.setText(f"Còn {mm:02d}:{ss:02d}")
        if detail:
            self.lbl_detail.setText(detail)

    def finish_pipeline(self, ok: bool = True, detail: str = "") -> None:
        self._running = False
        self._paused = False
        if ok:
            for k, _, _ in self.STEPS:
                self.set_step_state(k, "done", 1.0)
            self.ring.set_progress(100.0, False)
            self.lbl_eta.setText("Hoàn tất")
            self.lbl_detail.setText(detail or "Đã hoàn thành xử lý AI.")
        else:
            self.ring.set_progress(self.ring._percent, False)
            self.lbl_eta.setText("Đã dừng")
            self.lbl_detail.setText(detail or "Quy trình AI đã dừng.")
        self._apply_button_style()

    def mark_ready_for_editing(self, total_cues: int = 0) -> None:
        """Hoàn tất 3 bước AI (Tách phụ đề -> Dịch -> Lồng tiếng), giữ bước Render ở trạng thái chờ duyệt Xuất video."""
        self._running = False
        self._paused = False
        for k in ("stt", "translate", "tts"):
            self.set_step_state(k, "done", 1.0)
        self.set_step_state("render", "pending", 0.0)
        self.ring.set_progress(100.0, False)
        if total_cues > 0:
            self.lbl_count.setText(f"{total_cues} / {total_cues} câu")
        self.lbl_eta.setText("Sẵn sàng chỉnh sửa")
        self.lbl_detail.setText("Đã bàn giao lời thoại & giọng AI về Preview. Chỉnh sửa xong bấm 'Xuất video' để Render.")
        self._apply_button_style()
