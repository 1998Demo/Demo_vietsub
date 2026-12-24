from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.license_manager import LicenseStatusSnapshot
from ui.widgets.premium_ui_kit import GradientProgressBar


class AccountCard(QFrame):
    """Account Card cố định ở đáy Sidebar trái: Avatar, Tên, Gói bản quyền, Key che, Đếm ngược, Tiến trình & Nút Gia hạn."""

    clicked = Signal()
    renew_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarAccountCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._collapsed = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)

        self.lbl_avatar = QLabel("D98")
        self.lbl_avatar.setFixedSize(34, 34)
        self.lbl_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_avatar.setStyleSheet(
            "background-color: #3478F6; color: #FFFFFF; border-radius: 17px; font-size: 12px; font-weight: 700;"
        )

        self._info_box = QWidget()
        self._info_box.setStyleSheet("background: transparent;")
        il = QVBoxLayout(self._info_box)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(1)

        self.lbl_name = QLabel("Khách (Chưa đăng nhập)")
        self.lbl_name.setStyleSheet("font-size: 12px; font-weight: 700;")
        self.lbl_plan = QLabel("Chưa kích hoạt · Nhấn để đăng nhập")
        self.lbl_plan.setStyleSheet("color: #A6B0C3; font-size: 11px;")
        il.addWidget(self.lbl_name)
        il.addWidget(self.lbl_plan)

        top.addWidget(self.lbl_avatar)
        top.addWidget(self._info_box, 1)
        lay.addLayout(top)

        self._detail_box = QWidget()
        self._detail_box.setStyleSheet("background: transparent;")
        dl = QVBoxLayout(self._detail_box)
        dl.setContentsMargins(0, 2, 0, 0)
        dl.setSpacing(5)

        self.lbl_key = QLabel("Key: Chưa kích hoạt")
        self.lbl_key.setStyleSheet("color: #A6B0C3; font-size: 10px;")
        self.lbl_countdown = QLabel("Chưa kích hoạt bản quyền")
        self.lbl_countdown.setStyleSheet("color: #22C7D9; font-size: 11px; font-weight: 600;")
        self.bar_expiry = GradientProgressBar("#3478F6", "#22C7D9", height=5)

        self.btn_renew = QPushButton("Quản lý / Gia hạn")
        self.btn_renew.setFixedHeight(26)
        self.btn_renew.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_renew.setStyleSheet(
            "QPushButton { background-color: rgba(52, 120, 246, 0.16); color: #5290FF; "
            "border: 1px solid rgba(52, 120, 246, 0.4); border-radius: 6px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background-color: #3478F6; color: #FFFFFF; }"
        )
        self.btn_renew.clicked.connect(self.renew_clicked.emit)

        dl.addWidget(self.lbl_key)
        dl.addWidget(self.lbl_countdown)
        dl.addWidget(self.bar_expiry)
        dl.addWidget(self.btn_renew)
        lay.addWidget(self._detail_box)

        self.setStyleSheet(
            "QFrame#SidebarAccountCard { background-color: rgba(255,255,255,0.04); "
            "border: 1px solid rgba(255,255,255,0.10); border-radius: 10px; }"
            "QFrame#SidebarAccountCard:hover { border-color: #3478F6; }"
        )

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self._info_box.setVisible(not self._collapsed)
        self._detail_box.setVisible(not self._collapsed)

    def update_snapshot(self, snap: LicenseStatusSnapshot) -> None:
        initials = "".join(w[0].upper() for w in (snap.full_name or "D98").split()[:2]) or "D98"
        self.lbl_avatar.setText(initials[:2])
        self.lbl_name.setText(snap.full_name)
        if snap.signed_in:
            badge = "✓ Đã xác minh" if snap.verified else "Chưa kích hoạt"
            self.lbl_plan.setText(f"{snap.plan_name} · {badge}")
            self.lbl_key.setText(f"Key: {snap.masked_key}")
            self.lbl_countdown.setText(snap.countdown_text)
            col = "#EF4444" if snap.is_expired else ("#F59E0B" if snap.reminder_level in ("24h", "1h", "3d") else "#22C55E")
            self.lbl_countdown.setStyleSheet(f"color: {col}; font-size: 11px; font-weight: 600;")
            self.bar_expiry.set_value(snap.progress_pct)
            self.btn_renew.setText("Gia hạn bản quyền" if snap.plan_id else "Kích hoạt bản quyền")
        else:
            self.lbl_plan.setText("Nhấn để đăng nhập / kích hoạt")
            self.lbl_key.setText("Key: Chưa kích hoạt")
            self.lbl_countdown.setText("Chế độ dùng thử cục bộ")
            self.lbl_countdown.setStyleSheet("color: #A6B0C3; font-size: 11px;")
            self.bar_expiry.set_value(0.0)
            self.btn_renew.setText("Đăng nhập / Kích hoạt")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)
