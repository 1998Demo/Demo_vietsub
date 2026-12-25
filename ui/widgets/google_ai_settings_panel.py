from __future__ import annotations

import os
import webbrowser
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.ai_auto_connect import (
    CAPABILITY_SPECS,
    AIAutoConnectEngine,
    AutoConnectReport,
    CapabilityStatus,
)
from core.config_manager import ConfigManager
from core.google_ai_manager import (
    AI_STUDIO_APIKEYS_URL,
    CLOUD_CONSOLE_GEMINI_URL,
    DiagnosticStep,
    GeminiModelCapability,
    GoogleAIManager,
    mask_api_key,
)
from core.secret_store import SecretStore
from ui.icons import make_svg_icon
from ui.widgets.premium_ui_kit import (
    PREMIUM_PALETTE,
    AnimatedToggleSwitch,
    GradientProgressBar,
    show_toast,
)


class _AutoConnectWorker(QObject):
    finished = Signal(object)

    def __init__(self, engine: AIAutoConnectEngine, use_reconnect: bool) -> None:
        super().__init__()
        self._engine = engine
        self._reconnect = use_reconnect

    def run(self) -> None:
        rep = self._engine.check_all_capabilities(use_reconnect=self._reconnect)
        self.finished.emit(rep)


class _SingleCapWorker(QObject):
    finished = Signal(object)

    def __init__(self, engine: AIAutoConnectEngine, cap_id: str) -> None:
        super().__init__()
        self._engine = engine
        self._cap_id = cap_id

    def run(self) -> None:
        st = self._engine.check_single_capability(self._cap_id)
        self.finished.emit(st)


class _DiagWorker(QObject):
    finished = Signal(object, object)

    def __init__(self, mgr: GoogleAIManager) -> None:
        super().__init__()
        self._mgr = mgr

    def run(self) -> None:
        steps, models = self._mgr.run_auto_diagnostic()
        self.finished.emit(steps, models)


class _OAuthWorker(QObject):
    finished = Signal(bool, str)

    def __init__(self, mgr: GoogleAIManager, client_id: str, client_secret: str) -> None:
        super().__init__()
        self._mgr = mgr
        self._cid = client_id
        self._csec = client_secret

    def run(self) -> None:
        ok, msg = self._mgr.start_oauth_pkce_login(self._cid, self._csec)
        self.finished.emit(ok, msg)


class _ModelProbeWorker(QObject):
    finished = Signal(bool, str, float)

    def __init__(self, mgr: GoogleAIManager, model_id: str) -> None:
        super().__init__()
        self._mgr = mgr
        self._mid = model_id

    def run(self) -> None:
        ok, msg, lat = self._mgr.test_model_short_prompt(self._mid)
        self.finished.emit(ok, msg, lat)


class GoogleAISettingsPanel(QFrame):
    """Bảng quản lý TÀI KHOẢN GOOGLE, GEMINI API & QUYỀN TRUY CẬP MODEL ĐỘC LẬP (6 màu trạng thái + Auto Connect)."""

    config_synced = Signal()

    def __init__(
        self,
        config: ConfigManager,
        secrets: SecretStore | None = None,
        models_root: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.secrets = secrets or SecretStore()
        self.mgr = GoogleAIManager(self.config, self.secrets)
        self.auto_engine = AIAutoConnectEngine(
            self.config,
            self.secrets,
            models_root=models_root or Path(str(self.config.get("models_dir", "models") or "models")),
        )
        self._live_threads: list[tuple[QThread, QObject]] = []
        self._last_report: AutoConnectReport | None = None
        self._cap_rows: dict[str, dict[str, Any]] = {}

        self.setObjectName("GoogleAIPanel")
        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QFrame#GoogleAIPanel {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 14px;
            }}
            QFrame#GAICard {{
                background-color: {p['bg_nav']};
                border: 1px solid #252834;
                border-radius: 12px;
            }}
            QFrame#CapRowCard {{
                background-color: #141720;
                border: 1px solid #252834;
                border-radius: 10px;
            }}
            QFrame#CapRowCard:hover {{
                border-color: #3B4256;
            }}
            QPushButton#GAIBtnPrimary {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
                border: 1px solid {p['accent_red_light']};
                border-radius: 8px;
                padding: 0 14px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#GAIBtnPrimary:hover {{ background-color: {p['accent_red_light']}; }}
            QPushButton#GAIBtnSec {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 0 11px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#GAIBtnSec:hover {{ background-color: {p['bg_hover']}; border-color: #464B5C; }}
            QComboBox#GAICombo {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # ---- 1. TIÊU ĐỀ & THANH KẾT NỐI NHANH ----
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setFixedSize(36, 36)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background-color: rgba(255, 0, 60, 0.14); border: 1px solid #FF003C; border-radius: 10px;")
        ico.setPixmap(make_svg_icon("sparkles", p["accent_red_light"], 19).pixmap(QSize(19, 19)))

        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        lbl_t = QLabel("TÀI KHOẢN GOOGLE, GEMINI AI & TỰ ĐỘNG KẾT NỐI")
        lbl_t.setStyleSheet("color: #F5F6FA; font-size: 16px; font-weight: 700; background: transparent;")
        lbl_s = QLabel("Tự động kiểm tra độc lập từng nhóm AI (Cloud + Offline Local), tự chọn model tối ưu & Auto Reconnect.")
        lbl_s.setStyleSheet("color: #A0A6B8; font-size: 12px; background: transparent;")
        tcol.addWidget(lbl_t)
        tcol.addWidget(lbl_s)

        self.btn_connect_all = QPushButton("  Kết nối tất cả")
        self.btn_connect_all.setObjectName("GAIBtnPrimary")
        self.btn_connect_all.setIcon(make_svg_icon("cable", "#FFFFFF", 15))
        self.btn_connect_all.setFixedHeight(36)
        self.btn_connect_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_connect_all.clicked.connect(lambda: self.run_auto_connect_async(use_reconnect=True))

        self.btn_auto_diag = QPushButton("  Chẩn đoán 12 bước")
        self.btn_auto_diag.setObjectName("GAIBtnSec")
        self.btn_auto_diag.setIcon(make_svg_icon("wrench", "#F5F6FA", 15))
        self.btn_auto_diag.setFixedHeight(36)
        self.btn_auto_diag.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_diag.clicked.connect(self.run_auto_diagnostic_async)

        hdr.addWidget(ico)
        hdr.addLayout(tcol, 1)
        hdr.addWidget(self.btn_connect_all)
        hdr.addWidget(self.btn_auto_diag)
        root.addLayout(hdr)

        # ---- 2. HÀNG TRÊN: 3 THẺ (TÀI KHOẢN GOOGLE · CLOUD PROJECT · GEMINI API KEY) ----
        top_grid = QGridLayout()
        top_grid.setSpacing(10)

        # Thẻ 1: TÀI KHOẢN GOOGLE
        c_acc = QFrame()
        c_acc.setObjectName("GAICard")
        l_acc = QVBoxLayout(c_acc)
        l_acc.setContentsMargins(14, 12, 14, 12)
        l_acc.setSpacing(6)
        l_acc.addWidget(self._card_title("TÀI KHOẢN GOOGLE"))
        self.lbl_google_email = QLabel("Chưa đăng nhập Google OAuth")
        self.lbl_google_email.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 600;")
        self.lbl_google_state = QLabel("● Chưa cấu hình")
        self.lbl_google_state.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        l_acc.addWidget(self.lbl_google_email)
        l_acc.addWidget(self.lbl_google_state)

        acc_btns = QHBoxLayout()
        acc_btns.setSpacing(6)
        self.btn_oauth_login = QPushButton("Kết nối Google")
        self.btn_oauth_login.setObjectName("GAIBtnSec")
        self.btn_oauth_login.setFixedHeight(28)
        self.btn_oauth_login.clicked.connect(self._start_oauth_login)

        self.btn_open_aistudio = QPushButton("AI Studio")
        self.btn_open_aistudio.setObjectName("GAIBtnSec")
        self.btn_open_aistudio.setFixedHeight(28)
        self.btn_open_aistudio.clicked.connect(lambda: webbrowser.open(AI_STUDIO_APIKEYS_URL))

        self.btn_oauth_logout = QPushButton("Ngắt kết nối")
        self.btn_oauth_logout.setObjectName("GAIBtnSec")
        self.btn_oauth_logout.setFixedHeight(28)
        self.btn_oauth_logout.clicked.connect(self._sign_out_google)

        for b in (self.btn_oauth_login, self.btn_open_aistudio, self.btn_oauth_logout):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            acc_btns.addWidget(b)
        l_acc.addLayout(acc_btns)

        # Thẻ 2: GOOGLE CLOUD PROJECT
        c_proj = QFrame()
        c_proj.setObjectName("GAICard")
        l_proj = QVBoxLayout(c_proj)
        l_proj.setContentsMargins(14, 12, 14, 12)
        l_proj.setSpacing(6)
        l_proj.addWidget(self._card_title("GOOGLE CLOUD PROJECT"))
        self.lbl_proj_info = QLabel("Dùng trực tiếp Gemini Developer API")
        self.lbl_proj_info.setWordWrap(True)
        self.lbl_proj_info.setStyleSheet("color: #F5F6FA; font-size: 12px;")
        self.lbl_proj_service = QLabel("● Generative Language API")
        self.lbl_proj_service.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        l_proj.addWidget(self.lbl_proj_info)
        l_proj.addWidget(self.lbl_proj_service)

        self.btn_enable_api = QPushButton("Mở Google Cloud Console")
        self.btn_enable_api.setObjectName("GAIBtnSec")
        self.btn_enable_api.setFixedHeight(28)
        self.btn_enable_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_enable_api.clicked.connect(lambda: webbrowser.open(CLOUD_CONSOLE_GEMINI_URL))
        l_proj.addWidget(self.btn_enable_api)

        # Thẻ 3: GEMINI API KEY MANAGER
        c_key = QFrame()
        c_key.setObjectName("GAICard")
        l_key = QVBoxLayout(c_key)
        l_key.setContentsMargins(14, 12, 14, 12)
        l_key.setSpacing(6)
        l_key.addWidget(self._card_title("THIẾT LẬP GEMINI API KEY"))

        self.cmb_key_profiles = QComboBox()
        self.cmb_key_profiles.setObjectName("GAICombo")
        self.cmb_key_profiles.setFixedHeight(30)
        self.cmb_key_profiles.currentIndexChanged.connect(self._on_profile_selected)
        l_key.addWidget(self.cmb_key_profiles)

        self.lbl_key_status = QLabel("Chưa thiết lập API Key")
        self.lbl_key_status.setWordWrap(True)
        self.lbl_key_status.setStyleSheet("color: #FFB547; font-size: 12px;")
        l_key.addWidget(self.lbl_key_status)

        key_btns = QHBoxLayout()
        key_btns.setSpacing(6)
        self.btn_add_key = QPushButton("Thiết lập API Key")
        self.btn_add_key.setObjectName("GAIBtnSec")
        self.btn_add_key.setFixedHeight(28)
        self.btn_add_key.clicked.connect(self._prompt_add_api_key)

        self.btn_del_key = QPushButton("Xóa Key")
        self.btn_del_key.setObjectName("GAIBtnSec")
        self.btn_del_key.setFixedHeight(28)
        self.btn_del_key.clicked.connect(self._delete_selected_key)

        for b in (self.btn_add_key, self.btn_del_key):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            key_btns.addWidget(b)
        l_key.addLayout(key_btns)

        top_grid.addWidget(c_acc, 0, 0)
        top_grid.addWidget(c_proj, 0, 1)
        top_grid.addWidget(c_key, 0, 2)
        for col in range(3):
            top_grid.setColumnStretch(col, 1)
        root.addLayout(top_grid)

        # ---- 3. KHU VỰC QUYỀN TRUY CẬP & MODEL (5 HÀNG ĐỘC LẬP · 6 MÀU TRẠNG THÁI) ----
        cap_card = QFrame()
        cap_card.setObjectName("GAICard")
        cap_lay = QVBoxLayout(cap_card)
        cap_lay.setContentsMargins(14, 12, 14, 12)
        cap_lay.setSpacing(8)

        cap_hdr = QHBoxLayout()
        cap_hdr.addWidget(self._card_title("QUYỀN TRUY CẬP & MODEL (KIỂM TRA ĐỘC LẬP TỪNG CHỨC NĂNG)"), 1)
        self.lbl_last_sync = QLabel("Đồng bộ gần nhất: Chưa đồng bộ")
        self.lbl_last_sync.setStyleSheet("color: #A0A6B8; font-size: 11px;")
        cap_hdr.addWidget(self.lbl_last_sync)
        cap_lay.addLayout(cap_hdr)

        for cid, clabel, cicon in CAPABILITY_SPECS:
            row_card = QFrame()
            row_card.setObjectName("CapRowCard")
            rl = QHBoxLayout(row_card)
            rl.setContentsMargins(12, 8, 12, 8)
            rl.setSpacing(10)

            lbl_i = QLabel()
            lbl_i.setFixedSize(20, 20)
            lbl_i.setPixmap(make_svg_icon(cicon, "#A0A6B8", 18).pixmap(QSize(18, 18)))

            lbl_n = QLabel(clabel)
            lbl_n.setFixedWidth(165)
            lbl_n.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 600; background: transparent;")

            cmb_m = QComboBox()
            cmb_m.setObjectName("GAICombo")
            cmb_m.setFixedHeight(30)
            cmb_m.setMinimumWidth(190)
            cmb_m.addItem("Đang đồng bộ...", "")
            cmb_m.currentIndexChanged.connect(lambda _idx, _cid=cid: self._on_task_model_changed(_cid))

            lbl_st = QLabel("● Chưa kiểm tra")
            lbl_st.setMinimumWidth(195)
            lbl_st.setStyleSheet("color: #6B7280; font-size: 12px; font-weight: 600; background: transparent;")

            btn_chk = QPushButton("Kiểm tra")
            btn_chk.setObjectName("GAIBtnSec")
            btn_chk.setFixedHeight(28)
            btn_chk.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_chk.clicked.connect(lambda _c=False, _cid=cid: self.check_single_capability_async(_cid))

            rl.addWidget(lbl_i)
            rl.addWidget(lbl_n)
            rl.addWidget(cmb_m, 1)
            rl.addWidget(lbl_st, 1)
            rl.addWidget(btn_chk)
            cap_lay.addWidget(row_card)

            self._cap_rows[cid] = {
                "icon_lbl": lbl_i,
                "icon_name": cicon,
                "combo": cmb_m,
                "status_lbl": lbl_st,
                "btn_check": btn_chk,
            }

        # Thanh tùy chọn Auto Connect + 4 nút thao tác dưới cùng
        prefs = self.auto_engine.get_preferences()
        opts_row = QHBoxLayout()
        opts_row.setSpacing(16)

        self.sw_auto_connect = AnimatedToggleSwitch(checked=prefs["auto_connect_startup"])
        self.sw_auto_connect.toggled.connect(lambda v: self.auto_engine.save_preferences(auto_connect_startup=v))
        self.sw_auto_model = AnimatedToggleSwitch(checked=prefs["auto_select_model"])
        self.sw_auto_model.toggled.connect(lambda v: self.auto_engine.save_preferences(auto_select_model=v))
        self.sw_auto_reconnect = AnimatedToggleSwitch(checked=prefs["auto_reconnect"])
        self.sw_auto_reconnect.toggled.connect(lambda v: self.auto_engine.save_preferences(auto_reconnect=v))

        for lbl_txt, sw in [
            ("Tự động kết nối khi khởi động", self.sw_auto_connect),
            ("Tự động lựa chọn model", self.sw_auto_model),
            ("Tự động kết nối lại", self.sw_auto_reconnect),
        ]:
            opts_row.addWidget(sw)
            lt = QLabel(lbl_txt)
            lt.setStyleSheet("color: #A0A6B8; font-size: 12px;")
            opts_row.addWidget(lt)
        opts_row.addStretch(1)
        cap_lay.addLayout(opts_row)

        foot_row = QHBoxLayout()
        foot_row.setSpacing(8)
        self.btn_refresh_caps = QPushButton("  Làm mới / Đồng bộ Model")
        self.btn_refresh_caps.setObjectName("GAIBtnSec")
        self.btn_refresh_caps.setIcon(make_svg_icon("refresh_cw", "#F5F6FA", 14))
        self.btn_refresh_caps.setFixedHeight(32)
        self.btn_refresh_caps.clicked.connect(lambda: self.run_auto_connect_async(use_reconnect=False))

        self.btn_test_model = QPushButton("Chạy thử model")
        self.btn_test_model.setObjectName("GAIBtnSec")
        self.btn_test_model.setFixedHeight(32)
        self.btn_test_model.clicked.connect(self._probe_selected_model)

        self.btn_error_details = QPushButton("Xem chi tiết lỗi")
        self.btn_error_details.setObjectName("GAIBtnSec")
        self.btn_error_details.setFixedHeight(32)
        self.btn_error_details.clicked.connect(self._show_error_details)

        for b in (self.btn_refresh_caps, self.btn_test_model, self.btn_error_details):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            foot_row.addWidget(b)
        foot_row.addStretch(1)
        cap_lay.addLayout(foot_row)
        root.addWidget(cap_card)

        # Thanh tiến trình & nhật ký chẩn đoán
        self.bar_diag = GradientProgressBar("#FF003C", "#FF365D", height=6)
        self.bar_diag.setVisible(False)
        root.addWidget(self.bar_diag)

        self.txt_diag = QTextEdit()
        self.txt_diag.setReadOnly(True)
        self.txt_diag.setMaximumHeight(135)
        self.txt_diag.setVisible(False)
        self.txt_diag.setStyleSheet(
            "background-color: #111218; color: #F5F6FA; border: 1px solid #252834; border-radius: 10px; padding: 8px; font-size: 12px;"
        )
        root.addWidget(self.txt_diag)

        self.refresh_state()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen" and prefs["auto_connect_startup"]:
            QTimer.singleShot(800, lambda: self.run_auto_connect_async(use_reconnect=False, silent=True))

    @staticmethod
    def _card_title(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #A0A6B8; font-size: 11px; font-weight: 700; letter-spacing: 0.8px;")
        return lbl

    def refresh_state(self) -> None:
        acc = self.mgr.get_oauth_account_info()
        if acc["signed_in"]:
            self.lbl_google_email.setText(acc["email"] or "Tài khoản Google đã xác thực")
            self.lbl_google_state.setText("● Đã đăng nhập (OAuth 2.0 PKCE)")
            self.lbl_google_state.setStyleSheet("color: #25D695; font-size: 12px; font-weight: 600;")
        else:
            self.lbl_google_email.setText("Chưa đăng nhập Google OAuth")
            self.lbl_google_state.setText("● Có thể dùng API Key trực tiếp hoặc AI Offline")
            self.lbl_google_state.setStyleSheet("color: #A0A6B8; font-size: 12px;")

        if acc["project_id"]:
            self.lbl_proj_info.setText(f"{acc['project_name'] or acc['project_id']} ({acc['project_id']})")
        else:
            self.lbl_proj_info.setText("Gemini Developer API (Google AI Studio)")

        self.cmb_key_profiles.blockSignals(True)
        self.cmb_key_profiles.clear()
        profiles = self.mgr.list_api_key_profiles()
        sel_idx = 0
        for idx, p in enumerate(profiles):
            mark = "★ " if p.is_default else ""
            self.cmb_key_profiles.addItem(f"{mark}{p.label} ({p.masked_key})", p.id)
            if p.is_default:
                sel_idx = idx
        if not profiles:
            res = self.mgr.resolve_active_api_key()
            if res.active_key:
                self.cmb_key_profiles.addItem(f"Nguồn {res.source_name} ({mask_api_key(res.active_key)})", "")
            else:
                self.cmb_key_profiles.addItem("(Chưa thiết lập API Key)", "")
        else:
            self.cmb_key_profiles.setCurrentIndex(sel_idx)
        self.cmb_key_profiles.blockSignals(False)

        res = self.mgr.resolve_active_api_key()
        if res.active_key:
            warn = f" · ⚠ {len(res.conflicts)} xung đột" if res.conflicts else ""
            self.lbl_key_status.setText(f"● Khóa: {mask_api_key(res.active_key)}{warn}")
            self.lbl_key_status.setStyleSheet(f"color: {'#FFB547' if res.conflicts else '#25D695'}; font-size: 12px; font-weight: 600;")
        else:
            self.lbl_key_status.setText("● Chưa thiết lập — Bấm 'Thiết lập API Key'")
            self.lbl_key_status.setStyleSheet("color: #FFB547; font-size: 12px; font-weight: 600;")

        last_sync = str(self.config.get("ai_last_sync_at", "") or "")
        if last_sync:
            self.lbl_last_sync.setText(f"Đồng bộ gần nhất: {last_sync}")

    def _apply_capability_status(self, st: CapabilityStatus) -> None:
        row = self._cap_rows.get(st.id)
        if not row:
            return
        row["icon_lbl"].setPixmap(make_svg_icon(row["icon_name"], st.color_hex, 18).pixmap(QSize(18, 18)))
        row["status_lbl"].setText(f"● {st.status_text}")
        row["status_lbl"].setStyleSheet(f"color: {st.color_hex}; font-size: 12px; font-weight: 600; background: transparent;")
        if st.error_detail:
            row["status_lbl"].setToolTip(st.error_detail)

        cmb: QComboBox = row["combo"]
        cmb.blockSignals(True)
        cmb.clear()
        if st.available_models:
            for m in st.available_models:
                cmb.addItem(m, m)
            idx = cmb.findData(st.active_model)
            if idx >= 0:
                cmb.setCurrentIndex(idx)
        else:
            cmb.addItem(st.active_model or "(Chưa có model khả dụng)", "")
        cmb.blockSignals(False)

    def _on_task_model_changed(self, cap_id: str) -> None:
        row = self._cap_rows.get(cap_id)
        if not row:
            return
        mid = str(row["combo"].currentData() or "")
        if not mid:
            return
        prefs = self.auto_engine.get_preferences()
        tm = dict(prefs["task_models"])
        tm[cap_id] = mid
        self.auto_engine.save_preferences(task_models=tm)
        self.config_synced.emit()

    # ------------------------------------------------------------------
    # TỰ ĐỘNG KẾT NỐI & KIỂM TRA ĐỘC LẬP Ở LUỒNG NỀN
    # ------------------------------------------------------------------
    def run_auto_connect_async(self, *, use_reconnect: bool = False, silent: bool = False) -> None:
        self.btn_connect_all.setEnabled(False)
        self.btn_refresh_caps.setEnabled(False)
        self.bar_diag.setVisible(True)
        self.bar_diag.set_value(20.0)
        self.bar_diag.set_shimmer(True)
        for cid, row in self._cap_rows.items():
            row["status_lbl"].setText("● Đang kết nối / đồng bộ...")
            row["status_lbl"].setStyleSheet("color: #459BFF; font-size: 12px; font-weight: 600; background: transparent;")

        th = QThread()
        worker = _AutoConnectWorker(self.auto_engine, use_reconnect)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[AutoConnectReport] = []

        def _done(rep: AutoConnectReport) -> None:
            holder.append(rep)
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [p for p in self._live_threads if p[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_connect_all.setEnabled(True)
            self.btn_refresh_caps.setEnabled(True)
            self.bar_diag.set_shimmer(False)
            self.bar_diag.set_value(100.0)

            if holder:
                rep = holder[0]
                self._last_report = rep
                for st in rep.capabilities.values():
                    self._apply_capability_status(st)
                self.lbl_last_sync.setText(f"Đồng bộ gần nhất: {rep.synced_at}")
                self.refresh_state()
                self.config_synced.emit()
                if not silent:
                    ok_cnt = sum(1 for c in rep.capabilities.values() if c.state == "connected")
                    show_toast(self, f"Đã đồng bộ xong: {ok_cnt}/5 nhóm chức năng AI sẵn sàng.", "success" if ok_cnt else "warning")

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def check_single_capability_async(self, cap_id: str) -> None:
        row = self._cap_rows.get(cap_id)
        if not row:
            return
        row["btn_check"].setEnabled(False)
        row["status_lbl"].setText("● Đang kiểm tra...")
        row["status_lbl"].setStyleSheet("color: #459BFF; font-size: 12px; font-weight: 600; background: transparent;")

        th = QThread()
        worker = _SingleCapWorker(self.auto_engine, cap_id)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[CapabilityStatus] = []

        def _done(st: CapabilityStatus) -> None:
            holder.append(st)
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [p for p in self._live_threads if p[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            row["btn_check"].setEnabled(True)
            if holder:
                st = holder[0]
                self._apply_capability_status(st)
                show_toast(self, f"{st.label}: {st.status_text}", "success" if st.state == "connected" else "warning")

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _show_error_details(self) -> None:
        if self._last_report is None:
            show_toast(self, "Bấm 'Kết nối tất cả' trước để xem báo cáo chi tiết.", "info")
            return
        lines: list[str] = []
        for st in self._last_report.capabilities.values():
            if st.error_detail:
                lines.append(f"• {st.label} [{st.error_code or st.state}]: {st.error_detail}")
        if not lines:
            QMessageBox.information(self, "Chi tiết trạng thái AI", "Tất cả nhóm chức năng AI đã đồng bộ ổn định, không có lỗi.")
            return
        self.txt_diag.setVisible(True)
        self.txt_diag.setPlainText("\n".join(lines))

    # ------------------------------------------------------------------
    # QUẢN LÝ KEY, OAUTH, CHẠY THỬ MODEL & CHẨN ĐOÁN 12 BƯỚC
    # ------------------------------------------------------------------
    def _on_profile_selected(self) -> None:
        pid = str(self.cmb_key_profiles.currentData() or "")
        if pid and self.mgr.set_default_profile(pid):
            self.refresh_state()
            self.config_synced.emit()
            self.run_auto_connect_async(use_reconnect=False)

    def _prompt_add_api_key(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog, QFormLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("Thiết lập Gemini API Key")
        dlg.setMinimumWidth(460)
        dlg.setStyleSheet(_PANEL_QSS)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lay.addWidget(
            QLabel(
                "<b>Dán Gemini API Key</b><br>"
                "<span style='color:#A8A8BA; font-size:11.5px;'>Lấy tại https://aistudio.google.com/apikey — lưu mã hóa an toàn trên máy này.</span>"
            )
        )
        form = QFormLayout()
        form.setSpacing(8)
        edt_label = QLineEdit("Google AI Studio")
        form.addRow("Tên hồ sơ:", edt_label)

        key_row = QWidget()
        krl = QHBoxLayout(key_row)
        krl.setContentsMargins(0, 0, 0, 0)
        krl.setSpacing(6)
        edt_key = QLineEdit()
        edt_key.setEchoMode(QLineEdit.EchoMode.Password)
        edt_key.setPlaceholderText("Dán hoặc nhập Gemini API Key...")
        btn_eye = QPushButton("Hiện")
        btn_eye.setObjectName("GAIBtnSec")
        btn_eye.setCheckable(True)
        btn_eye.setFixedWidth(54)
        btn_eye.toggled.connect(
            lambda on: (
                edt_key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
                btn_eye.setText("Ẩn" if on else "Hiện"),
            )
        )
        btn_paste = QPushButton("Dán")
        btn_paste.setObjectName("GAIBtnSec")
        btn_paste.setFixedWidth(54)

        def _do_paste() -> None:
            cb = QApplication.clipboard()
            txt = (cb.text() if cb is not None else "").strip()
            if txt:
                edt_key.setText(txt)
                edt_key.setFocus()
            else:
                show_toast(dlg, "Khay nhớ tạm hiện đang trống.", "warning")

        btn_paste.clicked.connect(_do_paste)
        krl.addWidget(edt_key, 1)
        krl.addWidget(btn_eye)
        krl.addWidget(btn_paste)
        form.addRow("API Key:", key_row)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        b_cancel = QPushButton("Hủy")
        b_cancel.setObjectName("GAIBtnSec")
        b_cancel.clicked.connect(dlg.reject)
        b_save = QPushButton("Lưu & Kết nối")
        b_save.setObjectName("GAIBtnPrimary")
        b_save.clicked.connect(dlg.accept)
        btns.addWidget(b_cancel)
        btns.addWidget(b_save)
        lay.addLayout(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        key = edt_key.text().strip()
        label = edt_label.text().strip() or "Google AI Studio"
        if not key:
            show_toast(self, "API Key không được để trống.", "warning")
            return
        try:
            self.mgr.add_or_update_api_key(label, key, set_default=True)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi lưu API Key", f"Không thể lưu Gemini API Key: {exc}")
            return
        self.refresh_state()
        self.config_synced.emit()
        self.run_auto_connect_async(use_reconnect=False)

    def _delete_selected_key(self) -> None:
        pid = str(self.cmb_key_profiles.currentData() or "")
        if not pid:
            return
        if QMessageBox.question(self, "Xóa API Key", "Xóa hồ sơ API Key này khỏi cấu hình cục bộ?") == QMessageBox.StandardButton.Yes:
            self.mgr.delete_profile(pid)
            self.refresh_state()
            self.config_synced.emit()
            self.run_auto_connect_async(use_reconnect=False, silent=True)

    def _start_oauth_login(self) -> None:
        cid = str(self.config.get("google_oauth_client_id", "") or "")
        if not cid:
            cid, ok = QInputDialog.getText(
                self,
                "Kết nối Google OAuth 2.0",
                "Nhập Google OAuth Desktop Client ID (từ Google Cloud Console).\n(Nếu dùng trực tiếp API Key từ Google AI Studio, bấm Hủy rồi chọn 'Thiết lập API Key'):",
            )
            if not ok or not cid.strip():
                return
            self.config.set("google_oauth_client_id", cid.strip(), save=True)

        self.btn_oauth_login.setEnabled(False)
        self.lbl_google_state.setText("● Đang chờ xác nhận trên trình duyệt...")
        self.lbl_google_state.setStyleSheet("color: #459BFF; font-size: 12px;")

        th = QThread()
        worker = _OAuthWorker(self.mgr, cid.strip(), "")
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[tuple[bool, str]] = []

        def _done(ok: bool, msg: str) -> None:
            holder.append((ok, msg))
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [p for p in self._live_threads if p[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_oauth_login.setEnabled(True)
            ok, msg = holder[0] if holder else (False, "Đã hủy đăng nhập.")
            self.refresh_state()
            show_toast(self, msg, "success" if ok else "warning")
            if ok:
                self.run_auto_connect_async(use_reconnect=False)

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _sign_out_google(self) -> None:
        ok, msg = self.mgr.sign_out_google(revoke_remote=False)
        self.refresh_state()
        show_toast(self, msg, "info" if ok else "warning")

    def _probe_selected_model(self) -> None:
        row = self._cap_rows.get("translate")
        mid = str(row["combo"].currentData() or "") if row else ""
        if not mid or mid.startswith(("ollama/", "local/")):
            show_toast(self, "Hãy kết nối Gemini API để chọn model cần chạy thử.", "warning")
            return
        ans = QMessageBox.question(
            self,
            "Xác nhận chạy thử model",
            f"Gửi 1 yêu cầu cực ngắn ('Reply OK') đến model '{mid}' để kiểm tra quyền thực thi?\n"
            "(Lưu ý: Có thể tính vào hạn mức token miễn phí hoặc chi phí theo gói Google AI Studio của bạn.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.btn_test_model.setEnabled(False)
        th = QThread()
        worker = _ModelProbeWorker(self.mgr, mid)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[tuple[bool, str, float]] = []

        def _done(ok: bool, msg: str, lat: float) -> None:
            holder.append((ok, msg, lat))
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [p for p in self._live_threads if p[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_test_model.setEnabled(True)
            ok, msg, _ = holder[0] if holder else (False, "Không nhận được phản hồi.", 0.0)
            show_toast(self, msg, "success" if ok else "error")

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def run_auto_diagnostic_async(self) -> None:
        self.btn_auto_diag.setEnabled(False)
        self.bar_diag.setVisible(True)
        self.bar_diag.set_value(25.0)
        self.bar_diag.set_shimmer(True)
        self.txt_diag.setVisible(True)
        self.txt_diag.setPlainText("Đang chạy kiểm tra & khắc phục 12 bước kết nối Google Gemini AI...")

        th = QThread()
        worker = _DiagWorker(self.mgr)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[tuple[list[DiagnosticStep], list[GeminiModelCapability]]] = []

        def _done(steps: list[DiagnosticStep], models: list[GeminiModelCapability]) -> None:
            holder.append((steps, models))
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [p for p in self._live_threads if p[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_auto_diag.setEnabled(True)
            self.bar_diag.set_shimmer(False)
            self.bar_diag.set_value(100.0)

            steps, _models = holder[0] if holder else ([], [])
            lines = [f"{({'ok': '✓', 'warn': '⚠', 'error': '✗', 'skipped': '•'}.get(s.status, '•'))} [{s.index:02d}] {s.title}: {s.detail}" for s in steps]
            self.txt_diag.setPlainText("\n".join(lines))
            self.run_auto_connect_async(use_reconnect=False, silent=True)

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()
