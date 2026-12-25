from __future__ import annotations

import threading
import webbrowser
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.ai_provider_center import (
    AI_SOURCE_MODES,
    ASR_PROVIDER_CATALOG,
    CUSTOMER_AI_PRESETS,
    PROVIDER_BILLING_META,
    AIProviderCenter,
)
from core.gemini_auto_setup import (
    AI_TASK_ROLES,
    GeminiAutoSetupManager,
    audit_no_key_local_sources,
)
from core.models import ProviderSpec
from core.provider_setup import ProviderSetupManager
from connectors.browser.session_manager import SessionManager
from providers.registry import ProviderRegistry
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme
from ui.widgets.premium_ui_kit import show_toast

_CENTER_QSS = """
QWidget#AICenterRoot { background-color: #09090D; color: #FFFFFF; font-family: 'Be Vietnam Pro', 'Inter', 'Segoe UI', sans-serif; }
QFrame#AICenterCard { background-color: #17171F; border: 1px solid #2C2C38; border-radius: 14px; }
QFrame#AICenterCard:hover { border-color: #FF174D; background-color: #1E1E29; }
QFrame#AICenterPanel { background-color: #111118; border: 1px solid #2C2C38; border-radius: 12px; }
QPushButton#AIBtnPrimary {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF003C, stop:1 #FF3975);
    color: #FFFFFF; border: none; border-radius: 9px; padding: 0 16px; font-size: 12.5px; font-weight: 700; min-height: 36px;
}
QPushButton#AIBtnPrimary:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF315F, stop:1 #FF5C8D); }
QPushButton#AIBtnSec {
    background-color: #1B1B26; color: #FFFFFF; border: 1px solid #2C2C38;
    border-radius: 8px; padding: 4px 12px; font-size: 12px; font-weight: 600; min-height: 32px;
}
QPushButton#AIBtnSec:hover { background-color: #252534; border-color: #FF174D; }
QPushButton#AIFilterBtn {
    background-color: transparent; color: #A8A8BA; border: 1px solid transparent;
    border-radius: 8px; padding: 4px 11px; font-size: 12px; font-weight: 600;
}
QPushButton#AIFilterBtn:hover { background-color: #17171F; color: #FFFFFF; }
QPushButton#AIFilterBtn[active="true"] { background-color: rgba(255,0,60,0.16); color: #FFFFFF; border: 1px solid rgba(255,23,77,0.55); }
QLineEdit, QComboBox, QDoubleSpinBox {
    background-color: #101017; color: #FFFFFF; border: 1px solid #2C2C38;
    border-radius: 8px; padding: 4px 10px; font-size: 12px; min-height: 30px;
}
QLineEdit:focus, QComboBox:focus { border-color: #FF174D; }
QTabWidget::pane { background-color: #101017; border: 1px solid #2C2C38; border-radius: 12px; top: -1px; }
QTabBar::tab { background-color: #17171F; color: #A8A8BA; border: 1px solid #2C2C38; padding: 7px 16px; border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 4px; font-weight: 600; }
QTabBar::tab:selected { background-color: #22222D; color: #FFFFFF; border-bottom: 2px solid #FF003C; }
"""

_STATUS_COLOR_MAP: dict[str, tuple[str, str]] = {
    "CONNECTED": ("#22C55E", "Đã kết nối"),
    "READY": ("#22D3EE", "Sẵn sàng"),
    "NOT CONFIGURED": ("#818199", "Chưa cấu hình"),
    "NEED LOGIN": ("#FFAA45", "Cần đăng nhập"),
    "NEED API KEY": ("#FACC15", "Cần API Key"),
    "QUOTA EXCEEDED": ("#F97316", "Hết hạn mức"),
    "UNAVAILABLE": ("#818199", "Ngoại tuyến"),
    "ERROR": ("#FF315F", "Lỗi kết nối"),
    "NOT TESTED": ("#A8A8BA", "Chưa kiểm tra"),
}

_BADGE_COLORS: dict[str, str] = {
    "FREE": "#22C55E",
    "FREE TIER": "#2DD4BF",
    "TRIAL": "#3B82F6",
    "PREMIUM": "#955CFF",
    "LOCAL": "#22D3EE",
    "API": "#438BFF",
    "CONNECTED": "#22C55E",
    "OFFLINE": "#818199",
    "SETUP REQUIRED": "#FACC15",
}


class _ProviderConfigDialog(QDialog):
    """Hộp thoại cấu hình gọn cho từng nhà cung cấp: API Key (Windows Credential Manager), Base URL / Region & Mở trang lấy key."""

    def __init__(self, spec: ProviderSpec, registry: ProviderRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.registry = registry
        self.setWindowTitle(f"Cấu hình — {spec.name}")
        self.setMinimumWidth(460)
        self.setStyleSheet(_CENTER_QSS)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        lay.addWidget(QLabel(f"<b style='font-size:15px;'>{spec.name}</b><br><span style='color:#A8A8BA; font-size:12px;'>{spec.description}</span>"))

        form = QFormLayout()
        form.setSpacing(8)

        self.edt_key = QLineEdit()
        self.edt_key.setEchoMode(QLineEdit.EchoMode.Password)
        has_key = bool(registry.secrets and registry.secrets.has_secret(spec.id, field="api_key"))
        self.edt_key.setPlaceholderText("Đã lưu API Key bảo mật (dán hoặc nhập mới để thay đổi)..." if has_key else "Dán hoặc nhập API Key của bạn vào đây...")
        if spec.auth_type == "api_key":
            key_row = QWidget()
            krl = QHBoxLayout(key_row)
            krl.setContentsMargins(0, 0, 0, 0)
            krl.setSpacing(6)
            krl.addWidget(self.edt_key, 1)

            btn_eye = QPushButton("Hiện")
            btn_eye.setObjectName("AIBtnSec")
            btn_eye.setCheckable(True)
            btn_eye.setFixedWidth(54)
            btn_eye.setToolTip("Hiện / ẩn API Key")
            btn_eye.toggled.connect(
                lambda on, b=btn_eye: (
                    self.edt_key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
                    b.setText("Ẩn" if on else "Hiện"),
                )
            )

            btn_paste = QPushButton("Dán")
            btn_paste.setObjectName("AIBtnSec")
            btn_paste.setFixedWidth(54)
            btn_paste.setToolTip("Dán API Key từ khay nhớ tạm")
            btn_paste.clicked.connect(self._paste_key)

            krl.addWidget(btn_eye)
            krl.addWidget(btn_paste)
            form.addRow("API Key (BYOK):", key_row)

        self.edt_base_url = QLineEdit()
        cur_url = str(registry.config.get(f"providers.{spec.id}.base_url") or spec.default_options.get("base_url") or "")
        self.edt_base_url.setText(cur_url)
        if spec.id in ("custom_openai", "llama_cpp", "ollama") or "base_url" in spec.default_options:
            form.addRow("Endpoint Base URL:", self.edt_base_url)

        self.edt_region = QLineEdit()
        cur_reg = str(registry.config.get(f"providers.{spec.id}.region") or spec.default_options.get("region") or "")
        self.edt_region.setText(cur_reg)
        if spec.id in ("microsoft_translator", "azure_speech"):
            form.addRow("Azure Region:", self.edt_region)

        lay.addLayout(form)

        btns = QHBoxLayout()
        if spec.api_key_url:
            btn_web = QPushButton("Mở trang lấy API Key")
            btn_web.setObjectName("AIBtnSec")
            btn_web.clicked.connect(lambda: webbrowser.open(spec.api_key_url))
            btns.addWidget(btn_web)
        if spec.auth_type == "api_key" and has_key:
            btn_del = QPushButton("Xóa Key")
            btn_del.setObjectName("AIBtnSec")
            btn_del.clicked.connect(self._delete_key)
            btns.addWidget(btn_del)
        btns.addStretch()
        btn_cancel = QPushButton("Hủy")
        btn_cancel.setObjectName("AIBtnSec")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Lưu cấu hình")
        btn_save.setObjectName("AIBtnPrimary")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

    def _paste_key(self) -> None:
        cb = QApplication.clipboard()
        txt = (cb.text() if cb is not None else "").strip()
        if not txt:
            show_toast(self, "Khay nhớ tạm hiện đang trống.", "warning")
            return
        self.edt_key.setText(txt)
        self.edt_key.setFocus()

    def _delete_key(self) -> None:
        if self.registry.secrets:
            self.registry.secrets.delete_secret(self.spec.id, field="api_key")
        self.accept()

    def _save(self) -> None:
        key_val = self.edt_key.text().strip()
        try:
            if key_val and self.registry.secrets:
                self.registry.secrets.set_secret(self.spec.id, key_val, field="api_key")
            if self.edt_base_url.text().strip():
                self.registry.config.set(f"providers.{self.spec.id}.base_url", self.edt_base_url.text().strip(), save=True)
            if self.edt_region.text().strip():
                self.registry.config.set(f"providers.{self.spec.id}.region", self.edt_region.text().strip(), save=True)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi lưu cấu hình", f"Không thể lưu API Key: {exc}")
            return
        self.accept()


class ConnectionsView(QWidget):
    """Multi-Platform AI Provider Center — Quản lý tập trung Dịch thuật, TTS, ASR, Preset, Ngân sách & Kết nối 1 chạm."""

    models_synced = Signal()
    _check_done_sig = Signal(object)
    _single_done_sig = Signal(str, object)
    _gemini_setup_done_sig = Signal(object)

    def __init__(
        self,
        registry: ProviderRegistry,
        session_manager: SessionManager,
        on_connect_browser: Callable[[ProviderSpec], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.session_manager = session_manager
        self.on_connect_browser = on_connect_browser
        self.setup_manager = ProviderSetupManager(registry, session_manager)
        self.ai_center = AIProviderCenter(registry)
        self.gemini_setup = GeminiAutoSetupManager(registry)

        self._active_filter = "all"
        self._health_cache: dict[str, dict[str, Any]] = {}
        self._favorites: set[str] = set(registry.config.get("ai_center.favorites", []) or [])
        self._busy = False

        self._check_done_sig.connect(self._on_bulk_check_done, Qt.ConnectionType.QueuedConnection)
        self._single_done_sig.connect(self._on_single_check_done, Qt.ConnectionType.QueuedConnection)
        self._gemini_setup_done_sig.connect(self._on_gemini_setup_done, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("AICenterRoot")
        self.setStyleSheet(_CENTER_QSS)
        self._build_ui()
        self.refresh_table()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        # ---- 1. HEADER & 2 NÚT 1 CHẠM ----
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.addWidget(QLabel("<b style='font-size:20px; color:#FFFFFF;'>AI Provider Center — Trung tâm Kết nối Đa nền tảng</b>"))
        self.lbl_summary = QLabel("Hỗ trợ BYOK (API cá nhân), Miễn phí trực tuyến, Local Offline & Hybrid. Không tự động chuyển sang trả phí.")
        self.lbl_summary.setStyleSheet("color: #A8A8BA; font-size: 12px;")
        title_col.addWidget(self.lbl_summary)

        self.btn_auto_connect = QPushButton(" KẾT NỐI AI TỰ ĐỘNG")
        self.btn_auto_connect.setObjectName("AIBtnPrimary")
        self.btn_auto_connect.setIcon(make_svg_icon("sparkles", "#FFFFFF", 16))
        self.btn_auto_connect.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_connect.clicked.connect(self.run_auto_setup)

        self.btn_check_all = QPushButton(" Kiểm tra tất cả kết nối")
        self.btn_check_all.setObjectName("AIBtnSec")
        self.btn_check_all.setIcon(make_svg_icon("refresh", "#22D3EE", 15))
        self.btn_check_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_all.clicked.connect(self.run_check_all_connections)

        self.btn_open_aistudio = QPushButton(" Mở Google AI Studio")
        self.btn_open_aistudio.setObjectName("AIBtnSec")
        self.btn_open_aistudio.setToolTip("Mở trang quản lý Gemini API Key chính thức trên trình duyệt (https://aistudio.google.com/apikey)")
        self.btn_open_aistudio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_aistudio.clicked.connect(lambda: webbrowser.open("https://aistudio.google.com/apikey"))

        self.btn_sync_gemini_roles = QPushButton(" Phân vai 8 Model Gemini")
        self.btn_sync_gemini_roles.setObjectName("AIBtnSec")
        self.btn_sync_gemini_roles.setToolTip("Tự động lấy model Gemini thực tế trên tài khoản và phân vai tối ưu cho 8 chức năng")
        self.btn_sync_gemini_roles.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_gemini_roles.clicked.connect(self.run_gemini_8_role_setup)

        hdr.addLayout(title_col, 1)
        hdr.addWidget(self.btn_open_aistudio)
        hdr.addWidget(self.btn_sync_gemini_roles)
        hdr.addWidget(self.btn_auto_connect)
        hdr.addWidget(self.btn_check_all)
        root.addLayout(hdr)

        # ---- 2. THANH CHỌN 5 CHẾ ĐỘ NGUỒN AI & 6 PRESET KHÁCH HÀNG ----
        mode_panel = QFrame()
        mode_panel.setObjectName("AICenterPanel")
        ml = QVBoxLayout(mode_panel)
        ml.setContentsMargins(14, 10, 14, 10)
        ml.setSpacing(8)

        row_sel = QHBoxLayout()
        row_sel.setSpacing(12)
        row_sel.addWidget(QLabel("<b style='color:#FFFFFF;'>Nhóm nguồn AI:</b>"))
        self.cmb_mode = QComboBox()
        for m_id, m_lbl, _m_desc in AI_SOURCE_MODES:
            self.cmb_mode.addItem(m_lbl, m_id)
        cur_mode = str(self.registry.config.get("ai_center.source_mode", "auto"))
        if (idx := self.cmb_mode.findData(cur_mode)) >= 0:
            self.cmb_mode.setCurrentIndex(idx)
        self.cmb_mode.currentIndexChanged.connect(self._on_mode_or_preset_changed)

        row_sel.addWidget(self.cmb_mode, 1)
        row_sel.addWidget(QLabel("<b style='color:#FFFFFF;'>Preset cấu hình:</b>"))
        self.cmb_preset = QComboBox()
        for pid, pr in CUSTOMER_AI_PRESETS.items():
            self.cmb_preset.addItem(pr.name, pid)
        cur_preset = str(self.registry.config.get("ai_center.preset_id", "balanced"))
        if (idx2 := self.cmb_preset.findData(cur_preset)) >= 0:
            self.cmb_preset.setCurrentIndex(idx2)
        self.cmb_preset.currentIndexChanged.connect(self._on_mode_or_preset_changed)
        row_sel.addWidget(self.cmb_preset, 1)
        ml.addLayout(row_sel)

        self.lbl_preset_detail = QLabel("")
        self.lbl_preset_detail.setWordWrap(True)
        self.lbl_preset_detail.setStyleSheet("color: #A8A8BA; font-size: 11.5px;")
        ml.addWidget(self.lbl_preset_detail)
        root.addWidget(mode_panel)

        self.prog = QProgressBar()
        self.prog.setRange(0, 0)
        self.prog.setFixedHeight(4)
        self.prog.setVisible(False)
        root.addWidget(self.prog)

        # ---- 3. TABS CHÍNH ----
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_providers_tab(), "Nhà cung cấp AI (Dịch && TTS)")
        self.tabs.addTab(self._build_roles_and_local_tab(), "8 Vai trò Gemini && 7 Nguồn Local")
        self.tabs.addTab(self._build_asr_fallback_tab(), "Nhận diện ASR && Chuỗi dự phòng")
        self.tabs.addTab(self._build_usage_cloud_tab(), "Hạn mức, Chi phí && Demo98 AI Cloud")
        root.addWidget(self.tabs, 1)

        self._update_preset_info_label()

    def _build_providers_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Thanh tìm kiếm + 8 bộ lọc nhanh
        f_row = QHBoxLayout()
        f_row.setSpacing(6)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("Tìm nền tảng hoặc model (Gemini, Groq, DeepL, Ollama, Azure...)")
        self.edt_search.setFixedWidth(280)
        self.edt_search.textChanged.connect(self._render_provider_cards)
        f_row.addWidget(self.edt_search)

        self._filter_btns: dict[str, QPushButton] = {}
        for k, lbl in (
            ("all", "Tất cả"),
            ("free", "Miễn phí"),
            ("paid", "Trả phí"),
            ("offline", "Offline"),
            ("connected", "Đã kết nối"),
            ("favorite", "Yêu thích"),
            ("fastest", "Nhanh nhất"),
            ("recommended", "Đề xuất"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("AIFilterBtn")
            b.setProperty("active", k == "all")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, fk=k: self._set_filter(fk))
            self._filter_btns[k] = b
            f_row.addWidget(b)
        f_row.addStretch()
        lay.addLayout(f_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        self._cards_host = QWidget()
        self._cards_grid = QGridLayout(self._cards_host)
        self._cards_grid.setContentsMargins(0, 0, 4, 0)
        self._cards_grid.setSpacing(12)
        scroll.setWidget(self._cards_host)
        lay.addWidget(scroll, 1)
        return tab

    def _build_roles_and_local_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        lay.addWidget(QLabel("<b style='font-size:14px;'>Phân vai tự động 8 chức năng Gemini (từ API chính thức — không hardcode model cũ)</b>"))
        self.tbl_roles = QTableWidget(len(AI_TASK_ROLES), 4)
        self.tbl_roles.setHorizontalHeaderLabels(["Chức năng AI", "Model đang gán", "Trạng thái", "Ghi chú"])
        apply_dark_table_theme(self.tbl_roles)
        self.tbl_roles.verticalHeader().setVisible(False)
        self.tbl_roles.horizontalHeader().setStretchLastSection(True)
        for r, (r_id, r_lbl) in enumerate(AI_TASK_ROLES):
            saved_m = str(self.registry.config.get(f"ai_center.role_models.{r_id}", "") or "")
            self.tbl_roles.setItem(r, 0, QTableWidgetItem(r_lbl))
            self.tbl_roles.setItem(r, 1, QTableWidgetItem(saved_m or "Chưa gán (nhấn Phân vai 8 Model Gemini)"))
            self.tbl_roles.setItem(r, 2, QTableWidgetItem("READY" if saved_m else "NOT CONFIGURED"))
            self.tbl_roles.setItem(r, 3, QTableWidgetItem("Tự khôi phục khi mở lại phần mềm"))
        lay.addWidget(self.tbl_roles, 1)

        lay.addWidget(QLabel("<b style='font-size:14px;'>7 Nguồn AI Local không cần API Key (ưu tiên tiết kiệm chi phí & bảo mật)</b>"))
        local_rows = audit_no_key_local_sources(self.ai_center.root_dir)
        self.tbl_local = QTableWidget(len(local_rows), 4)
        self.tbl_local.setHorizontalHeaderLabels(["Công cụ Local", "Nhóm", "Trạng thái thực tế", "Chi tiết trên máy"])
        apply_dark_table_theme(self.tbl_local)
        self.tbl_local.verticalHeader().setVisible(False)
        self.tbl_local.horizontalHeader().setStretchLastSection(True)
        for r, item in enumerate(local_rows):
            self.tbl_local.setItem(r, 0, QTableWidgetItem(item["name"]))
            self.tbl_local.setItem(r, 1, QTableWidgetItem(item["category"]))
            self.tbl_local.setItem(r, 2, QTableWidgetItem(item["status"]))
            self.tbl_local.setItem(r, 3, QTableWidgetItem(item["detail"]))
        lay.addWidget(self.tbl_local, 1)
        return tab

    def run_gemini_8_role_setup(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.prog.setVisible(True)
        self.lbl_summary.setText("Đang kiểm tra Gemini API Key & tự động phân vai 8 model khả dụng...")

        def _worker() -> None:
            rep = self.gemini_setup.discover_and_assign_8_roles(save_to_config=True)
            try:
                self._gemini_setup_done_sig.emit(rep)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="d98-gemini-8roles", daemon=True).start()

    def _on_gemini_setup_done(self, rep: Any) -> None:
        self._busy = False
        self.prog.setVisible(False)
        self.lbl_summary.setText(rep.message if rep.ok else f"{rep.message} {rep.error_guidance}")
        if rep.ok and hasattr(self, "tbl_roles"):
            for r, (r_id, _r_lbl) in enumerate(AI_TASK_ROLES):
                asg = rep.role_assignments.get(r_id)
                if asg:
                    self.tbl_roles.setItem(r, 1, QTableWidgetItem(asg.model_id or "Fallback Local/Edge"))
                    self.tbl_roles.setItem(r, 2, QTableWidgetItem(asg.status))
                    self.tbl_roles.setItem(r, 3, QTableWidgetItem(asg.note))
            show_toast(self, f"Đã tự động phân vai 8 chức năng từ {rep.discovered_models_count} model Gemini.", "success")
            self.models_synced.emit()
        elif not rep.ok:
            show_toast(self, rep.error_guidance or rep.message, "warning")

    def _build_asr_fallback_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)

        lay.addWidget(QLabel("<b style='font-size:14px;'>Danh mục Nhận diện Giọng nói (ASR Local & Online)</b>"))
        tbl = QTableWidget(len(ASR_PROVIDER_CATALOG), 6)
        tbl.setHorizontalHeaderLabels(["Model / Dịch vụ ASR", "Loại", "VRAM", "Phân biệt người nói", "Ngôn ngữ hỗ trợ", "Chi phí"])
        apply_dark_table_theme(tbl)
        tbl.verticalHeader().setVisible(False)
        tbl.horizontalHeader().setStretchLastSection(True)
        for r, item in enumerate(ASR_PROVIDER_CATALOG):
            tbl.setItem(r, 0, QTableWidgetItem(item["name"]))
            tbl.setItem(r, 1, QTableWidgetItem("LOCAL" if item["kind"] == "local" else "ONLINE API"))
            tbl.setItem(r, 2, QTableWidgetItem(f"{item['vram_gb']:.1f} GB" if item["vram_gb"] > 0 else "Cloud"))
            tbl.setItem(r, 3, QTableWidgetItem("Có" if item["diarization"] else "Không"))
            tbl.setItem(r, 4, QTableWidgetItem(item["languages"]))
            tbl.setItem(r, 5, QTableWidgetItem(item["cost"]))
        lay.addWidget(tbl, 1)

        fb_box = QFrame()
        fb_box.setObjectName("AICenterPanel")
        fl = QVBoxLayout(fb_box)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.addWidget(QLabel("<b style='font-size:14px;'>Chuỗi dự phòng tự động theo Preset đang chọn</b>"))
        self.lbl_fallback_chains = QLabel("")
        self.lbl_fallback_chains.setWordWrap(True)
        self.lbl_fallback_chains.setStyleSheet("color: #D4D4E4; font-size: 12px;")
        fl.addWidget(self.lbl_fallback_chains)
        fl.addWidget(QLabel("<span style='color:#FFAA45; font-size:11.5px;'>• Bảo vệ đồng nhất giọng nói: Khi chuyển nguồn TTS dự phòng, phần mềm KHÔNG tự đổi giọng giữa video; nếu không có giọng tương đương sẽ tạm dừng hỏi bạn.</span>"))
        lay.addWidget(fb_box)
        return tab

    def _build_usage_cloud_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)

        # Kiểm soát ngân sách
        bud_panel = QFrame()
        bud_panel.setObjectName("AICenterPanel")
        bl = QHBoxLayout(bud_panel)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(12)
        bl.addWidget(QLabel("<b>Giới hạn ngân sách (USD):</b>"))
        self.spn_video_cap = QDoubleSpinBox()
        self.spn_video_cap.setRange(0.0, 500.0)
        self.spn_video_cap.setPrefix("Video: $")
        self.spn_video_cap.setValue(self.ai_center.usage_ledger.limits.per_video_usd)
        self.spn_day_cap = QDoubleSpinBox()
        self.spn_day_cap.setRange(0.0, 1000.0)
        self.spn_day_cap.setPrefix("Ngày: $")
        self.spn_day_cap.setValue(self.ai_center.usage_ledger.limits.per_day_usd)
        self.spn_month_cap = QDoubleSpinBox()
        self.spn_month_cap.setRange(0.0, 5000.0)
        self.spn_month_cap.setPrefix("Tháng: $")
        self.spn_month_cap.setValue(self.ai_center.usage_ledger.limits.per_month_usd)
        btn_save_bud = QPushButton("Lưu ngân sách")
        btn_save_bud.setObjectName("AIBtnPrimary")
        btn_save_bud.clicked.connect(self._save_budget)
        for w in (self.spn_video_cap, self.spn_day_cap, self.spn_month_cap, btn_save_bud):
            bl.addWidget(w)
        bl.addStretch()
        lay.addWidget(bud_panel)

        # Bảng Usage Dashboard
        self.tbl_usage = QTableWidget(0, 7)
        self.tbl_usage.setHorizontalHeaderLabels(["Nhà cung cấp", "Gói", "Hạn mức còn lại", "Token Vào / Ra", "Ký tự TTS", "Số yêu cầu", "Chi phí đã ghi nhận"])
        apply_dark_table_theme(self.tbl_usage)
        self.tbl_usage.verticalHeader().setVisible(False)
        self.tbl_usage.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.tbl_usage, 1)

        # Phương thức 2: Demo98 AI Cloud (trung thực trạng thái chưa triển khai)
        cloud_box = QFrame()
        cloud_box.setObjectName("AICenterPanel")
        cl = QVBoxLayout(cloud_box)
        cl.setContentsMargins(14, 10, 14, 10)
        c_status = self.ai_center.get_demo98_cloud_status()
        cl.addWidget(QLabel(f"<b style='font-size:14px;'>Phương thức 2: Demo98 AI Cloud</b> · <span style='color:#FACC15;'>[{c_status['status']}]</span>"))
        lbl_cm = QLabel(c_status["message"])
        lbl_cm.setWordWrap(True)
        lbl_cm.setStyleSheet("color: #A8A8BA; font-size: 12px;")
        cl.addWidget(lbl_cm)
        lay.addWidget(cloud_box)
        self._refresh_usage_table()
        return tab

    # ------------------------------------------------------------------
    # CẬP NHẬT GIAO DIỆN & TƯƠNG TÁC
    # ------------------------------------------------------------------
    def _on_mode_or_preset_changed(self) -> None:
        self.registry.config.set("ai_center.source_mode", str(self.cmb_mode.currentData() or "auto"), save=True)
        self.registry.config.set("ai_center.preset_id", str(self.cmb_preset.currentData() or "balanced"), save=True)
        self._update_preset_info_label()

    def _update_preset_info_label(self) -> None:
        pid = str(self.cmb_preset.currentData() or "balanced")
        pr = CUSTOMER_AI_PRESETS.get(pid, CUSTOMER_AI_PRESETS["balanced"])
        self.lbl_preset_detail.setText(
            f"<b>Chất lượng:</b> {pr.expected_quality} · <b>Tài nguyên:</b> {pr.hardware_need}<br>"
            f"<b>Dữ liệu Cloud:</b> {pr.cloud_data_policy} · <b>Chi phí:</b> {pr.cost_note}"
        )
        if hasattr(self, "lbl_fallback_chains"):
            self.lbl_fallback_chains.setText(
                f"• <b>Dịch thuật:</b> {' → '.join(pr.translate_chain)}<br>"
                f"• <b>Nhận diện ASR:</b> {' → '.join(pr.asr_chain)}<br>"
                f"• <b>Lồng tiếng TTS:</b> {' → '.join(pr.tts_chain)}<br>"
                f"• <b>OCR:</b> {' → '.join(pr.ocr_chain)}"
            )

    def _set_filter(self, key: str) -> None:
        self._active_filter = key
        for k, b in self._filter_btns.items():
            b.setProperty("active", k == key)
            b.style().unpolish(b)
            b.style().polish(b)
        self._render_provider_cards()

    def refresh_cards(self) -> None:
        """Tương thích ngược với signal từ MainWindow khi đóng trình duyệt đăng nhập."""
        self._health_cache.clear()
        self.refresh_table()

    def refresh_table(self) -> None:
        self._render_provider_cards()
        self._refresh_usage_table()

    def _render_provider_cards(self) -> None:
        while self._cards_grid.count():
            item = self._cards_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        q = self.edt_search.text().strip().lower() if hasattr(self, "edt_search") else ""
        specs: list[ProviderSpec] = []
        for kind in ("translate", "tts"):
            for sp in self.registry.list_specs(kind):
                if sp.id.startswith("mock_"):
                    continue
                specs.append(sp)

        filtered: list[ProviderSpec] = []
        for sp in specs:
            meta = PROVIDER_BILLING_META.get(sp.id, {"badge": "API", "is_paid": sp.auth_type == "api_key", "is_local": sp.auth_type == "local", "speed_rank": 70, "recommended": False})
            hc = self._health_cache.get(sp.id) or self.ai_center.check_single_provider_status(sp, online_ok=True, active_probe=False)
            if q and q not in sp.name.lower() and q not in sp.id.lower() and q not in sp.description.lower():
                continue
            if self._active_filter == "free" and meta["is_paid"]:
                continue
            if self._active_filter == "paid" and not meta["is_paid"]:
                continue
            if self._active_filter == "offline" and not meta["is_local"]:
                continue
            if self._active_filter == "connected" and hc["status"] not in ("CONNECTED", "READY"):
                continue
            if self._active_filter == "favorite" and sp.id not in self._favorites:
                continue
            if self._active_filter == "recommended" and not meta.get("recommended", False):
                continue
            filtered.append(sp)

        if self._active_filter == "fastest":
            filtered.sort(key=lambda s: PROVIDER_BILLING_META.get(s.id, {}).get("speed_rank", 70), reverse=True)

        default_tr = str(self.registry.config.get("default_translate_provider", "gemini"))
        default_tts = str(self.registry.config.get("default_tts_provider", "edge_tts"))

        cols = 3
        for c in range(cols):
            self._cards_grid.setColumnStretch(c, 1)
        for idx, sp in enumerate(filtered):
            card = self._create_provider_card(sp, is_default=(sp.id in (default_tr, default_tts)))
            self._cards_grid.addWidget(card, idx // cols, idx % cols)

    def _create_provider_card(self, sp: ProviderSpec, *, is_default: bool) -> QFrame:
        meta = PROVIDER_BILLING_META.get(sp.id, {"badge": "API", "is_paid": False, "is_local": sp.auth_type == "local"})
        hc = self._health_cache.get(sp.id) or self.ai_center.check_single_provider_status(sp, online_ok=True, active_probe=False)
        st_color, st_vi = _STATUS_COLOR_MAP.get(hc["status"], ("#A8A8BA", hc["status"]))
        badge_txt = hc.get("badge") or meta["badge"]
        badge_col = _BADGE_COLORS.get(badge_txt, "#438BFF")

        card = QFrame()
        card.setObjectName("AICenterCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        ico = QLabel()
        ico.setFixedSize(34, 34)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet(f"background-color: rgba(255,255,255,0.06); border: 1px solid {badge_col}; border-radius: 9px;")
        ico.setPixmap(make_svg_icon("languages" if sp.kind == "translate" else "mic", badge_col, 17).pixmap(QSize(17, 17)))

        name_col = QVBoxLayout()
        name_col.setSpacing(1)
        lbl_n = QLabel(sp.name)
        lbl_n.setWordWrap(True)
        lbl_n.setStyleSheet("color: #FFFFFF; font-size: 13px; font-weight: 700; background: transparent;")
        kind_lbl = "Dịch thuật" if sp.kind == "translate" else "Lồng tiếng TTS"
        m_cnt = hc.get("models_count", 0)
        m_txt = f" · {m_cnt} model" if m_cnt > 0 else ""
        lbl_k = QLabel(f"{kind_lbl}{m_txt}")
        lbl_k.setStyleSheet("color: #A8A8BA; font-size: 11px; background: transparent;")
        name_col.addWidget(lbl_n)
        name_col.addWidget(lbl_k)

        lbl_badge = QLabel(badge_txt)
        lbl_badge.setStyleSheet(f"background-color: rgba(255,255,255,0.08); color: {badge_col}; border: 1px solid {badge_col}; border-radius: 6px; padding: 2px 6px; font-size: 9.5px; font-weight: 800;")

        btn_fav = QPushButton("★" if sp.id in self._favorites else "☆")
        btn_fav.setFixedSize(26, 26)
        btn_fav.setStyleSheet(f"background: transparent; color: {'#FFAA45' if sp.id in self._favorites else '#818199'}; border: none; font-size: 15px;")
        btn_fav.clicked.connect(lambda _c=False, pid=sp.id: self._toggle_favorite(pid))

        top.addWidget(ico)
        top.addLayout(name_col, 1)
        top.addWidget(lbl_badge)
        top.addWidget(btn_fav)
        lay.addLayout(top)

        lat = f" · {hc['latency_ms']:.0f}ms" if hc.get("latency_ms") else ""
        lbl_st = QLabel(f"<span style='color:{st_color};'>● {st_vi}</span>{lat} — <span style='color:#A8A8BA;'>{hc['message']}</span>")
        lbl_st.setWordWrap(True)
        lbl_st.setStyleSheet("font-size: 11.5px; background: transparent;")
        lay.addWidget(lbl_st)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        btn_cfg = QPushButton("Cấu hình")
        btn_cfg.setObjectName("AIBtnSec")
        btn_cfg.clicked.connect(lambda _c=False, s=sp: self._open_config(s))

        btn_test = QPushButton("Kiểm tra")
        btn_test.setObjectName("AIBtnSec")
        btn_test.clicked.connect(lambda _c=False, s=sp: self._test_one(s))

        btn_def = QPushButton("✓ Mặc định" if is_default else "Đặt mặc định")
        btn_def.setObjectName("AIBtnPrimary" if is_default else "AIBtnSec")
        btn_def.clicked.connect(lambda _c=False, s=sp: self._set_default_provider(s))

        btns.addWidget(btn_cfg)
        btns.addWidget(btn_test)
        btns.addWidget(btn_def, 1)
        lay.addLayout(btns)
        return card

    def _toggle_favorite(self, pid: str) -> None:
        if pid in self._favorites:
            self._favorites.remove(pid)
        else:
            self._favorites.add(pid)
        self.registry.config.set("ai_center.favorites", sorted(self._favorites), save=True)
        self._render_provider_cards()

    def _open_config(self, sp: ProviderSpec) -> None:
        if sp.auth_type == "browser_session":
            self.on_connect_browser(sp)
            return
        dlg = _ProviderConfigDialog(sp, self.registry, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._health_cache.pop(sp.id, None)
            self._render_provider_cards()
            self.models_synced.emit()

    def _set_default_provider(self, sp: ProviderSpec) -> None:
        key = "default_translate_provider" if sp.kind == "translate" else "default_tts_provider"
        self.registry.config.set(key, sp.id, save=True)
        show_toast(self, f"Đã đặt mặc định: {sp.name}", "success")
        self._render_provider_cards()
        self.models_synced.emit()

    def _test_one(self, sp: ProviderSpec) -> None:
        self.prog.setVisible(True)
        self.lbl_summary.setText(f"Đang kiểm tra kết nối {sp.name}...")

        def _worker() -> None:
            res = self.ai_center.check_single_provider_status(sp, online_ok=self.ai_center.check_internet(), active_probe=True)
            try:
                self._single_done_sig.emit(sp.id, res)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name=f"d98-test-{sp.id}", daemon=True).start()

    def _on_single_check_done(self, pid: str, res: dict[str, Any]) -> None:
        self.prog.setVisible(False)
        self._health_cache[pid] = res
        self.lbl_summary.setText(f"{pid}: {res['status']} — {res['message']}")
        self._render_provider_cards()
        if res["status"] == "CONNECTED":
            self.models_synced.emit()

    def run_auto_setup(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.prog.setVisible(True)
        self.lbl_summary.setText("Đang chạy KẾT NỐI AI TỰ ĐỘNG (kiểm tra Internet, API, Local models)...")

        def _worker() -> None:
            try:
                rep = self.ai_center.run_one_click_auto_connect()
            except Exception as exc:
                rep = {"error": str(exc)}
            try:
                self._check_done_sig.emit(rep)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="d98-auto-connect", daemon=True).start()

    def run_check_all_connections(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.prog.setVisible(True)
        self.lbl_summary.setText("Đang kiểm tra tất cả kết nối nhà cung cấp...")

        def _worker() -> None:
            try:
                rep = self.ai_center.run_full_system_check(active_probe=True)
            except Exception as exc:
                rep = {"error": str(exc)}
            try:
                self._check_done_sig.emit(rep)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="d98-check-all", daemon=True).start()

    def _on_bulk_check_done(self, rep: dict[str, Any]) -> None:
        self._busy = False
        self.prog.setVisible(False)
        if "error" in rep:
            self.lbl_summary.setText(f"Lỗi kiểm tra: {rep['error']}")
            return
        self._health_cache.update(rep.get("providers") or {})
        note = rep.get("recommendation_note") or f"Hoàn tất kiểm tra: {rep.get('connected_count', 0)}/{rep.get('total_count', 0)} nguồn sẵn sàng."
        self.lbl_summary.setText(note)
        self._render_provider_cards()
        self.models_synced.emit()

    def _save_budget(self) -> None:
        self.ai_center.usage_ledger.limits.per_video_usd = self.spn_video_cap.value()
        self.ai_center.usage_ledger.limits.per_day_usd = self.spn_day_cap.value()
        self.ai_center.usage_ledger.limits.per_month_usd = self.spn_month_cap.value()
        self.ai_center.usage_ledger.save()
        show_toast(self, "Đã lưu giới hạn ngân sách AI.", "success")

    def _refresh_usage_table(self) -> None:
        if not hasattr(self, "tbl_usage"):
            return
        recs = list(self.ai_center.usage_ledger.records.values())
        self.tbl_usage.setRowCount(len(recs))
        for r, rec in enumerate(recs):
            self.tbl_usage.setItem(r, 0, QTableWidgetItem(rec.provider_id))
            self.tbl_usage.setItem(r, 1, QTableWidgetItem(rec.plan_label))
            self.tbl_usage.setItem(r, 2, QTableWidgetItem(rec.remaining_quota))
            self.tbl_usage.setItem(r, 3, QTableWidgetItem(f"{rec.tokens_in:,} / {rec.tokens_out:,}"))
            self.tbl_usage.setItem(r, 4, QTableWidgetItem(f"{rec.tts_chars:,}"))
            self.tbl_usage.setItem(r, 5, QTableWidgetItem(str(rec.requests)))
            self.tbl_usage.setItem(r, 6, QTableWidgetItem(f"${rec.recorded_cost_usd:.4f}"))
