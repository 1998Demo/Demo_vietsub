from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.branding import get_branding
from core.license_manager import LICENSE_PLANS, LicenseManager, mask_license_key
from ui.theme import apply_dark_table_theme


class AccountLicenseDialog(QDialog):
    """Cửa sổ Quản lý Tài khoản khách hàng, Đăng nhập/Đăng ký, Kích hoạt Bản quyền & Quản trị Admin."""

    status_changed = Signal()

    def __init__(self, license_mgr: LicenseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mgr = license_mgr
        self.setWindowTitle(f"Tài khoản & Bản quyền — {get_branding().app_name}")
        self.setMinimumSize(640, 500)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        lbl_h = QLabel(f"<b style='font-size:18px;'>Tài khoản &amp; Bản quyền Thương mại</b><br>"
                       f"<span style='color:#A6B0C3; font-size:12px;'>Mã thiết bị hiện tại: {self.mgr.device_id} · Tách biệt hoàn toàn với Gemini API Key.</span>")
        lay.addWidget(lbl_h)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_account_tab(), "Tài khoản & Kích hoạt")
        self.tabs.addTab(self._build_login_register_tab(), "Đăng nhập / Đăng ký")
        self.tabs.addTab(self._build_admin_tab(), "Quản trị bản quyền (Admin)")
        lay.addWidget(self.tabs, 1)

        self.refresh_all()

    def _build_account_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        self.lbl_acc_summary = QLabel()
        self.lbl_acc_summary.setWordWrap(True)
        self.lbl_acc_summary.setStyleSheet("background-color: rgba(255,255,255,0.04); border: 1px solid #2B3548; border-radius: 10px; padding: 14px; font-size: 13px;")
        lay.addWidget(self.lbl_acc_summary)

        act_row = QHBoxLayout()
        self.edt_license_key = QLineEdit()
        self.edt_license_key.setFixedHeight(38)
        self.edt_license_key.setPlaceholderText("Nhập mã bản quyền (VD: D98-XXXX-XXXX-XXXX-XXXX)...")
        btn_act = QPushButton("Kích hoạt bản quyền")
        btn_act.setProperty("primary", True)
        btn_act.setFixedHeight(38)
        btn_act.clicked.connect(self._do_activate)
        act_row.addWidget(self.edt_license_key, 1)
        act_row.addWidget(btn_act)
        lay.addLayout(act_row)

        # Đổi mật khẩu + Đăng xuất
        pw_row = QHBoxLayout()
        self.edt_old_pw = QLineEdit()
        self.edt_old_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_old_pw.setPlaceholderText("Mật khẩu cũ")
        self.edt_new_pw = QLineEdit()
        self.edt_new_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_new_pw.setPlaceholderText("Mật khẩu mới (>= 6 ký tự)")
        btn_chpw = QPushButton("Đổi mật khẩu")
        btn_chpw.clicked.connect(self._do_change_pw)
        btn_logout = QPushButton("Đăng xuất")
        btn_logout.clicked.connect(self._do_logout)
        for x in (self.edt_old_pw, self.edt_new_pw, btn_chpw, btn_logout):
            pw_row.addWidget(x)
        lay.addLayout(pw_row)
        lay.addStretch(1)
        return w

    def _build_login_register_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        form = QFormLayout()
        self.edt_email = QLineEdit()
        self.edt_email.setPlaceholderText("khachhang@email.com")
        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("Họ tên (dùng khi đăng ký mới)")
        self.edt_pw = QLineEdit()
        self.edt_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_pw.setPlaceholderText("Mật khẩu (>= 6 ký tự)")

        self.chk_show_pw = QCheckBox("Hiện mật khẩu")
        self.chk_show_pw.toggled.connect(
            lambda ch: self.edt_pw.setEchoMode(QLineEdit.EchoMode.Normal if ch else QLineEdit.EchoMode.Password)
        )
        self.chk_remember = QCheckBox("Ghi nhớ đăng nhập trên thiết bị này")
        self.chk_remember.setChecked(True)

        form.addRow("Email:", self.edt_email)
        form.addRow("Họ tên:", self.edt_name)
        form.addRow("Mật khẩu:", self.edt_pw)
        form.addRow("", self.chk_show_pw)
        form.addRow("", self.chk_remember)
        lay.addLayout(form)

        row = QHBoxLayout()
        btn_login = QPushButton("Đăng nhập")
        btn_login.setProperty("primary", True)
        btn_login.setFixedHeight(38)
        btn_login.clicked.connect(self._do_login)

        btn_reg = QPushButton("Đăng ký tài khoản mới")
        btn_reg.setFixedHeight(38)
        btn_reg.clicked.connect(self._do_register)

        row.addWidget(btn_login, 1)
        row.addWidget(btn_reg, 1)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _build_admin_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        gen_row = QHBoxLayout()
        self.cmb_admin_plan = QComboBox()
        for pid, meta in LICENSE_PLANS.items():
            self.cmb_admin_plan.addItem(f"{meta['name']} ({meta['max_devices']} thiết bị)", pid)
        self.spn_admin_cnt = QSpinBox()
        self.spn_admin_cnt.setRange(1, 50)
        self.spn_admin_cnt.setValue(1)
        btn_gen = QPushButton("Tạo Key bản quyền")
        btn_gen.setProperty("primary", True)
        btn_gen.clicked.connect(self._admin_gen_keys)
        gen_row.addWidget(self.cmb_admin_plan, 1)
        gen_row.addWidget(QLabel("Số lượng:"))
        gen_row.addWidget(self.spn_admin_cnt)
        gen_row.addWidget(btn_gen)
        lay.addLayout(gen_row)

        self.tbl_keys = QTableWidget(0, 5)
        self.tbl_keys.setHorizontalHeaderLabels(["Mã Key", "Gói", "Trạng thái", "Khách hàng", "Hết hạn"])
        self.tbl_keys.horizontalHeader().setStretchLastSection(True)
        self.tbl_keys.verticalHeader().setVisible(False)
        self.tbl_keys.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        apply_dark_table_theme(self.tbl_keys)
        lay.addWidget(self.tbl_keys, 1)

        act = QHBoxLayout()
        btn_renew30 = QPushButton("Gia hạn +30 ngày")
        btn_renew30.clicked.connect(self._admin_renew_selected)
        btn_reset_dev = QPushButton("Reset thiết bị")
        btn_reset_dev.clicked.connect(self._admin_reset_devices)
        btn_revoke = QPushButton("Thu hồi Key")
        btn_revoke.clicked.connect(self._admin_revoke_selected)
        for b in (btn_renew30, btn_reset_dev, btn_revoke):
            act.addWidget(b)
        act.addStretch(1)
        lay.addLayout(act)
        return w

    def refresh_all(self) -> None:
        snap = self.mgr.get_current_status()
        if snap.signed_in:
            self.lbl_acc_summary.setText(
                f"<b>Họ tên:</b> {snap.full_name} &nbsp;|&nbsp; <b>Email:</b> {snap.email}<br>"
                f"<b>Mã khách hàng:</b> {snap.customer_id}<br>"
                f"<b>Gói bản quyền:</b> {snap.plan_name} &nbsp;|&nbsp; <b>Key:</b> {snap.masked_key}<br>"
                f"<b>Thời hạn:</b> {snap.countdown_text} &nbsp;|&nbsp; <b>Thiết bị:</b> {snap.devices_used}/{snap.max_devices}"
            )
        else:
            self.lbl_acc_summary.setText("<b>Chưa đăng nhập tài khoản khách hàng.</b><br>Chuyển sang tab 'Đăng nhập / Đăng ký' để tạo tài khoản hoặc đăng nhập.")

        keys = self.mgr.list_all_keys()
        self.tbl_keys.setRowCount(0)
        for k in keys:
            r = self.tbl_keys.rowCount()
            self.tbl_keys.insertRow(r)
            for c, val in enumerate((k["license_key"], k["plan_id"], k["status"], k["assigned_customer_id"] or "—", k["expires_at"] or "—")):
                it = QTableWidgetItem(str(val))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_keys.setItem(r, c, it)

    def _do_login(self) -> None:
        ok, msg = self.mgr.login_customer(self.edt_email.text(), self.edt_pw.text(), self.chk_remember.isChecked())
        QMessageBox.information(self, "Đăng nhập", msg) if ok else QMessageBox.warning(self, "Đăng nhập", msg)
        if ok:
            self.refresh_all()
            self.tabs.setCurrentIndex(0)
            self.status_changed.emit()

    def _do_register(self) -> None:
        ok, msg, _ = self.mgr.register_customer(self.edt_email.text(), self.edt_name.text(), self.edt_pw.text())
        QMessageBox.information(self, "Đăng ký", msg) if ok else QMessageBox.warning(self, "Đăng ký", msg)
        if ok:
            self.refresh_all()
            self.tabs.setCurrentIndex(0)
            self.status_changed.emit()

    def _do_activate(self) -> None:
        ok, msg = self.mgr.activate_license(self.edt_license_key.text())
        QMessageBox.information(self, "Kích hoạt bản quyền", msg) if ok else QMessageBox.warning(self, "Kích hoạt bản quyền", msg)
        if ok:
            self.edt_license_key.clear()
            self.refresh_all()
            self.status_changed.emit()

    def _do_change_pw(self) -> None:
        snap = self.mgr.get_current_status()
        if not snap.signed_in:
            return
        ok, msg = self.mgr.change_password(snap.customer_id, self.edt_old_pw.text(), self.edt_new_pw.text())
        QMessageBox.information(self, "Đổi mật khẩu", msg) if ok else QMessageBox.warning(self, "Đổi mật khẩu", msg)

    def _do_logout(self) -> None:
        self.mgr.logout()
        self.refresh_all()
        self.status_changed.emit()

    def _selected_admin_key(self) -> str:
        r = self.tbl_keys.currentRow()
        if r >= 0 and self.tbl_keys.item(r, 0):
            return self.tbl_keys.item(r, 0).text()
        return ""

    def _admin_gen_keys(self) -> None:
        pid = str(self.cmb_admin_plan.currentData() or "plan_30d")
        keys = self.mgr.generate_license_keys(pid, self.spn_admin_cnt.value())
        self.refresh_all()
        if keys:
            self.edt_license_key.setText(keys[0])
            QMessageBox.information(self, "Đã tạo Key", f"Đã tạo {len(keys)} mã bản quyền mới:\n" + "\n".join(keys[:5]))

    def _admin_renew_selected(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.renew_license(k, 30)
        self.refresh_all()
        self.status_changed.emit()
        QMessageBox.information(self, "Gia hạn", msg) if ok else QMessageBox.warning(self, "Gia hạn", msg)

    def _admin_reset_devices(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.reset_license_devices(k)
        self.refresh_all()
        QMessageBox.information(self, "Reset thiết bị", msg)

    def _admin_revoke_selected(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.revoke_license(k)
        self.refresh_all()
        self.status_changed.emit()
        QMessageBox.information(self, "Thu hồi Key", msg)
