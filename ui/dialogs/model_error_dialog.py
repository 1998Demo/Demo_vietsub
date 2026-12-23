from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.model_validator import AutoRepairModel, ModelValidationReport
from ui.icons import make_svg_icon
from ui.widgets.premium_ui_kit import PREMIUM_PALETTE, GradientProgressBar


class _RepairWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(bool, str, object)

    def __init__(self, report: ModelValidationReport, full_redownload: bool) -> None:
        super().__init__()
        self._report = report
        self._full = full_redownload

    def run(self) -> None:
        repairer = AutoRepairModel()
        ok, msg, new_rep = repairer.repair_whisper_model(
            self._report,
            full_redownload=self._full,
            verify_load=True,
            on_progress=lambda p, m: self.progress.emit(p, m),
        )
        self.finished.emit(ok, msg, new_rep)


class ModelErrorDialog(QDialog):
    """Hộp thoại thông báo & tự động sửa chữa Model AI bị thiếu vocabulary/config (Theme Đen-Đỏ Demo98)."""

    def __init__(
        self,
        report: ModelValidationReport,
        operation: str = "Tách phụ đề AI",
        on_retry_task: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.report = report
        self.operation = operation
        self.on_retry_task = on_retry_task
        self._live_threads: list[tuple[QThread, _RepairWorker]] = []
        self.repaired_successfully: bool = False

        self.setWindowTitle("PHÁT HIỆN MODEL GẶP SỰ CỐ — Demo98 VietSub")
        self.setMinimumWidth(580)
        self.setModal(True)

        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
                font-family: {p['font_family']};
            }}
            QFrame#ErrInfoCard {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 12px;
            }}
            QPushButton#ErrBtnPrimary {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
                border: 1px solid {p['accent_red_light']};
                border-radius: 8px;
                padding: 0 14px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#ErrBtnPrimary:hover {{ background-color: {p['accent_red_light']}; }}
            QPushButton#ErrBtnPrimary:disabled {{ background-color: #2A161D; color: #6B7280; }}
            QPushButton#ErrBtnSec {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#ErrBtnSec:hover {{ background-color: {p['bg_hover']}; border-color: #464B5C; }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        # ---- TIÊU ĐỀ ----
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        ico = QLabel()
        ico.setFixedSize(42, 42)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background-color: rgba(255, 0, 60, 0.14); border: 1px solid #FF003C; border-radius: 11px;")
        ico.setPixmap(make_svg_icon("wrench", p["accent_red_light"], 22).pixmap(QSize(22, 22)))

        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        lbl_h = QLabel("PHÁT HIỆN MODEL GẶP SỰ CỐ")
        lbl_h.setStyleSheet("color: #FF365D; font-size: 17px; font-weight: 800; letter-spacing: 0.5px;")
        lbl_s = QLabel("Tác vụ nền đã dừng an toàn để bảo vệ dữ liệu. Bạn có thể sửa lỗi tự động ngay tại đây.")
        lbl_s.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        tcol.addWidget(lbl_h)
        tcol.addWidget(lbl_s)
        hdr.addWidget(ico)
        hdr.addLayout(tcol, 1)
        root.addLayout(hdr)

        # ---- THẺ CHI TIẾT 6 THÔNG TIN ----
        card = QFrame()
        card.setObjectName("ErrInfoCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(8)

        missing_txt = ", ".join(report.missing_files + report.corrupted_files + report.partial_files) or "Không rõ"
        rows = [
            ("Tên model:", report.model_name),
            ("Chức năng đang thực hiện:", operation),
            ("Thành phần bị thiếu / lỗi:", missing_txt),
            ("Nguyên nhân:", report.reason),
            ("Đường dẫn model:", report.resolved_dir or report.model_dir),
            ("Phương án khắc phục:", report.suggested_fix or "Nhấn 'Tự động sửa lỗi' để tải bổ sung đúng tệp còn thiếu."),
        ]
        for k, v in rows:
            r_lay = QHBoxLayout()
            r_lay.setSpacing(10)
            lk = QLabel(k)
            lk.setFixedWidth(165)
            lk.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            lk.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 700; background: transparent;")
            lv = QLabel(v)
            lv.setWordWrap(True)
            lv.setStyleSheet("color: #F5F6FA; font-size: 13px; background: transparent;")
            r_lay.addWidget(lk)
            r_lay.addWidget(lv, 1)
            cl.addLayout(r_lay)
        root.addWidget(card)

        # ---- TIẾN TRÌNH SỬA LỖI THỰC TẾ ----
        self.lbl_repair_status = QLabel("")
        self.lbl_repair_status.setWordWrap(True)
        self.lbl_repair_status.setStyleSheet("color: #459BFF; font-size: 12px; font-weight: 600;")
        self.lbl_repair_status.setVisible(False)
        self.bar_repair = GradientProgressBar("#FF003C", "#FF365D", height=8)
        self.bar_repair.setVisible(False)
        root.addWidget(self.lbl_repair_status)
        root.addWidget(self.bar_repair)

        # ---- 6 NÚT CHỨC NĂNG ----
        btn_row1 = QHBoxLayout()
        btn_row1.setSpacing(8)

        self.btn_auto_fix = QPushButton("  Tự động sửa lỗi")
        self.btn_auto_fix.setObjectName("ErrBtnPrimary")
        self.btn_auto_fix.setIcon(make_svg_icon("wrench", "#FFFFFF", 15))
        self.btn_auto_fix.setFixedHeight(38)
        self.btn_auto_fix.clicked.connect(lambda: self._start_repair(full_redownload=False))

        self.btn_redownload = QPushButton("  Tải lại model")
        self.btn_redownload.setObjectName("ErrBtnSec")
        self.btn_redownload.setIcon(make_svg_icon("cloud_download", "#F5F6FA", 15))
        self.btn_redownload.setFixedHeight(38)
        self.btn_redownload.clicked.connect(lambda: self._start_repair(full_redownload=True))

        self.btn_retry = QPushButton("  Thử lại")
        self.btn_retry.setObjectName("ErrBtnSec")
        self.btn_retry.setIcon(make_svg_icon("refresh_cw", "#25D695", 15))
        self.btn_retry.setFixedHeight(38)
        self.btn_retry.clicked.connect(self._retry_and_close)

        btn_row1.addWidget(self.btn_auto_fix, 2)
        btn_row1.addWidget(self.btn_redownload, 1)
        btn_row1.addWidget(self.btn_retry, 1)
        root.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        btn_row2.setSpacing(8)

        self.btn_open_dir = QPushButton("  Mở thư mục")
        self.btn_open_dir.setObjectName("ErrBtnSec")
        self.btn_open_dir.setIcon(make_svg_icon("folder_open", "#F5F6FA", 14))
        self.btn_open_dir.setFixedHeight(34)
        self.btn_open_dir.clicked.connect(self._open_model_dir)

        self.btn_view_logs = QPushButton("  Xem nhật ký")
        self.btn_view_logs.setObjectName("ErrBtnSec")
        self.btn_view_logs.setIcon(make_svg_icon("file_text", "#F5F6FA", 14))
        self.btn_view_logs.setFixedHeight(34)
        self.btn_view_logs.clicked.connect(self._open_logs_dir)

        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("ErrBtnSec")
        self.btn_close.setFixedHeight(34)
        self.btn_close.clicked.connect(self.reject)

        for b in (self.btn_auto_fix, self.btn_redownload, self.btn_retry, self.btn_open_dir, self.btn_view_logs, self.btn_close):
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        btn_row2.addWidget(self.btn_open_dir)
        btn_row2.addWidget(self.btn_view_logs)
        btn_row2.addStretch(1)
        btn_row2.addWidget(self.btn_close)
        root.addLayout(btn_row2)

    def _start_repair(self, full_redownload: bool) -> None:
        self.btn_auto_fix.setEnabled(False)
        self.btn_redownload.setEnabled(False)
        self.btn_retry.setEnabled(False)
        self.lbl_repair_status.setVisible(True)
        self.lbl_repair_status.setStyleSheet("color: #459BFF; font-size: 12px; font-weight: 600;")
        self.lbl_repair_status.setText("Đang bắt đầu tự động sửa lỗi model...")
        self.bar_repair.setVisible(True)
        self.bar_repair.set_value(5.0)
        self.bar_repair.set_shimmer(True)

        th = QThread()
        worker = _RepairWorker(self.report, full_redownload)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        holder: list[tuple[bool, str, ModelValidationReport]] = []

        def _on_prog(pct: int, msg: str) -> None:
            self.bar_repair.set_value(float(pct))
            self.lbl_repair_status.setText(f"{msg} ({pct}%)")

        def _on_done(ok: bool, msg: str, new_rep: ModelValidationReport) -> None:
            holder.append((ok, msg, new_rep))
            if th.isRunning():
                th.quit()

        def _on_th_done() -> None:
            pair = (th, worker)
            if pair in self._live_threads:
                self._live_threads.remove(pair)
            worker.deleteLater()
            th.deleteLater()

            self.bar_repair.set_shimmer(False)
            self.btn_auto_fix.setEnabled(True)
            self.btn_redownload.setEnabled(True)
            self.btn_retry.setEnabled(True)

            ok, msg, new_rep = holder[0] if holder else (False, "Tác vụ sửa lỗi bị gián đoạn.", self.report)
            self.report = new_rep
            self.repaired_successfully = ok
            if ok:
                self.bar_repair.set_value(100.0)
                self.lbl_repair_status.setStyleSheet("color: #25D695; font-size: 13px; font-weight: 700;")
                self.lbl_repair_status.setText(f"✓ {msg}")
            else:
                self.lbl_repair_status.setStyleSheet("color: #FF365D; font-size: 12px; font-weight: 600;")
                self.lbl_repair_status.setText(f"✗ {msg}")

        worker.progress.connect(_on_prog)
        worker.finished.connect(_on_done)
        th.finished.connect(_on_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _retry_and_close(self) -> None:
        self.accept()
        if self.on_retry_task is not None:
            self.on_retry_task()

    def _open_model_dir(self) -> None:
        p = Path(self.report.resolved_dir or self.report.model_dir)
        target = p if p.exists() else p.parent
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target.resolve()))  # type: ignore[attr-defined]

    def _open_logs_dir(self) -> None:
        logs_dir = Path("logs")
        logs_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(logs_dir.resolve()))  # type: ignore[attr-defined]
