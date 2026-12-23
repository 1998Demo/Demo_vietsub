from __future__ import annotations

import webbrowser
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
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
from ui.widgets.premium_ui_kit import PREMIUM_PALETTE, GradientProgressBar, show_toast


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
    """Bảng quản lý TÀI KHOẢN GOOGLE & GEMINI AI (4 thẻ trạng thái + API Key Manager + 12-Step Auto Diagnostic)."""

    config_synced = Signal()

    def __init__(
        self,
        config: ConfigManager,
        secrets: SecretStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.secrets = secrets or SecretStore()
        self.mgr = GoogleAIManager(self.config, self.secrets)
        self._live_threads: list[tuple[QThread, QObject]] = []
        self._discovered_models: list[GeminiModelCapability] = []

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

        # ---- TIÊU ĐỀ & NÚT AUTO DIAGNOSTIC 12 BƯỚC ----
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setFixedSize(36, 36)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background-color: rgba(255, 0, 60, 0.14); border: 1px solid #FF003C; border-radius: 10px;")
        ico.setPixmap(make_svg_icon("sparkles", p["accent_red_light"], 19).pixmap(QSize(19, 19)))

        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        lbl_t = QLabel("TÀI KHOẢN GOOGLE & GEMINI AI")
        lbl_t.setStyleSheet("color: #F5F6FA; font-size: 16px; font-weight: 700; background: transparent;")
        lbl_s = QLabel("Đăng nhập Google OAuth 2.0 PKCE, quản lý API Key an toàn (Windows Credential Manager) & chẩn đoán HTTP 403.")
        lbl_s.setStyleSheet("color: #A0A6B8; font-size: 12px; background: transparent;")
        tcol.addWidget(lbl_t)
        tcol.addWidget(lbl_s)

        self.btn_auto_diag = QPushButton("  KIỂM TRA & KHẮC PHỤC KẾT NỐI AI")
        self.btn_auto_diag.setObjectName("GAIBtnPrimary")
        self.btn_auto_diag.setIcon(make_svg_icon("wrench", "#FFFFFF", 15))
        self.btn_auto_diag.setFixedHeight(38)
        self.btn_auto_diag.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_diag.clicked.connect(self.run_auto_diagnostic_async)

        hdr.addWidget(ico)
        hdr.addLayout(tcol, 1)
        hdr.addWidget(self.btn_auto_diag)
        root.addLayout(hdr)

        # ---- 4 THẺ TRẠNG THÁI (2x2 GRID) ----
        grid = QGridLayout()
        grid.setSpacing(12)

        # Thẻ 1: TÀI KHOẢN GOOGLE
        c_acc = QFrame()
        c_acc.setObjectName("GAICard")
        l_acc = QVBoxLayout(c_acc)
        l_acc.setContentsMargins(14, 12, 14, 12)
        l_acc.setSpacing(8)
        l_acc.addWidget(self._card_title("TÀI KHOẢN GOOGLE"))
        self.lbl_google_email = QLabel("Chưa đăng nhập Google OAuth")
        self.lbl_google_email.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 600;")
        self.lbl_google_state = QLabel("● Chưa kiểm tra")
        self.lbl_google_state.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        l_acc.addWidget(self.lbl_google_email)
        l_acc.addWidget(self.lbl_google_state)

        acc_btns = QHBoxLayout()
        acc_btns.setSpacing(6)
        self.btn_oauth_login = QPushButton("Đăng nhập Google")
        self.btn_oauth_login.setObjectName("GAIBtnSec")
        self.btn_oauth_login.setFixedHeight(30)
        self.btn_oauth_login.clicked.connect(self._start_oauth_login)

        self.btn_open_aistudio = QPushButton("AI Studio")
        self.btn_open_aistudio.setObjectName("GAIBtnSec")
        self.btn_open_aistudio.setFixedHeight(30)
        self.btn_open_aistudio.clicked.connect(lambda: webbrowser.open(AI_STUDIO_APIKEYS_URL))

        self.btn_oauth_logout = QPushButton("Đăng xuất")
        self.btn_oauth_logout.setObjectName("GAIBtnSec")
        self.btn_oauth_logout.setFixedHeight(30)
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
        l_proj.setSpacing(8)
        l_proj.addWidget(self._card_title("GOOGLE CLOUD PROJECT"))
        self.lbl_proj_info = QLabel("Dùng trực tiếp Gemini Developer API (AI Studio)")
        self.lbl_proj_info.setWordWrap(True)
        self.lbl_proj_info.setStyleSheet("color: #F5F6FA; font-size: 13px;")
        self.lbl_proj_service = QLabel("● Dịch vụ: Generative Language API")
        self.lbl_proj_service.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        l_proj.addWidget(self.lbl_proj_info)
        l_proj.addWidget(self.lbl_proj_service)

        proj_btns = QHBoxLayout()
        proj_btns.setSpacing(6)
        self.btn_enable_api = QPushButton("Kích hoạt Gemini API (Console)")
        self.btn_enable_api.setObjectName("GAIBtnSec")
        self.btn_enable_api.setFixedHeight(30)
        self.btn_enable_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_enable_api.clicked.connect(lambda: webbrowser.open(CLOUD_CONSOLE_GEMINI_URL))
        proj_btns.addWidget(self.btn_enable_api)
        l_proj.addLayout(proj_btns)

        # Thẻ 3: GEMINI API KEY MANAGER
        c_key = QFrame()
        c_key.setObjectName("GAICard")
        l_key = QVBoxLayout(c_key)
        l_key.setContentsMargins(14, 12, 14, 12)
        l_key.setSpacing(8)
        l_key.addWidget(self._card_title("GEMINI API KEY MANAGER"))

        self.cmb_key_profiles = QComboBox()
        self.cmb_key_profiles.setObjectName("GAICombo")
        self.cmb_key_profiles.setFixedHeight(32)
        self.cmb_key_profiles.currentIndexChanged.connect(self._on_profile_selected)
        l_key.addWidget(self.cmb_key_profiles)

        self.lbl_key_status = QLabel("Chưa kiểm tra API Key")
        self.lbl_key_status.setWordWrap(True)
        self.lbl_key_status.setStyleSheet("color: #A0A6B8; font-size: 12px;")
        l_key.addWidget(self.lbl_key_status)

        key_btns = QHBoxLayout()
        key_btns.setSpacing(6)
        self.btn_add_key = QPushButton("+ Thêm / Sửa Key")
        self.btn_add_key.setObjectName("GAIBtnSec")
        self.btn_add_key.setFixedHeight(30)
        self.btn_add_key.clicked.connect(self._prompt_add_api_key)

        self.btn_del_key = QPushButton("Xóa Key")
        self.btn_del_key.setObjectName("GAIBtnSec")
        self.btn_del_key.setFixedHeight(30)
        self.btn_del_key.clicked.connect(self._delete_selected_key)

        for b in (self.btn_add_key, self.btn_del_key):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            key_btns.addWidget(b)
        l_key.addLayout(key_btns)

        # Thẻ 4: QUYỀN TRUY CẬP & MODEL KHẢ DỤNG
        c_perm = QFrame()
        c_perm.setObjectName("GAICard")
        l_perm = QVBoxLayout(c_perm)
        l_perm.setContentsMargins(14, 12, 14, 12)
        l_perm.setSpacing(6)
        l_perm.addWidget(self._card_title("QUYỀN TRUY CẬP & MODEL"))

        self._perm_labels: dict[str, QLabel] = {}
        for pkey, plbl in [
            ("translate", "Dịch thuật & SRT"),
            ("content", "Tạo nội dung & Review"),
            ("audio", "Xử lý âm thanh"),
            ("video", "Phân tích video"),
            ("tts", "Sử dụng TTS"),
        ]:
            lbl = QLabel(f"● {plbl}: Chưa kiểm tra")
            lbl.setStyleSheet("color: #A0A6B8; font-size: 12px;")
            self._perm_labels[pkey] = lbl
            l_perm.addWidget(lbl)

        probe_row = QHBoxLayout()
        probe_row.setSpacing(6)
        self.cmb_test_model = QComboBox()
        self.cmb_test_model.setObjectName("GAICombo")
        self.cmb_test_model.setFixedHeight(30)
        self.btn_test_model = QPushButton("Chạy thử model")
        self.btn_test_model.setObjectName("GAIBtnSec")
        self.btn_test_model.setFixedHeight(30)
        self.btn_test_model.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test_model.clicked.connect(self._probe_selected_model)
        probe_row.addWidget(self.cmb_test_model, 1)
        probe_row.addWidget(self.btn_test_model)
        l_perm.addLayout(probe_row)

        grid.addWidget(c_acc, 0, 0)
        grid.addWidget(c_proj, 0, 1)
        grid.addWidget(c_key, 1, 0)
        grid.addWidget(c_perm, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        # ---- THANH TIẾN TRÌNH & KẾT QUẢ CHẨN ĐOÁN 12 BƯỚC ----
        self.bar_diag = GradientProgressBar("#FF003C", "#FF365D", height=6)
        self.bar_diag.setVisible(False)
        root.addWidget(self.bar_diag)

        self.txt_diag = QTextEdit()
        self.txt_diag.setReadOnly(True)
        self.txt_diag.setMaximumHeight(145)
        self.txt_diag.setVisible(False)
        self.txt_diag.setStyleSheet(
            "background-color: #111218; color: #F5F6FA; border: 1px solid #252834; border-radius: 10px; padding: 8px; font-size: 12px;"
        )
        root.addWidget(self.txt_diag)

        self.refresh_state()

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
            self.lbl_google_state.setText("● Chưa đăng nhập (Có thể dùng trực tiếp API Key)")
            self.lbl_google_state.setStyleSheet("color: #A0A6B8; font-size: 12px;")

        if acc["project_id"]:
            self.lbl_proj_info.setText(f"{acc['project_name'] or acc['project_id']} ({acc['project_id']})")
        else:
            self.lbl_proj_info.setText("Dùng trực tiếp Gemini Developer API (Google AI Studio)")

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
                self.cmb_key_profiles.addItem("(Chưa có API Key — bấm '+ Thêm / Sửa Key')", "")
        else:
            self.cmb_key_profiles.setCurrentIndex(sel_idx)
        self.cmb_key_profiles.blockSignals(False)

        res = self.mgr.resolve_active_api_key()
        if res.active_key:
            warn = f"\n⚠ Xung đột: {len(res.conflicts)} khóa khác nguồn" if res.conflicts else ""
            self.lbl_key_status.setText(f"● Khóa hoạt động: {mask_api_key(res.active_key)} ({res.source_name}){warn}")
            self.lbl_key_status.setStyleSheet(
                f"color: {'#FFB547' if res.conflicts else '#25D695'}; font-size: 12px; font-weight: 600;"
            )
        else:
            self.lbl_key_status.setText("● Chưa có Gemini API Key")
            self.lbl_key_status.setStyleSheet("color: #FF365D; font-size: 12px; font-weight: 600;")

    def _on_profile_selected(self) -> None:
        pid = str(self.cmb_key_profiles.currentData() or "")
        if pid and self.mgr.set_default_profile(pid):
            self.refresh_state()
            self.config_synced.emit()
            show_toast(self, "Đã chuyển API Key mặc định và đồng bộ sang các module.", "success")

    def _prompt_add_api_key(self) -> None:
        label, ok1 = QInputDialog.getText(self, "Thêm Gemini API Key", "Tên hồ sơ (ví dụ: Cá nhân / AI Studio):", text="Google AI Studio")
        if not ok1:
            return
        key, ok2 = QInputDialog.getText(
            self,
            "Nhập Gemini API Key",
            "Dán API Key lấy từ https://aistudio.google.com/apikeys\n(Lưu an toàn bằng Windows Credential Manager, không lưu dạng văn bản thuần):",
            QLineEdit.EchoMode.Password,
        )
        if not ok2 or not key.strip():
            return
        self.mgr.add_or_update_api_key(label, key.strip(), set_default=True)
        self.refresh_state()
        self.config_synced.emit()
        show_toast(self, "Đã lưu API Key an toàn. Đang tự động kiểm tra kết nối...", "info")
        self.run_auto_diagnostic_async()

    def _delete_selected_key(self) -> None:
        pid = str(self.cmb_key_profiles.currentData() or "")
        if not pid:
            return
        if QMessageBox.question(self, "Xóa API Key", "Xóa hồ sơ API Key này khỏi cấu hình cục bộ?") == QMessageBox.StandardButton.Yes:
            self.mgr.delete_profile(pid)
            self.refresh_state()
            self.config_synced.emit()
            show_toast(self, "Đã xóa hồ sơ API Key khỏi thiết bị.", "info")

    def _start_oauth_login(self) -> None:
        cid = str(self.config.get("google_oauth_client_id", "") or "")
        if not cid:
            cid, ok = QInputDialog.getText(
                self,
                "Google OAuth 2.0 Desktop Client ID",
                "Nhập Google OAuth Desktop Client ID (từ Google Cloud Console).\n(Hoặc bấm Hủy nếu bạn chỉ dùng API Key từ Google AI Studio):",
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

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _sign_out_google(self) -> None:
        ok, msg = self.mgr.sign_out_google(revoke_remote=False)
        self.refresh_state()
        show_toast(self, msg, "info" if ok else "warning")

    def _probe_selected_model(self) -> None:
        mid = str(self.cmb_test_model.currentData() or self.cmb_test_model.currentText() or "").strip()
        if not mid:
            show_toast(self, "Hãy bấm 'Kiểm tra & Khắc phục kết nối AI' để tải danh sách model trước.", "warning")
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

            steps, models = holder[0] if holder else ([], [])
            self._discovered_models = models
            lines: list[str] = []
            has_err = False
            for st in steps:
                icon = {"ok": "✓", "warn": "⚠", "error": "✗", "skipped": "•"}.get(st.status, "•")
                if st.status == "error":
                    has_err = True
                lines.append(f"{icon} [{st.index:02d}] {st.title}: {st.detail}")
            self.txt_diag.setPlainText("\n".join(lines))

            # Cập nhật thẻ Quyền truy cập & combobox model
            self.cmb_test_model.clear()
            for m in models:
                self.cmb_test_model.addItem(f"{m.display_name} ({m.id})", m.id)

            if models:
                self._set_perm("translate", True, f"Dịch thuật & SRT: Sẵn sàng ({len(models)} model)")
                self._set_perm("content", True, f"Tạo nội dung & Review: Sẵn sàng")
                self._set_perm("audio", any(m.supports_audio for m in models), "Xử lý âm thanh: " + ("Hỗ trợ" if any(m.supports_audio for m in models) else "Chưa hỗ trợ"))
                self._set_perm("video", any(m.supports_video for m in models), "Phân tích video: " + ("Hỗ trợ" if any(m.supports_video for m in models) else "Chưa hỗ trợ"))
                self._set_perm("tts", any(m.supports_tts for m in models), "Sử dụng TTS: " + ("Hỗ trợ" if any(m.supports_tts for m in models) else "Dùng TTS cục bộ"))
            elif has_err:
                for k in self._perm_labels:
                    self._set_perm(k, False, f"{self._perm_labels[k].text().split(':')[0].lstrip('● ')}: Bị từ chối / Chưa kết nối")

            self.refresh_state()
            self.config_synced.emit()
            show_toast(
                self,
                "Kiểm tra 12 bước hoàn tất — Gemini AI sẵn sàng!" if not has_err else "Phát hiện lỗi kết nối — xem chi tiết chẩn đoán bên dưới.",
                "success" if not has_err else "error",
            )

        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _set_perm(self, key: str, ok: bool, text: str) -> None:
        lbl = self._perm_labels.get(key)
        if lbl is None:
            return
        col = PREMIUM_PALETTE["success"] if ok else PREMIUM_PALETTE["accent_red_light"]
        lbl.setText(f"● {text}")
        lbl.setStyleSheet(f"color: {col}; font-size: 12px; font-weight: 600;")
