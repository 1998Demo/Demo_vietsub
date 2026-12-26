from __future__ import annotations

import os
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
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
from core.auto_model_center import (
    MODEL_STATE_META,
    AutoModelCenter,
    AutoModelEntry,
    DownloadProgressEvent,
    ModelInstallResult,
)
from core.auto_source_manager import ModelSourceManager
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
from ui.widgets.download_manager_drawer import DownloadManagerDrawer
from ui.widgets.smart_model_source_panel import SmartModelSourcePanel
from ui.widgets.premium_ui_kit import (
    PREMIUM_PALETTE,
    DonutProgressChart,
    GradientProgressBar,
    HardwareLiveMonitor,
    LiveMetricsSample,
    LiveSparklineWidget,
    SlideOverDrawer,
    is_reduced_motion,
    set_reduced_motion,
    show_toast,
)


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
    """Trung tâm Cập nhật & Tài nguyên — Premium Dark Dashboard + Quản lý Model AI + Slide-over Drawer."""

    resources_changed = Signal()
    _bg_prog_sig = Signal(int, int, str)
    _bg_done_sig = Signal(bool, object, str)
    _inv_ready_sig = Signal(object)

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
        self._active_bg_on_done: Callable[[bool, Any, str], None] | None = None
        self._bg_prog_sig.connect(self._on_main_bg_progress, Qt.ConnectionType.QueuedConnection)
        self._bg_done_sig.connect(self._on_main_bg_done, Qt.ConnectionType.QueuedConnection)
        self._inv_ready_sig.connect(self._apply_inventory_snapshot, Qt.ConnectionType.QueuedConnection)
        self._inv_scanning: bool = False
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
        self.auto_center = AutoModelCenter(models_root=hub.models_root)
        self._live_model_progress: dict[str, DownloadProgressEvent] = {}

        self._snapshot: InventorySnapshot | None = None
        self._tables_map: dict[str, tuple[QTableWidget, list[ManagedResource]]] = {}
        self._model_ai_all_items: list[ManagedResource] = []
        self._model_ai_filtered_items: list[ManagedResource] = []
        self._model_ai_filter: str = "all"
        self._checked_model_ids: set[str] = set()
        self._worker_thread: QThread | None = None
        self._worker: _ResourceWorker | None = None
        self._live_workers: list[tuple[QThread, _ResourceWorker]] = []
        self._update_dialog: Any = None
        self._control: TaskControl | None = None
        self._busy: bool = False
        self._stat_cards_4col: bool = True

        self.setObjectName("ModelsViewRoot")
        self.setAutoFillBackground(False)
        self.setMinimumSize(640, 480)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        # ==================================================================
        # 1. THANH CHỨC NĂNG PHÍA TRÊN GỌN GÀNG, PHÂN CẤP RÕ RÀNG
        # ==================================================================
        hdr = QHBoxLayout()
        hdr.setSpacing(12)

        # Góc trái: Icon + Tiêu đề + Badge phiên bản + Mô tả ngắn
        left_hdr = QHBoxLayout()
        left_hdr.setSpacing(12)
        self.lbl_hdr_icon = QLabel()
        self.lbl_hdr_icon.setFixedSize(42, 42)
        self.lbl_hdr_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_hdr_icon.setObjectName("PremiumHdrIconBox")
        self.lbl_hdr_icon.setPixmap(make_svg_icon("layers", PREMIUM_PALETTE["accent_red"], 22).pixmap(QSize(22, 22)))

        vinfo = self.manager.get_version_info()
        ver_str = str(vinfo.get("version", "2.4.0"))
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self.lbl_title = QLabel("Trung tâm tài nguyên")
        self.lbl_title.setObjectName("PremiumPageTitle")
        self.lbl_ver_badge = QLabel(f"v{ver_str}")
        self.lbl_ver_badge.setObjectName("PremiumVersionBadge")
        title_row.addWidget(self.lbl_title)
        title_row.addWidget(self.lbl_ver_badge)
        title_row.addStretch()

        self.lbl_subtitle = QLabel("Quản lý phiên bản, model AI, thư viện, kho giọng và giám sát tài nguyên phần cứng.")
        self.lbl_subtitle.setObjectName("ModelsSubtitle")
        self.lbl_subtitle.setWordWrap(True)
        self.lbl_subtitle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title_col.addLayout(title_row)
        title_col.addWidget(self.lbl_subtitle)

        left_hdr.addWidget(self.lbl_hdr_icon)
        left_hdr.addLayout(title_col)
        hdr.addLayout(left_hdr, 1)

        # Góc phải: Bộ chọn hồ sơ hiệu năng + Làm mới + Kiểm tra cập nhật (Đỏ nổi bật) + Menu ⋮
        right_hdr = QHBoxLayout()
        right_hdr.setSpacing(8)

        self.cmb_profile = QComboBox()
        self.cmb_profile.setObjectName("ModelsCombo")
        self.cmb_profile.setFixedHeight(38)
        self.cmb_profile.setMinimumWidth(185)
        self.cmb_profile.setToolTip("Chọn hồ sơ hiệu năng tối ưu cho cấu hình máy")
        for pid, plabel in PERFORMANCE_PROFILES:
            self.cmb_profile.addItem(plabel, pid)
        saved_prof = str(hub.config.get("hardware_profile_mode", "balanced") or "balanced")
        idx_p = self.cmb_profile.findData(saved_prof)
        if idx_p >= 0:
            self.cmb_profile.setCurrentIndex(idx_p)
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)

        self.btn_refresh_all = QPushButton("  Làm mới")
        self.btn_refresh_all.setObjectName("ModelsBtn_secondary")
        self.btn_refresh_all.setIcon(make_svg_icon("refresh_cw", "#F5F6FA", 16))
        self.btn_refresh_all.setIconSize(QSize(16, 16))
        self.btn_refresh_all.setFixedHeight(38)
        self.btn_refresh_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh_all.setToolTip("Quét lại trạng thái phần cứng, model AI và thư viện")
        self.btn_refresh_all.clicked.connect(self._manual_refresh)

        self.btn_check_update = QPushButton("  Kiểm tra cập nhật")
        self.btn_check_update.setObjectName("ModelsBtn_primary")
        self.btn_check_update.setProperty("primary", True)
        self.btn_check_update.setIcon(make_svg_icon("cloud_download", "#FFFFFF", 17))
        self.btn_check_update.setIconSize(QSize(17, 17))
        self.btn_check_update.setFixedHeight(38)
        self.btn_check_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_update.clicked.connect(self.check_updates_and_rescan)

        self.btn_more_menu = QPushButton("⋮")
        self.btn_more_menu.setObjectName("ModelsBtn_icon")
        self.btn_more_menu.setFixedSize(38, 38)
        self.btn_more_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_more_menu.setToolTip("Chức năng nâng cao")
        self._more_menu = QMenu(self)
        self._more_menu.setObjectName("PremiumPopupMenu")
        self._build_more_menu()
        self.btn_more_menu.setMenu(self._more_menu)

        right_hdr.addWidget(self.cmb_profile)
        right_hdr.addWidget(self.btn_refresh_all)
        right_hdr.addWidget(self.btn_check_update)
        right_hdr.addWidget(self.btn_more_menu)
        hdr.addLayout(right_hdr)
        root.addLayout(hdr)

        # ==================================================================
        # 2. THANH TÁC VỤ NGỮ CẢNH (CHỈ HIỆN KHI ĐANG TẢI HOẶC CÓ CHỌN MODEL)
        # ==================================================================
        self.context_bar = QFrame()
        self.context_bar.setObjectName("PremiumContextBar")
        ctx_lay = QHBoxLayout(self.context_bar)
        ctx_lay.setContentsMargins(14, 8, 14, 8)
        ctx_lay.setSpacing(10)

        self.lbl_op_status = QLabel("Sẵn sàng kiểm kê & cập nhật tài nguyên.")
        self.lbl_op_status.setObjectName("ModelsStatusLabel")
        self.op_progress_visual = GradientProgressBar("#FF003C", "#FF365D", height=8)
        self.op_progress_visual.setFixedWidth(220)
        self.op_progress_visual.setVisible(False)
        # Giữ QProgressBar ẩn để tương thích ngược thuộc tính op_progress nếu test gọi
        self.op_progress = QProgressBar()
        self.op_progress.setRange(0, 100)
        self.op_progress.setVisible(False)

        self.btn_download_sel = QPushButton("  Tải xuống đã chọn")
        self.btn_download_sel.setObjectName("ModelsBtn_primary")
        self.btn_download_sel.setIcon(make_svg_icon("download", "#FFFFFF", 15))
        self.btn_download_sel.setFixedHeight(32)
        self.btn_download_sel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download_sel.clicked.connect(self.download_selected_resource)

        self.btn_pause = QPushButton("  Tạm dừng")
        self.btn_pause.setObjectName("ModelsBtn_secondary")
        self.btn_pause.setIcon(make_svg_icon("pause", "#F5F6FA", 15))
        self.btn_pause.setFixedHeight(32)
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause.clicked.connect(self._pause_active)

        self.btn_resume = QPushButton("  Tiếp tục")
        self.btn_resume.setObjectName("ModelsBtn_secondary")
        self.btn_resume.setIcon(make_svg_icon("play", "#25D695", 15))
        self.btn_resume.setFixedHeight(32)
        self.btn_resume.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_resume.clicked.connect(self._resume_active)

        self.btn_cancel = QPushButton("  Hủy tải")
        self.btn_cancel.setObjectName("ModelsBtn_danger")
        self.btn_cancel.setIcon(make_svg_icon("x_circle", "#FF365D", 15))
        self.btn_cancel.setFixedHeight(32)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self._cancel_active)

        ctx_lay.addWidget(self.lbl_op_status, 1)
        ctx_lay.addWidget(self.op_progress_visual)
        ctx_lay.addWidget(self.btn_download_sel)
        ctx_lay.addWidget(self.btn_pause)
        ctx_lay.addWidget(self.btn_resume)
        ctx_lay.addWidget(self.btn_cancel)
        self.context_bar.setVisible(False)
        root.addWidget(self.context_bar)

        # Nút tương thích ngược (được gán trong menu ⋮ & hệ thống, giữ attribute cho code/test cũ)
        self.btn_update_all = QPushButton("Cập nhật tất cả")
        self.btn_update_all.clicked.connect(self.run_update_all)
        self.btn_install_missing = QPushButton("Cài đặt thành phần còn thiếu")
        self.btn_install_missing.clicked.connect(self.run_install_missing)
        self.btn_auto_repair = QPushButton("Sửa chữa tự động")
        self.btn_auto_repair.clicked.connect(self.run_auto_repair)
        self.btn_open_storage = QPushButton("Mở thư mục lưu trữ")
        self.btn_open_storage.clicked.connect(self._open_storage_dir)
        self.btn_rollback = QPushButton("Khôi phục phiên bản trước")
        self.btn_rollback.clicked.connect(self.run_rollback)

        # ==================================================================
        # 3. THANH TAB NGANG HIỆN ĐẠI CÓ ICON SVG (KHÔNG TRÙNG SIDEBAR CHÍNH)
        # ==================================================================
        self.tabs = QTabWidget()
        self.tabs.setObjectName("ModelsTabWidget")
        self.tabs.setDocumentMode(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setMinimumWidth(0)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.tabs.setIconSize(QSize(16, 16))
        self.source_mgr = ModelSourceManager(models_root=self.hub.models_root)
        self.smart_source_panel = SmartModelSourcePanel(self.source_mgr, parent=self)
        self.smart_source_panel.models_updated.connect(self.resources_changed.emit)
        self.tabs.addTab(self._build_overview_tab(), make_svg_icon("gauge", "#A0A6B8", 16), "Tổng quan")
        self.tabs.addTab(self._build_software_tab(), make_svg_icon("package", "#A0A6B8", 16), "Phần mềm")
        self.tabs.addTab(self.smart_source_panel, make_svg_icon("download", "#FF0033", 16), "Nguồn tải thông minh")
        self.tabs.addTab(self._build_model_ai_tab(), make_svg_icon("sparkles", "#A0A6B8", 16), "Model AI")
        self.tabs.addTab(self._build_resource_table_tab("translate"), make_svg_icon("languages", "#A0A6B8", 16), "Dịch thuật")
        self.tabs.addTab(self._build_resource_table_tab("dubbing"), make_svg_icon("mic", "#A0A6B8", 16), "Lồng tiếng")
        self.tabs.addTab(self._build_voices_tab(), make_svg_icon("volume_2", "#A0A6B8", 16), "Kho giọng")
        self.tabs.addTab(self._build_resource_table_tab("libraries"), make_svg_icon("wrench", "#A0A6B8", 16), "Thư viện")
        self.tabs.addTab(self._build_assets_tab(), make_svg_icon("folder_open", "#A0A6B8", 16), "Tài nguyên")
        self.tabs.addTab(self._build_history_tab(), make_svg_icon("history", "#A0A6B8", 16), "Lịch sử cập nhật")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # Slide-Over Detail Drawer & Download Manager Drawer
        self.detail_drawer = SlideOverDrawer(self, width=390)
        self.download_drawer = DownloadManagerDrawer(self.auto_center, self)
        self.download_drawer.model_progress.connect(self._on_auto_model_progress)
        self.download_drawer.model_finished.connect(self._on_auto_model_finished)
        self.download_drawer.queue_changed.connect(self._on_download_queue_changed)

        # Giám sát phần cứng thời gian thực (mỗi 2 giây, tự dừng khi ẩn tab)
        self._hw_monitor = HardwareLiveMonitor(self.hub.models_root, interval_ms=2000, parent=self)
        self._hw_monitor.metrics_updated.connect(self._on_live_metrics)

        # Tương thích ngược thuộc tính self.table
        self.table = self._tables_map["models_ai"][0]

        tm = get_theme_manager()
        tm.theme_changed.connect(self._apply_module_theme)
        self._apply_module_theme(tm.tokens())

        # Lazy Loading (§07): không quét toàn bộ ổ đĩa/FFmpeg đồng bộ lúc khởi động ứng dụng;
        # chỉ quét lần đầu khi người dùng mở trang Quản lý tài nguyên hoặc gọi refresh_table() trực tiếp.
        self._initial_refreshed: bool = False

    def _build_more_menu(self) -> None:
        self._more_menu.clear()
        items = [
            ("Cập nhật tất cả", "cloud_download", self.run_update_all),
            ("Cài đặt thành phần còn thiếu", "package_plus", self.run_install_missing),
            ("Sửa chữa tự động", "wrench", self.run_auto_repair),
            None,
            ("Mở thư mục lưu trữ", "folder_open", self._open_storage_dir),
            ("Khôi phục phiên bản trước", "history", self.run_rollback),
            ("Quản lý dung lượng", "layers", lambda: self.tabs.setCurrentIndex(7)),
            ("Xem nhật ký hệ thống", "file_text", self._open_logs_dir),
        ]
        for entry in items:
            if entry is None:
                self._more_menu.addSeparator()
                continue
            label, ico, fn = entry
            act = QAction(make_svg_icon(ico, "#F5F6FA", 15), label, self)
            act.triggered.connect(fn)
            self._more_menu.addAction(act)

        self._more_menu.addSeparator()
        self._act_reduce_motion = QAction("Giảm hiệu ứng chuyển động", self)
        self._act_reduce_motion.setCheckable(True)
        self._act_reduce_motion.setChecked(is_reduced_motion())
        self._act_reduce_motion.toggled.connect(self._toggle_reduced_motion)
        self._more_menu.addAction(self._act_reduce_motion)

    def _toggle_reduced_motion(self, checked: bool) -> None:
        set_reduced_motion(checked)
        self.hub.config.set("ui_reduced_motion", bool(checked), save=True)
        show_toast(self, "Đã giảm hiệu ứng chuyển động." if checked else "Đã bật hiệu ứng chuyển động mượt.", "info")

    def _open_logs_dir(self) -> None:
        logs_dir = Path("logs")
        logs_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(logs_dir.resolve()))  # type: ignore[attr-defined]

    def _manual_refresh(self) -> None:
        self.refresh_table()
        show_toast(self, "Đã cập nhật lại thông số phần cứng & danh sách tài nguyên.", "success")

    # ------------------------------------------------------------------
    # Lifecycle & Responsive Reflow
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not getattr(self, "_initial_refreshed", False):
            self._initial_refreshed = True
            self.refresh_table_async()
        if self.tabs.currentIndex() == 0:
            self._hw_monitor.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hw_monitor.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.detail_drawer.sync_geometry()
        if hasattr(self, "download_drawer"):
            self.download_drawer.sync_geometry()
        want_4col = self.width() >= 1040
        if want_4col != self._stat_cards_4col and hasattr(self, "_stat_grid"):
            self._reflow_stat_cards(want_4col)

    def _on_tab_changed(self, idx: int) -> None:
        # Chỉ chạy giám sát live chart khi tab Tổng quan đang hiển thị (chống tốn CPU/GPU khi tab ẩn!)
        if idx == 0 and self.isVisible():
            self._hw_monitor.start()
        else:
            self._hw_monitor.stop()
        # Cập nhật icon màu đỏ cho tab đang hoạt động
        tab_icons = [
            "gauge", "package", "sparkles", "languages", "mic",
            "volume_2", "wrench", "folder_open", "history",
        ]
        for i, ico in enumerate(tab_icons):
            col = PREMIUM_PALETTE["accent_red_light"] if i == idx else PREMIUM_PALETTE["text_secondary"]
            self.tabs.setTabIcon(i, make_svg_icon(ico, col, 16))
        self.detail_drawer.close_drawer()
        self._update_context_bar_visibility()

    def _update_context_bar_visibility(self) -> None:
        has_selection = bool(self._checked_model_ids)
        show_bar = self._busy or has_selection
        self.context_bar.setVisible(show_bar)
        self.op_progress_visual.setVisible(self._busy)
        self.btn_pause.setVisible(self._busy)
        self.btn_resume.setVisible(self._busy)
        self.btn_cancel.setVisible(self._busy)
        self.btn_download_sel.setVisible((not self._busy) and has_selection)
        if has_selection and not self._busy:
            self.lbl_op_status.setText(f"Đã chọn {len(self._checked_model_ids)} model AI để tải xuống.")

    # ------------------------------------------------------------------
    # Áp dụng Theme Premium Dark thống nhất
    # ------------------------------------------------------------------
    def _apply_module_theme(self, tokens) -> None:
        p = PREMIUM_PALETTE
        pal = build_app_palette(tokens)
        self.setPalette(pal)
        self.tabs.setPalette(pal)
        self.tabs.tabBar().setPalette(pal)

        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            if page is not None:
                page.setPalette(pal)
                page.setAutoFillBackground(False)

        self.setStyleSheet(
            f"""
            QWidget#ModelsViewRoot {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
                font-family: {p['font_family']};
            }}
            QLabel#PremiumPageTitle {{
                color: {p['text_primary']};
                font-size: 24px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#PremiumVersionBadge {{
                color: {p['accent_red_light']};
                background-color: rgba(255, 0, 60, 0.14);
                border: 1px solid rgba(255, 0, 60, 0.35);
                border-radius: 6px;
                padding: 2px 9px;
                font-size: 12px;
                font-weight: 700;
            }}
            QFrame#PremiumHdrIconBox {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 12px;
            }}
            QLabel#ModelsSubtitle, QLabel#ModelsFieldLabel, QLabel#ModelsStatusLabel {{
                color: {p['text_secondary']};
                background: transparent;
                font-size: 13px;
            }}
            QFrame#PremiumContextBar {{
                background-color: {p['bg_card']};
                border: 1px solid rgba(255, 0, 60, 0.35);
                border-radius: 10px;
            }}
            QFrame#ModelsSubCard, QFrame#DashPanelCard {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 14px;
            }}
            QFrame#StatCard {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 14px;
            }}
            QFrame#StatCard:hover {{
                background-color: #1D202A;
                border: 1px solid #3D4252;
            }}
            QLabel#StatCardLabel {{
                color: {p['text_secondary']};
                font-size: 13px;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#StatCardBigValue {{
                color: {p['text_primary']};
                font-size: 26px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#StatCardSub {{
                color: {p['text_secondary']};
                font-size: 12px;
                background: transparent;
            }}
            QLabel#SectionTitle {{
                color: {p['text_primary']};
                font-size: 16px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#MiniMetricLabel {{
                color: {p['text_secondary']};
                font-size: 12px;
                background: transparent;
            }}
            QLabel#MiniMetricValue {{
                color: {p['text_primary']};
                font-size: 18px;
                font-weight: 700;
                background: transparent;
            }}
            QPushButton#ModelsBtn_primary {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
                border: 1px solid {p['accent_red_light']};
                border-radius: 9px;
                padding: 0 16px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton#ModelsBtn_primary:hover {{
                background-color: {p['accent_red_light']};
                border-color: #FF597A;
            }}
            QPushButton#ModelsBtn_primary:pressed {{
                background-color: {p['accent_red_pressed']};
            }}
            QPushButton#ModelsBtn_primary:disabled {{
                background-color: #2A161D;
                color: {p['text_muted']};
                border-color: #3A2229;
            }}
            QPushButton#ModelsBtn_secondary, QPushButton#ModelsBtn_icon {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 0 14px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton#ModelsBtn_icon {{
                padding: 0;
                font-size: 18px;
                font-weight: 700;
            }}
            QPushButton#ModelsBtn_secondary:hover, QPushButton#ModelsBtn_icon:hover {{
                background-color: {p['bg_hover']};
                border-color: #464B5C;
            }}
            QPushButton#ModelsBtn_danger {{
                background-color: rgba(255, 0, 60, 0.12);
                color: {p['accent_red_light']};
                border: 1px solid rgba(255, 0, 60, 0.45);
                border-radius: 9px;
                padding: 0 14px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton#ModelsBtn_danger:hover {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
            }}
            QPushButton#FilterPill {{
                background-color: {p['bg_card']};
                color: {p['text_secondary']};
                border: 1px solid {p['border']};
                border-radius: 16px;
                padding: 5px 13px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#FilterPill:hover {{
                background-color: {p['bg_hover']};
                color: {p['text_primary']};
            }}
            QPushButton#FilterPill[active="true"] {{
                background-color: rgba(255, 0, 60, 0.16);
                color: {p['accent_red_light']};
                border: 1px solid {p['accent_red']};
            }}
            QComboBox#ModelsCombo {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 4px 12px;
                font-size: 13px;
            }}
            QComboBox#ModelsCombo:hover, QComboBox#ModelsCombo:focus {{
                border-color: {p['accent_red']};
            }}
            QComboBox#ModelsCombo::drop-down {{
                border: none;
                width: 24px;
            }}
            QComboBox#ModelsCombo QAbstractItemView {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                selection-background-color: rgba(255, 0, 60, 0.22);
                selection-color: #FFFFFF;
            }}
            QLineEdit#ModelsInput {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 7px 12px;
                font-size: 13px;
            }}
            QLineEdit#ModelsInput:focus {{
                border-color: {p['accent_red']};
            }}
            QTextEdit#ModelsChangelog {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 10px;
                padding: 12px;
                font-size: 13px;
            }}
            QMenu#PremiumPopupMenu {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 10px;
                padding: 6px;
                font-size: 13px;
            }}
            QMenu#PremiumPopupMenu::item {{
                padding: 8px 18px 8px 12px;
                border-radius: 6px;
            }}
            QMenu#PremiumPopupMenu::item:selected {{
                background-color: {p['bg_hover']};
                color: #FFFFFF;
            }}
            QTabWidget#ModelsTabWidget::pane {{
                background-color: transparent;
                border: none;
                margin-top: 8px;
            }}
            QTabWidget#ModelsTabWidget > QTabBar {{
                background-color: {p['bg_nav']};
                border: 1px solid {p['border']};
                border-radius: 10px;
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab {{
                background-color: transparent;
                color: {p['text_secondary']};
                border: none;
                border-bottom: 2px solid transparent;
                border-radius: 8px;
                padding: 9px 14px;
                margin: 3px 2px;
                font-size: 13px;
                font-weight: 600;
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab:hover {{
                background-color: {p['bg_hover']};
                color: {p['text_primary']};
            }}
            QTabWidget#ModelsTabWidget > QTabBar::tab:selected {{
                background-color: rgba(255, 0, 60, 0.12);
                color: {p['accent_red_light']};
                border-bottom: 2px solid {p['accent_red']};
            }}
            QScrollArea#ModelsScroll, QScrollArea#ModelsScroll > QWidget, QScrollArea#ModelsScroll > QWidget > QWidget {{
                background-color: {p['bg_main']};
                border: none;
            }}
            QScrollBar:vertical {{
                background: {p['bg_nav']};
                width: 8px;
                border-radius: 4px;
                margin: 2px;
            }}
            QScrollBar::handle:vertical {{
                background: #363A48;
                border-radius: 4px;
                min-height: 28px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {p['accent_red']};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
                height: 0px;
            }}
            """
        )

        for tbl, _ in self._tables_map.values():
            apply_dark_table_theme(tbl, tokens)
        if hasattr(self, "voices_table"):
            apply_dark_table_theme(self.voices_table, tokens)
        if hasattr(self, "history_table"):
            apply_dark_table_theme(self.history_table, tokens)
        self._on_tab_changed(self.tabs.currentIndex())

    def _refresh_theme_icons(self, tokens) -> None:
        self._apply_module_theme(tokens)

    # ------------------------------------------------------------------
    # TAB 1: DASHBOARD TỔNG QUAN (HÀNG 1: 4 THẺ LIVE · HÀNG 2: 60/40 · HÀNG 3: HOẠT ĐỘNG GẦN ĐÂY)
    # ------------------------------------------------------------------
    def _make_stat_card(self, title: str, icon_name: str, accent_hex: str) -> tuple[QFrame, QLabel, QLabel, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("StatCard")
        card.setMinimumHeight(148)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        ico_box = QLabel()
        ico_box.setFixedSize(32, 32)
        ico_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico_box.setStyleSheet(
            f"background-color: rgba({QColor(accent_hex).red()}, {QColor(accent_hex).green()}, {QColor(accent_hex).blue()}, 36);"
            f"border-radius: 9px; border: 1px solid rgba({QColor(accent_hex).red()}, {QColor(accent_hex).green()}, {QColor(accent_hex).blue()}, 90);"
        )
        ico_box.setPixmap(make_svg_icon(icon_name, accent_hex, 18).pixmap(QSize(18, 18)))

        lbl_t = QLabel(title)
        lbl_t.setObjectName("StatCardLabel")
        lbl_val = QLabel("0%")
        lbl_val.setObjectName("StatCardBigValue")
        lbl_val.setStyleSheet(f"color: {accent_hex}; font-size: 24px; font-weight: 700; background: transparent;")
        top.addWidget(ico_box)
        top.addWidget(lbl_t, 1)
        top.addWidget(lbl_val)
        lay.addLayout(top)

        lbl_sub = QLabel("Đang đọc thông số thực tế...")
        lbl_sub.setObjectName("StatCardSub")
        lbl_sub.setWordWrap(True)
        lay.addWidget(lbl_sub)
        return card, lbl_val, lbl_sub, lay

    def _reflow_stat_cards(self, four_cols: bool) -> None:
        self._stat_cards_4col = four_cols
        for c in self._stat_cards_list:
            self._stat_grid.removeWidget(c)
        if four_cols:
            for idx, c in enumerate(self._stat_cards_list):
                self._stat_grid.addWidget(c, 0, idx)
            for col in range(4):
                self._stat_grid.setColumnStretch(col, 1)
        else:
            for idx, c in enumerate(self._stat_cards_list):
                self._stat_grid.addWidget(c, idx // 2, idx % 2)
            for col in range(2):
                self._stat_grid.setColumnStretch(col, 1)
            for col in range(2, 4):
                self._stat_grid.setColumnStretch(col, 0)

    def _build_overview_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)

        self.overview_scroll = QScrollArea()
        self.overview_scroll.setObjectName("ModelsScroll")
        self.overview_scroll.setWidgetResizable(True)
        self.overview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.overview_scroll.setMinimumWidth(0)
        self.overview_scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.overview_scroll.viewport().setStyleSheet(f"background-color: {PREMIUM_PALETTE['bg_main']};")

        inner = QWidget()
        inner.setAutoFillBackground(False)
        vlay = QVBoxLayout(inner)
        vlay.setContentsMargins(2, 4, 6, 12)
        vlay.setSpacing(14)

        # ---- HÀNG 1: 4 THẺ THỐNG KÊ NHANH (CPU · GPU · RAM · Ổ CỨNG) ----
        self._stat_grid = QGridLayout()
        self._stat_grid.setSpacing(12)

        # Thẻ 1: CPU (Xanh dương #459BFF)
        c_cpu, self.lbl_cpu_pct, self.lbl_cpu_sub, lay_cpu = self._make_stat_card("CPU", "gauge", PREMIUM_PALETTE["info"])
        self.spark_cpu = LiveSparklineWidget(PREMIUM_PALETTE["info"])
        lay_cpu.addWidget(self.spark_cpu)

        # Thẻ 2: NVIDIA GPU (Tím #A78BFA)
        c_gpu, self.lbl_gpu_pct, self.lbl_gpu_sub, lay_gpu = self._make_stat_card("NVIDIA GPU", "sparkles", PREMIUM_PALETTE["ai_purple"])
        self.spark_gpu = LiveSparklineWidget(PREMIUM_PALETTE["ai_purple"])
        lay_gpu.addWidget(self.spark_gpu)

        # Thẻ 3: RAM (Đỏ hồng #FF365D)
        c_ram, self.lbl_ram_pct, self.lbl_ram_sub, lay_ram = self._make_stat_card("RAM", "layers", PREMIUM_PALETTE["accent_red_light"])
        lay_ram.addStretch(1)
        self.bar_ram_grad = GradientProgressBar("#FF003C", "#FF365D", height=8)
        lay_ram.addWidget(self.bar_ram_grad)

        # Thẻ 4: Ổ cứng (Xanh ngọc #25D695)
        c_disk, self.lbl_disk_pct, self.lbl_disk_sub, lay_disk = self._make_stat_card("Ổ cứng", "folder_open", PREMIUM_PALETTE["success"])
        lay_disk.addStretch(1)
        self.bar_disk_grad = GradientProgressBar("#10B981", "#25D695", height=8)
        lay_disk.addWidget(self.bar_disk_grad)

        self._stat_cards_list = [c_cpu, c_gpu, c_ram, c_disk]
        self._reflow_stat_cards(True)
        vlay.addLayout(self._stat_grid)

        # ---- HÀNG 2: PHÂN CHIA BỐ CỤC 60% / 40% ----
        row2 = QHBoxLayout()
        row2.setSpacing(14)

        # BÊN TRÁI (60%): QUẢN LÝ MODEL AI + DONUT CHART + 6 PHÂN LOẠI
        left_panel = QFrame()
        left_panel.setObjectName("DashPanelCard")
        lp_lay = QVBoxLayout(left_panel)
        lp_lay.setContentsMargins(18, 16, 18, 16)
        lp_lay.setSpacing(12)

        lp_hdr = QHBoxLayout()
        lbl_m_title = QLabel("Quản lý Model AI")
        lbl_m_title.setObjectName("SectionTitle")
        btn_go_models = QPushButton("Quản lý Model AI →")
        btn_go_models.setObjectName("ModelsBtn_secondary")
        btn_go_models.setFixedHeight(32)
        btn_go_models.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_go_models.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        lp_hdr.addWidget(lbl_m_title, 1)
        lp_hdr.addWidget(btn_go_models)
        lp_lay.addLayout(lp_hdr)

        mid_row = QHBoxLayout()
        mid_row.setSpacing(18)
        self.donut_chart = DonutProgressChart()
        mid_row.addWidget(self.donut_chart)

        stats_grid = QGridLayout()
        stats_grid.setSpacing(10)
        self._model_stat_labels: dict[str, QLabel] = {}
        stat_defs = [
            ("total", "Tổng số model", "#F5F6FA", 0, 0),
            ("installed", "Đã cài đặt", PREMIUM_PALETTE["success"], 0, 1),
            ("missing", "Chưa cài đặt", PREMIUM_PALETTE["text_secondary"], 0, 2),
            ("updates", "Cần cập nhật", PREMIUM_PALETTE["warning"], 1, 0),
            ("disk", "Dung lượng sử dụng", PREMIUM_PALETTE["info"], 1, 1),
        ]
        for key, lbl_txt, col_hex, r, c in stat_defs:
            box = QFrame()
            box.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #252834; border-radius: 10px; } QLabel { border: none; background: transparent; }")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.setSpacing(2)
            l_k = QLabel(lbl_txt)
            l_k.setObjectName("MiniMetricLabel")
            l_v = QLabel("0")
            l_v.setStyleSheet(f"color: {col_hex}; font-size: 18px; font-weight: 700; background: transparent;")
            bl.addWidget(l_k)
            bl.addWidget(l_v)
            self._model_stat_labels[key] = l_v
            stats_grid.addWidget(box, r, c)
        mid_row.addLayout(stats_grid, 1)
        lp_lay.addLayout(mid_row)

        # 6 phân loại model AI
        cat_grid = QGridLayout()
        cat_grid.setSpacing(8)
        self._cat_labels: dict[str, QLabel] = {}
        cats = [
            ("stt", "Nhận diện giọng nói", 0, 0),
            ("translate_offline", "Dịch thuật Offline", 0, 1),
            ("audio_sep", "Tách âm thanh", 0, 2),
            ("tts", "Lồng tiếng AI", 1, 0),
            ("video_ocr", "OCR", 1, 1),
            ("subtitle", "Phụ đề", 1, 2),
        ]
        for cid, cname, r, c in cats:
            pill = QFrame()
            pill.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #252834; border-radius: 8px; } QLabel { border: none; background: transparent; }")
            pl = QHBoxLayout(pill)
            pl.setContentsMargins(10, 6, 10, 6)
            l_n = QLabel(cname)
            l_n.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 600; background: transparent;")
            l_cnt = QLabel("0")
            l_cnt.setStyleSheet("color: #F5F6FA; font-size: 12px; font-weight: 700; background: transparent;")
            pl.addWidget(l_n, 1)
            pl.addWidget(l_cnt)
            self._cat_labels[cid] = l_cnt
            cat_grid.addWidget(pill, r, c)
        lp_lay.addLayout(cat_grid)

        # BÊN PHẢI (40%): TÌNH TRẠNG HỆ THỐNG (9 THÀNH PHẦN + 3 NÚT THAO TÁC)
        right_panel = QFrame()
        right_panel.setObjectName("DashPanelCard")
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(18, 16, 18, 16)
        rp_lay.setSpacing(10)

        lbl_sys_t = QLabel("Tình trạng hệ thống")
        lbl_sys_t.setObjectName("SectionTitle")
        rp_lay.addWidget(lbl_sys_t)

        self._sys_rows: dict[str, tuple[QLabel, QLabel]] = {}
        sys_components = [
            ("python", "Python"),
            ("ffmpeg", "FFmpeg"),
            ("driver", "NVIDIA Driver"),
            ("cuda", "CUDA"),
            ("torch", "PyTorch"),
            ("onnx", "ONNX Runtime"),
            ("ollama", "Ollama"),
            ("whisper", "Whisper"),
            ("deps", "Thư viện phụ thuộc"),
        ]
        for skey, sname in sys_components:
            row_w = QHBoxLayout()
            row_w.setSpacing(8)
            dot = QLabel("●")
            dot.setFixedWidth(14)
            dot.setStyleSheet("color: #6B7280; font-size: 12px; background: transparent;")
            lbl_n = QLabel(sname)
            lbl_n.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 500; background: transparent;")
            lbl_st = QLabel("Chưa kiểm tra")
            lbl_st.setStyleSheet("color: #A0A6B8; font-size: 12px; background: transparent;")
            row_w.addWidget(dot)
            row_w.addWidget(lbl_n, 1)
            row_w.addWidget(lbl_st)
            self._sys_rows[skey] = (dot, lbl_st)
            rp_lay.addLayout(row_w)

        sys_btns = QHBoxLayout()
        sys_btns.setSpacing(8)
        btn_sys_chk = QPushButton("Kiểm tra")
        btn_sys_chk.setObjectName("ModelsBtn_secondary")
        btn_sys_chk.setFixedHeight(34)
        btn_sys_chk.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_sys_chk.clicked.connect(self._manual_refresh)

        btn_sys_miss = QPushButton("Cài thiếu")
        btn_sys_miss.setObjectName("ModelsBtn_secondary")
        btn_sys_miss.setFixedHeight(34)
        btn_sys_miss.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_sys_miss.clicked.connect(self.run_install_missing)

        btn_sys_fix = QPushButton("Sửa tự động")
        btn_sys_fix.setObjectName("ModelsBtn_primary")
        btn_sys_fix.setFixedHeight(34)
        btn_sys_fix.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_sys_fix.clicked.connect(self.run_auto_repair)

        sys_btns.addWidget(btn_sys_chk)
        sys_btns.addWidget(btn_sys_miss)
        sys_btns.addWidget(btn_sys_fix)
        rp_lay.addLayout(sys_btns)

        row2.addWidget(left_panel, 6)
        row2.addWidget(right_panel, 4)
        vlay.addLayout(row2)

        # ---- HÀNG 3: HOẠT ĐỘNG GẦN ĐÂY (KHÔNG ĐỂ KHOẢNG TRỐNG LỚN PHÍA DƯỚI) ----
        act_card = QFrame()
        act_card.setObjectName("DashPanelCard")
        act_lay = QVBoxLayout(act_card)
        act_lay.setContentsMargins(18, 14, 18, 14)
        act_lay.setSpacing(10)

        act_hdr = QHBoxLayout()
        lbl_act_t = QLabel("Hoạt động gần đây & Gợi ý tối ưu")
        lbl_act_t.setObjectName("SectionTitle")
        btn_see_all = QPushButton("Xem tất cả →")
        btn_see_all.setObjectName("ModelsBtn_secondary")
        btn_see_all.setFixedHeight(30)
        btn_see_all.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_see_all.clicked.connect(lambda: self.tabs.setCurrentIndex(8))
        act_hdr.addWidget(lbl_act_t, 1)
        act_hdr.addWidget(btn_see_all)
        act_lay.addLayout(act_hdr)

        self.recent_list_layout = QVBoxLayout()
        self.recent_list_layout.setSpacing(8)
        act_lay.addLayout(self.recent_list_layout)
        vlay.addWidget(act_card)

        # Tương thích ngược cho test/code cũ
        self.lbl_hw_summary = self.lbl_cpu_sub
        self.lbl_inv_summary = self.lbl_disk_sub

        self.overview_scroll.setWidget(inner)
        outer.addWidget(self.overview_scroll, 1)
        return w

    def _on_live_metrics(self, sample: LiveMetricsSample) -> None:
        self.lbl_cpu_pct.setText(f"{sample.cpu_pct:.0f}%")
        self.spark_cpu.push_value(sample.cpu_pct)

        if sample.has_nvidia:
            self.lbl_gpu_pct.setText(f"{sample.gpu_pct:.0f}%")
            self.spark_gpu.push_value(sample.gpu_pct)
            vram_used_gb = sample.vram_used_mb / 1024.0
            vram_tot_gb = sample.vram_total_mb / 1024.0
            cuda_ok = bool(self._snapshot and self._snapshot.hardware.cuda_available)
            self.lbl_gpu_sub.setText(
                f"{sample.gpu_name}\nVRAM: {vram_used_gb:.1f} / {vram_tot_gb:.1f} GB · CUDA {'Sẵn sàng' if cuda_ok else 'Off'}"
            )
        elif self._snapshot and not self._snapshot.hardware.cuda_available:
            self.lbl_gpu_pct.setText("CPU")
            self.spark_gpu.push_value(0.0)

        if sample.ram_total_gb > 0:
            self.lbl_ram_pct.setText(f"{sample.ram_pct:.0f}%")
            self.lbl_ram_sub.setText(f"Đang dùng {sample.ram_used_gb:.1f} / {sample.ram_total_gb:.1f} GB RAM")
            self.bar_ram_grad.set_value(sample.ram_pct)

        if sample.disk_total_gb > 0:
            self.lbl_disk_pct.setText(f"{sample.disk_free_gb:.0f} GB")
            mod_sz = format_bytes(self._snapshot.total_disk_used_bytes) if self._snapshot else "0 B"
            self.lbl_disk_sub.setText(f"Còn trống / {sample.disk_total_gb:.0f} GB · Model AI: {mod_sz}")
            self.bar_disk_grad.set_value(sample.disk_pct)

    def _set_sys_status(self, key: str, state: str, label_text: str) -> None:
        if key not in self._sys_rows:
            return
        dot, lbl = self._sys_rows[key]
        color_map = {
            "ok": PREMIUM_PALETTE["success"],
            "warn": PREMIUM_PALETTE["warning"],
            "err": PREMIUM_PALETTE["accent_red"],
            "idle": "#6B7280",
        }
        c = color_map.get(state, "#6B7280")
        dot.setStyleSheet(f"color: {c}; font-size: 12px; background: transparent;")
        lbl.setText(label_text)
        lbl.setStyleSheet(f"color: {c if state != 'idle' else '#A0A6B8'}; font-size: 12px; font-weight: 600; background: transparent;")

    def _rebuild_recent_activities(self, snap: InventorySnapshot) -> None:
        while self.recent_list_layout.count():
            item = self.recent_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        entries: list[tuple[str, str, str, str]] = []
        # 1. Tác vụ đang tải
        if self._busy:
            entries.append(("cloud_download", PREMIUM_PALETTE["info"], "Đang xử lý tài nguyên", self.lbl_op_status.text()))

        # 2. Lịch sử cập nhật thật gần nhất (tối đa 3 dòng)
        hist = self.manager.load_update_history()
        for h in hist[:3]:
            st = str(h.get("status", ""))
            col = PREMIUM_PALETTE["success"] if "ok" in st.lower() or "thành" in st.lower() else PREMIUM_PALETTE["warning"]
            entries.append((
                "history",
                col,
                f"{h.get('action', 'Cập nhật')} — {h.get('target', '')}",
                f"{h.get('timestamp', '')} · {h.get('detail', '')}",
            ))

        # 3. Cảnh báo thành phần thiếu thực tế
        if snap.missing_items:
            entries.append((
                "wrench",
                PREMIUM_PALETTE["warning"],
                f"Phát hiện {len(snap.missing_items)} thành phần còn thiếu",
                ", ".join(snap.missing_items[:5]),
            ))

        # 4. Đề xuất model phù hợp cấu hình máy thực tế
        hw = snap.hardware
        if hw.vram_total_gb >= 6.0:
            entries.append((
                "sparkles",
                PREMIUM_PALETTE["ai_purple"],
                f"Đề xuất cho {hw.gpu_name} ({hw.vram_total_gb:.0f}GB VRAM)",
                "Whisper Large V3 Turbo · Qwen 2.5 7B · BS-RoFormer (chạy mượt trên GPU).",
            ))
        elif hw.vram_total_gb >= 3.5:
            entries.append((
                "sparkles",
                PREMIUM_PALETTE["ai_purple"],
                f"Đề xuất cho {hw.gpu_name} ({hw.vram_total_gb:.0f}GB VRAM)",
                "Whisper Medium / Faster-Whisper Small · Qwen 2.5 3B Q4_K_M · Kim Vocal 2.",
            ))

        # Hiển thị tối đa 5 hoạt động gần nhất
        entries = entries[:5]
        if not entries:
            empty = QFrame()
            empty.setStyleSheet("background-color: #111218; border: 1px dashed #2C2F3A; border-radius: 10px;")
            el = QHBoxLayout(empty)
            el.setContentsMargins(16, 14, 16, 14)
            el.setSpacing(12)
            e_ico = QLabel()
            e_ico.setPixmap(make_svg_icon("sparkles", "#A0A6B8", 22).pixmap(QSize(22, 22)))
            e_txt = QLabel("Chưa có lịch sử cập nhật nào. Hệ thống đang hoạt động ổn định.")
            e_txt.setStyleSheet("color: #A0A6B8; font-size: 13px; background: transparent;")
            e_btn = QPushButton("Kiểm tra cập nhật")
            e_btn.setObjectName("ModelsBtn_secondary")
            e_btn.setFixedHeight(32)
            e_btn.clicked.connect(self.check_updates_and_rescan)
            el.addWidget(e_ico)
            el.addWidget(e_txt, 1)
            el.addWidget(e_btn)
            self.recent_list_layout.addWidget(empty)
            return

        for ico, col, title, desc in entries:
            row = QFrame()
            row.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #252834; border-radius: 10px; } QLabel { border: none; background: transparent; }")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 9, 12, 9)
            rl.setSpacing(10)
            i_lbl = QLabel()
            i_lbl.setPixmap(make_svg_icon(ico, col, 18).pixmap(QSize(18, 18)))
            t_lbl = QLabel(f"<b style='color:#F5F6FA;'>{title}</b><br><span style='color:#A0A6B8; font-size:12px;'>{desc}</span>")
            t_lbl.setWordWrap(True)
            t_lbl.setStyleSheet("background: transparent;")
            rl.addWidget(i_lbl)
            rl.addWidget(t_lbl, 1)
            self.recent_list_layout.addWidget(row)

    # ------------------------------------------------------------------
    # TAB 2: PHẦN MỀM
    # ------------------------------------------------------------------
    def _build_software_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(12)
        vinfo = self.manager.get_version_info()

        info_card = QFrame()
        info_card.setObjectName("ModelsSubCard")
        il = QVBoxLayout(info_card)
        il.setContentsMargins(16, 14, 16, 14)
        il.setSpacing(10)
        self.lbl_sw_ver = QLabel(
            f"<b style='font-size:16px; color:#F5F6FA;'>{get_branding().app_name} v{vinfo.get('version', '2.4.0')}</b> "
            f"<span style='color:#A0A6B8;'>· Kênh: {vinfo.get('channel', 'stable')} "
            f"· Ngày phát hành: {vinfo.get('release_date', '—')}</span>"
        )
        il.addWidget(self.lbl_sw_ver)

        feed_row = QHBoxLayout()
        feed_row.setSpacing(8)
        lbl_feed = QLabel("URL nguồn cập nhật (tùy chọn):")
        lbl_feed.setObjectName("ModelsFieldLabel")
        self.edt_feed_url = QLineEdit(str(vinfo.get("update_feed_url", "")))
        self.edt_feed_url.setObjectName("ModelsInput")
        self.edt_feed_url.setFixedHeight(38)
        self.edt_feed_url.setPlaceholderText("Để trống nếu cập nhật bằng gói ZIP cục bộ hoặc GitHub Releases")
        self.btn_apply_zip = QPushButton("  Cập nhật từ gói ZIP cục bộ...")
        self.btn_apply_zip.setObjectName("ModelsBtn_primary")
        self.btn_apply_zip.setIcon(make_svg_icon("package_plus", "#FFFFFF", 16))
        self.btn_apply_zip.setFixedHeight(38)
        self.btn_apply_zip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_zip.clicked.connect(self._update_from_local_zip)
        feed_row.addWidget(lbl_feed)
        feed_row.addWidget(self.edt_feed_url, 1)
        feed_row.addWidget(self.btn_apply_zip)
        il.addLayout(feed_row)
        lay.addWidget(info_card)

        lbl_cl = QLabel("Nhật ký thay đổi (Changelog)")
        lbl_cl.setObjectName("SectionTitle")
        lay.addWidget(lbl_cl)
        self.txt_changelog = QTextEdit()
        self.txt_changelog.setObjectName("ModelsChangelog")
        self.txt_changelog.setReadOnly(True)
        self.txt_changelog.setPlainText("\n\n".join(vinfo.get("changelog", [])))
        lay.addWidget(self.txt_changelog, 1)
        return w

    # ------------------------------------------------------------------
    # TAB 3: BẢNG QUẢN LÝ MODEL AI (TÌM KIẾM · 9 BỘ LỌC NHANH · MULTI-SELECT · DRAWER)
    # ------------------------------------------------------------------
    def _build_model_ai_tab(self) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(10)

        # Thanh tìm kiếm + sắp xếp
        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self.edt_model_search = QLineEdit()
        self.edt_model_search.setObjectName("ModelsInput")
        self.edt_model_search.setFixedHeight(38)
        self.edt_model_search.setPlaceholderText("Tìm kiếm model AI theo tên, chức năng, backend (Whisper, Qwen, UVR, Demucs)...")
        self.edt_model_search.textChanged.connect(self._render_model_ai_table)

        self.cmb_model_sort = QComboBox()
        self.cmb_model_sort.setObjectName("ModelsCombo")
        self.cmb_model_sort.setFixedHeight(38)
        self.cmb_model_sort.addItem("Sắp xếp: Mặc định", "default")
        self.cmb_model_sort.addItem("Trạng thái (Đã cài trước)", "status")
        self.cmb_model_sort.addItem("Dung lượng (Nhẹ → Nặng)", "size_asc")
        self.cmb_model_sort.addItem("Dung lượng (Nặng → Nhẹ)", "size_desc")
        self.cmb_model_sort.currentIndexChanged.connect(self._render_model_ai_table)

        self.btn_recommended_pack = QPushButton("  Cài bộ Model đề xuất")
        self.btn_recommended_pack.setObjectName("ModelsBtn_primary")
        self.btn_recommended_pack.setIcon(make_svg_icon("sparkles", "#FFFFFF", 15))
        self.btn_recommended_pack.setFixedHeight(38)
        self.btn_recommended_pack.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_recommended_pack.setToolTip("Tự động đề xuất 5 gói model tối ưu theo CPU / RAM / NVIDIA GPU của máy")
        self.btn_recommended_pack.clicked.connect(self._open_recommended_packs_dialog)

        self.btn_open_dl_mgr = QPushButton("  Trình tải xuống")
        self.btn_open_dl_mgr.setObjectName("ModelsBtn_secondary")
        self.btn_open_dl_mgr.setIcon(make_svg_icon("cloud_download", "#F5F6FA", 15))
        self.btn_open_dl_mgr.setFixedHeight(38)
        self.btn_open_dl_mgr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dl_mgr.clicked.connect(lambda: self.download_drawer.open_drawer())

        search_row.addWidget(self.edt_model_search, 1)
        search_row.addWidget(self.cmb_model_sort)
        search_row.addWidget(self.btn_recommended_pack)
        search_row.addWidget(self.btn_open_dl_mgr)
        lay.addLayout(search_row)

        # 9 bộ lọc nhanh dạng Pill (cuộn ngang ẩn để không kéo giãn minWidth khi thu nhỏ cửa sổ)
        pill_scroll = QScrollArea()
        pill_scroll.setWidgetResizable(True)
        pill_scroll.setFrameShape(QFrame.Shape.NoFrame)
        pill_scroll.setFixedHeight(38)
        pill_scroll.setMinimumWidth(0)
        pill_scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        pill_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pill_scroll.setStyleSheet("background: transparent; border: none;")
        pill_host = QWidget()
        pill_host.setStyleSheet("background: transparent;")
        pill_row = QHBoxLayout(pill_host)
        pill_row.setContentsMargins(0, 2, 0, 2)
        pill_row.setSpacing(6)
        self._filter_pills: dict[str, QPushButton] = {}
        filters = [
            ("all", "Tất cả"),
            ("installed", "Đã cài đặt"),
            ("not_installed", "Chưa cài đặt"),
            ("update", "Có bản cập nhật"),
            ("recommended", "Khuyến dùng"),
            ("gpu", "Tương thích GPU"),
            ("cpu", "Chạy CPU"),
            ("downloading", "Đang tải"),
            ("error", "Bị lỗi"),
        ]
        for fkey, flabel in filters:
            btn = QPushButton(flabel)
            btn.setObjectName("FilterPill")
            btn.setProperty("active", "true" if fkey == "all" else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=fkey: self._set_model_filter(k))
            self._filter_pills[fkey] = btn
            pill_row.addWidget(btn)
        pill_row.addStretch()
        pill_scroll.setWidget(pill_host)
        lay.addWidget(pill_scroll)

        # Bảng gọn 7 cột, chiều cao hàng 52px
        tbl = QTableWidget(0, 7)
        tbl.setHorizontalHeaderLabels([
            "Chọn",
            "Tên model",
            "Chức năng",
            "Dung lượng",
            "RAM / VRAM",
            "Trạng thái",
            "Thao tác",
        ])
        tbl.setAlternatingRowColors(True)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(52)
        tbl.setMouseTracking(True)
        hdr = tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        tbl.setColumnWidth(0, 48)
        tbl.setColumnWidth(6, 185)
        tbl.cellClicked.connect(self._on_model_ai_cell_clicked)
        apply_dark_table_theme(tbl)
        lay.addWidget(tbl, 1)
        self._tables_map["models_ai"] = (tbl, [])
        return w

    def _set_model_filter(self, fkey: str) -> None:
        self._model_ai_filter = fkey
        for k, btn in self._filter_pills.items():
            btn.setProperty("active", "true" if k == fkey else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._render_model_ai_table()

    def _on_model_ai_cell_clicked(self, row: int, col: int) -> None:
        if col in (0, 6):
            return
        if 0 <= row < len(self._model_ai_filtered_items):
            self._open_model_detail_drawer(self._model_ai_filtered_items[row])

    def _render_model_ai_table(self) -> None:
        tbl, _ = self._tables_map["models_ai"]
        q = self.edt_model_search.text().strip().lower() if hasattr(self, "edt_model_search") else ""
        fkey = self._model_ai_filter
        hw = self._snapshot.hardware if self._snapshot else None
        prof = str(self.cmb_profile.currentData() or "balanced")

        filtered: list[ManagedResource] = []
        for res in self._model_ai_all_items:
            if q and (q not in res.name.lower() and q not in res.description.lower() and q not in res.group_label.lower()):
                continue
            if fkey == "installed" and res.status != "installed":
                continue
            elif fkey == "not_installed" and res.status == "installed":
                continue
            elif fkey == "update" and res.status != "update_available":
                continue
            elif fkey == "recommended":
                if hw is not None:
                    ok_rec, _ = recommend_for_hardware(hw, res.min_ram_gb, res.min_vram_gb, res.est_download_mb, prof)
                    if not ok_rec:
                        continue
            elif fkey == "gpu" and res.min_vram_gb <= 0:
                continue
            elif fkey == "cpu" and res.min_vram_gb > 0:
                continue
            elif fkey == "downloading" and res.status != "downloading":
                continue
            elif fkey == "error" and res.status not in ("broken", "error"):
                continue
            filtered.append(res)

        sort_mode = str(self.cmb_model_sort.currentData() or "default") if hasattr(self, "cmb_model_sort") else "default"
        if sort_mode == "status":
            filtered.sort(key=lambda r: (0 if r.status == "installed" else 1, r.name.lower()))
        elif sort_mode == "size_asc":
            filtered.sort(key=lambda r: (r.actual_size_bytes or int(r.est_download_mb * 1024 * 1024)))
        elif sort_mode == "size_desc":
            filtered.sort(key=lambda r: -(r.actual_size_bytes or int(r.est_download_mb * 1024 * 1024)))

        self._model_ai_filtered_items = filtered
        self._tables_map["models_ai"] = (tbl, filtered)
        tbl.setRowCount(0)

        for res in filtered:
            row = tbl.rowCount()
            tbl.insertRow(row)
            tbl.setRowHeight(row, 52)

            # Col 0: Checkbox multi-select
            cb_wrap = QWidget()
            cb_wrap.setStyleSheet("background: transparent;")
            cbl = QHBoxLayout(cb_wrap)
            cbl.setContentsMargins(0, 0, 0, 0)
            cbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cb = QCheckBox()
            cb.setChecked(res.id in self._checked_model_ids)
            cb.toggled.connect(lambda checked, rid=res.id: self._on_model_checkbox(rid, checked))
            cbl.addWidget(cb)
            tbl.setCellWidget(row, 0, cb_wrap)

            # Col 1: Icon + Tên model
            it_name = QTableWidgetItem(res.name)
            it_name.setIcon(make_svg_icon("sparkles", PREMIUM_PALETTE["ai_purple"], 16))
            it_name.setFlags(it_name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(row, 1, it_name)

            # Col 2: Chức năng
            it_grp = QTableWidgetItem(res.group_label)
            it_grp.setFlags(it_grp.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(row, 2, it_grp)

            # Col 3: Dung lượng
            size_txt = (
                format_bytes(res.actual_size_bytes)
                if res.actual_size_bytes > 0
                else (f"~{res.est_download_mb:.0f} MB" if res.est_download_mb > 0 else "—")
            )
            it_sz = QTableWidgetItem(size_txt)
            it_sz.setFlags(it_sz.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(row, 3, it_sz)

            # Col 4: RAM / VRAM
            req_txt = (
                f"{res.min_ram_gb:.0f}GB / {res.min_vram_gb:.1f}GB"
                if (res.min_ram_gb > 0 or res.min_vram_gb > 0)
                else "Nhẹ"
            )
            it_req = QTableWidgetItem(req_txt)
            it_req.setFlags(it_req.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(row, 4, it_req)

            # Col 5: Trạng thái
            badge_txt, badge_col = RESOURCE_BADGES.get(res.status, RESOURCE_BADGES["not_installed"])
            it_st = QTableWidgetItem(badge_txt)
            it_st.setForeground(QColor(badge_col))
            it_st.setFlags(it_st.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(row, 5, it_st)

            # Col 6: Nút thao tác theo trạng thái + Xem chi tiết
            act_wrap = QWidget()
            act_wrap.setStyleSheet("background: transparent;")
            al = QHBoxLayout(act_wrap)
            al.setContentsMargins(4, 6, 4, 6)
            al.setSpacing(6)

            if res.status == "installed":
                btn_main = QPushButton("Sử dụng")
                btn_main.setObjectName("ModelsBtn_secondary")
                btn_main.clicked.connect(lambda _c=False, r=res: show_toast(self, f"Đã sẵn sàng sử dụng {r.name}.", "success"))
            elif res.status == "update_available":
                btn_main = QPushButton("Cập nhật")
                btn_main.setObjectName("ModelsBtn_primary")
                btn_main.clicked.connect(lambda _c=False, r=res: self._download_single_resource(r))
            else:
                btn_main = QPushButton("Tải xuống")
                btn_main.setObjectName("ModelsBtn_primary")
                btn_main.clicked.connect(lambda _c=False, r=res: self._download_single_resource(r))
            btn_main.setFixedHeight(30)
            btn_main.setCursor(Qt.CursorShape.PointingHandCursor)

            btn_det = QPushButton("Chi tiết")
            btn_det.setObjectName("ModelsBtn_secondary")
            btn_det.setFixedHeight(30)
            btn_det.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_det.clicked.connect(lambda _c=False, r=res: self._open_model_detail_drawer(r))

            al.addWidget(btn_main)
            al.addWidget(btn_det)
            tbl.setCellWidget(row, 6, act_wrap)

    def _on_model_checkbox(self, res_id: str, checked: bool) -> None:
        if checked:
            self._checked_model_ids.add(res_id)
        else:
            self._checked_model_ids.discard(res_id)
        self._update_context_bar_visibility()

    def _open_model_detail_drawer(self, res: ManagedResource) -> None:
        self.detail_drawer.clear_body()
        self.detail_drawer.lbl_title.setText(res.name)

        badge_txt, badge_col = RESOURCE_BADGES.get(res.status, RESOURCE_BADGES["not_installed"])
        lbl_badge = QLabel(badge_txt)
        lbl_badge.setStyleSheet(
            f"color: {badge_col}; background-color: #111218; border: 1px solid #2C2F3A; "
            "border-radius: 6px; padding: 4px 10px; font-size: 12px; font-weight: 700;"
        )
        self.detail_drawer.body_layout.addWidget(lbl_badge)

        lbl_desc = QLabel(res.description or "Không có mô tả chi tiết.")
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #A0A6B8; font-size: 13px; background: transparent;")
        self.detail_drawer.body_layout.addWidget(lbl_desc)

        specs = [
            ("Nhóm chức năng", res.group_label),
            ("Phiên bản hiện tại", res.current_version or "—"),
            ("Phiên bản mới nhất", res.latest_version or "—"),
            ("Loại cài đặt / Backend", res.install_type),
            ("Dung lượng", format_bytes(res.actual_size_bytes) if res.actual_size_bytes > 0 else f"~{res.est_download_mb:.0f} MB"),
            ("Yêu cầu RAM / VRAM", f"{res.min_ram_gb:.0f} GB RAM · {res.min_vram_gb:.1f} GB VRAM"),
            ("Đường dẫn lưu trữ", str(getattr(res, "path", "") or self.hub.models_root)),
        ]
        if self._snapshot is not None and (res.min_ram_gb > 0 or res.min_vram_gb > 0):
            prof = str(self.cmb_profile.currentData() or "balanced")
            _, rec_note = recommend_for_hardware(self._snapshot.hardware, res.min_ram_gb, res.min_vram_gb, res.est_download_mb, prof)
            specs.append(("Tương thích phần cứng", rec_note))

        for k, v in specs:
            row = QFrame()
            row.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #252834; border-radius: 8px; } QLabel { border: none; background: transparent; }")
            rl = QVBoxLayout(row)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(2)
            lk = QLabel(k)
            lk.setStyleSheet("color: #A0A6B8; font-size: 11px; font-weight: 600; background: transparent;")
            lv = QLabel(v)
            lv.setWordWrap(True)
            lv.setStyleSheet("color: #F5F6FA; font-size: 13px; background: transparent;")
            rl.addWidget(lk)
            rl.addWidget(lv)
            self.detail_drawer.body_layout.addWidget(row)

        self.detail_drawer.body_layout.addStretch(1)

        btn_dl = QPushButton("  Tải xuống / Cập nhật")
        btn_dl.setObjectName("ModelsBtn_primary")
        btn_dl.setIcon(make_svg_icon("download", "#FFFFFF", 15))
        btn_dl.setFixedHeight(36)
        btn_dl.clicked.connect(lambda _c=False, r=res: self._download_single_resource(r))

        btn_dir = QPushButton("  Thư mục")
        btn_dir.setObjectName("ModelsBtn_secondary")
        btn_dir.setIcon(make_svg_icon("folder_open", "#F5F6FA", 15))
        btn_dir.setFixedHeight(36)
        btn_dir.clicked.connect(self._open_storage_dir)

        btn_rm = QPushButton("Gỡ")
        btn_rm.setObjectName("ModelsBtn_danger")
        btn_rm.setFixedHeight(36)
        btn_rm.setToolTip("Gỡ cài đặt model này khỏi ổ đĩa")
        btn_rm.clicked.connect(lambda _c=False, r=res: self._uninstall_single_resource(r))

        self.detail_drawer.footer_layout.addWidget(btn_dl, 1)
        self.detail_drawer.footer_layout.addWidget(btn_dir)
        self.detail_drawer.footer_layout.addWidget(btn_rm)
        self.detail_drawer.open_drawer()

    # ------------------------------------------------------------------
    # CÁC TAB DỮ LIỆU KHÁC (DỊCH THUẬT · LỒNG TIẾNG · KHO GIỌNG · THƯ VIỆN · TÀI NGUYÊN · LỊCH SỬ)
    # ------------------------------------------------------------------
    def _build_resource_table_tab(self, tab_key: str) -> QWidget:
        w = QWidget()
        w.setAutoFillBackground(False)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 6, 4, 6)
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
        tbl.verticalHeader().setDefaultSectionSize(44)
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
        lay.setContentsMargins(4, 6, 4, 6)
        self.voices_table = QTableWidget(0, 5)
        self.voices_table.setHorizontalHeaderLabels(["Tên giọng", "Giới tính / Vùng", "Engine", "Loại", "Trạng thái"])
        self.voices_table.setAlternatingRowColors(True)
        self.voices_table.horizontalHeader().setStretchLastSection(True)
        self.voices_table.verticalHeader().setVisible(False)
        self.voices_table.verticalHeader().setDefaultSectionSize(44)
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
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(10)
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        lbl_dir = QLabel("Thư mục lưu model AI:")
        lbl_dir.setObjectName("ModelsFieldLabel")
        self.edt_models_dir = QLineEdit(str(self.hub.models_root))
        self.edt_models_dir.setObjectName("ModelsInput")
        self.edt_models_dir.setFixedHeight(38)
        self.edt_models_dir.setReadOnly(True)
        self.btn_pick_models_dir = QPushButton("  Đổi thư mục lưu model...")
        self.btn_pick_models_dir.setObjectName("ModelsBtn_secondary")
        self.btn_pick_models_dir.setIcon(make_svg_icon("folder_open", "#F5F6FA", 16))
        self.btn_pick_models_dir.setFixedHeight(38)
        self.btn_pick_models_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_models_dir.clicked.connect(self._pick_models_dir)
        dir_row.addWidget(lbl_dir)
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
        lay.setContentsMargins(4, 6, 4, 6)
        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Thời gian (UTC)", "Thao tác", "Đối tượng", "Kết quả", "Chi tiết"])
        self.history_table.setAlternatingRowColors(True)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.verticalHeader().setDefaultSectionSize(44)
        self.history_table.setMouseTracking(True)
        self.history_table.setColumnWidth(0, 155)
        self.history_table.setColumnWidth(1, 150)
        self.history_table.setColumnWidth(2, 190)
        self.history_table.setColumnWidth(3, 95)
        apply_dark_table_theme(self.history_table)
        lay.addWidget(self.history_table, 1)
        return w

    # ------------------------------------------------------------------
    # NẠP DỮ LIỆU KIỂM KÊ THẬT VÀO DASHBOARD + 9 TAB
    # ------------------------------------------------------------------
    def refresh_table_async(self) -> None:
        """Quét kiểm kê hệ thống ở luồng nền — TUYỆT ĐỐI không chặn UI Thread khi chuyển sang tab Tài nguyên."""
        if getattr(self, "_inv_scanning", False):
            return
        self._inv_scanning = True
        import threading

        def _bg() -> None:
            try:
                snap = self.manager.scan_inventory()
                self._inv_ready_sig.emit(snap)
            except Exception:
                self._inv_scanning = False

        threading.Thread(target=_bg, name="dm-inventory-scan", daemon=True).start()

    def refresh_table(self) -> None:
        snap = self.manager.scan_inventory()
        self._apply_inventory_snapshot(snap)

    def _apply_inventory_snapshot(self, snap: InventorySnapshot) -> None:
        self._inv_scanning = False
        self._snapshot = snap
        hw = snap.hardware
        prof = str(self.cmb_profile.currentData() or "balanced")

        # 1. Cập nhật 4 thẻ thống kê phần cứng thực tế (KHÔNG hardcode!)
        threads_count = os.cpu_count() or hw.cpu_cores
        self.lbl_cpu_sub.setText(f"{hw.cpu_name}\n{hw.cpu_cores} nhân / {threads_count} luồng · {hw.os_name}")

        if hw.vram_total_gb > 0:
            cuda_txt = f"CUDA {hw.cuda_version}" if hw.cuda_available else "CUDA chưa sẵn sàng"
            self.lbl_gpu_pct.setText(f"{hw.vram_total_gb:.0f}GB")
            self.lbl_gpu_sub.setText(f"{hw.gpu_name}\n{cuda_txt} · Driver {hw.driver_version}")
        else:
            self.lbl_gpu_pct.setText("CPU")
            self.lbl_gpu_sub.setText(f"{hw.gpu_name}\nChạy bằng CPU · Không phát hiện NVIDIA CUDA")

        ram_used = max(0.0, hw.ram_total_gb - hw.ram_available_gb)
        ram_pct = (ram_used / hw.ram_total_gb * 100.0) if hw.ram_total_gb > 0 else 0.0
        self.lbl_ram_pct.setText(f"{ram_pct:.0f}%")
        self.lbl_ram_sub.setText(f"Đang dùng {ram_used:.1f} / {hw.ram_total_gb:.1f} GB RAM")
        self.bar_ram_grad.set_value(ram_pct)

        disk_used = max(0.0, hw.disk_total_gb - hw.disk_free_gb)
        disk_pct = (disk_used / hw.disk_total_gb * 100.0) if hw.disk_total_gb > 0 else 0.0
        self.lbl_disk_pct.setText(f"{hw.disk_free_gb:.0f} GB")
        self.lbl_disk_sub.setText(
            f"Còn trống / {hw.disk_total_gb:.0f} GB · Model AI: {format_bytes(snap.total_disk_used_bytes)}"
        )
        self.bar_disk_grad.set_value(disk_pct)

        # 2. Cập nhật Quản lý Model AI (Donut + 5 chỉ số + 6 phân loại)
        upd_cnt = sum(1 for r in snap.resources if r.status == "update_available")
        not_inst = max(0, snap.total_models_detected - snap.installed_models_count)
        self.donut_chart.set_stats(snap.installed_models_count, upd_cnt, snap.total_models_detected)
        self._model_stat_labels["total"].setText(str(snap.total_models_detected))
        self._model_stat_labels["installed"].setText(str(snap.installed_models_count))
        self._model_stat_labels["missing"].setText(str(not_inst))
        self._model_stat_labels["updates"].setText(str(upd_cnt))
        self._model_stat_labels["disk"].setText(format_bytes(snap.total_disk_used_bytes))

        cat_counts: dict[str, int] = {k: 0 for k in self._cat_labels}
        for r in snap.resources:
            if r.group in cat_counts:
                cat_counts[r.group] += 1
        cat_counts["subtitle"] = cat_counts.get("stt", 0) + cat_counts.get("video_ocr", 0)
        for k, lbl in self._cat_labels.items():
            lbl.setText(f"{cat_counts.get(k, 0)} model")

        # 3. Cập nhật Tình trạng hệ thống (9 dòng)
        import importlib.util
        import shutil as _sh

        self._set_sys_status("python", "ok", f"v{snap.python_version}" + (" (.venv)" if snap.venv_active else ""))
        self._set_sys_status("ffmpeg", "ok" if _sh.which("ffmpeg") else "err", "Hoạt động" if _sh.which("ffmpeg") else "Chưa cài đặt")
        self._set_sys_status("driver", "ok" if hw.driver_version and hw.driver_version != "—" else "idle", hw.driver_version or "Chưa phát hiện")
        self._set_sys_status("cuda", "ok" if hw.cuda_available else "warn", f"CUDA {hw.cuda_version}" if hw.cuda_available else "Chế độ CPU")
        self._set_sys_status("torch", "ok" if hw.torch_version and hw.torch_version != "Chưa cài" else "err", hw.torch_version)
        self._set_sys_status("onnx", "ok" if hw.onnxruntime_version and hw.onnxruntime_version != "Chưa cài" else "err", hw.onnxruntime_version)
        self._set_sys_status("ollama", "ok" if _sh.which("ollama") else "warn", "Đã cài" if _sh.which("ollama") else "Tùy chọn")
        has_wh = importlib.util.find_spec("faster_whisper") is not None or importlib.util.find_spec("whisper") is not None
        self._set_sys_status("whisper", "ok" if has_wh else "warn", "Sẵn sàng" if has_wh else "Chưa cài")
        miss_n = len(snap.missing_items)
        self._set_sys_status("deps", "ok" if miss_n == 0 else "warn", "Đầy đủ" if miss_n == 0 else f"Thiếu {miss_n} mục")

        # 4. Cập nhật Hoạt động gần đây
        self._rebuild_recent_activities(snap)

        # 5. Phân loại tài nguyên vào từng tab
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

        self._model_ai_all_items = buckets["models_ai"]
        self._render_model_ai_table()

        for key in ("translate", "dubbing", "libraries", "assets"):
            items = buckets[key]
            tbl, _ = self._tables_map[key]
            self._tables_map[key] = (tbl, items)
            tbl.setRowCount(0)
            for res in items:
                row = tbl.rowCount()
                tbl.insertRow(row)
                badge_txt, badge_col = RESOURCE_BADGES.get(res.status, RESOURCE_BADGES["not_installed"])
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
                    if col == 6:
                        it.setForeground(QColor(badge_col))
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
                st, st_col = RESOURCE_BADGES["installed"] if v.available else RESOURCE_BADGES["not_installed"]
                for c, val in enumerate((v.name, f"{v.gender} · {v.region}", v.engine_label, kind, st)):
                    it = QTableWidgetItem(val)
                    if c == 4:
                        it.setForeground(QColor(st_col))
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
    # CHẠY NỀN CÓ TẠM DỪNG / TIẾP TỤC / HỦY TẢI
    # ------------------------------------------------------------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        self.btn_check_update.setEnabled(not busy)
        self.btn_refresh_all.setEnabled(not busy)
        self.btn_pause.setEnabled(busy)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(busy)
        self.op_progress_visual.set_shimmer(busy)
        if busy:
            self.op_progress.setValue(0)
            self.op_progress_visual.set_value(0)
        if status_text:
            self.lbl_op_status.setText(status_text)
        self._update_context_bar_visibility()

    def _on_main_bg_progress(self, cur: int, tot: int, msg: str) -> None:
        pct = int(round((cur / tot) * 100)) if tot > 0 else 0
        pct = max(0, min(100, pct))
        self.op_progress.setValue(pct)
        self.op_progress_visual.set_value(pct)
        self.lbl_op_status.setText(f"{msg} ({pct}%)")

    def _on_main_bg_done(self, ok: bool, res: Any, err: str) -> None:
        cb = self._active_bg_on_done
        self._active_bg_on_done = None
        self._worker_thread = None
        self._worker = None
        self._control = None
        self._set_busy(False, "Hoàn tất." if ok else err)
        try:
            if cb is not None:
                cb(ok, res, err)
        finally:
            self.refresh_table()
            self.resources_changed.emit()

    def _run_bg(
        self,
        title: str,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        on_done: Callable[[bool, Any, str], None],
    ) -> None:
        import threading

        if self._busy:
            show_toast(self, "Đang có tác vụ tải/cập nhật chạy nền. Vui lòng chờ hoàn tất.", "warning")
            return
        control = TaskControl()
        self._control = control
        self._active_bg_on_done = on_done
        self._set_busy(True, title)

        def _worker() -> None:
            try:
                res = fn(control, lambda c, t, m: self._bg_prog_sig.emit(int(c), int(t), str(m)))
                self._bg_done_sig.emit(True, res, "")
            except TaskCancelledError:
                self._bg_done_sig.emit(False, None, "Đã hủy tác vụ theo yêu cầu người dùng.")
            except Exception as exc:
                self._bg_done_sig.emit(False, None, str(exc))

        threading.Thread(target=_worker, name="d98-models-view-bg", daemon=True).start()

    def _pause_active(self) -> None:
        if self._control is not None:
            self._control.request_pause()
            self.btn_pause.setEnabled(False)
            self.btn_resume.setEnabled(True)
            self.op_progress_visual.set_shimmer(False)
            self.lbl_op_status.setText("Đã tạm dừng tải xuống...")

    def _resume_active(self) -> None:
        if self._control is not None:
            self._control.resume()
            self.btn_pause.setEnabled(True)
            self.btn_resume.setEnabled(False)
            self.op_progress_visual.set_shimmer(True)
            self.lbl_op_status.setText("Tiếp tục tải xuống...")

    def _cancel_active(self) -> None:
        if self._control is not None:
            self._control.request_cancel()
            self.lbl_op_status.setText("Đang hủy tác vụ...")

    # ------------------------------------------------------------------
    # HÀNH ĐỘNG NGHIỆP VỤ (GIỮ NGUYÊN 100% LOGIC GỐC)
    # ------------------------------------------------------------------
    def _on_profile_changed(self) -> None:
        prof = str(self.cmb_profile.currentData() or "balanced")
        self.hub.config.set("hardware_profile_mode", prof, save=True)
        self.refresh_table()

    def check_updates_and_rescan(self) -> None:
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
        dlg.setMinimumWidth(500)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        vinfo = self.manager.get_version_info()
        lbl_hdr = QLabel(
            f"<b>Kiểm tra &amp; Cập nhật trực tuyến (Hugging Face · GitHub Releases)</b><br>"
            f"<span style='color:#A0A6B8; font-size:12px;'>Phần cứng: {hw.gpu_name if hw else 'CPU'} "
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
        chk_opt = QCheckBox(f"Tải toàn bộ model tùy chọn tương thích ({len(opt_missing)} model · ~{sum(i.size_mb for i in opt_missing):.0f} MB)")
        for cb in (chk_sw, chk_upd_inst, chk_libs, chk_repair, chk_rec, chk_opt):
            lay.addWidget(cb)

        lbl_total = QLabel("")
        lbl_total.setStyleSheet("color: #FF365D; font-weight: 600; font-size: 13px;")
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

        do_sw, do_upd_inst, do_libs, do_repair = chk_sw.isChecked(), chk_upd_inst.isChecked(), chk_libs.isChecked(), chk_repair.isChecked()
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
                prog(45, 100, "Đang xác minh toàn vẹn các model AI đã cài...")
                ok_m = 0
                bad_m: list[str] = []
                for s in statuses:
                    if s.installed and s.item.kind == "model":
                        v_ok, v_msg = self.online_mgr.verify_model_integrity(s.item)
                        if v_ok:
                            ok_m += 1
                        else:
                            bad_m.append(f"{s.item.name} ({v_msg})")
                report_lines.append(f"• Xác minh model đã cài: {ok_m} hợp lệ" + (f" · {len(bad_m)} lỗi" if bad_m else ""))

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
            show_toast(self, "Cập nhật trực tuyến hoàn tất.", "success")
            QMessageBox.information(self, "Kết quả Cập nhật trực tuyến", str(summary))

        self._run_bg("Đang chạy Cập nhật trực tuyến...", _work, _done)

    def run_install_missing(self) -> None:
        if self.manager.provider_setup is None:
            show_toast(self, "Môi trường hiện tại đã đầy đủ.", "success")
            return
        missing = self.manager.provider_setup.find_missing_packages()
        if not missing:
            show_toast(self, "Tất cả thư viện Python cốt lõi đã được cài đặt đầy đủ.", "success")
            return

        def _work(ctrl, prog):
            return self.manager.provider_setup.install_missing_components(missing, on_progress=prog, control=ctrl)

        def _done(ok: bool, res: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi cài đặt", err)
                return
            succ, msg = res
            show_toast(self, msg, "success" if succ else "error")

        self._run_bg("Đang cài đặt thành phần còn thiếu...", _work, _done)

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
            show_toast(self, f"Hoàn tất kiểm tra {rep.checked_count} hạng mục.", "success")
            QMessageBox.information(self, "Kết quả Tự động sửa chữa", body)

        self._run_bg("Đang kiểm tra & tự động sửa chữa hệ thống...", _work, _done)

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

    def _on_auto_model_progress(self, ev: DownloadProgressEvent) -> None:
        self._live_model_progress[ev.model_id] = ev
        self.lbl_op_status.setText(ev.message)
        self.op_progress.setValue(int(round(ev.percent)))
        self.op_progress_visual.set_value(ev.percent)

    def _on_auto_model_finished(self, res: ModelInstallResult) -> None:
        self._live_model_progress.pop(res.model_id, None)
        self.refresh_table()
        self.resources_changed.emit()

    def _on_download_queue_changed(self, total_count: int) -> None:
        if hasattr(self, "btn_open_dl_mgr"):
            self.btn_open_dl_mgr.setText(f"  Trình tải xuống ({total_count})" if total_count > 0 else "  Trình tải xuống")

    def _uninstall_single_resource(self, res: ManagedResource) -> None:
        ans = QMessageBox.question(
            self,
            "Xác nhận gỡ cài đặt model",
            f"Bạn có chắc muốn gỡ cài đặt '{res.name}' khỏi máy không?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ok, msg = self.auto_center.uninstall_model(res.id)
        if not ok and getattr(res, "path", ""):
            p = Path(str(res.path))
            try:
                if p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir():
                    import shutil as _sh
                    _sh.rmtree(p, ignore_errors=True)
                ok, msg = True, f"Đã gỡ cài đặt {res.name}."
            except Exception as exc:
                ok, msg = False, str(exc)
        show_toast(self, msg, "success" if ok else "error")
        self.detail_drawer.close_drawer()
        self.refresh_table()
        self.resources_changed.emit()

    def _open_recommended_packs_dialog(self) -> None:
        hw = self._snapshot.hardware if self._snapshot else None
        packs = self.auto_center.get_recommended_packs(
            vram_gb=hw.vram_total_gb if hw else 0.0,
            ram_gb=hw.ram_total_gb if hw else 16.0,
            has_cuda=bool(hw.cuda_available) if hw else False,
        )
        dlg = QDialog(self)
        dlg.setWindowTitle("Cài đặt bộ Model đề xuất — Demo98 VietSub")
        dlg.setMinimumWidth(560)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        gpu_txt = f"{hw.gpu_name} ({hw.vram_total_gb:.0f} GB VRAM)" if hw and hw.vram_total_gb > 0 else "CPU Only"
        lbl_top = QLabel(
            f"<b style='font-size:15px;'>Đề xuất bộ Model AI tối ưu cho máy hiện tại</b><br>"
            f"<span style='color:#A0A6B8;'>Phần cứng phát hiện: {gpu_txt} · RAM: {hw.ram_total_gb if hw else 16:.1f} GB</span>"
        )
        lay.addWidget(lbl_top)

        from PySide6.QtWidgets import QRadioButton

        radios: list[tuple[QRadioButton, Any]] = []
        for idx, pk in enumerate(packs):
            rb = QRadioButton(f"{pk.name}  (~{pk.est_total_mb:.0f} MB cần tải · {len(pk.missing_model_ids)}/{len(pk.model_ids)} model chưa cài)")
            rb.setStyleSheet("font-weight: 700; font-size: 13px;")
            if pk.recommended_for_current_hw or (idx == 0 and not any(x.recommended_for_current_hw for x in packs)):
                rb.setChecked(True)
            lbl_sub = QLabel(f"    {pk.subtitle}\n    Model: {', '.join(pk.model_ids)}")
            lbl_sub.setWordWrap(True)
            lbl_sub.setStyleSheet("color: #A0A6B8; font-size: 12px; margin-bottom: 4px;")
            lay.addWidget(rb)
            lay.addWidget(lbl_sub)
            radios.append((rb, pk))

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Bắt đầu tải bộ đã chọn")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        for rb, pk in radios:
            if rb.isChecked():
                if not pk.missing_model_ids:
                    show_toast(self, f"Tất cả model trong '{pk.name}' đã được cài đặt sẵn!", "success")
                    return
                self.download_drawer.open_drawer()
                self.download_drawer.enqueue_many(pk.missing_model_ids)
                show_toast(self, f"Đã đưa {len(pk.missing_model_ids)} model vào hàng đợi tải tự động!", "info")
                return

    def _download_single_resource(self, res: ManagedResource) -> None:
        # Ưu tiên tải trực tiếp trong phần mềm bằng AutoModelCenter (KHÔNG mở trình duyệt!)
        auto_entry = self.auto_center.get_model(res.id)
        if auto_entry is not None:
            if auto_entry.download_method == "unverified":
                show_toast(self, f"'{auto_entry.name}' chưa có nguồn tải chính thức được xác minh.", "warning")
                return
            hf_token = ""
            if auto_entry.download_method == "gated_hf":
                from PySide6.QtWidgets import QInputDialog

                tok, ok_t = QInputDialog.getText(
                    self,
                    "Xác thực Hugging Face",
                    f"Model '{auto_entry.name}' ({auto_entry.repo_id}) yêu cầu Hugging Face Access Token.\nNhập token (không lưu vào log):",
                    QLineEdit.EchoMode.Password,
                )
                if not ok_t or not tok.strip():
                    return
                hf_token = tok.strip()
            self.detail_drawer.close_drawer()
            self.download_drawer.open_drawer()
            self.download_drawer.enqueue(auto_entry.id, hf_token=hf_token, force_update=(res.status == "update_available"))
            return

        if res.install_type == "external":
            if res.url:
                webbrowser.open(res.url)
            show_toast(self, f"Đã mở trang phát hành chính thức của {res.name}.", "info")
            return
        if res.install_type == "builtin":
            show_toast(self, f"{res.name} đã được tích hợp sẵn.", "info")
            return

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
            show_toast(self, msg, "success" if succ else "error")

        self._run_bg(f"Đang tải xuống {res.name}...", _work, _done)

    def download_selected_resource(self) -> None:
        if self._checked_model_ids:
            ids = list(self._checked_model_ids)
            self._checked_model_ids.clear()
            self._update_context_bar_visibility()
            auto_ids = [mid for mid in ids if self.auto_center.get_model(mid) is not None]
            if auto_ids:
                self.download_drawer.open_drawer()
                self.download_drawer.enqueue_many(auto_ids)
                show_toast(self, f"Đã thêm {len(auto_ids)} model vào hàng đợi tải tự động.", "info")
                return
            targets = [r for r in self._model_ai_all_items if r.id in ids]
            if targets:
                self._download_single_resource(targets[0])
                return
        res = self._current_selected_resource()
        if res is None:
            show_toast(self, "Hãy chọn một tài nguyên hoặc đánh dấu checkbox trước khi tải.", "warning")
            return
        self._download_single_resource(res)

    def _update_from_local_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Chọn gói cập nhật {get_branding().app_name} (.zip)", "", "Gói cập nhật ZIP (*.zip)")
        if not path:
            return
        ok, msg = self.manager.apply_zip_update(Path(path), is_busy_fn=self.is_app_busy_fn)
        self.refresh_table()
        if ok:
            QMessageBox.information(self, "Cập nhật thành công — Cần khởi động lại", msg)
        else:
            QMessageBox.warning(self, "Cập nhật không thành công", msg)

    def run_rollback(self) -> None:
        ans = QMessageBox.question(
            self,
            "Khôi phục phiên bản trước",
            "Bạn có chắc muốn khôi phục mã nguồn về bản sao lưu gần nhất? (Dữ liệu người dùng & model AI được giữ nguyên.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ok, msg = self.manager.rollback_last_update()
        self.refresh_table()
        show_toast(self, msg, "success" if ok else "error")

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
        show_toast(self, f"Đã đổi thư mục lưu model AI sang: {folder}", "success")
