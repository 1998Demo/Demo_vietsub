from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class StartupErrorDialog(QDialog):
    """Hộp thoại xử lý sự cố khởi động Demo98 VietSub (Tiếng Việt, đủ 4 nút Thử lại / Xem chi tiết / Mở nhật ký / Thoát)."""

    RESULT_RETRY = 100
    RESULT_EXIT = 0

    def __init__(
        self,
        title: str,
        cause: str,
        details: str = "",
        log_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._log_path = log_path or Path("logs/startup_error.log")
        self.setWindowTitle("Sự cố khởi động — Demo98 VietSub")
        self.setMinimumWidth(520)
        self.setStyleSheet(
            """
            QDialog { background-color: #0B101A; color: #FFFFFF; font-family: "Segoe UI", sans-serif; }
            QPushButton {
                background-color: #121C2C; color: #FFFFFF; border: 1px solid #263246;
                border-radius: 8px; padding: 0 14px; font-size: 13px; font-weight: 600;
            }
            QPushButton:hover { background-color: #1D2B42; border-color: #3478FF; }
            QPushButton#BtnRetry { background-color: #3478FF; border-color: #3478FF; }
            QPushButton#BtnRetry:hover { background-color: #5290FF; }
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        lbl_t = QLabel(f"<b style='font-size:17px; color:#FFFFFF;'>{title}</b>")
        lbl_c = QLabel(cause)
        lbl_c.setWordWrap(True)
        lbl_c.setStyleSheet("color: #94A3B8; font-size: 13px;")
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_c)

        self.txt_details = QTextEdit()
        self.txt_details.setReadOnly(True)
        self.txt_details.setPlainText(details or cause)
        self.txt_details.setMaximumHeight(160)
        self.txt_details.setVisible(False)
        self.txt_details.setStyleSheet("background-color: #121C2C; color: #CBD5E1; border: 1px solid #263246; border-radius: 8px; padding: 8px; font-size: 11px;")
        lay.addWidget(self.txt_details)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_det = QPushButton("Xem chi tiết")
        btn_det.setFixedHeight(36)
        btn_det.clicked.connect(lambda: self.txt_details.setVisible(not self.txt_details.isVisible()))

        btn_log = QPushButton("Mở nhật ký")
        btn_log.setFixedHeight(36)
        btn_log.clicked.connect(self._open_log)

        btn_exit = QPushButton("Thoát")
        btn_exit.setFixedHeight(36)
        btn_exit.clicked.connect(lambda: self.done(self.RESULT_EXIT))

        btn_retry = QPushButton("Thử lại")
        btn_retry.setObjectName("BtnRetry")
        btn_retry.setFixedHeight(36)
        btn_retry.clicked.connect(lambda: self.done(self.RESULT_RETRY))

        for b in (btn_det, btn_log, btn_exit, btn_retry):
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        row.addWidget(btn_det)
        row.addWidget(btn_log)
        row.addStretch(1)
        row.addWidget(btn_exit)
        row.addWidget(btn_retry)
        lay.addLayout(row)

    def _open_log(self) -> None:
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        target = self._log_path if self._log_path.exists() else self._log_path.parent
        if hasattr(os, "startfile"):
            os.startfile(str(target.resolve()))  # type: ignore[attr-defined]
