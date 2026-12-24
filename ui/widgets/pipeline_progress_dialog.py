from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.branding import get_app_icon, render_brand_logo_pixmap
from core.processing_center import (
    JOB_TYPE_PROFILES,
    STATUS_LABELS_VI,
    ProcessingController,
    ProcessingJobState,
    StageSpec,
    format_mmss,
)
from ui.icons import make_svg_icon

# Bảng màu chuẩn theo thiết kế tham chiếu Universal Processing Center
_BG = "#0D0B14"
_PANEL = "#15131F"
_PANEL_ACTIVE = "#302044"
_BORDER = "#403550"
_PURPLE = "#9554F5"
_PINK = "#F34BC4"
_SUCCESS = "#36E6A1"
_WARN = "#FFB547"
_ERR = "#FF626E"
_TXT_PRI = "#FFFFFF"
_TXT_SEC = "#B5AFC6"

_DIALOG_QSS = f"""
QDialog#UniversalProcessingDialog {{
    background-color: {_BG};
    color: {_TXT_PRI};
    font-family: 'Be Vietnam Pro', 'Inter', 'Segoe UI', sans-serif;
}}
QFrame#ProcOuterShell {{
    background-color: {_BG};
    border: 1px solid {_BORDER};
    border-radius: 18px;
}}
QFrame#ProcPanel {{
    background-color: {_PANEL};
    border: 1px solid {_BORDER};
    border-radius: 14px;
}}
QPushButton#ProcHeaderBtn {{
    background-color: #1A1626;
    color: {_TXT_PRI};
    border: 1px solid {_BORDER};
    border-radius: 8px;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#ProcHeaderBtn:hover {{
    background-color: #2A223D;
    border-color: {_PURPLE};
}}
QPushButton#ProcCancelBtn {{
    background-color: rgba(255, 98, 110, 0.14);
    color: #FF8A93;
    border: 1px solid rgba(255, 98, 110, 0.65);
    border-radius: 10px;
    padding: 0 18px;
    font-size: 13px;
    font-weight: 700;
    min-height: 38px;
}}
QPushButton#ProcCancelBtn:hover {{
    background-color: rgba(255, 98, 110, 0.28);
    color: #FFFFFF;
}}
QPushButton#ProcPrimaryBtn {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #7C3AED, stop:1 {_PURPLE});
    color: #FFFFFF;
    border: 1px solid rgba(180, 130, 255, 0.45);
    border-radius: 10px;
    padding: 0 22px;
    font-size: 13px;
    font-weight: 700;
    min-height: 38px;
}}
QPushButton#ProcPrimaryBtn:hover {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8B5CF6, stop:1 #A855F7);
}}
QPushButton#ProcGhostBtn {{
    background-color: #1A1626;
    color: {_TXT_PRI};
    border: 1px solid {_BORDER};
    border-radius: 9px;
    padding: 0 14px;
    font-size: 12.5px;
    font-weight: 600;
    min-height: 34px;
}}
QPushButton#ProcGhostBtn:hover {{
    background-color: #28213A;
    border-color: {_PURPLE};
}}
QLineEdit {{
    background-color: #100D1A;
    color: #FFFFFF;
    border: 1px solid {_BORDER};
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 12px;
}}
QPlainTextEdit {{
    background-color: #100D1A;
    color: #E2DDF0;
    border: 1px solid #2C243D;
    border-radius: 10px;
    font-family: 'Consolas', monospace;
    font-size: 11.5px;
    padding: 8px;
}}
"""


def _open_folder(path_str: str) -> None:
    if not path_str:
        return
    p = Path(path_str)
    target = p if p.is_dir() else p.parent
    if not target.exists():
        return
    try:
        if sys.platform == "win32":
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception:
        pass


# ==============================================================================
# 01. VERTICAL STEPPER (CỘT TRÁI — ĐƯỜNG NỐI DỌC + TRẠNG THÁI 5 MÀU)
# ==============================================================================
class _VerticalStepperWidget(QWidget):
    """Vẽ danh sách công đoạn dọc với đường nối màu xanh/xám và thẻ active tím phát sáng."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stages: tuple[StageSpec, ...] = JOB_TYPE_PROFILES["video_dubbing"].stages
        self._states: list[str] = ["pending"] * len(self._stages)
        self._active_pct: int = 0
        self.setMinimumHeight(260)

    def update_steps(self, stages: tuple[StageSpec, ...], states: list[str], active_pct: int) -> None:
        self._stages = stages
        self._states = list(states) + ["pending"] * max(0, len(stages) - len(states))
        self._active_pct = max(0, min(100, int(active_pct)))
        self.setMinimumHeight(max(240, len(stages) * 56 + 12))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = self.width()
        row_h = 54
        cx = 22.0

        # 1. Đường kết nối dọc giữa các vòng tròn
        for i in range(len(self._stages) - 1):
            y1 = i * row_h + 28.0
            y2 = (i + 1) * row_h + 28.0
            st = self._states[i]
            line_col = QColor(_SUCCESS) if st in ("done", "skipped") else (QColor(_PURPLE) if st == "running" else QColor("#352C47"))
            p.setPen(QPen(line_col, 2.0))
            p.drawLine(QPointF(cx, y1 + 10.0), QPointF(cx, y2 - 10.0))

        # 2. Từng bước
        for i, spec in enumerate(self._stages):
            st = self._states[i]
            cy = i * row_h + 28.0
            row_rect = QRectF(2.0, i * row_h + 6.0, w - 4.0, 44.0)

            if st == "running":
                grad = QLinearGradient(row_rect.left(), 0, row_rect.right(), 0)
                grad.setColorAt(0.0, QColor("#35234D"))
                grad.setColorAt(1.0, QColor("#251938"))
                p.setBrush(grad)
                p.setPen(QPen(QColor(_PURPLE), 1.3))
                p.drawRoundedRect(row_rect, 11.0, 11.0)
            elif st == "failed":
                p.setBrush(QColor(255, 98, 110, 28))
                p.setPen(QPen(QColor(_ERR), 1.2))
                p.drawRoundedRect(row_rect, 11.0, 11.0)
            elif st == "paused":
                p.setBrush(QColor(255, 181, 71, 24))
                p.setPen(QPen(QColor(_WARN), 1.1))
                p.drawRoundedRect(row_rect, 11.0, 11.0)

            # Vòng tròn trạng thái
            if st in ("done", "skipped"):
                p.setBrush(QColor(54, 230, 161, 28))
                p.setPen(QPen(QColor(_SUCCESS), 2.0))
                p.drawEllipse(QPointF(cx, cy), 9.5, 9.5)
                # Dấu tích
                p.setPen(QPen(QColor(_SUCCESS), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(cx - 4.0, cy), QPointF(cx - 1.0, cy + 3.2))
                p.drawLine(QPointF(cx - 1.0, cy + 3.2), QPointF(cx + 4.5, cy - 3.2))
            elif st == "running":
                p.setBrush(QColor(149, 84, 245, 55))
                p.setPen(QPen(QColor(_PURPLE), 2.2))
                p.drawEllipse(QPointF(cx, cy), 10.5, 10.5)
                p.setBrush(QColor("#FFFFFF"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(cx, cy), 3.8, 3.8)
            elif st == "paused":
                p.setBrush(QColor(255, 181, 71, 45))
                p.setPen(QPen(QColor(_WARN), 2.0))
                p.drawEllipse(QPointF(cx, cy), 9.5, 9.5)
            elif st == "failed":
                p.setBrush(QColor(255, 98, 110, 45))
                p.setPen(QPen(QColor(_ERR), 2.0))
                p.drawEllipse(QPointF(cx, cy), 9.5, 9.5)
            else:
                p.setBrush(QColor("#15131F"))
                p.setPen(QPen(QColor("#554B6B"), 1.6))
                p.drawEllipse(QPointF(cx, cy), 9.0, 9.0)

            # Số thứ tự + Icon SVG + Tên công đoạn
            txt_col = QColor("#FFFFFF") if st in ("done", "running", "skipped") else (QColor(_WARN) if st == "paused" else (QColor(_ERR) if st == "failed" else QColor("#8D85A3")))
            p.setPen(txt_col)
            p.setFont(QFont("Segoe UI", 10.5, QFont.Weight.Bold if st == "running" else QFont.Weight.DemiBold))
            p.drawText(QRectF(40, cy - 11, 20, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{i + 1}.")

            ico_pm = make_svg_icon(spec.icon, txt_col.name(), 15).pixmap(QSize(15, 15))
            p.drawPixmap(60, int(cy - 7.5), ico_pm)

            label_w = w - 134 if st == "running" else w - 92
            p.drawText(QRectF(82, cy - 11, max(60, label_w), 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, spec.label)

            if st == "running":
                p.setPen(QColor("#D8C2FF"))
                p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                p.drawText(QRectF(w - 50, cy - 11, 40, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{self._active_pct}%")

        p.end()


# ==============================================================================
# 02. WAVEFORM GRADIENT TÍM -> HỒNG CÓ PLAYHEAD TRẮNG MẢNH
# ==============================================================================
class _GradientWaveformWidget(QWidget):
    """Dải waveform ngang gradient Tím -> Hồng phần đã chạy, xám tối phần chưa chạy + Playhead trắng."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._peaks: list[float] = [
            0.22, 0.45, 0.32, 0.72, 0.54, 0.40, 0.28, 0.58, 0.48, 0.35,
            0.66, 0.85, 0.52, 0.44, 0.74, 0.90, 0.62, 0.38, 0.55, 0.42,
            0.64, 0.46, 0.78, 0.60, 0.94, 0.70, 0.50, 0.36, 0.68, 0.82,
            0.48, 0.34, 0.58, 0.74, 0.92, 0.65, 0.42, 0.30, 0.54, 0.76,
            0.62, 0.45, 0.80, 0.58, 0.38, 0.48, 0.66, 0.50, 0.35, 0.24,
        ]
        self._progress: float = 0.0  # 0.0 .. 1.0
        self.setFixedHeight(58)

    def set_peaks(self, peaks: list[float]) -> None:
        if peaks:
            self._peaks = [max(0.12, min(1.0, float(v))) for v in peaks]
            self.update()

    def set_progress(self, pct: float) -> None:
        self._progress = max(0.0, min(1.0, float(pct) / 100.0))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        mid_y = h * 0.54
        n = len(self._peaks)
        step = max(4.0, (w - 16.0) / max(1, n))
        bar_w = max(2.2, min(4.2, step * 0.48))
        play_x = 8.0 + (w - 16.0) * self._progress

        grad = QLinearGradient(0, 0, max(10.0, play_x), 0)
        grad.setColorAt(0.0, QColor("#8B5CF6"))
        grad.setColorAt(0.55, QColor(_PURPLE))
        grad.setColorAt(1.0, QColor(_PINK))

        for i, pk in enumerate(self._peaks):
            x = 8.0 + i * step + step * 0.5
            if x > w - 8.0:
                break
            amp = max(4.0, pk * (h * 0.40))
            if x <= play_x:
                p.setPen(QPen(grad, bar_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            else:
                p.setPen(QPen(QColor("#433C56"), bar_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, mid_y - amp), QPointF(x, mid_y + amp))

        # Đường Playhead trắng mảnh + chấm tròn trên đỉnh
        if self._progress > 0.01:
            p.setPen(QPen(QColor("#FFFFFF"), 1.6))
            p.drawLine(QPointF(play_x, 8.0), QPointF(play_x, h - 4.0))
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(play_x, 7.0), 3.6, 3.6)
        p.end()


# ==============================================================================
# 03. THANH TIẾN TRÌNH LỚN 14PX GRADIENT TÍM -> HỒNG MƯỢT
# ==============================================================================
class _SmoothGradientBar(QWidget):
    """Thanh tiến trình 14px bo tròn 2 đầu, gradient Tím -> Hồng mượt mà không giật."""

    def __init__(self, height_px: int = 14, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value: float = 0.0
        self.setFixedHeight(height_px)

    def set_value(self, pct: float) -> None:
        self._value = max(0.0, min(100.0, float(pct)))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#2A243B"))
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)

        fill_w = w * (self._value / 100.0)
        if fill_w > 2.0:
            grad = QLinearGradient(0, 0, fill_w, 0)
            grad.setColorAt(0.0, QColor(_PURPLE))
            grad.setColorAt(1.0, QColor(_PINK))
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(0, 0, fill_w, h), r, r)
        p.end()


# ==============================================================================
# 04. MINI PROCESSING WIDGET (360x110px — CHẠY NỀN GÓC DƯỚI PHẢI, KÉO ĐƯỢC)
# ==============================================================================
class MiniProcessingWidget(QFrame):
    """Widget chạy nền 360x110px ở góc dưới bên phải, kéo di chuyển được, không mất tiến trình."""

    expand_requested = Signal()
    pause_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_pos: QPoint | None = None
        self._paused = False
        self.setFixedSize(360, 112)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setStyleSheet(
            f"QFrame {{ background-color: {_PANEL}; border: 1.3px solid {_PURPLE}; border-radius: 14px; color: #FFFFFF; }}"
            "QLabel { border: none; background: transparent; }"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.lbl_thumb = QLabel()
        self.lbl_thumb.setFixedSize(56, 34)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet("background-color: #0D0B14; border-radius: 6px;")

        info = QVBoxLayout()
        info.setSpacing(1)
        self.lbl_file = QLabel("Đang xử lý...")
        self.lbl_file.setStyleSheet("font-size: 12px; font-weight: 700; color: #FFFFFF;")
        self.lbl_stage = QLabel("Đang chuẩn bị · 0%")
        self.lbl_stage.setStyleSheet(f"font-size: 11px; color: {_TXT_SEC};")
        info.addWidget(self.lbl_file)
        info.addWidget(self.lbl_stage)

        self.btn_pause = QPushButton("⏸")
        self.btn_pause.setFixedSize(28, 28)
        self.btn_pause.setStyleSheet(f"background: #2A223D; color: #FFF; border: 1px solid {_BORDER}; border-radius: 7px;")
        self.btn_pause.clicked.connect(self._on_pause)

        self.btn_exp = QPushButton("⤢")
        self.btn_exp.setFixedSize(28, 28)
        self.btn_exp.setToolTip("Mở rộng bảng xử lý")
        self.btn_exp.setStyleSheet(f"background: {_PURPLE}; color: #FFF; border: none; border-radius: 7px; font-weight: 700;")
        self.btn_exp.clicked.connect(self.expand_requested.emit)

        top.addWidget(self.lbl_thumb)
        top.addLayout(info, 1)
        top.addWidget(self.btn_pause)
        top.addWidget(self.btn_exp)
        lay.addLayout(top)

        self.bar = _SmoothGradientBar(height_px=8)
        lay.addWidget(self.bar)

        self.lbl_eta = QLabel("Còn khoảng: Đang ước tính...")
        self.lbl_eta.setStyleSheet(f"font-size: 10.5px; color: {_TXT_SEC};")
        lay.addWidget(self.lbl_eta)

    def _on_pause(self) -> None:
        self._paused = not self._paused
        self.btn_pause.setText("▶" if self._paused else "⏸")
        self.pause_toggled.emit(self._paused)

    def sync_state(self, st: ProcessingJobState) -> None:
        self._paused = st.status == "paused"
        self.btn_pause.setText("▶" if self._paused else "⏸")
        short_f = st.filename if len(st.filename) <= 24 else f"{st.filename[:22]}…"
        self.lbl_file.setText(short_f or "Demo98 VietSub")
        self.lbl_stage.setText(f"{st.stage_title} · {st.total_progress}%")
        self.bar.set_value(st.total_progress)
        self.lbl_eta.setText(f"Còn khoảng: {format_mmss(st.remaining_seconds)}")
        if st.thumbnail_path and Path(st.thumbnail_path).is_file():
            pm = QPixmap(st.thumbnail_path).scaled(56, 34, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            self.lbl_thumb.setPixmap(pm)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_pos = None
        super().mouseReleaseEvent(event)


# ==============================================================================
# 05. UNIVERSAL PROCESSING DIALOG (920x610px — THAY THẾ TOÀN BỘ BẢNG CŨ)
# ==============================================================================
class ProcessingDialog(QDialog):
    """Bảng điều khiển quy trình xử lý tập trung — 1 giao diện duy nhất cho mọi chức năng Demo98 VietSub."""

    # Giữ đủ Signal tương thích ngược 100% với PipelineProgressDialog cũ
    stage_signal = Signal(int, str, int, str)
    finished_signal = Signal(str)
    failed_signal = Signal(str)
    cancel_requested = Signal()
    pause_toggled = Signal(bool)
    retry_requested = Signal()

    def __init__(
        self,
        video_title: str = "",
        parent: QWidget | None = None,
        *,
        job_type: str = "video_dubbing",
        queue_index: int = 1,
        queue_total: int = 1,
        model: str = "",
        provider: str = "",
        device: str = "Local",
        thumbnail_path: str = "",
        duration_text: str = "",
        controller: ProcessingController | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller or ProcessingController()
        self._state = self.controller.start_job(
            job_type=job_type,
            filename=video_title,
            queue_index=queue_index,
            queue_total=queue_total,
            model=model,
            provider=provider,
            device=device,
            thumbnail_path=thumbnail_path,
            duration_text=duration_text,
        )
        self._job_id = self._state.job_id
        self._display_pct: float = 0.0
        self._target_pct: float = 0.0
        self._pulse_on = True
        self._mini_widget: MiniProcessingWidget | None = None

        self.setObjectName("UniversalProcessingDialog")
        self.setWindowTitle(f"Demo98 VietSub — {self.controller.get_profile(job_type).title}")
        self.setWindowIcon(get_app_icon())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(920, 610)
        self.setMinimumSize(720, 480)
        self.setModal(False)
        self.setStyleSheet(_DIALOG_QSS)
        self._drag_pos: QPoint | None = None

        self._build_ui()
        self._sync_ui_from_state()

        # Kết nối Signal tương thích ngược
        self.stage_signal.connect(self._on_legacy_stage_signal, Qt.ConnectionType.QueuedConnection)
        self.finished_signal.connect(self._on_legacy_finished_signal, Qt.ConnectionType.QueuedConnection)
        self.failed_signal.connect(self._on_legacy_failed_signal, Qt.ConnectionType.QueuedConnection)

        # Timer duy nhất cho nội suy thanh mượt + cập nhật đồng hồ chạy (không tự tăng % giả!)
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(50)
        self._ui_timer.timeout.connect(self._on_ui_tick)
        self._ui_timer.start()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        shell = QFrame()
        shell.setObjectName("ProcOuterShell")
        outer.addWidget(shell)

        root = QVBoxLayout(shell)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        # ---- 1. HEADER ----
        hdr = QHBoxLayout()
        hdr.setSpacing(12)

        lbl_logo = QLabel()
        lbl_logo.setFixedSize(40, 40)
        lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_logo.setStyleSheet("background: transparent; border: none;")
        lbl_logo.setPixmap(render_brand_logo_pixmap(40, dpr=2.0))

        vdiv1 = QFrame()
        vdiv1.setFixedSize(1, 34)
        vdiv1.setStyleSheet(f"background-color: {_BORDER};")

        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        self.lbl_job_title = QLabel("")
        self.lbl_job_title.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 800; background: transparent;")
        self.lbl_file_queue = QLabel("")
        self.lbl_file_queue.setStyleSheet(f"color: {_TXT_SEC}; font-size: 12px; background: transparent;")
        t_col.addWidget(self.lbl_job_title)
        t_col.addWidget(self.lbl_file_queue)

        self.lbl_status_dot = QLabel("●")
        self.lbl_status_dot.setStyleSheet(f"color: {_SUCCESS}; font-size: 13px; background: transparent;")
        self.lbl_status_text = QLabel("Đang chạy")
        self.lbl_status_text.setStyleSheet("color: #FFFFFF; font-size: 13px; font-weight: 700; background: transparent;")

        vdiv2 = QFrame()
        vdiv2.setFixedSize(1, 24)
        vdiv2.setStyleSheet(f"background-color: {_BORDER};")

        self.btn_min = QPushButton("—")
        self.btn_min.setObjectName("ProcHeaderBtn")
        self.btn_min.setFixedSize(32, 30)
        self.btn_min.setToolTip("Thu nhỏ thành Mini Processing chạy nền")
        self.btn_min.clicked.connect(self.minimize_to_mini)

        self.btn_close = QPushButton("×")
        self.btn_close.setObjectName("ProcHeaderBtn")
        self.btn_close.setFixedSize(32, 30)
        self.btn_close.setToolTip("Đóng cửa sổ xử lý")
        self.btn_close.clicked.connect(self._on_close_clicked)

        hdr.addWidget(lbl_logo)
        hdr.addWidget(vdiv1)
        hdr.addLayout(t_col, 1)
        hdr.addWidget(self.lbl_status_dot)
        hdr.addWidget(self.lbl_status_text)
        hdr.addWidget(vdiv2)
        hdr.addWidget(self.btn_min)
        hdr.addWidget(self.btn_close)
        root.addLayout(hdr)

        hsep = QFrame()
        hsep.setFixedHeight(1)
        hsep.setStyleSheet("background-color: #262035;")
        root.addWidget(hsep)

        # ---- 2. THÂN 2 CỘT (30% QUY TRÌNH DỌC · 70% THÔNG TIN & WAVEFORM) ----
        body = QHBoxLayout()
        body.setSpacing(14)

        # Cột trái: Quy trình dọc
        left_panel = QFrame()
        left_panel.setObjectName("ProcPanel")
        left_panel.setMinimumWidth(240)
        left_panel.setMaximumWidth(290)
        ll = QVBoxLayout(left_panel)
        ll.setContentsMargins(14, 14, 14, 12)
        ll.setSpacing(8)
        lbl_q = QLabel("Quy trình")
        lbl_q.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 800; background: transparent;")
        ll.addWidget(lbl_q)

        step_scroll = QScrollArea()
        step_scroll.setWidgetResizable(True)
        step_scroll.setFrameShape(QFrame.Shape.NoFrame)
        step_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        step_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        self.stepper = _VerticalStepperWidget()
        step_scroll.setWidget(self.stepper)
        ll.addWidget(step_scroll, 1)

        # Cột phải: Thumbnail + Thông tin + Waveform + Tiến độ + Hiệu suất
        right_panel = QFrame()
        right_panel.setObjectName("ProcPanel")
        rl = QVBoxLayout(right_panel)
        rl.setContentsMargins(18, 16, 18, 16)
        rl.setSpacing(14)

        # Hàng trên: Thumbnail 16:9 + thông tin công đoạn
        top_info = QHBoxLayout()
        top_info.setSpacing(18)

        self.thumb_box = QFrame()
        self.thumb_box.setFixedSize(256, 144)
        self.thumb_box.setStyleSheet("background-color: #0D0B14; border: 1px solid #352B4A; border-radius: 12px;")
        self.lbl_thumb = QLabel(self.thumb_box)
        self.lbl_thumb.setGeometry(0, 0, 256, 144)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_dur_badge = QLabel("", self.thumb_box)
        self.lbl_dur_badge.setStyleSheet(
            "background-color: rgba(13,11,20,215); color: #FFFFFF; font-size: 11px; "
            "font-family: 'Consolas', monospace; font-weight: 700; border-radius: 6px; padding: 2px 7px;"
        )
        self.lbl_dur_badge.setVisible(False)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(6)
        self.lbl_stage_big = QLabel("Đang chuẩn bị...")
        self.lbl_stage_big.setWordWrap(True)
        self.lbl_stage_big.setStyleSheet("color: #FFFFFF; font-size: 20px; font-weight: 800; background: transparent;")
        self.lbl_items_count = QLabel("")
        self.lbl_items_count.setStyleSheet("color: #E2DDF0; font-size: 15px; font-weight: 600; background: transparent;")
        self.lbl_model_dev = QLabel("")
        self.lbl_model_dev.setStyleSheet(f"color: {_TXT_SEC}; font-size: 13px; background: transparent;")
        meta_col.addStretch()
        meta_col.addWidget(self.lbl_stage_big)
        meta_col.addWidget(self.lbl_items_count)
        meta_col.addWidget(self.lbl_model_dev)
        meta_col.addStretch()

        top_info.addWidget(self.thumb_box)
        top_info.addLayout(meta_col, 1)
        rl.addLayout(top_info)

        # Dải Waveform gradient tím hồng
        self.waveform = _GradientWaveformWidget()
        rl.addWidget(self.waveform)

        # Thanh tiến độ lớn
        prog_hdr = QHBoxLayout()
        self.lbl_prog_title = QLabel("Tiến độ video")
        self.lbl_prog_title.setStyleSheet("color: #FFFFFF; font-size: 15px; font-weight: 700; background: transparent;")
        self.lbl_prog_pct = QLabel("0%")
        self.lbl_prog_pct.setStyleSheet("color: #FFFFFF; font-size: 20px; font-weight: 800; background: transparent;")
        prog_hdr.addWidget(self.lbl_prog_title)
        prog_hdr.addStretch()
        prog_hdr.addWidget(self.lbl_prog_pct)
        rl.addLayout(prog_hdr)

        self.progress_bar = _SmoothGradientBar(height_px=14)
        rl.addWidget(self.progress_bar)

        # Thời gian Đã chạy | Còn khoảng
        time_row = QHBoxLayout()
        self.lbl_elapsed = QLabel("Đã chạy   00:00")
        self.lbl_elapsed.setStyleSheet(f"color: {_TXT_SEC}; font-size: 13px; font-weight: 600; background: transparent;")
        t_div = QFrame()
        t_div.setFixedSize(1, 16)
        t_div.setStyleSheet(f"background-color: {_BORDER};")
        self.lbl_remaining = QLabel("Còn khoảng   Đang ước tính...")
        self.lbl_remaining.setStyleSheet(f"color: {_TXT_SEC}; font-size: 13px; font-weight: 600; background: transparent;")
        self.btn_perf_toggle = QPushButton("Chi tiết hiệu suất ▾")
        self.btn_perf_toggle.setStyleSheet(f"background: transparent; color: {_TXT_SEC}; border: none; font-size: 11.5px; font-weight: 600;")
        self.btn_perf_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_perf_toggle.clicked.connect(self._toggle_perf_box)
        time_row.addWidget(self.lbl_elapsed)
        time_row.addSpacing(12)
        time_row.addWidget(t_div)
        time_row.addSpacing(12)
        time_row.addWidget(self.lbl_remaining)
        time_row.addStretch()
        time_row.addWidget(self.btn_perf_toggle)
        rl.addLayout(time_row)

        self.lbl_perf_detail = QLabel("")
        self.lbl_perf_detail.setVisible(False)
        self.lbl_perf_detail.setWordWrap(True)
        self.lbl_perf_detail.setStyleSheet("background-color: #100D1A; color: #CFC8E2; border: 1px solid #2D2440; border-radius: 8px; padding: 8px; font-size: 11.5px;")
        rl.addWidget(self.lbl_perf_detail)

        body.addWidget(left_panel, 3)
        body.addWidget(right_panel, 7)
        root.addLayout(body, 1)

        # ---- 3. NHẬT KÝ HOẠT ĐỘNG THU GỌN / MỞ RỘNG ----
        log_panel = QFrame()
        log_panel.setObjectName("ProcPanel")
        log_lay = QVBoxLayout(log_panel)
        log_lay.setContentsMargins(14, 9, 14, 9)
        log_lay.setSpacing(8)

        log_hdr = QHBoxLayout()
        self.btn_log_toggle = QPushButton("⌄  Nhật ký hoạt động (1)")
        self.btn_log_toggle.setStyleSheet("background: transparent; color: #FFFFFF; border: none; font-size: 13.5px; font-weight: 700; text-align: left;")
        self.btn_log_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_log_toggle.clicked.connect(self._toggle_log_box)

        self.edt_log_search = QLineEdit()
        self.edt_log_search.setPlaceholderText("Tìm trong nhật ký...")
        self.edt_log_search.setFixedWidth(180)
        self.edt_log_search.setVisible(False)
        self.edt_log_search.textChanged.connect(self._refresh_log_view)

        btn_copy_log = QPushButton(" Sao chép")
        btn_copy_log.setIcon(make_svg_icon("copy", "#D4CEE5", 14))
        btn_copy_log.setStyleSheet("background: transparent; color: #D4CEE5; border: none; font-size: 12.5px; font-weight: 600;")
        btn_copy_log.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy_log.clicked.connect(self._copy_logs)

        self.btn_save_log = QPushButton("Lưu log")
        self.btn_save_log.setObjectName("ProcGhostBtn")
        self.btn_save_log.setVisible(False)
        self.btn_save_log.clicked.connect(self._save_logs)

        log_hdr.addWidget(self.btn_log_toggle)
        log_hdr.addStretch()
        log_hdr.addWidget(self.edt_log_search)
        log_hdr.addWidget(self.btn_save_log)
        log_hdr.addWidget(btn_copy_log)
        log_lay.addLayout(log_hdr)

        self.txt_logs = QPlainTextEdit()
        self.txt_logs.setReadOnly(True)
        self.txt_logs.setFixedHeight(110)
        self.txt_logs.setVisible(False)
        log_lay.addWidget(self.txt_logs)
        root.addWidget(log_panel)

        # ---- 4. FOOTER ĐIỀU KHIỂN ----
        foot = QHBoxLayout()
        foot.setSpacing(10)

        self.chk_shutdown = QCheckBox("Hẹn giờ tắt máy")
        self.chk_shutdown.setChecked(False)
        self.chk_shutdown.setStyleSheet(f"color: {_TXT_SEC}; font-size: 12.5px; font-weight: 600; background: transparent;")
        foot.addWidget(self.chk_shutdown)
        foot.addStretch()

        self.btn_open_folder = QPushButton("Mở thư mục")
        self.btn_open_folder.setObjectName("ProcGhostBtn")
        self.btn_open_folder.setVisible(False)
        self.btn_open_folder.clicked.connect(lambda: _open_folder(self._state.output_path))

        self.btn_retry = QPushButton("Thử lại")
        self.btn_retry.setObjectName("ProcPrimaryBtn")
        self.btn_retry.setVisible(False)
        self.btn_retry.clicked.connect(self.retry_requested.emit)

        self.btn_cancel = QPushButton(" ×  Hủy xử lý")
        self.btn_cancel.setObjectName("ProcCancelBtn")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)

        self.btn_pause = QPushButton(" ⏸  Tạm dừng")
        self.btn_pause.setObjectName("ProcPrimaryBtn")
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause.clicked.connect(self._on_pause_clicked)

        for b in (self.btn_open_folder, self.btn_retry, self.btn_cancel, self.btn_pause):
            foot.addWidget(b)
        root.addLayout(foot)

    # ------------------------------------------------------------------
    # CẬP NHẬT TRẠNG THÁI & TƯƠNG THÍCH NGƯỢC
    # ------------------------------------------------------------------
    def apply_state(self, st: ProcessingJobState) -> None:
        self._state = st
        self._target_pct = float(st.total_progress)
        if abs(self._target_pct - self._display_pct) > 15.0 or st.status != "running":
            self._display_pct = self._target_pct
        self._sync_ui_from_state()
        if self._mini_widget is not None:
            self._mini_widget.sync_state(st)

    def _sync_ui_from_state(self) -> None:
        st = self._state
        prof = self.controller.get_profile(st.job_type)
        self.lbl_job_title.setText(prof.title)
        q_str = f"Video {st.queue_index}/{st.queue_total}" if st.queue_total >= 1 else ""
        self.lbl_file_queue.setText(f"{st.filename}  ·  {q_str}" if st.filename else q_str)

        st_lbl, st_col = STATUS_LABELS_VI.get(st.status, ("Đang chạy", _SUCCESS))
        self.lbl_status_dot.setStyleSheet(f"color: {st_col}; font-size: 13px; background: transparent;")
        self.lbl_status_text.setText(st_lbl)

        self.stepper.update_steps(prof.stages, st.stage_states, st.stage_progress)

        self.lbl_stage_big.setText(st.stage_title or prof.title)
        if st.total_items > 0:
            self.lbl_items_count.setText(f"{st.completed_items} / {st.total_items} {st.unit_label}")
        else:
            self.lbl_items_count.setText(f"{st.stage_progress}% công đoạn hiện tại")

        parts = [x for x in (st.model, st.provider, st.device) if x]
        self.lbl_model_dev.setText("  ·  ".join(parts) if parts else "Đang tối ưu tự động")

        # Thumbnail 16:9 bo góc 12px
        if st.thumbnail_path and Path(st.thumbnail_path).is_file():
            raw = QPixmap(st.thumbnail_path)
            if not raw.isNull():
                scaled = raw.scaled(256, 144, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                out = QPixmap(256, 144)
                out.fill(Qt.GlobalColor.transparent)
                p = QPainter(out)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(0, 0, 256, 144), 12, 12)
                p.setClipPath(clip)
                p.drawPixmap(0, 0, scaled, (scaled.width() - 256) // 2, (scaled.height() - 144) // 2, 256, 144)
                p.end()
                self.lbl_thumb.setPixmap(out)
        else:
            self.lbl_thumb.setPixmap(make_svg_icon(prof.icon, _PURPLE, 42).pixmap(QSize(42, 42)))

        if st.duration_text:
            self.lbl_dur_badge.setText(f"▶  {st.duration_text}")
            self.lbl_dur_badge.adjustSize()
            self.lbl_dur_badge.move(256 - self.lbl_dur_badge.width() - 8, 144 - self.lbl_dur_badge.height() - 8)
            self.lbl_dur_badge.setVisible(True)

        self.lbl_prog_pct.setText(f"{st.total_progress}%")
        self.progress_bar.set_value(st.total_progress)
        self.waveform.set_progress(st.total_progress)
        self.lbl_elapsed.setText(f"Đã chạy   {format_mmss(st.elapsed_seconds)}")
        self.lbl_remaining.setText(f"Còn khoảng   {format_mmss(st.remaining_seconds)}")

        # Cập nhật nút Footer theo trạng thái
        if st.status == "completed":
            self.btn_open_folder.setVisible(bool(st.output_path))
            self.btn_retry.setVisible(False)
            self.btn_cancel.setVisible(False)
            self.btn_pause.setVisible(True)
            self.btn_pause.setText("Hoàn tất")
        elif st.status == "failed":
            self.btn_open_folder.setVisible(False)
            self.btn_retry.setVisible(True)
            self.btn_cancel.setVisible(True)
            self.btn_cancel.setText("Đóng")
            self.btn_pause.setVisible(False)
        elif st.status == "cancelled":
            self.btn_open_folder.setVisible(False)
            self.btn_retry.setVisible(True)
            self.btn_cancel.setVisible(True)
            self.btn_cancel.setText("Đóng")
            self.btn_pause.setVisible(False)
        elif st.status == "paused":
            self.btn_open_folder.setVisible(False)
            self.btn_retry.setVisible(False)
            self.btn_cancel.setVisible(True)
            self.btn_cancel.setText(" ×  Hủy xử lý")
            self.btn_pause.setVisible(True)
            self.btn_pause.setText(" ▶  Tiếp tục")
        else:
            self.btn_open_folder.setVisible(False)
            self.btn_retry.setVisible(False)
            self.btn_cancel.setVisible(True)
            self.btn_cancel.setText(" ×  Hủy xử lý")
            self.btn_pause.setVisible(True)
            self.btn_pause.setText(" ⏸  Tạm dừng")

        self._refresh_log_view()

    def _on_ui_tick(self) -> None:
        if self._state.status == "running":
            self._state.elapsed_seconds = self.controller.eta.elapsed_seconds()
            self.lbl_elapsed.setText(f"Đã chạy   {format_mmss(self._state.elapsed_seconds)}")
            # Nội suy hiển thị mượt thanh tiến trình về đúng % thực tế (KHÔNG tự tăng quá target!)
            diff = self._target_pct - self._display_pct
            if abs(diff) > 0.25:
                self._display_pct += diff * 0.28
                self.progress_bar.set_value(self._display_pct)
                self.waveform.set_progress(self._display_pct)

    def _on_legacy_stage_signal(self, stage_idx: int, status: str, pct: int, message: str) -> None:
        st = self.controller.update_stage(
            self._job_id,
            stage_index=stage_idx,
            stage_status=status,
            stage_progress=pct,
            log_message=message,
        )
        if st is not None:
            self.apply_state(st)

    def _on_legacy_finished_signal(self, summary: str) -> None:
        st = self.controller.set_status(self._job_id, "completed", message=summary)
        if st is not None:
            self.apply_state(st)

    def _on_legacy_failed_signal(self, err: str) -> None:
        st = self.controller.set_status(self._job_id, "failed", message=err, error_message=err)
        if st is not None:
            self.apply_state(st)

    # ------------------------------------------------------------------
    # ĐIỀU KHIỂN NGƯỜI DÙNG & MINI PROCESSING CHẠY NỀN
    # ------------------------------------------------------------------
    def _on_pause_clicked(self) -> None:
        if self._state.status == "completed":
            self.accept()
            return
        if self._state.status == "paused":
            st = self.controller.set_status(self._job_id, "running", message="Tiếp tục xử lý.")
            if st:
                self.apply_state(st)
            self.pause_toggled.emit(False)
        else:
            st = self.controller.set_status(self._job_id, "paused", message="Người dùng tạm dừng.")
            if st:
                self.apply_state(st)
            self.pause_toggled.emit(True)

    def _on_cancel_clicked(self) -> None:
        if self._state.status in ("completed", "failed", "cancelled"):
            self.reject()
            return
        st = self.controller.set_status(self._job_id, "cancelled", message="Người dùng đã hủy xử lý.")
        if st:
            self.apply_state(st)
        self.cancel_requested.emit()

    def _on_close_clicked(self) -> None:
        if self._state.status in ("running", "initializing", "retrying", "paused"):
            self.minimize_to_mini()
        else:
            self.close()

    def minimize_to_mini(self) -> None:
        if self._mini_widget is None:
            self._mini_widget = MiniProcessingWidget()
            self._mini_widget.expand_requested.connect(self.restore_from_mini)
            self._mini_widget.pause_toggled.connect(lambda p: self._on_pause_clicked())
        self._mini_widget.sync_state(self._state)
        scr = QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self._mini_widget.move(g.right() - self._mini_widget.width() - 20, g.bottom() - self._mini_widget.height() - 20)
        self.hide()
        self._mini_widget.show()

    def restore_from_mini(self) -> None:
        if self._mini_widget is not None:
            self._mini_widget.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    def _toggle_perf_box(self) -> None:
        vis = not self.lbl_perf_detail.isVisible()
        self.lbl_perf_detail.setVisible(vis)
        self.btn_perf_toggle.setText("Chi tiết hiệu suất ▴" if vis else "Chi tiết hiệu suất ▾")
        if vis:
            m = self._state.perf_metrics or {}
            self.lbl_perf_detail.setText(
                f"Model: {self._state.model or 'Tự động'} · Provider: {self._state.provider or 'Local'} · Thiết bị: {self._state.device}\n"
                f"CPU: {m.get('cpu', '—')} · RAM: {m.get('ram', '—')} · GPU/VRAM: {m.get('gpu', '—')} · Tốc độ: {m.get('speed', '—')}"
            )

    def _toggle_log_box(self) -> None:
        vis = not self.txt_logs.isVisible()
        self.txt_logs.setVisible(vis)
        self.edt_log_search.setVisible(vis)
        self.btn_save_log.setVisible(vis)
        self.resize(self.width(), 725 if vis else 610)
        self._refresh_log_view()

    def _refresh_log_view(self) -> None:
        entries = self.controller.logs.entries(self.edt_log_search.text())
        arrow = "⌃" if self.txt_logs.isVisible() else "⌄"
        self.btn_log_toggle.setText(f"{arrow}  Nhật ký hoạt động ({len(entries)})")
        if self.txt_logs.isVisible():
            self.txt_logs.setPlainText("\n".join(f"[{e.timestamp}] [{e.level}] {e.message}" for e in entries))

    def _copy_logs(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.controller.logs.export_text())

    def _save_logs(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Lưu nhật ký hoạt động", f"{self._job_id}_log.txt", "Text (*.txt)")
        if p:
            Path(p).write_text(self.controller.logs.export_text(), encoding="utf-8")

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 68:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._ui_timer.stop()
        if self._mini_widget is not None:
            self._mini_widget.close()
        super().closeEvent(event)


# Giữ tên tương thích ngược tuyệt đối cho mọi vị trí đang import PipelineProgressDialog
PipelineProgressDialog = ProcessingDialog
