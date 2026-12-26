from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.dubbing.cue_audit import sanitize_log_text


class AIAPIErrorDialog(QDialog):
    """Hộp thoại thông báo lỗi API tiếng Việt chuyên nghiệp, KHÔNG chặn toàn bộ giao diện & chống mở trùng (§12).

    - Tiêu đề: 'Tạm dừng xử lý AI'
    - Hiển thị thông tin chi tiết đã che API Key (Nhà cung cấp, Model, Mã lỗi, Công đoạn, Câu đạt/đang chờ, Thời điểm).
    - Nút hành động: [Kiểm tra thanh toán] [Thay API Key] [Đổi nhà cung cấp] [Tiếp tục] [Đóng].
    - Mục mở rộng: 'Xem chi tiết kỹ thuật' (lọc sạch mọi API Key/Token).
    """

    OPENAI_BILLING_URL = "https://platform.openai.com/settings/organization/billing/overview"

    # Chống mở hàng loạt hộp thoại trùng lặp cho cùng phiên & cùng loại lỗi (§12 / TEST 18)
    _ACTIVE_INSTANCES: dict[str, "AIAPIErrorDialog"] = {}

    @classmethod
    def show_deduplicated(
        cls,
        parent: QWidget | None,
        *,
        session_key: str,
        provider_name: str,
        model_id: str,
        error_code: str,
        rate_kind: str,
        stage_label: str,
        completed_count: int,
        pending_count: int,
        summary_vi: str,
        technical_detail: str,
        masked_key: str = "",
        timestamp: str = "",
        on_change_key: Callable[[], None] | None = None,
        on_change_provider: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
    ) -> "AIAPIErrorDialog":
        dedup_key = f"{session_key}|{provider_name}|{rate_kind or error_code}"
        existing = cls._ACTIVE_INSTANCES.get(dedup_key)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.update_counts(completed_count, pending_count)
                    existing.raise_()
                    existing.activateWindow()
                    return existing
            except RuntimeError:
                pass
            cls._ACTIVE_INSTANCES.pop(dedup_key, None)

        dlg = cls(
            parent=parent,
            dedup_key=dedup_key,
            provider_name=provider_name,
            model_id=model_id,
            error_code=error_code,
            rate_kind=rate_kind,
            stage_label=stage_label,
            completed_count=completed_count,
            pending_count=pending_count,
            summary_vi=summary_vi,
            technical_detail=technical_detail,
            masked_key=masked_key,
            timestamp=timestamp,
            on_change_key=on_change_key,
            on_change_provider=on_change_provider,
            on_resume=on_resume,
        )
        cls._ACTIVE_INSTANCES[dedup_key] = dlg
        dlg.show()  # Non-modal: KHÔNG khóa Preview, Timeline hay chỉnh sửa Text (§12)!
        return dlg

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        dedup_key: str = "",
        provider_name: str = "OpenAI API",
        model_id: str = "gpt-4.1",
        error_code: str = "HTTP 429",
        rate_kind: str = "quota_exhausted",
        stage_label: str = "03 · Dịch",
        completed_count: int = 0,
        pending_count: int = 0,
        summary_vi: str = "",
        technical_detail: str = "",
        masked_key: str = "",
        timestamp: str = "",
        on_change_key: Callable[[], None] | None = None,
        on_change_provider: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._dedup_key = dedup_key
        self._on_change_key = on_change_key
        self._on_change_provider = on_change_provider
        self._on_resume = on_resume

        self.setWindowTitle("Tạm dừng xử lý AI")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMinimumWidth(520)
        self.setStyleSheet(
            "QDialog { background-color: #111218; color: #F5F6FA; }"
            "QFrame#InfoBox { background-color: #171923; border: 1px solid #2A2D3D; border-radius: 10px; }"
            "QPushButton { background-color: #1C1F2B; border: 1px solid #2F3346; border-radius: 7px; "
            "color: #F5F6FA; font-size: 11.5px; font-weight: 600; padding: 6px 12px; min-height: 28px; }"
            "QPushButton:hover { border-color: #FF1744; background-color: #2B131D; }"
            "QPushButton#PrimaryBtn { background-color: #FF1744; border: none; color: #FFFFFF; font-weight: 700; }"
            "QPushButton#PrimaryBtn:hover { background-color: #FF3358; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # Header
        lbl_title = QLabel("Tạm dừng xử lý AI")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #FF4D6D;")
        root.addWidget(lbl_title)

        default_msg = (
            "OpenAI API không còn đủ credit để tiếp tục.\n"
            "Toàn bộ kết quả đã xử lý được giữ nguyên."
            if rate_kind == "quota_exhausted"
            else "Xử lý AI tạm dừng do lỗi kết nối dịch vụ.\nToàn bộ kết quả đã xử lý được giữ nguyên."
        )
        lbl_body = QLabel(summary_vi or default_msg)
        lbl_body.setWordWrap(True)
        lbl_body.setStyleSheet("font-size: 12.5px; color: #E5E7EB; line-height: 1.4;")
        root.addWidget(lbl_body)

        # Lưới thông tin chi tiết
        box = QFrame()
        box.setObjectName("InfoBox")
        grid = QGridLayout(box)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)

        self._lbl_done = QLabel(f"{completed_count} câu")
        self._lbl_pending = QLabel(f"{pending_count} câu")
        rows = [
            ("Nhà cung cấp:", QLabel(provider_name)),
            ("Model:", QLabel(model_id or "—")),
            ("Mã lỗi:", QLabel(error_code or "—")),
            ("Công đoạn bị ảnh hưởng:", QLabel(stage_label)),
            ("Số câu đã hoàn thành:", self._lbl_done),
            ("Số câu đang chờ:", self._lbl_pending),
            ("Định danh API Key:", QLabel(masked_key or "(đã che)")),
            ("Thời điểm xảy ra lỗi:", QLabel(timestamp or time.strftime("%Y-%m-%d %H:%M:%S"))),
        ]
        for idx, (k, val_lbl) in enumerate(rows):
            lk = QLabel(k)
            lk.setStyleSheet("color: #9CA3AF; font-size: 11.5px; background: transparent;")
            val_lbl.setStyleSheet("color: #F9FAFB; font-size: 11.5px; font-weight: 600; font-family: Consolas, monospace; background: transparent;")
            grid.addWidget(lk, idx, 0)
            grid.addWidget(val_lbl, idx, 1)
        root.addWidget(box)

        # Mục mở rộng: Xem chi tiết kỹ thuật (đã lọc sạch API Key)
        self.btn_tech = QPushButton("▸ Xem chi tiết kỹ thuật")
        self.btn_tech.setFlat(True)
        self.btn_tech.setStyleSheet(
            "QPushButton { text-align: left; color: #9CA3AF; border: none; background: transparent; padding: 2px 0; font-size: 11px; }"
        )
        self.btn_tech.clicked.connect(self._toggle_tech)
        root.addWidget(self.btn_tech)

        self.txt_tech = QTextEdit()
        self.txt_tech.setReadOnly(True)
        self.txt_tech.setVisible(False)
        self.txt_tech.setMaximumHeight(130)
        self.txt_tech.setPlainText(sanitize_log_text(technical_detail or "(Không có chi tiết bổ sung)"))
        self.txt_tech.setStyleSheet(
            "QTextEdit { background: #0B0C10; color: #D1D5DB; border: 1px solid #262837; border-radius: 6px; "
            "font-family: Consolas, monospace; font-size: 10.5px; }"
        )
        root.addWidget(self.txt_tech)

        # 5 nút hành động chuẩn (§12)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.btn_billing = QPushButton("Kiểm tra thanh toán")
        self.btn_billing.clicked.connect(self._open_billing)

        self.btn_change_key = QPushButton("Thay API Key")
        self.btn_change_key.clicked.connect(self._trigger_change_key)

        self.btn_change_provider = QPushButton("Đổi nhà cung cấp")
        self.btn_change_provider.clicked.connect(self._trigger_change_provider)

        self.btn_resume = QPushButton("Tiếp tục")
        self.btn_resume.setObjectName("PrimaryBtn")
        self.btn_resume.clicked.connect(self._trigger_resume)

        self.btn_close = QPushButton("Đóng")
        self.btn_close.clicked.connect(self.close)

        for b in (self.btn_billing, self.btn_change_key, self.btn_change_provider, self.btn_resume, self.btn_close):
            btn_row.addWidget(b)
        root.addLayout(btn_row)

    def update_counts(self, completed_count: int, pending_count: int) -> None:
        self._lbl_done.setText(f"{completed_count} câu")
        self._lbl_pending.setText(f"{pending_count} câu")

    def _toggle_tech(self) -> None:
        vis = not self.txt_tech.isVisible()
        self.txt_tech.setVisible(vis)
        self.btn_tech.setText(("▾ " if vis else "▸ ") + "Xem chi tiết kỹ thuật")
        self.adjustSize()

    def _open_billing(self) -> None:
        QDesktopServices.openUrl(QUrl(self.OPENAI_BILLING_URL))

    def _trigger_change_key(self) -> None:
        if self._on_change_key is not None:
            self._on_change_key()
        self.close()

    def _trigger_change_provider(self) -> None:
        if self._on_change_provider is not None:
            self._on_change_provider()
        self.close()

    def _trigger_resume(self) -> None:
        if self._on_resume is not None:
            self._on_resume()
        self.close()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._dedup_key and AIAPIErrorDialog._ACTIVE_INSTANCES.get(self._dedup_key) is self:
            AIAPIErrorDialog._ACTIVE_INSTANCES.pop(self._dedup_key, None)
        super().closeEvent(event)
