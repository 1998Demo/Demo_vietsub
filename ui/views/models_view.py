from __future__ import annotations

import os
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.branding import get_branding
from core.dubbing import VoiceLibraryManager
from core.model_hub import ModelAsset, ModelHubManager
from core.online_model_manager import (
    OnlineModelManager,
    check_github_release_update,
    check_internet_connectivity,
)
from core.provider_setup import format_bytes
from core.resource_manager import (
    PERFORMANCE_PROFILES,
    RESOURCE_BADGES,
    InventorySnapshot,
    ManagedResource,
    ResourceUpdateManager,
    recommend_for_hardware,
)
from core.task_queue import TaskCancelledError, TaskControl
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, build_app_palette, get_theme_manager


class _ResourceWorker(QObject):
    """Worker chạy nền không làm treo UI, hỗ trợ Tạm dừng / Tiếp tục / Hủy tải qua TaskControl."""

    progress = Signal(int, int, str)
    finished = Signal(bool, object, str)

    def __init__(self, fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any], control: TaskControl) -> None:
        super().__init__()
        self._fn = fn
        self._control = control

    def run(self) -> None:
        try:
            res = self._fn(self._control, lambda c, t, m: self.progress.emit(c, t, m))
            self.finished.emit(True, res, "")
        except TaskCancelledError:
            self.finished.emit(False, None, "Đã hủy tác vụ theo yêu cầu người dùng.")
        except Exception as exc:
            self.finished.emit(False, None, str(exc))


class ModelsView(QWidget):
    """Trung tâm Auto Update & Resource Manager (9 tab) tích hợp trực tiếp vào mục Tài nguyên."""

    resources_changed = Signal()

    def __init__(
        self,
        hub: ModelHubManager,
        on_download_asset: Callable[[ModelAsset], None],
        registry: Any | None = None,
        session_manager: Any | None = None,
        audio_engine: AudioEngine | None = None,
        is_app_busy_fn: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.hub = hub
        self.on_download_asset = on_download_asset
        self.registry = registry
        self.session_manager = session_manager
        self.is_app_busy_fn = is_app_busy_fn

        self.manager = ResourceUpdateManager(
            config=hub.config,
            hub=hub,
            registry=registry,
            session_manager=session_manager,
            audio_engine=audio_engine,
        )
        self.voice_lib = VoiceLibraryManager(registry) if registry is not None else None
        self.online_mgr = OnlineModelManager(models_root=hub.models_root)

        self._snapshot: InventorySnapshot | None = None
        self._tables_map: dict[str, tuple[QTableWidget, list[ManagedResource]]] = {}
        self._worker_thread: QThread | None = None
        self._worker: _ResourceWorker | None = None
        self._live_workers: list[tuple[QThread, _ResourceWorker]] = []
        self._update_dialog: Any = None
        self._control: TaskControl | None = None
        self._busy: bool = False
        self._overview_card_icons: list[tuple[QLabel, str]] = []

        self.setObjectName("ModelsViewRoot")
        self.setAutoFillBackground(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(10)

        # ===== TIÊU ĐỀ & PHIÊN BẢN =====
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        vinfo = self.manager.get_version_info()
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.lbl_title = QLabel(
            f"<span style='font-size:20px; font-weight:700; color:#FFFFFF;'>Trung tâm Cập nhật &amp; Tài nguyên</span> "
            f"<span style='font-size:12px; font-weight:600; color:#A1A1AA;'>v{vinfo.get('version', '2.4.0')}</span>"
        )
        self.lbl_subtitle = QLabel("Quản lý phiên bản, model AI, thư viện, kho giọng và tự động sửa chữa hệ thống.")
        self.lbl_subtitle.setObjectName("ModelsSubtitle")
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_subtitle)
        hdr.addLayout(title_col, 1)

        self.lbl_profile_lbl = QLabel("Hồ sơ hiệu năng:")
        self.lbl_profile_lbl.setObjectName("ModelsFieldLabel")
        self.cmb_profile = QComboBox()
        self.cmb_profile.setObjectName("ModelsCombo")
        self.cmb_profile.setMinimumHeight(34)
        self.cmb_profile.setMinimumWidth(195)
        for pid, plabel in PERFORMANCE_PROFILES:
            self.cmb_profile.addItem(plabel, pid)
        saved_prof = str(hub.config.get("hardware_profile_mode", "balanced") or "balanced")
        idx_p = self.cmb_profile.findData(saved_prof)
        if idx_p >= 0:
            self.cmb_profile.setCurrentIndex(idx_p)
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)
        hdr.addWidget(self.lbl_profile_lbl)
        hdr.addWidget(self.cmb_profile)
        root.addLayout(hdr)

        # ===== 10 NÚT CHỨC NĂNG CHÍNH =====
        self.bar_card = QFrame()
        self.bar_card.setObjectName("ModelsActionBar")
        bar_grid = QGridLayout(self.bar_card)
        bar_grid.setContentsMargins(10, 10, 10, 10)
        bar_grid.setSpacing(8)

        def _make_action_btn(label: str, icon_name: str, role: str = "secondary") -> QPushButton:
            btn = QPushButton(f"  {label}")
            btn.setObjectName(f"ModelsBtn_{role}")
            btn.setProperty("btnRole", role)
            btn.setProperty("iconName", icon_name)
            btn.setFixedHeight(38)
            btn.setIconSize(QSize(18, 18))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            return btn

        self.btn_check_update = _make_action_btn("Kiểm tra cập nhật", "refresh_cw", "primary")
        self.btn_check_update.setProperty("primary", True)
        self.btn_check_update.clicked.connect(self.check_updates_and_rescan)

        self.btn_update_all = _make_action_btn("Cập nhật tất cả", "cloud_download", "secondary")
        self.btn_update_all.clicked.connect(self.run_update_all)

        self.btn_install_missing = _make_action_btn("Cài đặt thành phần còn thiếu", "package_plus", "secondary")
        self.btn_install_missing.clicked.connect(self.run_install_missing)

        self.btn_auto_repair = _make_action_btn("Sửa chữa tự động", "wrench", "secondary")
        self.btn_auto_repair.clicked.connect(self.run_auto_repair)

        self.btn_download_sel = _make_action_btn("Tải xuống đã chọn", "download", "secondary")
        self.btn_download_sel.clicked.connect(self.download_selected_resource)

        self.btn_pause = _make_action_btn("Tạm dừng", "pause", "secondary")
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._pause_active)

        self.btn_resume = _make_action_btn("Tiếp tục", "play", "secondary")
        self.btn_resume.setEnabled(False)
        self.btn_resume.clicked.connect(self._resume_active)

        self.btn_cancel = _make_action_btn("Hủy tải", "x_circle", "danger")
        self.btn_cancel.setProperty("danger", True)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_active)

        self.btn_open_storage = _make_action_btn("Mở thư mục lưu trữ", "folder_open", "secondary")
        self.btn_open_storage.clicked.connect(self._open_storage_dir)

        self.btn_rollback = _make_action_btn("Khôi phục phiên bản trước", "history", "secondary")
        self.btn_rollback.clicked.connect(self.run_rollback)

        self._action_buttons = [
            self.btn_check_update,
            self.btn_update_all,
            self.btn_install_missing,
            self.btn_auto_repair,
            self.btn_download_sel,
            self.btn_pause,
            self.btn_resume,
            self.btn_cancel,
            self.btn_open_storage,
            self.btn_rollback,
        ]
        for i, btn in enumerate(self._action_buttons):
            bar_grid.addWidget(btn, i // 5, i % 5)
        root.addWidget(self.bar_card)

        # ===== THANH TIẾN TRÌNH TẢI (MB/s · ETA) =====
        prog_row = QHBoxLayout()
        prog_row.setSpacing(10)
        self.lbl_op_status = QLabel("Sẵn sàng kiểm kê & cập nhật tài nguyên.")
        self.lbl_op_status.setObjectName("ModelsStatusLabel")
        self.op_progress = QProgressBar()
        self.op_progress.setObjectName("ModelsProgressBar")
        self.op_progress.setRange(0, 100)
        self.op_progress.setFixedWidth(280)
        self.op_progress.setFixedHeight(14)
        self.op_progress.setVisible(False)
        prog_row.addWidget(self.lbl_op_status, 1)
        prog_row.addWidget(self.op_progress)
        root.addLayout(prog_row)

        # ===== 9 TAB TRUNG TÂM CẬP NHẬT =====
        self.tabs = QTabWidget()
        self.tabs.setObjectName("ModelsTabWidget")
        self.tabs.setDocumentMode(False)
        self.tabs.addTab(self._build_overview_tab(), "Tổng quan")
        self.tabs.addTab(self._build_software_tab(), "Phần mềm")
        self.tabs.addTab(self._build_resource_table_tab("models_ai"), "Model AI")
        self.tabs.addTab(self._build_resource_table_tab("translate"), "Dịch thuật")
        self.tabs.addTab(self._build_resource_table_tab("dubbing"), "Lồng tiếng")
        self.tabs.addTab(self._build_voices_tab(), "Kho giọng")
        self.tabs.addTab(self._build_resource_table_tab("libraries"), "Thư viện")
        self.tabs.addTab(self._build_assets_tab(), "Tài nguyên")
        self.tabs.addTab(self._build_history_tab(), "Lịch sử cập nhật")
        root.addWidget(self.tabs, 1)

        # Tương thích ngược thuộc tính self.table cho code/test cũ
        self.table = self._tables_map["models_ai"][0]
        tm = get_theme_manager()
        tm.theme_changed.connect(self._apply_module_theme)
        self._apply_module_theme(tm.tokens())
        # Tránh khóa Main Thread khi khởi động trên Desktop (scan_inventory chạy sau khi cửa sổ chính mở)
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self.refresh_table()
        else:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(180, self.refresh_table)

    def _apply_module_theme(self, tokens) -> None:
        """Áp dụng trực tiếp QSS + QPalette tối đồng bộ Theme Manager cho toàn bộ 9 tab, 10 nút & bảng."""
        is_dark = bool(getattr(tokens, "is_dark", True))
        accent = getattr(tokens, "accent", "#FF0033") if is_dark else "#FF0033"
        accent_hover = getattr(tokens, "accent_hover", "#FF2851") if is_dark else "#FF2851"
        accent_pressed = getattr(tokens, "accent_active", getattr(tokens, "btn_grad_end", "#CC0029")) if is_dark else "#CC0029"

        bg_panel = "#151518" if is_dark else getattr(tokens, "surface", "#FFFFFF")
        bg_card = "#1B1B20" if is_dark else getattr(tokens, "surface_alt", "#F4F4F5")
        bg_input = "#121215" if is_dark else getattr(tokens, "input_bg", "#FFFFFF")
        bg_btn = "#1F1F25" if is_dark else getattr(tokens, "surface_alt", "#F4F4F5")
        bg_hover = "#29292F" if is_dark else getattr(tokens, "hover_bg", "#E4E4E7")
        border = "#303036" if is_dark else getattr(tokens, "border", "#D4D4D8")
        text_main = "#FFFFFF" if is_dark else getattr(tokens, "text_primary", "#18181B")
        text_sec = "#A1A1AA" if is_dark else getattr(tokens, "text_secondary", "#52525B")
        text_dis = "#666670" if is_dark else "#9CA3AF"
        selected_bg = "#450019" if accent.upper() in ("#FF0033", "#FF1744") else getattr(tokens, "selection_bg", "#450019")

        pal = build_app_palette(tokens)
        self.setPalette(pal)
        self.tabs.setPalette(pal)
        self.tabs.tabBar().setPalette(pal)

        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            if page is not None:
                page.setPalette(pal)
                page.setAutoFillBackground(False)

        # Ép palette tối cho QComboBox popup & QTextEdit viewport để diệt triệt để nền trắng Windows
        dark_view_pal = QPalette(pal)
        dark_view_pal.setColor(QPalette.ColorRole.Base, QColor(bg_card))
        dark_view_pal.setColor(QPalette.ColorRole.AlternateBase, QColor(bg_panel))
        dark_view_pal.setColor(QPalette.ColorRole.Window, QColor(bg_panel))
        dark_view_pal.setColor(QPalette.ColorRole.Text, QColor(text_main))
        dark_view_pal.setColor(QPalette.ColorRole.WindowText, QColor(text_main))
        dark_view_pal.setColor(QPalette.ColorRole.Highlight, QColor(selected_bg))
        dark_view_pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))

        if hasattr(self, "cmb_profile"):
            self.cmb_profile.setPalette(dark_view_pal)
            if self.cmb_profile.view() is not None:
                self.cmb_profile.view().setPalette(dark_view_pal)
                self.cmb_profile.view().setAutoFillBackground(True)

        if hasattr(self, "txt_changelog"):
            txt_pal = QPalette(dark_view_pal)
            txt_pal.setColor(QPalette.ColorRole.Base, QColor(bg_input))
            self.txt_changelog.setPalette(txt_pal)
            self.txt_changelog.viewport().setPalette(txt_pal)
            self.txt_changelog.viewport().setAutoFillBackground(True)
            self.txt_changelog.document().setDefaultStyleSheet(
                f"body {{ color: {text_main}; background-color: {bg_input}; }}"
            )

        for edt_name in ("edt_feed_url", "edt_models_dir"):
            edt = getattr(self, edt_name, None)
            if edt is not None:
                edt.setPalette(dark_view_pal)

        if hasattr(self, "overview_scroll"):
            self.overview_scroll.setPalette(pal)
            self.overview_scroll.viewport().setPalette(pal)
            self.overview_scroll.viewport().setAutoFillBackground(False)

        # Cập nhật lại màu tiêu đề chính
        vinfo = self.manager.get_version_info()
        self.lbl_title.setText(
            f"<span style='font-size:20px; font-weight:700; color:{text_main};'>Trung tâm Cập nhật &amp; Tài nguyên</span> "
            f"<span style='font-size:12px; font-weight:600; color:{text_sec};'>v{vinfo.get('version', '2.4.0')}</span>"
        )

        # Cập nhật 10 icon nút chức năng (18px)
        ico_sec = "#E4E4E7" if is_dark else "#27272A"
        for btn in self._action_buttons:
            iname = str(btn.property("iconName") or "package")
            role = str(btn.property("btnRole") or "secondary")
            if role == "primary":
                col = "#FFFFFF"
            elif role == "danger":
                col = "#FF4D6D" if is_dark else "#DC2626"
            else:
                col = ico_sec
            btn.setIcon(make_svg_icon(iname, col, 18))
            btn.setIconSize(QSize(18, 18))

        if hasattr(self, "btn_apply_zip"):
            self.btn_apply_zip.setIcon(make_svg_icon("package_plus", "#FFFFFF", 18))
            self.btn_apply_zip.setIconSize(QSize(18, 18))
        if hasattr(self, "btn_pick_models_dir"):
            self.btn_pick_models_dir.setIcon(make_svg_icon("folder_open", ico_sec, 18))
            self.btn_pick_models_dir.setIconSize(QSize(18, 18))

        # Cập nhật icon cho 6 thẻ Overview Cards
        for lbl_ico, iname in self._overview_card_icons:
            lbl_ico.setPixmap(make_svg_icon(iname, accent, 18).pixmap(QSize(18, 18)))

        # QSS tự chủ 100% cho toàn bộ module ModelsView (không phụ thuộc style Windows mặc định)
        self.setStyleSheet(
            f"""
            QWidget#ModelsViewRoot {{
                background: transparent;
                color: {text_main};
            }}
            QLabel#ModelsSubtitle, QLabel#ModelsFieldLabel, QLabel#ModelsStatusLabel {{
                color: {text_sec};
                background: transparent;
                font-size: 12px;
            }}
            QFrame#ModelsActionBar, QFrame#ModelsSubCard {{
                background-color: {bg_panel};
                border: 1px solid {border};
                border-radius: 10px;
            }}
            QFrame#OverviewCard {{
                background-color: {bg_card};
                border: 1px solid {border};
                border-radius: 10px;
            }}
            QFrame#OverviewCard:hover {{
                border: 1px solid {accent};
            }}
            QLabel#OverviewCardTitle {{
                color: {text_main};
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#OverviewCardBadge {{
                color: {text_main};
                background-color: {selected_bg};
                border: 1px solid {accent};
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QLabel#OverviewCardBody {{
                color: #D4D4D8;
                font-size: 12px;
                background: transparent;
            }}
            QLabel#OverviewCardMetric {{
                color: {text_sec};
                font-size: 11px;
                background: transparent;
            }}
            QPushButton#ModelsBtn_primary {{
                background-color: {accent};
                color: #FFFFFF;
                border: 1px solid {accent};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
                text-align: center;
            }}
            QPushButton#ModelsBtn_primary:hover {{
                background-color: {accent_hover};
                border-color: {accent_hover};
            }}
            QPushButton#ModelsBtn_primary:pressed {{
                background-color: {accent_pressed};
                border-color: {accent_pressed};
            }}
            QPushButton#ModelsBtn_primary:disabled {{
                background-color: #2A161B;
                color: {text_dis};
                border-color: #3A2228;
            }}
            QPushButton#ModelsBtn_secondary {{
                background-color: {bg_btn};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 500;
                text-align: center;
            }}
            QPushButton#ModelsBtn_secondary:hover {{
                background-color: {bg_hover};
                border-color: #45454F;
                color: #FFFFFF;
            }}
            QPushButton#ModelsBtn_secondary:pressed {{
                background-color: #16161B;
            }}
            QPushButton#ModelsBtn_secondary:disabled {{
                background-color: #16161A;
                color: {text_dis};
                border-color: #25252B;
            }}
            QPushButton#ModelsBtn_danger {{
                background-color: transparent;
                color: #FF4D6D;
                border: 1px solid {accent};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
                text-align: center;
            }}
            QPushButton#ModelsBtn_danger:hover {{
                background-color: {accent};
                color: #FFFFFF;
                border-color: {accent};
            }}
            QPushButton#ModelsBtn_danger:pressed {{
                background-color: {accent_pressed};
                color: #FFFFFF;
            }}
            QPushButton#ModelsBtn_danger:disabled {{
                background-color: #16161A;
                color: {text_dis};
                border-color: #3A2228;
            }}
            QComboBox#ModelsCombo {{
                background-color: {bg_card};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 8px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QComboBox#ModelsCombo:hover, QComboBox#ModelsCombo:focus {{
                border-color: {accent};
            }}
            QComboBox#ModelsCombo::drop-down {{
                border: none;
                width: 24px;
                background: transparent;
            }}
            QComboBox#ModelsCombo QAbstractItemView {{
                background-color: {bg_card};
                color: {text_main};
                border: 1px solid {border};
                selection-background-color: {selected_bg};
                selection-color: #FFFFFF;
                outline: none;
            }}
            QLineEdit#ModelsInput {{
                background-color: {bg_input};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
                selection-background-color: {selected_bg};
            }}
            QLineEdit#ModelsInput:focus {{
                border-color: {accent};
            }}
            QTextEdit#ModelsChangelog {{
                background-color: {bg_input};
                color: #E4E4E7;
                border: 1px solid {border};
                border-radius: 8px;
                padding: 10px;
                font-size: 12px;
                selection-background-color: {selected_bg};
            }}
            QProgressBar#ModelsProgressBar, QProgressBar#OverviewBar {{
                background-color: #232329;
                border: 1px solid {border};
                border-radius: 5px;
                text-align: center;
                color: #FFFFFF;
                font-size: 10px;
                font-weight: 600;
            }}
            QProgressBar#ModelsProgressBar::chunk, QProgressBar#OverviewBar::chunk {{
                background-color: {accent};
                border-radius: 4px;
            }}
            QTabWidget#ModelsTabWidget::pane {{
                background-color: {bg_panel};
                border: 1px solid {border};
                border-radius: 10px;
                top: -1px;
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab {{
                background-color: #111114;
                color: {text_sec};
                border: 1px solid transparent;
                border-bottom: 2px solid transparent;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 8px 14px;
                margin-right: 3px;
                font-size: 12px;
                font-weight: 600;
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab:hover {{
                background-color: {bg_hover};
                color: {text_main};
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab:selected {{
                background-color: {bg_card};
                color: #FFFFFF;
                border: 1px solid {border};
                border-bottom: 2px solid {accent};
            }}
            QScrollArea#ModelsScroll {{
                background: transparent;
                border: none;
            }}
            QScrollBar:vertical {{
                background: #121215;
                width: 8px;
                border-radius: 4px;
                margin: 2px;
            }}
            QScrollBar::handle:vertical {{
                background: #3A3A44;
                border-radius: 4px;
                min-height: 28px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {accent};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
                height: 0px;
            }}
            QScrollBar:horizontal {{
                background: #121215;
                height: 8px;
                border-radius: 4px;
                margin: 2px;
            }}
            QScrollBar::handle:horizontal {{
                background: #3A3A44;
                border-radius: 4px;
                min-width: 28px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: {accent};
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
                background: transparent;
                width: 0px;
            }}
            """
        )

        # Đồng bộ bảng dữ liệu ở tất cả tab (triệt tiêu nền trắng viewport & góc header)
        for tbl, _ in self._tables_map.values():
            apply_dark_table_theme(tbl, tokens)
        if hasattr(self, "voices_table"):
            apply_dark_table_theme(self.voices_table, tokens)
        if hasattr(self, "history_table"):
            apply_dark_table_theme(self.history_table, tokens)

    # Giữ tương thích ngược nếu nơi nào gọi trực tiếp _refresh_theme_icons
    def _refresh_theme_icons(self, tokens) -> None:
        self._apply_module_theme(tokens)

    # ------------------------------------------------------------------
    # Xây dựng các Tab
    # ------------------------------------------------------------------
    def _create_overview_card(
        self, title: str, icon_name: str, badge_text: str = "—"
    ) -> tuple[QFrame, QLabel, QLabel, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("OverviewCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        lbl_ico = QLabel()
        lbl_ico.setFixedSize(20, 20)
        lbl_ico.setStyleSheet("background: transparent;")
        self._overview_card_icons.append((lbl_ico, icon_name))
        lbl_t = QLabel(title)
        lbl_t.setObjectName("OverviewCardTitle")
        lbl_badge = QLabel(badge_text)
        lbl_badge.setObjectName("OverviewCardBadge")
        top.addWidget(lbl_ico)
        top.addWidget(lbl_t, 1)
        top.addWidget(lbl_badge)
        cl.addLayout(top)

        body = QLabel("Đang quét dữ liệu...")
        body.setObjectName("OverviewCardBody")
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        cl.addWidget(body, 1)
        return card, lbl_badge, body, cl

    def _build_overview_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        outer = QVBoxLayout(w)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)

        self.overview_scroll = QScrollArea()
        self.overview_scroll.setObjectName("ModelsScroll")
        self.overview_scroll.setWidgetResizable(True)
        self.overview_scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        inner.setAutoFillBackground(False)
        grid = QGridLayout(inner)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(10)

        # Card 1: CPU & Hệ điều hành
        c_cpu, self.badge_cpu, self.lbl_card_cpu, _ = self._create_overview_card(
            "CPU & Hệ điều hành", "gauge", "Sẵn sàng"
        )
        # Card 2: GPU, VRAM & CUDA
        c_gpu, self.badge_gpu, self.lbl_card_gpu, _ = self._create_overview_card(
            "GPU, VRAM & CUDA", "sparkles", "Đang kiểm tra"
        )
        # Card 3: RAM & Dung lượng ổ đĩa
        c_mem, self.badge_mem, self.lbl_card_mem, c_mem_lay = self._create_overview_card(
            "RAM & Dung lượng ổ đĩa", "layers", "Khả dụng"
        )
        self.lbl_ram_bar = QLabel("RAM đang sử dụng")
        self.lbl_ram_bar.setObjectName("OverviewCardMetric")
        self.bar_ram = QProgressBar()
        self.bar_ram.setObjectName("OverviewBar")
        self.bar_ram.setFixedHeight(12)
        self.bar_ram.setRange(0, 100)
        self.lbl_disk_bar = QLabel("Ổ đĩa lưu model AI")
        self.lbl_disk_bar.setObjectName("OverviewCardMetric")
        self.bar_disk = QProgressBar()
        self.bar_disk.setObjectName("OverviewBar")
        self.bar_disk.setFixedHeight(12)
        self.bar_disk.setRange(0, 100)
        c_mem_lay.addWidget(self.lbl_ram_bar)
        c_mem_lay.addWidget(self.bar_ram)
        c_mem_lay.addWidget(self.lbl_disk_bar)
        c_mem_lay.addWidget(self.bar_disk)

        # Card 4: Phiên bản phần mềm
        c_sw, self.badge_sw, self.lbl_card_sw, _ = self._create_overview_card(
            "Phiên bản phần mềm", "package", "Stable"
        )
        # Card 5: Model AI đã cài đặt
        c_models, self.badge_models, self.lbl_card_models, c_models_lay = self._create_overview_card(
            "Model AI đã cài đặt", "cloud_download", "0/0"
        )
        self.bar_models = QProgressBar()
        self.bar_models.setObjectName("OverviewBar")
        self.bar_models.setFixedHeight(12)
        self.bar_models.setRange(0, 100)
        c_models_lay.addWidget(self.bar_models)

        # Card 6: Tình trạng tài nguyên & Thành phần còn thiếu
        c_status, self.badge_status, self.lbl_card_status, _ = self._create_overview_card(
            "Tình trạng tài nguyên & Thành phần thiếu", "wrench", "Ổn định"
        )

        grid.addWidget(c_cpu, 0, 0)
        grid.addWidget(c_gpu, 0, 1)
        grid.addWidget(c_mem, 0, 2)
        grid.addWidget(c_sw, 1, 0)
        grid.addWidget(c_models, 1, 1)
        grid.addWidget(c_status, 1, 2)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        grid.setRowStretch(2, 1)

        # Tương thích ngược thuộc tính cũ cho test/code khác
        self.lbl_hw_summary = self.lbl_card_cpu
        self.lbl_inv_summary = self.lbl_card_sw

        self.overview_scroll.setWidget(inner)
        outer.addWidget(self.overview_scroll, 1)
        return w

    def _build_software_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        vinfo = self.manager.get_version_info()

        info_card = QFrame()
        info_card.setObjectName("ModelsSubCard")
        il = QVBoxLayout(info_card)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(8)
        self.lbl_sw_ver = QLabel(
            f"<b style='font-size:14px; color:#FFFFFF;'>{get_branding().app_name} v{vinfo.get('version', '2.4.0')}</b> "
            f"<span style='color:#A1A1AA;'>· Kênh: {vinfo.get('channel', 'stable')} "
            f"· Ngày phát hành: {vinfo.get('release_date', '—')}</span>"
        )
        il.addWidget(self.lbl_sw_ver)

        feed_row = QHBoxLayout()
        feed_row.setSpacing(8)
        lbl_feed = QLabel("URL nguồn cập nhật (tùy chọn):")
        lbl_feed.setObjectName("ModelsFieldLabel")
        feed_row.addWidget(lbl_feed)
        self.edt_feed_url = QLineEdit(str(vinfo.get("update_feed_url", "")))
        self.edt_feed_url.setObjectName("ModelsInput")
        self.edt_feed_url.setFixedHeight(36)
        self.edt_feed_url.setPlaceholderText("Để trống nếu cập nhật bằng gói ZIP cục bộ")
        self.btn_apply_zip = QPushButton("  Cập nhật từ gói ZIP cục bộ...")
        self.btn_apply_zip.setObjectName("ModelsBtn_primary")
        self.btn_apply_zip.setProperty("primary", True)
        self.btn_apply_zip.setFixedHeight(36)
        self.btn_apply_zip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_zip.clicked.connect(self._update_from_local_zip)
        feed_row.addWidget(self.edt_feed_url, 1)
        feed_row.addWidget(self.btn_apply_zip)
        il.addLayout(feed_row)
        lay.addWidget(info_card)

        lbl_cl = QLabel("Nhật ký thay đổi (Changelog)")
        lbl_cl.setObjectName("OverviewCardTitle")
        lay.addWidget(lbl_cl)
        self.txt_changelog = QTextEdit()
        self.txt_changelog.setObjectName("ModelsChangelog")
        self.txt_changelog.setReadOnly(True)
        self.txt_changelog.setPlainText("\n\n".join(vinfo.get("changelog", [])))
        lay.addWidget(self.txt_changelog, 1)
        return w

    def _build_resource_table_tab(self, tab_key: str) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        tbl = QTableWidget(0, 8)
        tbl.setHorizontalHeaderLabels([
            "Tên tài nguyên",
            "Nhóm",
            "Hiện tại",
            "Mới nhất",
            "Dung lượng",
            "Yêu cầu RAM/VRAM",
            "Trạng thái",
            "Gợi ý / Mô tả",
        ])
        tbl.setAlternatingRowColors(True)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.verticalHeader().setVisible(False)
        tbl.setMouseTracking(True)
        tbl.setColumnWidth(0, 230)
        tbl.setColumnWidth(1, 145)
        tbl.setColumnWidth(2, 100)
        tbl.setColumnWidth(3, 85)
        tbl.setColumnWidth(4, 95)
        tbl.setColumnWidth(5, 130)
        tbl.setColumnWidth(6, 135)
        apply_dark_table_theme(tbl)
        lay.addWidget(tbl, 1)
        self._tables_map[tab_key] = (tbl, [])
        return w

    def _build_voices_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        self.voices_table = QTableWidget(0, 5)
        self.voices_table.setHorizontalHeaderLabels(["Tên giọng", "Giới tính / Vùng", "Engine", "Loại", "Trạng thái"])
        self.voices_table.setAlternatingRowColors(True)
        self.voices_table.horizontalHeader().setStretchLastSection(True)
        self.voices_table.verticalHeader().setVisible(False)
        self.voices_table.setMouseTracking(True)
        self.voices_table.setColumnWidth(0, 220)
        self.voices_table.setColumnWidth(1, 150)
        self.voices_table.setColumnWidth(2, 160)
        self.voices_table.setColumnWidth(3, 95)
        apply_dark_table_theme(self.voices_table)
        lay.addWidget(self.voices_table, 1)
        return w

    def _build_assets_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        lbl_dir = QLabel("Thư mục lưu model AI:")
        lbl_dir.setObjectName("ModelsFieldLabel")
        dir_row.addWidget(lbl_dir)
        self.edt_models_dir = QLineEdit(str(self.hub.models_root))
        self.edt_models_dir.setObjectName("ModelsInput")
        self.edt_models_dir.setFixedHeight(36)
        self.edt_models_dir.setReadOnly(True)
        self.btn_pick_models_dir = QPushButton("  Đổi thư mục lưu model...")
        self.btn_pick_models_dir.setObjectName("ModelsBtn_secondary")
        self.btn_pick_models_dir.setFixedHeight(36)
        self.btn_pick_models_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_models_dir.clicked.connect(self._pick_models_dir)
        dir_row.addWidget(self.edt_models_dir, 1)
        dir_row.addWidget(self.btn_pick_models_dir)
        lay.addLayout(dir_row)

        tbl_wrap = self._build_resource_table_tab("assets")
        lay.addWidget(tbl_wrap, 1)
        return w

    def _build_history_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Thời gian (UTC)", "Thao tác", "Đối tượng", "Kết quả", "Chi tiết"])
        self.history_table.setAlternatingRowColors(True)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setMouseTracking(True)
        self.history_table.setColumnWidth(0, 155)
        self.history_table.setColumnWidth(1, 150)
        self.history_table.setColumnWidth(2, 190)
        self.history_table.setColumnWidth(3, 95)
        apply_dark_table_theme(self.history_table)
        lay.addWidget(self.history_table, 1)
        return w

    # ------------------------------------------------------------------
    # Nạp dữ liệu kiểm kê thật vào toàn bộ 9 tab
    # ------------------------------------------------------------------
    def refresh_table(self) -> None:
        """Quét lại trạng thái thực tế của toàn bộ hệ thống và cập nhật 9 tab."""
        snap = self.manager.scan_inventory()
        self._snapshot = snap
        hw = snap.hardware
        prof = str(self.cmb_profile.currentData() or "balanced")
        prof_label = self.cmb_profile.currentText() or "Cân bằng"
        vinfo = self.manager.get_version_info()

        # Card 1: CPU & Hệ điều hành
        self.badge_cpu.setText(f"{hw.cpu_cores} nhân")
        self.lbl_card_cpu.setText(
            f"<b style='color:#FFFFFF;'>CPU:</b> {hw.cpu_name}<br>"
            f"<b style='color:#FFFFFF;'>Hệ điều hành:</b> {hw.os_name}<br>"
            f"<b style='color:#FFFFFF;'>Python:</b> {snap.python_version} "
            f"<span style='color:#A1A1AA;'>({'.venv đang hoạt động' if snap.venv_active else 'Python hệ thống'})</span>"
        )

        # Card 2: GPU, VRAM & CUDA
        self.badge_gpu.setText(f"{hw.vram_total_gb:.1f} GB VRAM" if hw.vram_total_gb > 0 else "CPU Mode")
        cuda_txt = f"Sẵn sàng ({hw.cuda_version})" if hw.cuda_available else "Không khả dụng"
        self.lbl_card_gpu.setText(
            f"<b style='color:#FFFFFF;'>GPU:</b> {hw.gpu_name}<br>"
            f"<b style='color:#FFFFFF;'>Driver:</b> {hw.driver_version} &nbsp;|&nbsp; "
            f"<b style='color:#FFFFFF;'>CUDA:</b> {cuda_txt}<br>"
            f"<b style='color:#FFFFFF;'>PyTorch:</b> {hw.torch_version} &nbsp;|&nbsp; "
            f"<b style='color:#FFFFFF;'>ONNX:</b> {hw.onnxruntime_version}"
        )

        # Card 3: RAM & Dung lượng ổ đĩa
        ram_used = max(0.0, hw.ram_total_gb - hw.ram_available_gb)
        ram_pct = int(round((ram_used / hw.ram_total_gb) * 100)) if hw.ram_total_gb > 0 else 0
        disk_used = max(0.0, hw.disk_total_gb - hw.disk_free_gb)
        disk_pct = int(round((disk_used / hw.disk_total_gb) * 100)) if hw.disk_total_gb > 0 else 0
        self.badge_mem.setText(f"Trống {hw.disk_free_gb:.0f} GB")
        self.lbl_card_mem.setText(
            f"<b style='color:#FFFFFF;'>RAM khả dụng:</b> {hw.ram_available_gb:.1f} / {hw.ram_total_gb:.1f} GB<br>"
            f"<b style='color:#FFFFFF;'>Ổ đĩa lưu model:</b> Còn trống {hw.disk_free_gb:.1f} / {hw.disk_total_gb:.1f} GB"
        )
        self.lbl_ram_bar.setText(f"RAM đang dùng: {ram_used:.1f} / {hw.ram_total_gb:.1f} GB ({ram_pct}%)")
        self.bar_ram.setValue(max(0, min(100, ram_pct)))
        self.lbl_disk_bar.setText(f"Ổ đĩa đã dùng: {disk_used:.1f} / {hw.disk_total_gb:.1f} GB ({disk_pct}%)")
        self.bar_disk.setValue(max(0, min(100, disk_pct)))

        # Card 4: Phiên bản phần mềm
        self.badge_sw.setText(f"v{snap.app_version}")
        self.lbl_card_sw.setText(
            f"<b style='color:#FFFFFF;'>{get_branding().app_name}</b> · Kênh: {vinfo.get('channel', 'stable')}<br>"
            f"<b style='color:#FFFFFF;'>Ngày phát hành:</b> {vinfo.get('release_date', '—')}<br>"
            f"<b style='color:#FFFFFF;'>Mã nguồn:</b> {snap.source_files_count} file Python · "
            f"{snap.config_files_count} file cấu hình"
        )

        # Card 5: Model AI đã cài đặt
        mod_pct = (
            int(round((snap.installed_models_count / snap.total_models_detected) * 100))
            if snap.total_models_detected > 0
            else 0
        )
        self.badge_models.setText(f"{snap.installed_models_count}/{snap.total_models_detected}")
        self.lbl_card_models.setText(
            f"<b style='color:#FFFFFF;'>Đã cài đặt:</b> {snap.installed_models_count} / {snap.total_models_detected} model AI<br>"
            f"<b style='color:#FFFFFF;'>Dung lượng đã dùng:</b> {format_bytes(snap.total_disk_used_bytes)}<br>"
            f"<b style='color:#FFFFFF;'>Thư mục lưu:</b> <span style='color:#A1A1AA;'>{self.hub.models_root}</span>"
        )
        self.bar_models.setValue(max(0, min(100, mod_pct)))

        # Card 6: Tình trạng tài nguyên & Thành phần còn thiếu
        miss_count = len(snap.missing_items)
        brok_count = len(snap.broken_items)
        miss_txt = ", ".join(snap.missing_items[:4]) + ("..." if miss_count > 4 else "") if miss_count else "Không có"
        brok_txt = ", ".join(snap.broken_items[:3]) + ("..." if brok_count > 3 else "") if brok_count else "Không có"
        self.badge_status.setText("Ổn định" if (miss_count == 0 and brok_count == 0) else f"{miss_count + brok_count} cần chú ý")
        self.lbl_card_status.setText(
            f"<b style='color:#FFFFFF;'>Thành phần còn thiếu ({miss_count}):</b> {miss_txt}<br>"
            f"<b style='color:#FFFFFF;'>Cảnh báo lỗi ({brok_count}):</b> {brok_txt}<br>"
            f"<b style='color:#FFFFFF;'>Hồ sơ hiệu năng:</b> {prof_label}"
        )

        # Phân loại tài nguyên vào từng tab
        buckets: dict[str, list[ManagedResource]] = {
            "models_ai": [],
            "translate": [],
            "dubbing": [],
            "libraries": [],
            "assets": [],
        }
        for r in snap.resources:
            if r.group in ("stt", "audio_sep", "video_ocr") or (r.group == "translate_offline" and not r.id.startswith("prov-")):
                buckets["models_ai"].append(r)
            if r.group in ("translate_offline", "translate_online"):
                buckets["translate"].append(r)
            if r.group == "tts":
                buckets["dubbing"].append(r)
            if r.group in ("library", "runtime"):
                buckets["libraries"].append(r)
            if r.group in ("asset", "software"):
                buckets["assets"].append(r)

        for key, items in buckets.items():
            tbl, _ = self._tables_map[key]
            self._tables_map[key] = (tbl, items)
            tbl.setRowCount(0)
            for res in items:
                row = tbl.rowCount()
                tbl.insertRow(row)
                badge_txt, _ = RESOURCE_BADGES.get(res.status, RESOURCE_BADGES["not_installed"])
                size_txt = (
                    format_bytes(res.actual_size_bytes)
                    if res.actual_size_bytes > 0
                    else (f"~{res.est_download_mb:.0f} MB" if res.est_download_mb > 0 else "—")
                )
                req_txt = (
                    f"{res.min_ram_gb:.0f}GB / {res.min_vram_gb:.1f}GB"
                    if (res.min_ram_gb > 0 or res.min_vram_gb > 0)
                    else "Nhẹ"
                )
                note = res.description
                if res.min_ram_gb > 0 or res.min_vram_gb > 0:
                    _, rec_note = recommend_for_hardware(hw, res.min_ram_gb, res.min_vram_gb, res.est_download_mb, prof)
                    note = f"{rec_note} · {res.description}"
                if res.is_paid:
                    note = f"[Trả phí · Thủ công] {note}"

                for col, val in enumerate((res.name, res.group_label, res.current_version, res.latest_version, size_txt, req_txt, badge_txt, note)):
                    it = QTableWidgetItem(val)
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    tbl.setItem(row, col, it)

        # Tab Kho giọng
        if self.voice_lib is not None:
            voices = self.voice_lib.list_all_voices()
            self.voices_table.setRowCount(0)
            for v in voices:
                r = self.voices_table.rowCount()
                self.voices_table.insertRow(r)
                kind = "Offline" if v.is_offline else "Online"
                st = RESOURCE_BADGES["installed"][0] if v.available else RESOURCE_BADGES["not_installed"][0]
                for c, val in enumerate((v.name, f"{v.gender} · {v.region}", v.engine_label, kind, st)):
                    it = QTableWidgetItem(val)
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.voices_table.setItem(r, c, it)

        # Tab Lịch sử cập nhật
        hist = self.manager.load_update_history()
        self.history_table.setRowCount(0)
        for h in hist:
            r = self.history_table.rowCount()
            self.history_table.insertRow(r)
            for c, k in enumerate(("timestamp", "action", "target", "status", "detail")):
                it = QTableWidgetItem(str(h.get(k, "")))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.history_table.setItem(r, c, it)

    # ------------------------------------------------------------------
    # Chạy nền có Tạm dừng / Tiếp tục / Hủy tải
    # ------------------------------------------------------------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for b in (
            self.btn_check_update,
            self.btn_update_all,
            self.btn_install_missing,
            self.btn_auto_repair,
            self.btn_download_sel,
            self.btn_rollback,
        ):
            b.setEnabled(not busy)
        self.btn_pause.setEnabled(busy)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(busy)
        self.op_progress.setVisible(busy)
        if busy:
            self.op_progress.setValue(0)
        if status_text:
            self.lbl_op_status.setText(status_text)

    def _run_bg(
        self,
        title: str,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        on_done: Callable[[bool, Any, str], None],
    ) -> None:
        if self._busy:
            QMessageBox.information(self, "Đang xử lý", "Đang có tác vụ tải/cập nhật chạy nền. Vui lòng chờ hoàn tất.")
            return
        self._control = TaskControl()
        self._set_busy(True, title)
        # Không đặt parent=self và KHÔNG deleteLater() trước khi th.finished phát ra (tránh crash QThread: Destroyed while running!)
        th = QThread()
        worker = _ResourceWorker(fn, self._control)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _prog(cur: int, tot: int, msg: str) -> None:
            pct = int(round((cur / tot) * 100)) if tot > 0 else 0
            self.op_progress.setValue(max(0, min(100, pct)))
            self.lbl_op_status.setText(msg)

        result_holder: list[tuple[bool, Any, str]] = []

        def _on_worker_finished(ok: bool, res: Any, err: str) -> None:
            result_holder.append((ok, res, err))
            if th.isRunning():
                th.quit()

        def _on_thread_finished() -> None:
            pair = (th, worker)
            if pair in self._live_workers:
                self._live_workers.remove(pair)
            if self._worker_thread is th:
                self._worker_thread = None
                self._worker = None
                self._control = None
            worker.deleteLater()
            th.deleteLater()

            ok, res, err = result_holder[0] if result_holder else (False, None, "Tác vụ đã dừng.")
            self._set_busy(False, "Hoàn tất." if ok else err)
            try:
                on_done(ok, res, err)
            finally:
                self.refresh_table()
                self.resources_changed.emit()

        worker.progress.connect(_prog)
        worker.finished.connect(_on_worker_finished)
        th.finished.connect(_on_thread_finished)
        self._live_workers.append((th, worker))
        self._worker_thread = th
        self._worker = worker
        th.start()

    def _pause_active(self) -> None:
        if self._control is not None:
            self._control.request_pause()
            self.btn_pause.setEnabled(False)
            self.btn_resume.setEnabled(True)
            self.lbl_op_status.setText("⏸ Đã tạm dừng tải xuống...")

    def _resume_active(self) -> None:
        if self._control is not None:
            self._control.resume()
            self.btn_pause.setEnabled(True)
            self.btn_resume.setEnabled(False)
            self.lbl_op_status.setText("▶ Tiếp tục tải xuống...")

    def _cancel_active(self) -> None:
        if self._control is not None:
            self._control.request_cancel()
            self.lbl_op_status.setText("Đang hủy tác vụ...")

    # ------------------------------------------------------------------
    # Hành động của 10 nút chức năng
    # ------------------------------------------------------------------
    def _on_profile_changed(self) -> None:
        prof = str(self.cmb_profile.currentData() or "balanced")
        self.hub.config.set("hardware_profile_mode", prof, save=True)
        self.refresh_table()

    def check_updates_and_rescan(self) -> None:
        """Mở Popup Kiểm tra cập nhật độc lập (tách Phần mềm & Model AI, an toàn 100%, không văng app)."""
        from ui.dialogs.update_check_dialog import UpdateCheckDialog

        if self._update_dialog is None:
            self._update_dialog = UpdateCheckDialog(
                models_root=self.hub.models_root,
                version_json=Path("config/version.json"),
                on_update_now=lambda sw: webbrowser.open(sw.release_url) if sw.release_url else self._update_from_local_zip(),
                parent=self,
            )
        self._update_dialog.show()
        self._update_dialog.raise_()
        self._update_dialog.activateWindow()
        self._update_dialog.start_check()

    def run_update_all(self) -> None:
        """Hộp thoại Cập nhật tất cả thông minh: chọn 6 hạng mục, hiện tổng dung lượng & tải trực tuyến không bị chặn."""
        from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox

        hw = self._snapshot.hardware if self._snapshot else None
        prof = str(self.cmb_profile.currentData() or "balanced")
        statuses = self.online_mgr.list_statuses(
            vram_gb=hw.vram_total_gb if hw else 0.0,
            ram_gb=hw.ram_total_gb if hw else 8.0,
            profile_mode=prof,
        )
        rec_missing = [s.item for s in statuses if s.recommended and not s.installed and s.item.download_url]
        opt_missing = [s.item for s in statuses if s.compatible and not s.installed and s.item.download_url and not s.item.requires_access_token]

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Cập nhật trực tuyến — {get_branding().app_name}")
        dlg.setMinimumWidth(480)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(8)

        vinfo = self.manager.get_version_info()
        lbl_hdr = QLabel(
            f"<b>Kiểm tra & Cập nhật trực tuyến (Hugging Face · GitHub Releases)</b><br>"
            f"<span style='color:#A1A1AA; font-size:12px;'>Phần cứng: {hw.gpu_name if hw else 'CPU'} "
            f"({hw.vram_total_gb:.1f} GB VRAM) · Hồ sơ: {self.cmb_profile.currentText()}</span>"
        )
        lay.addWidget(lbl_hdr)

        chk_sw = QCheckBox("Cập nhật phần mềm (GitHub Releases — tự bỏ qua nếu chưa có release mới)")
        chk_sw.setChecked(True)
        chk_upd_inst = QCheckBox("Cập nhật & xác minh model AI đã cài đặt")
        chk_upd_inst.setChecked(True)
        chk_libs = QCheckBox("Cập nhật thư viện Python tương thích còn thiếu")
        chk_libs.setChecked(True)
        chk_repair = QCheckBox("Sửa chữa file cấu hình / thành phần bị thiếu")
        chk_repair.setChecked(True)
        chk_rec = QCheckBox(f"Tải bộ model đề xuất theo cấu hình máy ({len(rec_missing)} model · ~{sum(i.size_mb for i in rec_missing):.0f} MB)")
        chk_rec.setChecked(False)
        chk_opt = QCheckBox(f"Tải toàn bộ model tùy chọn tương thích ({len(opt_missing)} model · ~{sum(i.size_mb for i in opt_missing):.0f} MB)")
        chk_opt.setChecked(False)

        for cb in (chk_sw, chk_upd_inst, chk_libs, chk_repair, chk_rec, chk_opt):
            lay.addWidget(cb)

        lbl_total = QLabel("")
        lbl_total.setStyleSheet("color: #FF4D6D; font-weight: 600; font-size: 12px;")
        lay.addWidget(lbl_total)

        def _update_est() -> None:
            chosen_items: dict[str, Any] = {}
            if chk_rec.isChecked():
                for it in rec_missing:
                    chosen_items[it.id] = it
            if chk_opt.isChecked():
                for it in opt_missing:
                    chosen_items[it.id] = it
            tot_mb = sum(i.size_mb for i in chosen_items.values())
            lbl_total.setText(f"Tổng dung lượng model dự kiến tải: ~{tot_mb:.0f} MB ({len(chosen_items)} model)")

        chk_rec.toggled.connect(_update_est)
        chk_opt.toggled.connect(_update_est)
        _update_est()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Bắt đầu cập nhật")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        do_sw = chk_sw.isChecked()
        do_upd_inst = chk_upd_inst.isChecked()
        do_libs = chk_libs.isChecked()
        do_repair = chk_repair.isChecked()
        to_download: list[Any] = []
        seen_ids: set[str] = set()
        if chk_rec.isChecked():
            for it in rec_missing:
                if it.id not in seen_ids:
                    seen_ids.add(it.id)
                    to_download.append(it)
        if chk_opt.isChecked():
            for it in opt_missing:
                if it.id not in seen_ids:
                    seen_ids.add(it.id)
                    to_download.append(it)

        def _work(ctrl, prog):
            report_lines: list[str] = []
            prog(5, 100, "Đang kiểm tra kết nối Internet...")
            online = check_internet_connectivity()
            report_lines.append(f"• Internet: {'Đã kết nối' if online else 'Ngoại tuyến'}")

            if do_sw and online:
                prog(12, 100, "Đang kiểm tra phiên bản phần mềm trên GitHub Releases...")
                gh = check_github_release_update(str(vinfo.get("github_repo") or ""), str(vinfo.get("version") or "2.4.0"))
                report_lines.append(f"• Phần mềm: {gh.message}")

            if do_repair:
                prog(22, 100, "Đang kiểm tra & tự sửa chữa thành phần bị thiếu...")
                rep = self.manager.run_auto_repair()
                report_lines.append(f"• Sửa chữa hệ thống: kiểm tra {rep.checked_count}, đã sửa {len(rep.fixed_items)}, lỗi {len(rep.errors)}")

            if do_libs and self.manager.provider_setup is not None:
                missing_pkgs = self.manager.provider_setup.find_missing_packages()
                if missing_pkgs and online:
                    prog(32, 100, f"Đang cài đặt {len(missing_pkgs)} thư viện Python còn thiếu...")
                    ok_p, msg_p = self.manager.provider_setup.install_missing_components(missing_pkgs, on_progress=prog, control=ctrl)
                    report_lines.append(f"• Thư viện: {msg_p}")
                else:
                    report_lines.append("• Thư viện cốt lõi: Đã đầy đủ.")

            if do_upd_inst:
                prog(45, 100, "Đang xác minh toàn vẹn & load thử các model AI đã cài...")
                ok_m = 0
                bad_m: list[str] = []
                for s in statuses:
                    if s.installed and s.item.kind == "model":
                        v_ok, v_msg = self.online_mgr.verify_model_integrity(s.item)
                        if v_ok:
                            ok_m += 1
                        else:
                            bad_m.append(f"{s.item.name} ({v_msg})")
                report_lines.append(f"• Xác minh model đã cài: {ok_m} hợp lệ" + (f" · {len(bad_m)} lỗi: {', '.join(bad_m[:3])}" if bad_m else ""))

            if to_download:
                if not online:
                    report_lines.append("• Tải model mới: Bỏ qua do đang ngoại tuyến.")
                else:
                    for idx, item in enumerate(to_download):
                        ctrl.check_point()
                        base_p = 50 + int((idx / len(to_download)) * 48)
                        self.online_mgr.downloader.download_and_install(
                            item,
                            control=ctrl,
                            on_progress=lambda c, t, m, bp=base_p: prog(min(98, bp + int((c / max(1, t)) * 40 / len(to_download))), 100, m),
                        )
                        v_ok, v_msg = self.online_mgr.verify_model_integrity(item)
                        report_lines.append(f"• Đã tải & cài {item.name}: {'Sẵn sàng' if v_ok else v_msg}")

            prog(100, 100, "Hoàn tất cập nhật trực tuyến!")
            return "\n".join(report_lines)

        def _done(ok: bool, summary: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Cập nhật trực tuyến dừng/lỗi", err)
                return
            QMessageBox.information(self, "Kết quả Cập nhật trực tuyến", str(summary))

        self._run_bg("🔵 Đang chạy Cập nhật trực tuyến...", _work, _done)

    def run_install_missing(self) -> None:
        if self.manager.provider_setup is None:
            QMessageBox.information(self, "Thành phần cốt lõi", "Môi trường hiện tại đã đầy đủ.")
            return
        missing = self.manager.provider_setup.find_missing_packages()
        if not missing:
            QMessageBox.information(self, "Đầy đủ thư viện", "Tất cả thư viện Python cốt lõi đã được cài đặt đầy đủ.")
            return

        def _work(ctrl, prog):
            return self.manager.provider_setup.install_missing_components(missing, on_progress=prog, control=ctrl)

        def _done(ok: bool, res: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi cài đặt", err)
                return
            succ, msg = res
            QMessageBox.information(self, "Cài đặt thành phần thiếu", msg) if succ else QMessageBox.warning(self, "Cài đặt lỗi", msg)

        self._run_bg("🔵 Đang cài đặt thành phần còn thiếu...", _work, _done)

    def run_auto_repair(self) -> None:
        def _work(_ctrl, prog):
            return self.manager.run_auto_repair(on_progress=prog)

        def _done(ok: bool, rep: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi tự động sửa chữa", err)
                return
            body = (
                f"Đã kiểm tra: {rep.checked_count} hạng mục\n"
                f"• Đã sửa: {len(rep.fixed_items)}\n"
                f"• Cảnh báo: {len(rep.warnings)}\n"
                f"• Lỗi nghiêm trọng: {len(rep.errors)}\n"
                f"Nhật ký: {rep.log_path}"
            )
            if rep.fixed_items:
                body += "\n\nĐã khắc phục:\n- " + "\n- ".join(rep.fixed_items)
            if rep.errors:
                body += "\n\nCần xử lý:\n- " + "\n- ".join(rep.errors)
            QMessageBox.information(self, "Kết quả Tự động sửa chữa", body)

        self._run_bg("🟡 Đang kiểm tra & tự động sửa chữa hệ thống...", _work, _done)

    def _current_selected_resource(self) -> ManagedResource | None:
        tab_idx = self.tabs.currentIndex()
        key_by_idx = {2: "models_ai", 3: "translate", 4: "dubbing", 6: "libraries", 7: "assets"}
        key = key_by_idx.get(tab_idx)
        if not key or key not in self._tables_map:
            return None
        tbl, items = self._tables_map[key]
        row = tbl.currentRow()
        if 0 <= row < len(items):
            return items[row]
        return None

    def download_selected_resource(self) -> None:
        res = self._current_selected_resource()
        if res is None:
            QMessageBox.information(self, "Chưa chọn tài nguyên", "Hãy chọn một dòng trong tab Model AI / Dịch thuật / Lồng tiếng / Thư viện trước.")
            return
        if res.install_type == "external":
            if res.url:
                webbrowser.open(res.url)
            QMessageBox.information(self, res.name, f"Đã mở trang phát hành chính thức của {res.name}:\n{res.url}")
            return
        if res.install_type == "builtin":
            QMessageBox.information(self, res.name, f"Thành phần này đã được tích hợp sẵn trong {get_branding().app_name}.")
            return

        # Cảnh báo nếu tài nguyên dung lượng lớn (> 1000 MB) hoặc vượt RAM/VRAM
        if res.est_download_mb >= 1000 or (self._snapshot and res.min_vram_gb > self._snapshot.hardware.vram_total_gb > 0):
            ans = QMessageBox.question(
                self,
                "Cảnh báo dung lượng / phần cứng",
                f"Bạn chuẩn bị tải '{res.name}' (~{res.est_download_mb:.0f} MB).\n"
                f"Yêu cầu RAM: {res.min_ram_gb:.0f} GB · VRAM: {res.min_vram_gb:.1f} GB.\n\nTiếp tục tải xuống?",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        def _work(ctrl, prog):
            return self.manager.download_resource(res, force=False, control=ctrl, on_progress=prog)

        def _done(ok: bool, out: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Tải xuống dừng/lỗi", err)
                return
            succ, msg = out
            QMessageBox.information(self, res.name, msg) if succ else QMessageBox.warning(self, res.name, msg)

        self._run_bg(f"🔵 Đang tải xuống {res.name}...", _work, _done)

    def _update_from_local_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Chọn gói cập nhật {get_branding().app_name} (.zip)", "", "Gói cập nhật ZIP (*.zip)")
        if not path:
            return
        ok, msg = self.manager.apply_zip_update(Path(path), is_busy_fn=self.is_app_busy_fn)
        self.refresh_table()
        if ok:
            QMessageBox.information(self, "Cập nhật thành công — 🟣 Cần khởi động lại", msg + f"\n\nVui lòng khởi động lại {get_branding().app_name} để áp dụng hoàn toàn.")
        else:
            QMessageBox.warning(self, "Cập nhật không thành công", msg)

    def run_rollback(self) -> None:
        ans = QMessageBox.question(
            self,
            "Khôi phục phiên bản trước",
            "Bạn có chắc muốn khôi phục mã nguồn về bản sao lưu gần nhất? (Dữ liệu người dùng, API key & model AI được giữ nguyên.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ok, msg = self.manager.rollback_last_update()
        self.refresh_table()
        QMessageBox.information(self, "Khôi phục phiên bản", msg) if ok else QMessageBox.warning(self, "Không thể khôi phục", msg)

    def _open_storage_dir(self) -> None:
        target = self.hub.models_root
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _pick_models_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu trữ Model AI", str(self.hub.models_root))
        if not folder:
            return
        self.hub.config.set("models_dir", folder, save=True)
        self.hub.models_root = Path(folder)
        self.edt_models_dir.setText(folder)
        self.refresh_table()
