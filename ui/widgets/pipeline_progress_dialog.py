from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.auto_pipeline import PIPELINE_STAGES

_STATUS_STYLE: dict[str, tuple[str, str, str]] = {
    "pending": ("Chờ xử lý", "#716A82", "#1A1626"),
    "running": ("Đang chạy...", "#A855F7", "rgba(147, 51, 234, 0.22)"),
    "skipped": ("Đã có · Bỏ qua", "#22D3EE", "rgba(34, 211, 238, 0.16)"),
    "done": ("Hoàn tất", "#22C55E", "rgba(34, 197, 94, 0.18)"),
    "error": ("Lỗi", "#EF4444", "rgba(239, 68, 68, 0.20)"),
}


class PipelineProgressDialog(QDialog):
    """Bảng điều khiển quy trình 5 công đoạn trực quan (01. Tách Sub -> 05. Render), thread-safe qua Signal."""

    stage_signal = Signal(int, str, int, str)
    finished_signal = Signal(str)
    failed_signal = Signal(str)
    cancel_requested = Signal()
    pause_toggled = Signal(bool)  # True = pause, False = resume

    def __init__(self, video_title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._started_at = time.monotonic()
        self._paused = False
        self._finished = False
        self.setWindowTitle("Demo98 VietSub — Quy trình xử lý AI tự động (5 công đoạn)")
        self.setMinimumSize(640, 460)
        self.setModal(False)
        self.setStyleSheet(
            "QDialog { background-color: #0D0A14; color: #F5F3FA; }"
            "QLabel { color: #F5F3FA; background: transparent; }"
            "QPlainTextEdit { background-color: #110E1B; color: #D4D0E2; border: 1px solid #292236; "
            "border-radius: 8px; font-family: 'Consolas', monospace; font-size: 11px; padding: 6px; }"
            "QProgressBar { background-color: #1A1626; border: 1px solid #292236; border-radius: 6px; "
            "height: 16px; text-align: center; color: #FFFFFF; font-weight: 700; font-size: 11px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9333EA, stop:1 #22D3EE); border-radius: 5px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        lbl_head = QLabel(f"<b style='font-size:15px;'>Quy trình xử lý tự động</b> · <span style='color:#ABA4BC;'>{video_title}</span>")
        root.addWidget(lbl_head)

        self.lbl_summary = QLabel("Đang khởi tạo đường ống xử lý thông minh...")
        self.lbl_summary.setStyleSheet("color: #22D3EE; font-size: 12px;")
        sum_row = QHBoxLayout()
        sum_row.addWidget(self.lbl_summary, 1)
        self.lbl_timing = QLabel("Đã chạy: 00:00 · Còn lại: --:--")
        self.lbl_timing.setStyleSheet("color: #ABA4BC; font-family: 'Consolas', monospace; font-size: 11px;")
        sum_row.addWidget(self.lbl_timing)
        root.addLayout(sum_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)

        # 5 thẻ công đoạn
        self._stage_badges: list[QLabel] = []
        self._stage_details: list[QLabel] = []
        self._stage_cards: list[QFrame] = []

        for _code, title in PIPELINE_STAGES:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #141020; border: 1px solid #292236; border-radius: 8px; }"
            )
            cl = QHBoxLayout(card)
            cl.setContentsMargins(12, 7, 12, 7)
            cl.setSpacing(10)

            lbl_title = QLabel(f"<b>{title}</b>")
            lbl_title.setFixedWidth(135)
            lbl_detail = QLabel("Đang chờ...")
            lbl_detail.setStyleSheet("color: #ABA4BC; font-size: 11.5px;")
            lbl_badge = QLabel("Chờ xử lý")
            lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_badge.setFixedWidth(116)
            lbl_badge.setStyleSheet(
                "background-color: #1A1626; color: #716A82; border-radius: 5px; padding: 3px 6px; font-size: 11px; font-weight: 700;"
            )
            cl.addWidget(lbl_title)
            cl.addWidget(lbl_detail, 1)
            cl.addWidget(lbl_badge)
            root.addWidget(card)
            self._stage_cards.append(card)
            self._stage_details.append(lbl_detail)
            self._stage_badges.append(lbl_badge)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(130)
        root.addWidget(self.log_box, 1)

        foot = QHBoxLayout()
        self.chk_shutdown = QCheckBox("Hẹn giờ tắt máy sau khi xong")
        self.chk_shutdown.setStyleSheet("color: #ABA4BC; font-size: 11px;")
        foot.addWidget(self.chk_shutdown)
        foot.addStretch()

        self.btn_copy_log = QPushButton("Sao chép log")
        self.btn_copy_log.setStyleSheet(
            "QPushButton { background-color: #1A1626; color: #D4D0E2; border: 1px solid #292236; border-radius: 6px; padding: 5px 10px; font-size: 11px; }"
            "QPushButton:hover { border-color: #9333EA; color: #FFFFFF; }"
        )
        self.btn_copy_log.clicked.connect(self._copy_logs)
        foot.addWidget(self.btn_copy_log)

        self.btn_pause = QPushButton("Tạm dừng")
        self.btn_pause.setStyleSheet(
            "QPushButton { background-color: #1A1626; color: #F5F3FA; border: 1px solid #30283D; border-radius: 6px; padding: 5px 12px; font-weight: 600; }"
            "QPushButton:hover { border-color: #22D3EE; }"
        )
        self.btn_pause.clicked.connect(self._toggle_pause)
        foot.addWidget(self.btn_pause)

        self.btn_cancel = QPushButton("Hủy tác vụ")
        self.btn_cancel.setStyleSheet(
            "QPushButton { background-color: rgba(239, 68, 68, 0.16); color: #EF4444; "
            "border: 1px solid #EF4444; border-radius: 6px; padding: 5px 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(239, 68, 68, 0.30); }"
        )
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setEnabled(False)
        self.btn_close.setStyleSheet(
            "QPushButton { background-color: #9333EA; color: #FFFFFF; border: none; "
            "border-radius: 6px; padding: 5px 18px; font-weight: 700; }"
            "QPushButton:disabled { background-color: #292236; color: #716A82; }"
        )
        self.btn_close.clicked.connect(self.accept)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_close)
        root.addLayout(foot)

        # Bộ đếm thời gian đã chạy / ước tính còn lại (tự dừng khi xong hoặc đóng)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._update_elapsed)
        self._timer.start()

        # Kết nối Signal để cập nhật UI an toàn từ luồng nền
        self.stage_signal.connect(self._apply_stage_update)
        self.finished_signal.connect(self._on_finished)
        self.failed_signal.connect(self._on_failed)

    def _copy_logs(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.log_box.toPlainText())
            self.lbl_summary.setText("Đã sao chép toàn bộ nhật ký xử lý vào Clipboard.")

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        self.btn_pause.setText("Tiếp tục" if self._paused else "Tạm dừng")
        self.pause_toggled.emit(self._paused)

    def _update_elapsed(self) -> None:
        if self._finished:
            self._timer.stop()
            return
        elapsed = max(0, int(time.monotonic() - self._started_at))
        em, es = divmod(elapsed, 60)
        pct = self.progress.value()
        if pct >= 5:
            est_rem = max(0, int(round(elapsed * (100 - pct) / max(1, pct))))
            rm, rs = divmod(est_rem, 60)
            rem_txt = f"{rm:02d}:{rs:02d}"
        else:
            rem_txt = "--:--"
        self.lbl_timing.setText(f"Đã chạy: {em:02d}:{es:02d} · Còn lại: ~{rem_txt}")

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._timer.stop()
        super().closeEvent(event)

    def _apply_stage_update(self, stage_idx: int, status: str, percent: int, detail: str) -> None:
        if 0 <= stage_idx < len(self._stage_badges):
            text, fg, bg = _STATUS_STYLE.get(status, _STATUS_STYLE["pending"])
            self._stage_badges[stage_idx].setText(text)
            self._stage_badges[stage_idx].setStyleSheet(
                f"background-color: {bg}; color: {fg}; border-radius: 5px; padding: 3px 6px; font-size: 11px; font-weight: 700;"
            )
            self._stage_details[stage_idx].setText(detail)
            border = "#9333EA" if status == "running" else ("#22C55E" if status == "done" else ("#EF4444" if status == "error" else "#292236"))
            self._stage_cards[stage_idx].setStyleSheet(
                f"QFrame {{ background-color: #141020; border: 1px solid {border}; border-radius: 8px; }}"
            )
            title = PIPELINE_STAGES[stage_idx][1]
            self.log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {title} ({text}): {detail}")
        self.progress.setValue(max(0, min(100, int(percent))))
        self.lbl_summary.setText(detail)

    def _on_finished(self, summary: str) -> None:
        self._finished = True
        self._timer.stop()
        self.progress.setValue(100)
        self.lbl_summary.setStyleSheet("color: #22C55E; font-size: 12px; font-weight: 700;")
        self.lbl_summary.setText(summary)
        self.log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] HOÀN TẤT: {summary}")
        self.btn_pause.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.btn_close.setEnabled(True)

    def _on_failed(self, err: str) -> None:
        self._finished = True
        self._timer.stop()
        self.lbl_summary.setStyleSheet("color: #EF4444; font-size: 12px; font-weight: 700;")
        self.lbl_summary.setText(f"Lỗi: {err}")
        self.log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] LỖI: {err}")
        self.btn_pause.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.btn_close.setEnabled(True)
