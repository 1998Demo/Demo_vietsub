from __future__ import annotations

import csv
import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.branding import get_app_icon, get_branding, render_brand_logo_pixmap
from core.license_manager import LICENSE_PLANS, LicenseManager, _parse_iso, _utc_now
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme
from ui.widgets.premium_ui_kit import PREMIUM_PALETTE, show_toast

_STATUS_VI: dict[str, tuple[str, str]] = {
    "unused": ("Chưa sử dụng", "#94A3B8"),
    "active": ("Đang hoạt động", "#25D695"),
    "expired": ("Đã hết hạn", "#FF365D"),
    "revoked": ("Đã thu hồi", "#EF4444"),
}


def format_vn_datetime(iso_str: str) -> str:
    """Định dạng thời gian chuẩn DD/MM/YYYY - HH:mm theo giờ địa phương."""
    s = (iso_str or "").strip()
    if not s:
        return "—"
    try:
        dt = _parse_iso(s).astimezone()
        return dt.strftime("%d/%m/%Y - %H:%M")
    except Exception:
        return s[:16].replace("T", " - ")


def format_remaining_vi(plan_id: str, status: str, expires_at: str) -> str:
    if status == "revoked":
        return "Đã thu hồi"
    if status == "unused" or not expires_at:
        return "Chưa kích hoạt"
    if plan_id == "lifetime":
        return "Vĩnh viễn"
    try:
        exp = _parse_iso(expires_at)
        secs = int((exp - _utc_now()).total_seconds())
        if secs <= 0:
            return "Đã hết hạn"
        d = secs // 86400
        h = (secs % 86400) // 3600
        m = (secs % 3600) // 60
        return f"Còn {d} ngày {h:02d}g {m:02d}p"
    except Exception:
        return "—"


def format_plan_vi(plan_id: str) -> str:
    meta = LICENSE_PLANS.get(plan_id)
    if meta:
        return str(meta["name"])
    return plan_id


def _copy_to_clipboard(text: str) -> None:
    cb = QApplication.clipboard()
    if cb is not None:
        cb.setText((text or "").strip())


class _CreatedKeysDialog(QDialog):
    """Hộp thoại kết quả tạo Key mới: hiện đầy đủ mã key, sao chép từng key / đã chọn / tất cả / thông tin & xuất TXT/Excel."""

    def __init__(self, keys: list[str], plan_id: str, created_at_str: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._keys = list(keys)
        self._plan_id = plan_id
        self._plan_meta = LICENSE_PLANS.get(plan_id, {"name": plan_id, "days": 30, "max_devices": 1})
        self._created_str = created_at_str

        self.setWindowTitle(f"Tạo mã bản quyền thành công ({len(keys)} key) — Demo98 VietSub")
        self.setMinimumSize(700, 420)
        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QPushButton {{ background-color: {p['bg_card']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 12px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background-color: {p['bg_hover']}; border-color: {p['accent_red']}; }}
            QPushButton[primary="true"] {{ background-color: {p['accent_red']}; border-color: {p['accent_red_light']}; color: #FFFFFF; }}
            QPushButton[primary="true"]:hover {{ background-color: {p['accent_red_light']}; }}
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        dur_txt = "Vĩnh viễn" if plan_id == "lifetime" else f"{self._plan_meta['days']} ngày"
        lbl_info = QLabel(
            f"<b style='font-size:15px; color:#25D695;'>Đã tạo thành công {len(keys)} mã bản quyền!</b><br>"
            f"<span style='color:#A0A6B8; font-size:12px;'>Gói: <b>{self._plan_meta['name']}</b> · "
            f"Thời hạn: <b>{dur_txt}</b> · Số thiết bị: <b>{self._plan_meta['max_devices']}</b> · "
            f"Ngày tạo: <b>{created_at_str}</b></span>"
        )
        lay.addWidget(lbl_info)

        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels(["STT", "Mã bản quyền đầy đủ", "Sao chép"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(40)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.tbl.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tbl.setColumnWidth(0, 48)
        self.tbl.setColumnWidth(2, 110)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        apply_dark_table_theme(self.tbl)

        mono = QFont("Consolas", 11)
        mono.setBold(True)
        for idx, k in enumerate(self._keys, 1):
            r = self.tbl.rowCount()
            self.tbl.insertRow(r)
            it0 = QTableWidgetItem(str(idx))
            it0.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it0.setFlags(it0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it1 = QTableWidgetItem(k)
            it1.setFont(mono)
            it1.setForeground(QColor("#22D3EE"))
            it1.setFlags(it1.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl.setItem(r, 0, it0)
            self.tbl.setItem(r, 1, it1)

            btn_cp = QPushButton(" Sao chép")
            btn_cp.setIcon(make_svg_icon("copy", "#F5F6FA", 14))
            btn_cp.setFixedHeight(28)
            btn_cp.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_cp.clicked.connect(lambda _c=False, _k=k, _b=btn_cp: self._copy_one(_k, _b))
            self.tbl.setCellWidget(r, 2, btn_cp)
        lay.addWidget(self.tbl, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_cp_sel = QPushButton("Sao chép các key đã chọn")
        btn_cp_sel.setFixedHeight(34)
        btn_cp_sel.clicked.connect(self._copy_selected)

        btn_cp_all = QPushButton("Sao chép tất cả Key")
        btn_cp_all.setProperty("primary", True)
        btn_cp_all.setFixedHeight(34)
        btn_cp_all.clicked.connect(self._copy_all_keys)

        btn_cp_info = QPushButton("Sao chép toàn bộ thông tin")
        btn_cp_info.setFixedHeight(34)
        btn_cp_info.clicked.connect(self._copy_full_info)

        btn_exp = QPushButton("Xuất TXT / Excel")
        btn_exp.setFixedHeight(34)
        btn_exp.clicked.connect(self._export_keys)

        btn_ok = QPushButton("Đóng")
        btn_ok.setFixedHeight(34)
        btn_ok.clicked.connect(self.accept)

        for b in (btn_cp_sel, btn_cp_all, btn_cp_info, btn_exp, btn_ok):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(b)
        lay.addLayout(row)

    def _copy_one(self, key: str, btn: QPushButton) -> None:
        _copy_to_clipboard(key)
        btn.setText(" ✓ Đã chép")
        btn.setStyleSheet("background-color: rgba(37, 214, 149, 0.18); color: #25D695; border: 1px solid #25D695; border-radius: 6px;")
        show_toast(self, "Đã sao chép mã bản quyền", "success", duration_ms=2000)
        QTimer.singleShot(2000, lambda: self._reset_btn(btn))

    @staticmethod
    def _reset_btn(btn: QPushButton) -> None:
        try:
            btn.setText(" Sao chép")
            btn.setStyleSheet("")
        except RuntimeError:
            pass

    def _copy_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl.selectionModel().selectedRows()})
        sel_keys = [self._keys[r] for r in rows if 0 <= r < len(self._keys)]
        if not sel_keys:
            sel_keys = self._keys[:1]
        _copy_to_clipboard("\n".join(sel_keys))
        show_toast(self, f"Đã sao chép {len(sel_keys)} mã bản quyền.", "success", duration_ms=2000)

    def _copy_all_keys(self) -> None:
        _copy_to_clipboard("\n".join(self._keys))
        show_toast(self, f"Đã sao chép toàn bộ {len(self._keys)} mã bản quyền.", "success", duration_ms=2000)

    def _copy_full_info(self) -> None:
        dur = "Vĩnh viễn" if self._plan_id == "lifetime" else f"{self._plan_meta['days']} ngày"
        lines = [
            f"Demo98 VietSub — Thông tin Bản quyền ({self._plan_meta['name']})",
            f"Thời hạn: {dur} | Thiết bị tối đa: {self._plan_meta['max_devices']} | Ngày tạo: {self._created_str}",
            "-" * 48,
            *self._keys,
        ]
        _copy_to_clipboard("\n".join(lines))
        show_toast(self, "Đã sao chép toàn bộ thông tin bản quyền.", "success", duration_ms=2000)

    def _export_keys(self) -> None:
        path, flt = QFileDialog.getSaveFileName(
            self,
            "Xuất danh sách mã bản quyền",
            f"Demo98_Keys_{self._plan_id}.txt",
            "Text (*.txt);;Excel CSV (*.csv)",
        )
        if not path:
            return
        fp = Path(path)
        if fp.suffix.lower() == ".csv" or "CSV" in flt:
            with fp.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["STT", "Mã Key", "Gói bản quyền", "Thời hạn (ngày)", "Số thiết bị", "Ngày tạo"])
                for idx, k in enumerate(self._keys, 1):
                    w.writerow([idx, k, self._plan_meta["name"], self._plan_meta["days"], self._plan_meta["max_devices"], self._created_str])
        else:
            fp.write_text("\n".join(self._keys) + "\n", encoding="utf-8")
        show_toast(self, f"Đã xuất {len(self._keys)} mã bản quyền ra {fp.name}.", "success")


class AccountLicenseDialog(QDialog):
    """Cửa sổ Quản lý Tài khoản khách hàng, Kích hoạt Bản quyền & Quản trị Bản quyền (Admin 1000x650px)."""

    status_changed = Signal()

    def __init__(self, license_mgr: LicenseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mgr = license_mgr
        self._all_key_rows: list[dict[str, Any]] = []
        self._filtered_rows: list[dict[str, Any]] = []

        self.setWindowTitle(f"Tài khoản & Quản trị Bản quyền — {get_branding().app_name}")
        self.setWindowIcon(get_app_icon())
        self.resize(1040, 660)
        self.setMinimumSize(860, 560)

        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
                font-family: {p['font_family']};
            }}
            QPushButton {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background-color: {p['bg_hover']}; border-color: {p['accent_red']}; }}
            QPushButton[primary="true"] {{
                background-color: {p['accent_red']};
                border: 1px solid {p['accent_red_light']};
                color: #FFFFFF;
                font-weight: 700;
            }}
            QPushButton[primary="true"]:hover {{ background-color: {p['accent_red_light']}; }}
            QPushButton[danger="true"] {{
                background-color: rgba(255, 0, 60, 0.12);
                border: 1px solid rgba(255, 0, 60, 0.45);
                color: {p['accent_red_light']};
            }}
            QPushButton[danger="true"]:hover {{ background-color: {p['accent_red']}; color: #FFFFFF; }}
            QLineEdit, QComboBox, QSpinBox {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 5px 10px;
                font-size: 13px;
            }}
            QLineEdit:focus, QComboBox:focus {{ border-color: {p['accent_red']}; }}
            QTabWidget::pane {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 10px;
                top: -1px;
            }}
            QTabBar::tab {{
                background-color: {p['bg_nav']};
                color: {p['text_secondary']};
                border: 1px solid {p['border']};
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 8px 16px;
                margin-right: 4px;
                font-size: 13px;
                font-weight: 600;
            }}
            QTabBar::tab:hover {{
                background-color: {p['bg_hover']};
                color: {p['text_primary']};
            }}
            QTabBar::tab:selected {{
                background-color: {p['bg_card']};
                color: #FFFFFF;
                border-bottom: 2px solid {p['accent_red']};
            }}
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        lbl_logo = QLabel()
        lbl_logo.setFixedSize(46, 46)
        lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_logo.setStyleSheet("background: transparent; border: none;")
        lbl_logo.setPixmap(render_brand_logo_pixmap(46))
        lbl_h = QLabel(
            f"<b style='font-size:20px; color:#F5F6FA;'>Tài khoản &amp; Quản trị Bản quyền</b><br>"
            f"<span style='color:#A0A6B8; font-size:12px;'>Mã thiết bị: {self.mgr.device_id} · Tách biệt hoàn toàn với Gemini API Key.</span>"
        )
        hdr_row.addWidget(lbl_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr_row.addWidget(lbl_h, 1, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(hdr_row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_account_tab(), "Tài khoản && Kích hoạt")
        self.tabs.addTab(self._build_login_register_tab(), "Đăng nhập / Đăng ký")
        self.tabs.addTab(self._build_admin_tab(), "Quản trị bản quyền (Admin)")
        lay.addWidget(self.tabs, 1)

        self.refresh_all()

    # ------------------------------------------------------------------
    # TAB 1: TÀI KHOẢN & KÍCH HOẠT
    # ------------------------------------------------------------------
    def _build_account_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(12)

        self.lbl_acc_summary = QLabel()
        self.lbl_acc_summary.setWordWrap(True)
        self.lbl_acc_summary.setStyleSheet(
            "background-color: #181A22; border: 1px solid #2C2F3A; border-radius: 12px; padding: 16px; font-size: 13px;"
        )
        lay.addWidget(self.lbl_acc_summary)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.edt_license_key = QLineEdit()
        self.edt_license_key.setFixedHeight(38)
        self.edt_license_key.setPlaceholderText("Nhập mã bản quyền (VD: D98-XXXX-XXXX-XXXX-XXXX)...")
        btn_act = QPushButton("Kích hoạt bản quyền")
        btn_act.setProperty("primary", True)
        btn_act.setFixedHeight(38)
        btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_act.clicked.connect(self._do_activate)
        act_row.addWidget(self.edt_license_key, 1)
        act_row.addWidget(btn_act)
        lay.addLayout(act_row)

        pw_row = QHBoxLayout()
        pw_row.setSpacing(8)
        self.edt_old_pw = QLineEdit()
        self.edt_old_pw.setFixedHeight(36)
        self.edt_old_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_old_pw.setPlaceholderText("Mật khẩu cũ")
        self.edt_new_pw = QLineEdit()
        self.edt_new_pw.setFixedHeight(36)
        self.edt_new_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_new_pw.setPlaceholderText("Mật khẩu mới (>= 6 ký tự)")
        btn_chpw = QPushButton("Đổi mật khẩu")
        btn_chpw.setFixedHeight(36)
        btn_chpw.clicked.connect(self._do_change_pw)
        btn_logout = QPushButton("Đăng xuất")
        btn_logout.setFixedHeight(36)
        btn_logout.clicked.connect(self._do_logout)
        for x in (self.edt_old_pw, self.edt_new_pw, btn_chpw, btn_logout):
            pw_row.addWidget(x)
        lay.addLayout(pw_row)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    # TAB 2: ĐĂNG NHẬP / ĐĂNG KÝ
    # ------------------------------------------------------------------
    def _build_login_register_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        self.edt_email = QLineEdit()
        self.edt_email.setFixedHeight(36)
        self.edt_email.setPlaceholderText("khachhang@email.com")
        self.edt_name = QLineEdit()
        self.edt_name.setFixedHeight(36)
        self.edt_name.setPlaceholderText("Họ tên (dùng khi đăng ký mới)")
        self.edt_pw = QLineEdit()
        self.edt_pw.setFixedHeight(36)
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
        row.setSpacing(10)
        btn_login = QPushButton("Đăng nhập")
        btn_login.setProperty("primary", True)
        btn_login.setFixedHeight(40)
        btn_login.clicked.connect(self._do_login)

        btn_reg = QPushButton("Đăng ký tài khoản mới")
        btn_reg.setFixedHeight(40)
        btn_reg.clicked.connect(self._do_register)

        row.addWidget(btn_login, 1)
        row.addWidget(btn_reg, 1)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    # TAB 3: QUẢN TRỊ BẢN QUYỀN (ADMIN) — 10 CỘT ĐẦY ĐỦ MÃ KEY + COPY 1 CHẠM
    # ------------------------------------------------------------------
    def _build_admin_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(10)

        # Hàng 1: Tạo Key + Tìm kiếm theo Mã Key / Khách hàng / Mã KH
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.cmb_admin_plan = QComboBox()
        self.cmb_admin_plan.setFixedHeight(36)
        self.cmb_admin_plan.setMinimumWidth(210)
        for pid, meta in LICENSE_PLANS.items():
            self.cmb_admin_plan.addItem(f"{meta['name']} ({meta['max_devices']} TB)", pid)

        self.spn_admin_cnt = QSpinBox()
        self.spn_admin_cnt.setFixedHeight(36)
        self.spn_admin_cnt.setRange(1, 100)
        self.spn_admin_cnt.setValue(1)

        btn_gen = QPushButton("  Tạo Key bản quyền")
        btn_gen.setProperty("primary", True)
        btn_gen.setIcon(make_svg_icon("sparkles", "#FFFFFF", 15))
        btn_gen.setFixedHeight(36)
        btn_gen.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_gen.clicked.connect(self._admin_gen_keys)

        self.edt_admin_search = QLineEdit()
        self.edt_admin_search.setFixedHeight(36)
        self.edt_admin_search.setPlaceholderText("Tìm theo Mã Key, tên khách hàng hoặc mã KH...")
        self.edt_admin_search.textChanged.connect(self._render_admin_table)

        top_row.addWidget(self.cmb_admin_plan)
        top_row.addWidget(QLabel("SL:"))
        top_row.addWidget(self.spn_admin_cnt)
        top_row.addWidget(btn_gen)
        top_row.addSpacing(8)
        top_row.addWidget(self.edt_admin_search, 1)
        lay.addLayout(top_row)

        # Bảng 10 cột chuẩn — KHÔNG rút gọn Mã Key, cho kéo rộng từng cột, hỗ trợ Ctrl+C & chuột phải
        self.tbl_keys = QTableWidget(0, 10)
        self.tbl_keys.setHorizontalHeaderLabels([
            "STT",
            "Mã Key",
            "Chép",
            "Gói bản quyền",
            "Trạng thái",
            "Khách hàng",
            "Ngày kích hoạt",
            "Ngày hết hạn",
            "Thời gian còn lại",
            "Thiết bị",
        ])
        self.tbl_keys.verticalHeader().setVisible(False)
        self.tbl_keys.verticalHeader().setDefaultSectionSize(42)
        self.tbl_keys.setAlternatingRowColors(True)
        self.tbl_keys.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_keys.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.tbl_keys.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tbl_keys.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_keys.customContextMenuRequested.connect(self._show_table_context_menu)

        hdr = self.tbl_keys.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(True)
        self.tbl_keys.setColumnWidth(0, 44)   # STT
        self.tbl_keys.setColumnWidth(1, 235)  # Mã Key đầy đủ không bị ...
        self.tbl_keys.setColumnWidth(2, 54)   # Icon Sao chép
        self.tbl_keys.setColumnWidth(3, 150)  # Gói bản quyền
        self.tbl_keys.setColumnWidth(4, 118)  # Trạng thái
        self.tbl_keys.setColumnWidth(5, 145)  # Khách hàng
        self.tbl_keys.setColumnWidth(6, 132)  # Ngày kích hoạt
        self.tbl_keys.setColumnWidth(7, 132)  # Ngày hết hạn
        self.tbl_keys.setColumnWidth(8, 130)  # Thời gian còn lại
        self.tbl_keys.setColumnWidth(9, 68)   # Thiết bị
        apply_dark_table_theme(self.tbl_keys)
        lay.addWidget(self.tbl_keys, 1)

        # Phím tắt Ctrl+C sao chép chính xác key gốc của các dòng đang chọn
        self._sc_copy = QShortcut(QKeySequence.StandardKey.Copy, self.tbl_keys)
        self._sc_copy.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._sc_copy.activated.connect(self._admin_copy_selected_keys)

        # Thanh chức năng phía dưới: 6 nút chuẩn theo yêu cầu
        act = QHBoxLayout()
        act.setSpacing(8)

        self.btn_copy_key = QPushButton("  Sao chép Key")
        self.btn_copy_key.setProperty("primary", True)
        self.btn_copy_key.setIcon(make_svg_icon("copy", "#FFFFFF", 15))
        self.btn_copy_key.setFixedHeight(36)
        self.btn_copy_key.clicked.connect(self._admin_copy_selected_keys)

        self.btn_copy_info = QPushButton("Sao chép thông tin")
        self.btn_copy_info.setFixedHeight(36)
        self.btn_copy_info.clicked.connect(self._admin_copy_selected_info)

        self.btn_renew30 = QPushButton("Gia hạn (+30 ngày)")
        self.btn_renew30.setFixedHeight(36)
        self.btn_renew30.clicked.connect(self._admin_renew_selected)

        self.btn_reset_dev = QPushButton("Reset thiết bị")
        self.btn_reset_dev.setFixedHeight(36)
        self.btn_reset_dev.clicked.connect(self._admin_reset_devices)

        self.btn_revoke = QPushButton("Thu hồi Key")
        self.btn_revoke.setProperty("danger", True)
        self.btn_revoke.setFixedHeight(36)
        self.btn_revoke.clicked.connect(self._admin_revoke_selected)

        self.btn_export_list = QPushButton("Xuất danh sách")
        self.btn_export_list.setFixedHeight(36)
        self.btn_export_list.clicked.connect(self._admin_export_list)

        for b in (
            self.btn_copy_key,
            self.btn_copy_info,
            self.btn_renew30,
            self.btn_reset_dev,
            self.btn_revoke,
            self.btn_export_list,
        ):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            act.addWidget(b)
        act.addStretch(1)
        lay.addLayout(act)
        return w

    # ------------------------------------------------------------------
    # NẠP & LỌC BẢNG QUẢN TRỊ BẢN QUYỀN
    # ------------------------------------------------------------------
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
            self.lbl_acc_summary.setText(
                "<b>Chưa đăng nhập tài khoản khách hàng.</b><br>"
                "Chuyển sang tab 'Đăng nhập / Đăng ký' để tạo tài khoản hoặc đăng nhập."
            )

        self._all_key_rows = self.mgr.list_all_keys()
        self._render_admin_table()

    def _render_admin_table(self) -> None:
        q = self.edt_admin_search.text().strip().lower() if hasattr(self, "edt_admin_search") else ""
        filtered: list[dict[str, Any]] = []
        for k in self._all_key_rows:
            if q:
                hay = " ".join([
                    str(k.get("license_key") or ""),
                    str(k.get("customer_name") or ""),
                    str(k.get("customer_email") or ""),
                    str(k.get("assigned_customer_id") or ""),
                    format_plan_vi(str(k.get("plan_id") or "")),
                ]).lower()
                if q not in hay:
                    continue
            filtered.append(k)

        self._filtered_rows = filtered
        self.tbl_keys.setRowCount(0)

        mono_font = QFont("Consolas", 10)
        mono_font.setBold(True)

        for idx, k in enumerate(filtered, 1):
            r = self.tbl_keys.rowCount()
            self.tbl_keys.insertRow(r)

            raw_key = str(k.get("license_key") or "").strip()
            plan_id = str(k.get("plan_id") or "")
            raw_status = str(k.get("status") or "unused")
            # Nếu đang active nhưng đã hết hạn -> hiển thị "Đã hết hạn"
            rem_txt = format_remaining_vi(plan_id, raw_status, str(k.get("expires_at") or ""))
            eff_status = "expired" if (raw_status == "active" and rem_txt == "Đã hết hạn") else raw_status
            st_vi, st_col = _STATUS_VI.get(eff_status, (eff_status, "#A0A6B8"))

            cust_name = str(k.get("customer_name") or "").strip()
            cust_id = str(k.get("assigned_customer_id") or "").strip()
            cust_txt = f"{cust_name} ({cust_id})" if (cust_name and cust_id) else (cust_id or "—")

            act_txt = format_vn_datetime(str(k.get("activated_at") or ""))
            exp_txt = "Vĩnh viễn" if (plan_id == "lifetime" and raw_status == "active") else format_vn_datetime(str(k.get("expires_at") or ""))
            dev_txt = f"{int(k.get('devices_used') or 0)}/{int(k.get('max_devices') or 1)}"

            # 0: STT
            it_stt = QTableWidgetItem(str(idx))
            it_stt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_stt.setFlags(it_stt.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl_keys.setItem(r, 0, it_stt)

            # 1: Mã Key đầy đủ (lưu nguyên bản gốc trong UserRole, font Consolas, màu xanh cyan sáng)
            it_key = QTableWidgetItem(raw_key)
            it_key.setData(Qt.ItemDataRole.UserRole, raw_key)
            it_key.setFont(mono_font)
            it_key.setForeground(QColor("#22D3EE"))
            it_key.setToolTip(f"Mã bản quyền đầy đủ: {raw_key}\nNhấn Ctrl+C hoặc nút sao chép bên cạnh.")
            it_key.setFlags(it_key.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl_keys.setItem(r, 1, it_key)

            # 2: Icon Copy 1 chạm
            cp_wrap = QWidget()
            cp_wrap.setStyleSheet("background: transparent;")
            cpl = QHBoxLayout(cp_wrap)
            cpl.setContentsMargins(4, 4, 4, 4)
            cpl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            btn_cp = QPushButton()
            btn_cp.setIcon(make_svg_icon("copy", "#F5F6FA", 15))
            btn_cp.setIconSize(QSize(15, 15))
            btn_cp.setFixedSize(30, 28)
            btn_cp.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_cp.setToolTip("Sao chép mã bản quyền này")
            btn_cp.clicked.connect(lambda _c=False, _k=raw_key, _b=btn_cp: self._copy_row_key(_k, _b))
            cpl.addWidget(btn_cp)
            self.tbl_keys.setCellWidget(r, 2, cp_wrap)

            # 3..9: Các cột thông tin tiếng Việt
            vals = [
                (3, format_plan_vi(plan_id), None),
                (4, st_vi, st_col),
                (5, cust_txt, None),
                (6, act_txt, None),
                (7, exp_txt, None),
                (8, rem_txt, "#25D695" if "Còn " in rem_txt or rem_txt == "Vĩnh viễn" else None),
                (9, dev_txt, None),
            ]
            for col, text, color_hex in vals:
                it = QTableWidgetItem(text)
                if color_hex:
                    it.setForeground(QColor(color_hex))
                if col == 9:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_keys.setItem(r, col, it)

        # Tự động đảm bảo cột Mã Key đủ rộng hiển thị 100% không bị ...
        self.tbl_keys.resizeColumnToContents(1)
        if self.tbl_keys.columnWidth(1) < 235:
            self.tbl_keys.setColumnWidth(1, 235)

    def _copy_row_key(self, raw_key: str, btn: QPushButton) -> None:
        _copy_to_clipboard(raw_key)
        btn.setIcon(make_svg_icon("check", "#25D695", 16))
        btn.setStyleSheet("background-color: rgba(37, 214, 149, 0.16); border: 1px solid #25D695; border-radius: 6px;")
        show_toast(self, "Đã sao chép mã bản quyền", "success", duration_ms=2000)
        QTimer.singleShot(2000, lambda: self._restore_copy_btn(btn))

    @staticmethod
    def _restore_copy_btn(btn: QPushButton) -> None:
        try:
            btn.setIcon(make_svg_icon("copy", "#F5F6FA", 15))
            btn.setStyleSheet("")
        except RuntimeError:
            pass

    def _selected_admin_rows(self) -> list[dict[str, Any]]:
        rows = sorted({idx.row() for idx in self.tbl_keys.selectionModel().selectedRows()})
        if not rows:
            cur = self.tbl_keys.currentRow()
            if cur >= 0:
                rows = [cur]
        return [self._filtered_rows[r] for r in rows if 0 <= r < len(self._filtered_rows)]

    def _selected_admin_key(self) -> str:
        sel = self._selected_admin_rows()
        if not sel:
            return ""
        return str(sel[0].get("license_key") or "").strip()

    def _admin_copy_selected_keys(self) -> None:
        sel = self._selected_admin_rows()
        if not sel:
            show_toast(self, "Hãy chọn ít nhất 1 dòng mã bản quyền trong bảng.", "warning")
            return
        keys = [str(x.get("license_key") or "").strip() for x in sel if x.get("license_key")]
        _copy_to_clipboard("\n".join(keys))
        show_toast(
            self,
            "Đã sao chép mã bản quyền" if len(keys) == 1 else f"Đã sao chép {len(keys)} mã bản quyền",
            "success",
            duration_ms=2000,
        )

    def _admin_copy_selected_info(self) -> None:
        sel = self._selected_admin_rows()
        if not sel:
            show_toast(self, "Hãy chọn ít nhất 1 dòng để sao chép thông tin.", "warning")
            return
        lines: list[str] = []
        for k in sel:
            raw_k = str(k.get("license_key") or "").strip()
            pid = str(k.get("plan_id") or "")
            st = _STATUS_VI.get(str(k.get("status") or ""), (str(k.get("status") or ""), ""))[0]
            exp = "Vĩnh viễn" if pid == "lifetime" else format_vn_datetime(str(k.get("expires_at") or ""))
            lines.append(f"{raw_k} | {format_plan_vi(pid)} | {st} | Hết hạn: {exp} | TB: {k.get('devices_used', 0)}/{k.get('max_devices', 1)}")
        _copy_to_clipboard("\n".join(lines))
        show_toast(self, f"Đã sao chép thông tin {len(sel)} bản quyền.", "success", duration_ms=2000)

    def _show_table_context_menu(self, pos) -> None:
        menu = QMenu(self)
        act_cp = QAction("Sao chép Key", self)
        act_cp.triggered.connect(self._admin_copy_selected_keys)
        act_info = QAction("Sao chép toàn bộ thông tin", self)
        act_info.triggered.connect(self._admin_copy_selected_info)
        act_ren = QAction("Gia hạn +30 ngày", self)
        act_ren.triggered.connect(self._admin_renew_selected)
        act_rst = QAction("Reset thiết bị", self)
        act_rst.triggered.connect(self._admin_reset_devices)
        act_rev = QAction("Thu hồi Key", self)
        act_rev.triggered.connect(self._admin_revoke_selected)
        menu.addAction(act_cp)
        menu.addAction(act_info)
        menu.addSeparator()
        menu.addAction(act_ren)
        menu.addAction(act_rst)
        menu.addAction(act_rev)
        menu.exec(self.tbl_keys.viewport().mapToGlobal(pos))

    def _admin_export_list(self) -> None:
        if not self._filtered_rows:
            show_toast(self, "Không có dữ liệu mã bản quyền để xuất.", "warning")
            return
        path, flt = QFileDialog.getSaveFileName(
            self,
            "Xuất danh sách bản quyền",
            "Demo98_License_List.csv",
            "Excel CSV (*.csv);;Text (*.txt)",
        )
        if not path:
            return
        fp = Path(path)
        if fp.suffix.lower() == ".txt" and "CSV" not in flt:
            lines = [str(k.get("license_key") or "").strip() for k in self._filtered_rows]
            fp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        else:
            with fp.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["STT", "Mã Key", "Gói bản quyền", "Trạng thái", "Khách hàng", "Ngày kích hoạt", "Ngày hết hạn", "Thời gian còn lại", "Thiết bị"])
                for idx, k in enumerate(self._filtered_rows, 1):
                    pid = str(k.get("plan_id") or "")
                    st = _STATUS_VI.get(str(k.get("status") or ""), (str(k.get("status") or ""), ""))[0]
                    rem = format_remaining_vi(pid, str(k.get("status") or ""), str(k.get("expires_at") or ""))
                    w.writerow([
                        idx,
                        str(k.get("license_key") or "").strip(),
                        format_plan_vi(pid),
                        st,
                        str(k.get("customer_name") or k.get("assigned_customer_id") or "—"),
                        format_vn_datetime(str(k.get("activated_at") or "")),
                        format_vn_datetime(str(k.get("expires_at") or "")),
                        rem,
                        f"{k.get('devices_used', 0)}/{k.get('max_devices', 1)}",
                    ])
        show_toast(self, f"Đã xuất {len(self._filtered_rows)} bản quyền ra {fp.name}.", "success")

    # ------------------------------------------------------------------
    # HÀNH ĐỘNG TÀI KHOẢN & ADMIN
    # ------------------------------------------------------------------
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

    def _admin_gen_keys(self) -> None:
        pid = str(self.cmb_admin_plan.currentData() or "plan_30d")
        keys = self.mgr.generate_license_keys(pid, self.spn_admin_cnt.value())
        self.refresh_all()
        if keys:
            self.edt_license_key.setText(keys[0])
            created_str = datetime.datetime.now().strftime("%d/%m/%Y - %H:%M")
            _CreatedKeysDialog(keys, pid, created_str, parent=self).exec()

    def _admin_renew_selected(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.renew_license(k, 30)
        self.refresh_all()
        self.status_changed.emit()
        show_toast(self, msg, "success" if ok else "error")

    def _admin_reset_devices(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.reset_license_devices(k)
        self.refresh_all()
        show_toast(self, msg, "success" if ok else "error")

    def _admin_revoke_selected(self) -> None:
        k = self._selected_admin_key()
        if not k:
            return
        ok, msg = self.mgr.revoke_license(k)
        self.refresh_all()
        self.status_changed.emit()
        show_toast(self, msg, "warning" if ok else "error")
