from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from connectors.browser.chrome_connector import ChromeConnector, WebSessionDisabledError
from connectors.browser.session_manager import SessionManager
from core.audio_engine import AudioEngine
from core.branding import get_app_icon, get_branding
from core.config_manager import ConfigManager
from core.database import Database
from core.dubbing import (
    DubAudioParams,
    DubExportOptions,
    DubExporter,
    DubMixConfig,
    SmartDubbingEngine,
    VocalSeparatorAndMixer,
)
from core.dubbing.handoff import DubbingHandoffSession, HandoffCoordinator
from core.gpu_manager import GPUManager
from core.license_manager import LicenseManager
from core.manual_ai_engine import ManualAIController, ManualRunReport, ManualUndoManager
from core.model_hub import ModelAsset, ModelHubManager
from core.notification_center import get_notification_center
from core.workspace_layout import WORKSPACE_PRESETS, WorkspaceLayoutManager
from core.resource_manager import load_app_version
from core.models import (
    CharacterVoiceConfig,
    ConnectionStatus,
    Project,
    ProviderSpec,
    Segment,
    SubtitleDocument,
    SynthesisOptions,
)
from core.review_pipeline import ReviewPhimPipeline, ReviewRenderOptions, ReviewScript
from core.secret_store import SecretStore
from core.color_grade import export_video_with_full_pipeline
from core.subtitle_io import export_subtitle, load_subtitle
from core.sub_mask import SubMaskRegion, detect_subtitle_regions_in_video, export_video_with_sub_masks
from core.task_queue import BackgroundTaskManager
from core.text_engine import TextExportOptions, TextLayer, export_video_with_text_layers
from core.translate_pipeline import TranslatePipeline
from core.tts_cache import TTSCache
from core.tts_pipeline import TTSPipeline
from core.video_stt import VideoSRTExtractor
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.dialogs.account_license_dialog import AccountLicenseDialog
from ui.dialogs.export_video_dialog import ExportVideoDialog
from ui.dialogs.glossary_dialog import GlossaryPronounDialog
from ui.dialogs.system_tools_dialogs import AccountInfoDialog, DiskCleanupDialog, SupportDialog
from ui.dialogs.video_srt_dialog import VideoExtractSRTDialog
from ui.dialogs.voice_by_id_dialog import VoiceByIdDialog
from ui.icons import make_3d_icon, make_svg_icon
from ui.theme import (
    DynamicGradientBackground,
    ThemeAppearanceConfig,
    build_app_palette,
    get_stylesheet,
    get_theme_manager,
)
from ui.widgets.animated_button import Animated3DButton
from ui.widgets.sidebar_nav import HVSubSidebar
from ui.views.home_view import HomeView
from ui.views.projects_view import ProjectsView
from ui.views.translate_view import TranslateView
from ui.views.tts_view import TTSView


class HVSubMainWindow(QMainWindow):
    """Cửa sổ chính của HVSub — Dịch thuật & Lồng tiếng TTS."""

    _browser_closed_signal = Signal()
    _pipeline_stage_data_signal = Signal(str, str, list)  # (job_token, stage_code, segments)
    _pipeline_stage_update_signal = Signal(str, int, str, int, str)  # (job_token, stage_idx, status, percent, detail)

    def __init__(
        self,
        root_dir: Path | None = None,
        on_startup_progress: Callable[[str, str, int, str], None] | None = None,
    ) -> None:
        super().__init__()
        self._startup_progress_cb = on_startup_progress
        self._lazy_views: dict[str, QWidget] = {}
        self._lazy_placeholders: dict[str, QWidget] = {}
        self._lazy_index_to_name: dict[int, str] = {}
        self._pipeline_stage_data_signal.connect(self._on_pipeline_stage_data)
        self._pipeline_stage_update_signal.connect(self._on_pipeline_stage_update)
        self._active_pipeline_dialog: QDialog | None = None
        brand = get_branding()
        self.setWindowTitle(f"{brand.app_name} — {brand.slogan}")
        self.setWindowIcon(get_app_icon())
        self.resize(1240, 780)

        self._emit_startup("preview_init", "start", 66, "Đang khởi tạo trình phát video...")

        # Khởi tạo lớp core & registry
        self.config = ConfigManager(root_dir)
        app_ver = str(load_app_version(self.config.root_dir).get("version", "2.4.0"))
        self.setWindowTitle(f"{brand.app_name} v{app_ver} — {brand.slogan}")
        self.secrets = SecretStore()
        self.db = Database(self.config.resolve_path("db_path"))
        self.gpu_manager = GPUManager(
            compute_mode=str(self.config.get("compute_mode", "gpu")),
            vram_limit_gb=float(self.config.get("gpu_vram_limit_gb", 4.0)),
        )
        self.registry = ProviderRegistry(self.config, self.secrets, self.gpu_manager)
        self.session_manager = SessionManager(self.db, self.secrets)
        self.chrome_connector = ChromeConnector(self.config, self.session_manager)
        self.model_hub = ModelHubManager(self.config)
        self.cache = TTSCache(self.config.resolve_path("cache_dir"))
        self.audio_engine = AudioEngine(str(self.config.get("ffmpeg_path", "ffmpeg")))
        self.video_extractor = VideoSRTExtractor(
            audio_engine=self.audio_engine,
            gpu_manager=self.gpu_manager,
            models_root=self.model_hub.models_root,
        )
        self.translate_pipeline = TranslatePipeline(
            batch_size=int(self.config.get("translate_batch_size", 15)),
            context_window=int(self.config.get("translate_context_window", 3)),
            max_retries=int(self.config.get("translate_max_retries", 3)),
        )
        self.review_pipeline = ReviewPhimPipeline(self.audio_engine)
        self.task_manager = BackgroundTaskManager(self)
        self._current_task_name: str = ""
        self.manual_ai_controller = ManualAIController(
            registry=self.registry,
            audio_engine=self.audio_engine,
            video_extractor=self.video_extractor,
            translate_pipeline=self.translate_pipeline,
            cache=self.cache,
            glossary_fn=lambda: (self.db.list_glossary(self.current_project.id) if (self.current_project and self.current_project.id is not None) else []),
            pronouns_fn=lambda: (self.db.list_pronouns(self.current_project.id) if (self.current_project and self.current_project.id is not None) else []),
        )
        self.manual_undo_mgr = ManualUndoManager()
        self._active_manual_dialogs: list[QDialog] = []

        # Trạng thái dự án đang mở
        self.current_project: Project | None = None
        self.current_segments: list[Segment] = []
        self.current_voice_map: dict[str, CharacterVoiceConfig] = {}
        self.clone_consent_confirmed: bool = False

        # Áp dụng bảng màu & stylesheet sớm trước khi dựng cây widget để Qt chỉ polish 1 lần duy nhất
        get_theme_manager().set_appearance(ThemeAppearanceConfig.from_config(self.config))
        _init_theme = str(self.config.get("theme", "dark"))
        _init_tok = get_theme_manager().set_theme(_init_theme)
        _app_inst = QApplication.instance()
        if _app_inst is not None:
            _app_inst.setPalette(build_app_palette(_init_tok))
            _app_inst.setStyleSheet(get_stylesheet(_init_tok.id, get_theme_manager().appearance()))

        self._build_ui()

        self._emit_startup("restore_settings", "start", 86, "Đang khôi phục thiết lập cá nhân...")

        # Đăng ký thư mục cache với PerformanceProfiler & khởi chạy UI Watchdog (§03 & §06)
        try:
            from core.perf_profiler import get_perf_profiler
            from core.resource_manager.resource_governor import get_resource_governor
            from core.ui_watchdog import UIWatchdog

            prof = get_perf_profiler()
            prof.register_cache_dir(self.config.data_root / "data" / "cache")
            prof.register_cache_dir(self.config.data_root / "data" / "tts_cache")
            get_resource_governor().set_mode(str(self.config.get("resource_perf_mode", "auto") or "auto"))
            get_resource_governor().set_preview_quality(str(self.config.get("preview_quality_mode", "auto") or "auto"))
            self.ui_watchdog = UIWatchdog(report_dir=self.config.data_root / "logs" / "freeze_reports", parent=self)
            self.ui_watchdog.start()
        except Exception:
            self.ui_watchdog = None

        self._browser_closed_signal.connect(self._on_browser_closed_refresh, Qt.ConnectionType.QueuedConnection)
        self._bind_task_signals()
        self._sync_theme_controls_only(_init_theme)
        self._refresh_projects()
        self._emit_startup("restore_settings", "done", 95, "Đã khôi phục thiết lập cá nhân")
        self._emit_startup("finalize", "start", 97, "Đang hoàn thiện không gian làm việc...")
        self._emit_startup("finalize", "done", 100, "DM Tool đã sẵn sàng.")

    def _emit_startup(self, stage_id: str, phase: str, pct: int, msg: str) -> None:
        cb = getattr(self, "_startup_progress_cb", None)
        if cb is not None:
            try:
                cb(stage_id, phase, pct, msg)
            except Exception:
                pass
            app = QApplication.instance()
            if app is not None:
                app.processEvents()

    def _on_browser_closed_refresh(self) -> None:
        cv = self._lazy_views.get("connections_view")
        if cv is not None and hasattr(cv, "refresh_cards"):
            cv.refresh_cards()

    def _build_ui(self) -> None:
        brand = get_branding()
        self._bg_root = DynamicGradientBackground()
        self.setCentralWidget(self._bg_root)
        outer = QVBoxLayout(self._bg_root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ===== THANH TIÊU ĐỀ STUDIO TRÊN CÙNG (DM Tool Crimson-Dark) =====
        top_header = QFrame()
        top_header.setObjectName("TopHeader")
        top_header.setFixedHeight(44)
        top_header.setStyleSheet(
            "QFrame#TopHeader { background-color: #0A0A0D; border-bottom: 1px solid #1E1E24; }"
        )
        th_layout = QHBoxLayout(top_header)
        th_layout.setContentsMargins(14, 4, 12, 4)
        th_layout.setSpacing(8)

        self.lbl_header_mode = QLabel(
            f"<b style='font-size:15px; font-style:italic; color:#FFFFFF;'>DM</b>"
            f"<b style='font-size:14px; color:#F43F5E;'> Tool</b>"
        )
        hdr_div = QLabel("|")
        hdr_div.setStyleSheet("color: #2E2E36; font-size: 13px;")
        self.lbl_active_project = QLabel("Chưa mở video")
        self.lbl_active_project.setStyleSheet("color: #D4D4D8; font-size: 12px; font-weight: 500;")
        hdr_div2 = QLabel("|")
        hdr_div2.setStyleSheet("color: #2E2E36; font-size: 13px;")
        self.lbl_ai_status_pill = QLabel("● Sẵn sàng")
        self.lbl_ai_status_pill.setStyleSheet(
            "color: #10B981; font-size: 11.5px; font-weight: 600; padding: 2px 8px; "
            "background-color: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.28); border-radius: 10px;"
        )
        th_layout.addWidget(self.lbl_header_mode)
        th_layout.addWidget(hdr_div)
        th_layout.addWidget(self.lbl_active_project)
        th_layout.addWidget(hdr_div2)
        th_layout.addWidget(self.lbl_ai_status_pill)
        th_layout.addStretch()

        self.btn_toggle_theme = Animated3DButton(" Giao diện", "palette", ("#FF0033", "#FF4455"), base_icon_size=18)
        self.btn_toggle_theme.setProperty("class", "HeaderPill")
        self.btn_toggle_theme.setToolTip("Chọn giao diện (Black Red – Đen Đỏ / Black Orange – Đen Cam / Sáng)")
        self._theme_menu = QMenu(self)
        self._theme_actions: dict[str, QAction] = {}
        theme_grp = QActionGroup(self)
        theme_grp.setExclusive(True)
        for tok in get_theme_manager().list_themes():
            sw_pm = QPixmap(14, 14)
            sw_pm.fill(Qt.GlobalColor.transparent)
            sp = QPainter(sw_pm)
            sp.setRenderHint(QPainter.RenderHint.Antialiasing)
            sp.setBrush(QColor(tok.swatch_hex))
            sp.setPen(QColor("#FFFFFF"))
            sp.drawRoundedRect(1, 1, 12, 12, 3, 3)
            sp.end()
            act = QAction(QIcon(sw_pm), tok.name, self)
            act.setCheckable(True)
            act.triggered.connect(lambda _=False, tid=tok.id: self._select_theme(tid))
            theme_grp.addAction(act)
            self._theme_menu.addAction(act)
            self._theme_actions[tok.id] = act
        self.btn_toggle_theme.setMenu(self._theme_menu)

        btn_hdr_tools = Animated3DButton(" Tách SRT", "video_srt", ("#F5F5F5", "#A1A1AA"), base_icon_size=18)
        btn_hdr_tools.setProperty("class", "HeaderPill")
        btn_hdr_tools.clicked.connect(self.open_video_extract_srt_dialog)

        btn_hdr_history = Animated3DButton(" Lịch sử", "history", ("#F5F5F5", "#A1A1AA"), base_icon_size=18)
        btn_hdr_history.setProperty("class", "HeaderPill")
        btn_hdr_history.clicked.connect(lambda: self.switch_page(0))

        btn_hdr_exports = Animated3DButton(" Kho video", "folder", ("#F5F5F5", "#A1A1AA"), base_icon_size=18)
        btn_hdr_exports.setProperty("class", "HeaderPill")
        btn_hdr_exports.clicked.connect(self._open_exports_root)

        btn_hdr_models = Animated3DButton(" Tài nguyên", "models", ("#F5F5F5", "#A1A1AA"), base_icon_size=18)
        btn_hdr_models.setProperty("class", "HeaderPill")
        btn_hdr_models.clicked.connect(lambda: self.switch_page(5))

        btn_hdr_settings = Animated3DButton(" Cấu hình chung", "settings", ("#F5F5F5", "#A1A1AA"), base_icon_size=18)
        btn_hdr_settings.setProperty("class", "HeaderPill")
        btn_hdr_settings.clicked.connect(lambda: self.switch_page(6))

        self.btn_hdr_gemini_web = Animated3DButton(" Gemini Web", "gemini", ("#FF0033", "#FF4455"), base_icon_size=18)
        self.btn_hdr_gemini_web.setProperty("class", "HeaderPill")
        self.btn_hdr_gemini_web.setToolTip("Mở nhanh cửa sổ Đăng nhập & Dịch trực tiếp trên Gemini (gemini.google.com)")
        self.btn_hdr_gemini_web.clicked.connect(self.open_gemini_web_bridge_window)
        btn_hdr_gemini_web = self.btn_hdr_gemini_web

        # Bộ chọn 4 Workspace Presets (Cơ bản / Biên tập / Dịch thuật / Lồng tiếng) + License + Thông báo + Xuất Video
        self.workspace_mgr = WorkspaceLayoutManager(self.config)
        self.license_mgr = LicenseManager(self.config.root_dir / "data" / "licensing.db")
        self.notify_center = get_notification_center()

        self.btn_workspace_preset = Animated3DButton(" Bố cục", "layers", ("#F5F5F5", "#A1A1AA"), base_icon_size=16)
        self.btn_workspace_preset.setProperty("class", "HeaderPill")
        self._ws_menu = QMenu(self)
        for pid, (pname, pdesc, _tpl) in WORKSPACE_PRESETS.items():
            act_ws = QAction(f"{pname} — {pdesc[:36]}...", self)
            act_ws.triggered.connect(lambda _=False, _pid=pid: self._apply_workspace_preset(_pid))
            self._ws_menu.addAction(act_ws)
        self._ws_menu.addSeparator()
        act_reset_ws = QAction("Khôi phục bố cục mặc định", self)
        act_reset_ws.triggered.connect(lambda: self._apply_workspace_preset("reset"))
        self._ws_menu.addAction(act_reset_ws)
        self.btn_workspace_preset.setMenu(self._ws_menu)

        self.btn_hdr_notifications = Animated3DButton(" Thông báo", "sparkles", ("#F5F5F5", "#A1A1AA"), base_icon_size=16)
        self.btn_hdr_notifications.setProperty("class", "HeaderPill")
        self.btn_hdr_notifications.clicked.connect(self._open_notifications_popup)

        self._web_studio_server = None
        btn_hdr_web_studio = Animated3DButton(" Web Studio", "monitor_play", ("#FF1744", "#22D3EE"), base_icon_size=16)
        btn_hdr_web_studio.setProperty("class", "HeaderPill")
        btn_hdr_web_studio.setToolTip("Mở Demo98 VietSub Web Studio (React + Zustand + 9-Track Synced Timeline)")
        btn_hdr_web_studio.clicked.connect(self.open_web_studio)

        # Bộ chọn nhanh Độ phân giải & FPS ngay trên thanh tiêu đề (đồng bộ 2 chiều với Export & TTSView)
        from PySide6.QtWidgets import QComboBox as _HdrCombo

        _hdr_combo_qss = (
            "QComboBox { background-color: #141419; border: 1px solid #272730; border-radius: 7px; "
            "color: #E4E4E7; font-size: 11.5px; font-weight: 600; padding: 3px 10px; min-height: 26px; }"
            "QComboBox:hover { border-color: #3F3F46; }"
        )
        self.cmb_hdr_res = _HdrCombo()
        for _rl, _rc in (("1080p", "1080p"), ("720p", "720p"), ("2K", "2k"), ("4K", "4k"), ("Gốc", "source")):
            self.cmb_hdr_res.addItem(_rl, _rc)
        self.cmb_hdr_res.setStyleSheet(_hdr_combo_qss)
        self.cmb_hdr_res.setToolTip("Độ phân giải xuất video nhanh")

        self.cmb_hdr_fps = _HdrCombo()
        for _fl, _fv in (("30 FPS", 30), ("60 FPS", 60), ("24 FPS", 24), ("FPS Gốc", 0)):
            self.cmb_hdr_fps.addItem(_fl, _fv)
        self.cmb_hdr_fps.setStyleSheet(_hdr_combo_qss)
        self.cmb_hdr_fps.setToolTip("Tốc độ khung hình xuất video nhanh")

        btn_hdr_export = Animated3DButton(" Xuất video ↗", "download", ("#FFFFFF", "#FFE4E6"), base_icon_size=16)
        btn_hdr_export.setProperty("primary", True)
        btn_hdr_export.setStyleSheet(
            "QPushButton { background-color: #E11D48; border: 1px solid #F43F5E; border-radius: 8px; "
            "color: #FFFFFF; font-size: 12px; font-weight: 700; padding: 4px 14px; min-height: 28px; }"
            "QPushButton:hover { background-color: #F43F5E; }"
        )
        btn_hdr_export.setToolTip("Mở cửa sổ Xuất Video chuẩn FFmpeg (6 Preset + Hậu kiểm FFprobe)")
        btn_hdr_export.clicked.connect(self._open_pro_export_dialog)

        for hb in (
            self.btn_toggle_theme,
            self.btn_workspace_preset,
            btn_hdr_tools,
            btn_hdr_models,
            btn_hdr_settings,
            self.btn_hdr_notifications,
            btn_hdr_gemini_web,
            btn_hdr_web_studio,
            self.cmb_hdr_res,
            self.cmb_hdr_fps,
            btn_hdr_export,
        ):
            th_layout.addWidget(hb)
        outer.addWidget(top_header)

        # ===== BỐ CỤC CHÍNH: SIDEBAR HVSUB STUDIO (240px / 64px, kéo 200-300px) + VÙNG NỘI DUNG =====
        self._main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._main_splitter.setHandleWidth(4)
        self._main_splitter.setChildrenCollapsible(False)
        self._main_splitter.setStyleSheet("QSplitter { background: transparent; } QSplitter::handle { background: transparent; }")
        outer.addWidget(self._main_splitter, 1)

        app_ver = str(load_app_version(self.config.root_dir).get("version", "2.4.0"))
        self._sidebar = HVSubSidebar(config=self.config, app_version=app_ver, parent=self)
        self._sidebar.action_triggered.connect(self._handle_sidebar_action)
        self._sidebar.collapse_toggled.connect(self._on_sidebar_collapse_toggled)
        self._main_splitter.addWidget(self._sidebar)

        # Ánh xạ tương thích ngược _nav_buttons theo trang 0..6
        self._nav_buttons = [
            (self._sidebar._main_buttons["extract_sub"], "captions", "Dự án", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["translate_srt"], "languages", "Dịch thuật", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["ai_dubbing"], "mic", "Lồng tiếng AI", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["review_ai"], "clapperboard", "Review Phim AI", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["provider_connections"], "cable", "Kết nối nhà cung cấp", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["resource_manager"], "package", "Quản lý tài nguyên", ("#FF1744", "#FF4565")),
            (self._sidebar._main_buttons["general_settings"], "settings", "Cài đặt chung", ("#FF1744", "#FF4565")),
        ]

        # Vùng nội dung chính
        self.stack = QStackedWidget()
        self.projects_view = ProjectsView(
            on_import_file=self.import_subtitle_file,
            on_extract_video_srt=self.open_video_extract_srt_dialog,
            on_open_project=self.open_project,
            on_delete_project=self.delete_project,
            on_export_subtitle=self.export_current_subtitle,
        )
        self.translate_view = TranslateView(
            registry=self.registry,
            on_translate_all=self.start_translate_all,
            on_translate_selected=self.start_translate_selected,
            on_open_glossary=self.open_glossary_dialog,
            on_segment_edited=self.on_translation_edited,
            on_export_subtitle=self.export_current_subtitle,
            on_extract_video_srt=self.open_video_extract_srt_dialog,
        )
        self.translate_view.send_to_dubbing_requested.connect(lambda: self.switch_page(2))
        self.tts_view = TTSView(
            on_open_voice_by_id=self.open_voice_by_id_dialog,
            on_preview_row=self.preview_tts_row,
            on_synthesize_all=self.start_tts_batch,
            on_speaker_edited=self.on_speaker_edited,
            registry=self.registry,
        )
        self.tts_view.import_srt_requested.connect(self.import_subtitle_for_dubbing)
        self.tts_view.sync_from_translate_requested.connect(self.sync_translate_to_dubbing)
        self.tts_view.segment_text_edited.connect(self.on_dub_segment_text_edited)
        self.tts_view.voice_map_updated.connect(self.on_dub_voice_map_updated)
        self.tts_view.dub_selected_requested.connect(self.start_dub_selected)
        self.tts_view.dub_all_requested.connect(self.start_dub_all)
        self.tts_view.dub_failed_requested.connect(self.start_dub_failed)
        self.tts_view.clone_voice_save_requested.connect(self.on_save_clone_voice)
        self.tts_view.separate_vocals_requested.connect(self.start_separate_vocals)
        self.tts_view.export_dub_requested.connect(self.start_dub_export)
        self.tts_view.retranslate_cue_requested.connect(lambda row: self.start_translation(indices=[row]))
        self.tts_view.video_changed.connect(self.on_dub_video_loaded)
        self.tts_view.auto_pipeline_requested.connect(self.start_auto_dub_pipeline)
        self.tts_view.manual_extract_requested.connect(self.open_manual_extract_dialog)
        self.tts_view.manual_translate_requested.connect(self.open_manual_translate_dialog)
        self.tts_view.manual_review_requested.connect(self.open_manual_review_dialog)
        self.tts_view.manual_dubbing_requested.connect(self.open_manual_dubbing_dialog)
        self.tts_view.manual_error_fix_requested.connect(self.open_manual_error_fix_dialog)
        self.tts_view.manual_export_requested.connect(self._open_pro_export_dialog)
        self.tts_view.ai_separate_requested.connect(self.start_ai_audio_separation)
        self.tts_view.play_audio_file_requested.connect(self.play_audio_file)
        self._active_project_token: str = ""
        self._emit_startup("preview_init", "done", 75, "Trình phát video & giọng đọc sẵn sàng")
        self._emit_startup("timeline_init", "start", 77, "Đang chuẩn bị không gian biên tập...")

        self.handoff_coordinator = HandoffCoordinator()
        self.tts_view.ai_card.reopen_review_requested.connect(
            lambda: self.navigate_to_route(HandoffCoordinator.TARGET_ROUTE_ID)
        )
        self.tts_view.ai_card.render_requested.connect(self._open_pro_export_dialog)

        self.home_view = HomeView(
            on_new_project=lambda: self.switch_page(2),
            on_add_video=self.open_video_extract_srt_dialog,
            on_open_downloader=lambda: self.switch_page(9),
            on_open_project=lambda pid: self.open_project(pid) if pid >= 0 else self.switch_page(0),
            on_open_ai_manager=lambda: self.switch_page(5),
            on_open_settings=lambda: self.switch_page(6),
            on_open_edit_merge=lambda: self.switch_page(7),
            on_open_translate_srt=lambda: self.switch_page(1),
            on_open_voice_ai=lambda: self.switch_page(14),
            on_delete_project=self._home_delete_project,
            on_delete_projects=self._home_delete_projects,
            on_rename_project=self._home_rename_project,
            on_duplicate_project=self._home_duplicate_project,
            on_relink_project=self._home_relink_project,
            on_drop_video=self._home_drop_video,
            get_project_segment_count=self.db.count_segments,
            audio_engine=self.audio_engine,
            root_dir=self.config.root_dir,
        )

        # Chỉ dựng 4 màn hình lõi lúc khởi động; 11 màn hình phụ nạp lười (Lazy Load) ngay khi người dùng mở tab
        # -> cắt >15 giây dựng widget thừa & giữ nguyên 100% chức năng và chỉ số trang 0..14!
        self.stack.addWidget(self.projects_view)       # 0
        self.stack.addWidget(self.translate_view)      # 1
        self.stack.addWidget(self.tts_view)            # 2
        self._register_lazy_slot(3, "review_view")
        self._register_lazy_slot(4, "connections_view")
        self._register_lazy_slot(5, "models_view")
        self._register_lazy_slot(6, "settings_view")
        self._register_lazy_slot(7, "video_merge_view")
        self.stack.addWidget(self.home_view)           # 8
        self._register_lazy_slot(9, "video_download_view")
        self._register_lazy_slot(10, "video_cut_view")
        self._register_lazy_slot(11, "short_clip_seo_view")
        self._register_lazy_slot(12, "voice_clone_view")
        self._register_lazy_slot(13, "stt_studio_view")
        self._register_lazy_slot(14, "tts_studio_view")
        self._emit_startup("timeline_init", "done", 85, "Không gian biên tập & Timeline sẵn sàng")
        self._sidebar.update_license_card(self.license_mgr.get_current_status())
        self._main_splitter.addWidget(self.stack)
        self._main_splitter.setStretchFactor(0, 0)
        self._main_splitter.setStretchFactor(1, 1)
        saved_sb_w = int(self.config.get("sidebar_width", 240))
        init_w = 64 if self._sidebar.is_collapsed() else max(200, min(300, saved_sb_w))
        self._main_splitter.setSizes([init_w, 1000])
        self._main_splitter.splitterMoved.connect(self._on_sidebar_resized)

        # Thanh tác vụ nền (tiến độ, Tạm dừng, Chạy tiếp, Hủy)
        task_bar = QFrame()
        self._global_task_bar = task_bar
        task_bar.setFrameShape(QFrame.Shape.StyledPanel)
        tb_layout = QHBoxLayout(task_bar)
        tb_layout.setContentsMargins(12, 6, 12, 6)

        self.lbl_task_status = QLabel("Sẵn sàng.")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(240)

        self.btn_pause = QPushButton(" Tạm dừng")
        self.btn_pause.setIcon(make_svg_icon("pause", "#c8c0da", 15))
        self.btn_resume = QPushButton(" Chạy tiếp")
        self.btn_resume.setIcon(make_svg_icon("play", "#c8c0da", 15))
        self.btn_cancel = QPushButton(" Hủy")
        self.btn_cancel.setIcon(make_svg_icon("stop", "#fecdd3", 15))
        self.btn_cancel.setProperty("danger", True)

        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)

        self.btn_pause.clicked.connect(self.task_manager.pause)
        self.btn_resume.clicked.connect(self.task_manager.resume)
        self.btn_cancel.clicked.connect(self.task_manager.cancel)

        tb_layout.addWidget(self.lbl_task_status, 1)
        tb_layout.addWidget(self.progress_bar)
        tb_layout.addWidget(self.btn_pause)
        tb_layout.addWidget(self.btn_resume)
        tb_layout.addWidget(self.btn_cancel)
        # Đã loại bỏ thanh tác vụ nền thừa ở đáy cửa sổ (tiến độ hiển thị trực tiếp trong cột Xử lý AI)
        task_bar.setVisible(False)

        self.switch_page(0)

    # ===== NẠP LƯỜI (LAZY LOADING) 11 MÀN HÌNH PHỤ ĐỂ KHỞI ĐỘNG NHANH TỨC THÌ =====
    def _register_lazy_slot(self, index: int, view_name: str) -> None:
        ph = QWidget(self.stack)
        ph.setObjectName(f"lazy_placeholder_{view_name}")
        self._lazy_placeholders[view_name] = ph
        self._lazy_index_to_name[index] = view_name
        self.stack.addWidget(ph)

    def _ensure_page_loaded(self, index: int) -> None:
        name = self._lazy_index_to_name.get(index)
        if name and name not in self._lazy_views:
            self._ensure_lazy_view(name)

    def _ensure_lazy_view(self, name: str) -> QWidget:
        existing = self._lazy_views.get(name)
        if existing is not None:
            return existing

        widget: QWidget
        if name == "review_view":
            from ui.views.review_view import ReviewView

            widget = ReviewView(
                registry=self.registry,
                on_generate_review=self.start_review_generation,
                on_send_to_tts=self.send_review_to_tts,
                on_export_script=self.export_review_script,
                on_render_video=self.start_review_video_render,
                on_extract_thumbnail=self.extract_review_thumbnail,
                on_import_subtitle=self.import_subtitle_file,
                on_open_translate=lambda: self.switch_page(1),
                on_open_glossary=self.open_glossary_dialog,
                on_open_voices=self.open_voice_by_id_dialog,
                on_save_text_layers=self.save_text_layers_to_db,
                on_export_text_video=self.start_text_video_export,
                on_get_project_subtitles=lambda: list(self.current_segments),
                on_detect_subtitles=self.start_subtitle_region_detection,
                on_preview_sub_mask=self.start_sub_mask_3s_preview,
                config=self.config,
            )
            widget.retry_failed_requested.connect(
                lambda: self._run_smart_dubbing(self.tts_view.current_audio_params(), only_failed=True)
            )
            if self.current_project is not None:
                try:
                    widget.set_default_movie_title(self.current_project.name)
                    if self.current_project.id is not None:
                        raw_list = self.db.load_text_layers(self.current_project.id)
                        widget.set_text_layers([TextLayer.from_dict(item) for item in raw_list])
                except Exception:
                    pass
        elif name == "connections_view":
            from ui.views.connections_view import ConnectionsView

            widget = ConnectionsView(
                registry=self.registry,
                session_manager=self.session_manager,
                on_connect_browser=self.on_connect_browser_requested,
            )
            widget.models_synced.connect(self.translate_view.reload_models)
        elif name == "models_view":
            from ui.views.models_view import ModelsView

            widget = ModelsView(
                hub=self.model_hub,
                on_download_asset=self.start_model_download,
                registry=self.registry,
                session_manager=self.session_manager,
                audio_engine=self.audio_engine,
                is_app_busy_fn=lambda: bool(self.task_manager.is_running()),
            )
            widget.resources_changed.connect(self.translate_view.reload_models)
        elif name == "settings_view":
            from ui.views.settings_view import SettingsView

            widget = SettingsView(
                config=self.config,
                on_theme_changed=self.apply_theme,
                on_settings_saved=self._apply_runtime_settings,
                on_clear_cache=self.cache.clear,
                on_appearance_changed=self.apply_appearance,
            )
            if hasattr(widget, "google_ai_panel"):
                widget.google_ai_panel.config_synced.connect(self.translate_view.reload_models)
            tok = get_theme_manager().tokens()
            widget._syncing_ui = True
            idx_t = widget.theme_combo.findData(tok.id)
            if idx_t >= 0:
                widget.theme_combo.setCurrentIndex(idx_t)
            widget._syncing_ui = False
        elif name == "video_merge_view":
            from ui.views.video_merge_view import VideoMergeView

            widget = VideoMergeView(
                config=self.config,
                on_continue_editing=self._open_merged_video_in_editor,
            )
        elif name == "video_download_view":
            from ui.views.video_download_view import VideoDownloadView

            widget = VideoDownloadView(
                download_dir=self.config.root_dir / "exports" / "downloads",
            )
            widget.send_video_to_dubbing.connect(self._send_downloaded_video_to_dubbing)
        elif name == "video_cut_view":
            from ui.views.video_cut_views import VideoCutView

            widget = VideoCutView(audio_engine=self.audio_engine)
        elif name == "short_clip_seo_view":
            from ui.views.video_cut_views import ShortClipSEOView

            widget = ShortClipSEOView(
                audio_engine=self.audio_engine,
                get_project_segments_fn=lambda: list(self.current_segments),
            )
        elif name == "voice_clone_view":
            from ui.views.audio_studio_views import VoiceCloneStudioView

            widget = VoiceCloneStudioView(
                audio_engine=self.audio_engine,
                on_save_clone_voice=self.on_save_clone_voice,
                play_audio_fn=self.play_audio_file,
            )
            widget.use_for_dubbing_requested.connect(lambda: self.switch_page(2))
        elif name == "stt_studio_view":
            from ui.views.audio_studio_views import SpeechToTextStudioView

            widget = SpeechToTextStudioView(
                video_extractor=self.video_extractor,
                play_audio_fn=self.play_audio_file,
            )
            widget.send_to_translate_requested.connect(self._handoff_stt_to_translate)
            widget.send_to_tts_requested.connect(self._handoff_text_to_tts_studio)
            widget.send_to_dubbing_requested.connect(self._handoff_stt_to_dubbing)
        elif name == "tts_studio_view":
            from ui.views.audio_studio_views import TextToSpeechStudioView

            widget = TextToSpeechStudioView(
                registry=self.registry,
                audio_engine=self.audio_engine,
                play_audio_fn=self.play_audio_file,
            )
        else:
            raise KeyError(f"Unknown lazy view: {name}")

        self._lazy_views[name] = widget
        ph = self._lazy_placeholders.pop(name, None)
        if ph is not None:
            idx = self.stack.indexOf(ph)
            if idx >= 0:
                self.stack.removeWidget(ph)
                ph.deleteLater()
                self.stack.insertWidget(idx, widget)
        return widget

    @property
    def review_view(self):
        return self._ensure_lazy_view("review_view")

    @property
    def connections_view(self):
        return self._ensure_lazy_view("connections_view")

    @property
    def models_view(self):
        return self._ensure_lazy_view("models_view")

    @property
    def settings_view(self):
        return self._ensure_lazy_view("settings_view")

    @property
    def video_merge_view(self):
        return self._ensure_lazy_view("video_merge_view")

    @property
    def video_download_view(self):
        return self._ensure_lazy_view("video_download_view")

    @property
    def video_cut_view(self):
        return self._ensure_lazy_view("video_cut_view")

    @property
    def short_clip_seo_view(self):
        return self._ensure_lazy_view("short_clip_seo_view")

    @property
    def voice_clone_view(self):
        return self._ensure_lazy_view("voice_clone_view")

    @property
    def stt_studio_view(self):
        return self._ensure_lazy_view("stt_studio_view")

    @property
    def tts_studio_view(self):
        return self._ensure_lazy_view("tts_studio_view")

    def _bind_task_signals(self) -> None:
        self.task_manager.task_started.connect(self._on_task_started)
        self.task_manager.task_progress.connect(self._on_task_progress)
        self.task_manager.task_finished.connect(self._on_task_finished)
        self.task_manager.task_failed.connect(self._on_task_failed)
        self.task_manager.task_cancelled.connect(self._on_task_cancelled)
        self.task_manager.pause_state_changed.connect(self._on_pause_changed)

        # Nối thẻ Xử lý AI & bộ chọn Độ phân giải / FPS trên thanh tiêu đề với TTSView
        if hasattr(self, "tts_view"):
            self.tts_view.ai_pause_toggled.connect(
                lambda paused: self.task_manager.pause() if paused else self.task_manager.resume()
            )
            self.tts_view.ai_stop_requested.connect(self.task_manager.cancel)
            if hasattr(self.tts_view, "qa_action_requested"):
                self.tts_view.qa_action_requested.connect(self._handle_ai_qa_action)
            if hasattr(self.tts_view, "translation_quality_mode_changed"):
                self.tts_view.translation_quality_mode_changed.connect(self._on_translation_quality_mode_changed)
            if hasattr(self.tts_view, "ai_card"):
                saved_qm = str(self.config.get("translation_quality_mode", "high") or "high")
                self.tts_view.ai_card.set_quality_mode(saved_qm)
                self._refresh_ai_card_model_badge()
            if hasattr(self, "cmb_hdr_res") and hasattr(self.tts_view, "cmb_exp_res"):
                self.cmb_hdr_res.currentIndexChanged.connect(self._sync_hdr_export_to_tts)
                self.cmb_hdr_fps.currentIndexChanged.connect(self._sync_hdr_export_to_tts)

    def _sync_hdr_export_to_tts(self) -> None:
        try:
            res_code = self.cmb_hdr_res.currentData()
            fps_val = self.cmb_hdr_fps.currentData()
            if res_code is not None:
                idx = self.tts_view.cmb_exp_res.findData(res_code)
                if idx >= 0:
                    self.tts_view.cmb_exp_res.setCurrentIndex(idx)
                self.config.set("video_resolution", str(res_code), save=False)
            if fps_val is not None:
                idx = self.tts_view.cmb_exp_fps.findData(fps_val)
                if idx >= 0:
                    self.tts_view.cmb_exp_fps.setCurrentIndex(idx)
                self.config.set("video_fps", "source" if int(fps_val) == 0 else str(fps_val), save=True)
        except Exception:
            pass

    @staticmethod
    def _infer_ai_step(text: str) -> str:
        low = (text or "").lower()
        if any(k in low for k in ("render", "xuất", "ghép", "ffmpeg", "export", "mp4")):
            return "render"
        if any(k in low for k in ("lồng tiếng", "tts", "giọng", "voice", "âm thanh")):
            return "tts"
        if any(k in low for k in ("dịch", "translate", "gemini", "ngữ cảnh")):
            return "translate"
        return "stt"

    def _on_task_started(self, name: str) -> None:
        self._current_task_name = name
        self.lbl_task_status.setText(f"Đang chạy: {name}...")
        self.progress_bar.setValue(0)
        self.btn_pause.setEnabled(True)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        if hasattr(self, "lbl_ai_status_pill"):
            self.lbl_ai_status_pill.setText("⟳ Đang xử lý")
            self.lbl_ai_status_pill.setStyleSheet(
                "color: #FB7185; font-size: 11.5px; font-weight: 700; padding: 2px 8px; "
                "background-color: rgba(225, 29, 72, 0.16); border: 1px solid rgba(225, 29, 72, 0.45); border-radius: 10px;"
            )
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.start_pipeline(total_cues=len(self.current_segments))
            self.tts_view.ai_card.update_live_progress(
                step_key=self._infer_ai_step(name),
                percent=3.0,
                done_items=0,
                total_items=len(self.current_segments),
                detail=f"Đang chạy: {name}",
            )
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(True)

    def _on_task_progress(self, cur: int, total: int, msg: str) -> None:
        pct = int(round((cur / total) * 100)) if total > 0 else 0
        self.progress_bar.setValue(max(0, min(100, pct)))
        self.lbl_task_status.setText(msg)
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.update_live_progress(
                step_key=self._infer_ai_step(f"{self._current_task_name} {msg}"),
                percent=float(pct),
                done_items=cur if total > 0 else 0,
                total_items=total if total > 0 else len(self.current_segments),
                detail=msg,
            )

    def _on_task_finished(self, _res: object) -> None:
        self.progress_bar.setValue(100)
        self.lbl_task_status.setText("Hoàn tất tác vụ.")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        if hasattr(self, "lbl_ai_status_pill"):
            self.lbl_ai_status_pill.setText("● Sẵn sàng")
            self.lbl_ai_status_pill.setStyleSheet(
                "color: #10B981; font-size: 11.5px; font-weight: 600; padding: 2px 8px; "
                "background-color: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.28); border-radius: 10px;"
            )
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.finish_pipeline(ok=True, detail=f"Hoàn tất: {self._current_task_name or 'Xử lý AI'}")
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(False)

    def _on_task_failed(self, err: str) -> None:
        name = self._current_task_name or "Tác vụ nền"
        self.lbl_task_status.setText("Tác vụ gặp lỗi.")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        if hasattr(self, "lbl_ai_status_pill"):
            self.lbl_ai_status_pill.setText("● Lỗi tác vụ")
            self.lbl_ai_status_pill.setStyleSheet(
                "color: #F87171; font-size: 11.5px; font-weight: 700; padding: 2px 8px; "
                "background-color: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.45); border-radius: 10px;"
            )
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.finish_pipeline(ok=False, detail=err.splitlines()[0] if err else "Gặp lỗi.")
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(False)
        try:
            logs_p = Path("logs")
            logs_p.mkdir(parents=True, exist_ok=True)
            with (logs_p / "background_worker.log").open("a", encoding="utf-8") as fh:
                import datetime as _dt
                fh.write(f"[{_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] TASK={name}\n{err}\n{'-'*60}\n")
        except Exception:
            pass

        err_low = err.lower()
        if ("vocabulary" in err_low) or ("không thể nạp từ vựng" in err_low) or ("thiếu tệp:" in err_low):
            from core.model_validator import ModelValidationReport
            from ui.dialogs.model_error_dialog import ModelErrorDialog

            first_line = err.splitlines()[0].strip() if err else "Model AI bị thiếu tệp từ vựng hoặc cấu hình."
            rep = ModelValidationReport(
                valid=False,
                model_name=name,
                model_dir=str(self.model_hub.models_root / "stt_whisper"),
                missing_files=["vocabulary.txt / vocabulary.json", "config.json", "tokenizer.json"],
                reason=first_line,
                suggested_fix="Nhấn 'Tự động sửa lỗi' để tải bổ sung đúng tệp còn thiếu từ nguồn chính thức.",
            )
            dlg = ModelErrorDialog(rep, operation=name, parent=self)
            dlg.exec()
            return

        if ("403" in err_low) or ("permission_denied" in err_low) or ("permission denied" in err_low) or ("api_key_invalid" in err_low) or ("service_disabled" in err_low):
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Lỗi quyền truy cập Google Gemini (HTTP 403)")
            box.setText(
                f"Tác vụ '{name}' đã tạm dừng an toàn và bảo toàn toàn bộ câu đã dịch / checkpoint.\n\n"
                f"Chi tiết: {err.splitlines()[0]}"
            )
            btn_cfg = box.addButton("Mở Cài đặt Google AI & Sửa lỗi", QMessageBox.ButtonRole.AcceptRole)
            btn_off = box.addButton("Chuyển sang Dịch Offline", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Đóng", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == btn_cfg:
                self.switch_page(7)
                if hasattr(self.settings_view, "google_ai_panel"):
                    self.settings_view.google_ai_panel.run_auto_diagnostic_async()
            elif box.clickedButton() == btn_off:
                self.switch_page(1)
                idx_off = self.translate_view.cmb_translate_mode.findData("offline")
                if idx_off >= 0:
                    self.translate_view.cmb_translate_mode.setCurrentIndex(idx_off)
            return

        QMessageBox.critical(self, "Lỗi tác vụ nền", err.splitlines()[0])

    def _on_task_cancelled(self, name: str) -> None:
        self.lbl_task_status.setText(f"Đã hủy: {name}.")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(False)

    def _on_pause_changed(self, paused: bool) -> None:
        if self.task_manager.is_busy:
            self.btn_pause.setEnabled(not paused)
            self.btn_resume.setEnabled(paused)
            if paused:
                self.lbl_task_status.setText("Đang tạm dừng...")

    def _home_delete_project(self, project_id: int) -> None:
        self.db.delete_project(project_id)
        self.home_view.set_projects(self.db.list_projects())
        self.projects_view.set_projects(self.db.list_projects())

    def _home_delete_projects(self, project_ids: list[int]) -> None:
        for pid in project_ids:
            self.db.delete_project(pid)
        refreshed = self.db.list_projects()
        self.home_view.set_projects(refreshed)
        self.projects_view.set_projects(refreshed)

    def _home_rename_project(self, project_id: int, new_name: str) -> None:
        self.db.rename_project(project_id, new_name)
        self.home_view.set_projects(self.db.list_projects())
        self.projects_view.set_projects(self.db.list_projects())

    def _home_duplicate_project(self, project_id: int) -> None:
        src = next((p for p in self.db.list_projects() if p.id == project_id), None)
        if src is None:
            return
        dup = self.db.create_project(
            Project(
                name=f"{src.name} (Bản sao)",
                source_path=src.source_path,
                source_format=src.source_format,
                ass_header=src.ass_header,
            )
        )
        if dup.id is not None:
            segs = self.db.list_segments(project_id)
            if segs:
                self.db.replace_segments(dup.id, segs)
        self.home_view.set_projects(self.db.list_projects())
        self.projects_view.set_projects(self.db.list_projects())

    def _home_relink_project(self, project_id: int, new_path: str) -> None:
        self.db.update_project_source_path(project_id, new_path)
        self.home_view.set_projects(self.db.list_projects())

    def _home_drop_video(self, video_path: str) -> None:
        self.switch_page(2)
        if hasattr(self.tts_view, "load_video_file"):
            try:
                self.tts_view.load_video_file(Path(video_path))
            except Exception:
                pass

    def _on_sidebar_resized(self, pos: int, _idx: int) -> None:
        if not self._sidebar.is_collapsed() and 200 <= pos <= 300:
            self.config.set("sidebar_width", pos, save=True)

    def _on_sidebar_collapse_toggled(self, collapsed: bool) -> None:
        w = 64 if collapsed else max(200, min(300, int(self.config.get("sidebar_width", 240))))
        self._main_splitter.setSizes([w, max(600, self.width() - w)])

    def _toggle_sidebar_width(self) -> None:
        self._sidebar.toggle_collapsed()

    def _handle_sidebar_action(self, item_id: str) -> None:
        """Điều hướng tập trung từ Menu Registry của HVSubSidebar sang đúng module thực tế."""
        if item_id == "home":
            if hasattr(self, "home_view"):
                self.home_view.set_projects(self.db.list_projects())
                self.home_view.refresh_system_status()
            self.switch_page(8)
        elif item_id == "download_video":
            self.switch_page(9)
        elif item_id == "vt_clone":
            self.switch_page(12)
        elif item_id == "vt_stt":
            self.switch_page(13)
        elif item_id == "vt_tts":
            self.switch_page(14)
        elif item_id in ("ai_dubbing", "vt_voices", "vt_sep", "vt_export"):
            self.switch_page(2)
            tab_map = {"vt_voices": 0, "vt_sep": 3}
            if item_id in tab_map and hasattr(self.tts_view, "right_tabs"):
                self.tts_view.right_tabs.setCurrentIndex(tab_map[item_id])
            elif item_id == "vt_export":
                self.tts_view._open_export_dialog()
        elif item_id in ("review_ai", "cut_editor", "cut_speed", "cut_extract_audio", "auto_queue"):
            self.switch_page(3)
        elif item_id == "tiktok_threads":
            self.switch_page(3)
            if hasattr(self.review_view, "aspect_combo"):
                idx = self.review_view.aspect_combo.findData("9:16")
                if idx >= 0:
                    self.review_view.aspect_combo.setCurrentIndex(idx)
        elif item_id == "cut_filter":
            self.switch_page(3)
            self.review_view.toggle_panel("filter")
        elif item_id == "cut_text":
            self.switch_page(3)
            self.review_view.toggle_panel("text")
        elif item_id == "cut_chesub":
            self.switch_page(3)
            self.review_view.toggle_panel("coverSub")
        elif item_id == "cut_watermark":
            self.switch_page(3)
            self.review_view._edit_watermark_text()
        elif item_id == "cut_thumb":
            self.switch_page(3)
            self.review_view._trigger_thumbnail()
        elif item_id == "cut_video":
            self.switch_page(10)
        elif item_id == "cut_short_seo":
            self.switch_page(11)
        elif item_id == "cut_merge_batch":
            self.switch_page(7)
        elif item_id == "translate_srt":
            self.switch_page(1)
        elif item_id == "extract_sub":
            self.switch_page(0)
            self.open_video_extract_srt_dialog()
        elif item_id == "resource_manager":
            self.switch_page(5)
        elif item_id == "provider_connections":
            self.switch_page(4)
        elif item_id == "general_settings":
            self.switch_page(6)
        elif item_id == "disk_cleanup":
            DiskCleanupDialog(self.config, parent=self).exec()
        elif item_id == "support_contact":
            SupportDialog(self.config, parent=self).exec()
        elif item_id == "account":
            dlg = AccountLicenseDialog(self.license_mgr, parent=self)
            dlg.status_changed.connect(lambda: self._sidebar.update_license_card(self.license_mgr.get_current_status()))
            dlg.exec()
            self._sidebar.update_license_card(self.license_mgr.get_current_status())

    def _apply_workspace_preset(self, preset_id: str) -> None:
        st = self.workspace_mgr.reset_default() if preset_id == "reset" else self.workspace_mgr.apply_preset(preset_id)
        if st.sidebar_collapsed != self._sidebar.is_collapsed():
            self._sidebar.toggle_collapsed()
        page_map = {"basic": 8, "editor": 3, "translate": 1, "dubbing": 2}
        if preset_id in page_map:
            self.switch_page(page_map[preset_id])
        self.notify_center.push(
            level="info",
            code="D98-LAYOUT",
            title="Đã chuyển bố cục làm việc",
            message=f"Đang sử dụng bố cục: {WORKSPACE_PRESETS.get(st.preset_id, ('Mặc định',))[0]}.",
        )

    def _on_pipeline_stage_update(self, job_token: str, stage_idx: int, status: str, percent: int, detail: str) -> None:
        """Nhận cập nhật thời gian thực của từng công đoạn trong 7 bước; tự động chặn kết quả của phiên video cũ."""
        if job_token != self._active_project_token:
            return
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.set_stage_status(stage_idx, status, percent, detail)

    def _open_pro_export_dialog(self) -> None:
        vid_p = getattr(self.tts_view, "_video_path", None) if hasattr(self, "tts_view") else None
        dub_p = getattr(self.tts_view, "_merged_output", None) if hasattr(self, "tts_view") else None
        if dub_p is not None and Path(dub_p).suffix.lower() not in (".wav", ".mp3", ".m4a", ".aac", ".ogg"):
            dub_p = None
        vid_dur_ms = int(getattr(self.tts_view, "_video_duration_ms", 0) or 0) if hasattr(self, "tts_view") else 0
        out_dir_raw = str(self.config.get("final_video_dir", "") or "").strip()
        out_dir = Path(out_dir_raw) if out_dir_raw else (self.config.root_dir / "exports")

        # Tạo bản ASS mới nhất từ đúng dữ liệu Preview/Timeline (S2/S1 styles + text layers), KHÔNG dùng cache cũ (§12)
        live_sub_path: Path | None = None
        if self.current_segments and hasattr(self, "tts_view"):
            try:
                from core.hardsub_ass import HardSubStyle, generate_ass_file

                tmp_ass = out_dir / f"_live_render_{(Path(vid_p).stem if vid_p else 'dm')}.ass"
                tmp_ass.parent.mkdir(parents=True, exist_ok=True)
                canvas = self.tts_view.video_player.video_canvas
                s2_st = dict(getattr(canvas, "_subtitle_style", {}) or {})
                vw = int(getattr(canvas, "_video_w", 1080) or 1080)
                vh = int(getattr(canvas, "_video_h", 1920) or 1920)
                hs = HardSubStyle(
                    font_name=str(s2_st.get("font_family") or "Arial"),
                    font_size=int(s2_st.get("font_size") or 48),
                    bold=bool(s2_st.get("bold", True)),
                    text_color=str(s2_st.get("text_color") or s2_st.get("color") or "#FFFFFF"),
                    outline_color=str(s2_st.get("outline_color") or "#000000"),
                    outline_width=float(s2_st.get("outline_width") or 3.0),
                )
                generate_ass_file(self.current_segments, tmp_ass, video_width=vw, video_height=vh, style=hs, mode="vi")
                if tmp_ass.is_file():
                    live_sub_path = tmp_ass
            except Exception:
                live_sub_path = None

        dlg = ExportVideoDialog(
            input_video=vid_p if (vid_p and Path(vid_p).is_file()) else None,
            subtitle_path=live_sub_path,
            dub_audio_path=dub_p if (dub_p and Path(dub_p).is_file()) else None,
            default_out_dir=out_dir,
            segments=list(self.current_segments),
            video_duration_ms=vid_dur_ms,
            parent=self,
        )
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            dlg.render_progress_changed.connect(
                lambda pct, msg: self.tts_view.ai_card.set_stage_status(6, "running", pct, msg)
            )
            dlg.render_finished.connect(
                lambda rep: self.tts_view.ai_card.finish_pipeline(
                    ok=bool(getattr(rep, "ok", False)),
                    detail=(f"Render hoàn tất: {Path(rep.output_path).name}" if getattr(rep, "ok", False) else str(getattr(rep, "error", "Render lỗi"))),
                )
            )
        dlg.exec()

    # ==================================================================
    # CHẾ ĐỘ MANUAL AI VIDEO EDITOR — 7 CHỨC NĂNG ĐỘC LẬP (§01–§15)
    # ==================================================================
    def _manual_workspace_dir(self) -> Path:
        from core.project_isolation import ProjectWorkspace, new_job_id

        pid = int(self.current_project.id) if (self.current_project and self.current_project.id is not None) else 0
        if not self._active_project_token:
            self._active_project_token = new_job_id()
        vid = getattr(self.tts_view, "_video_path", None)
        ws = ProjectWorkspace.create(self.config.resolve_path("export_dir"), pid, vid, job_id=self._active_project_token)
        return ws.audio_dir

    def _commit_manual_segments_to_editor(
        self,
        new_segments: list[Segment],
        *,
        undo_label: str,
        stage_idx: int,
        report: ManualRunReport | None = None,
        status_note: str = "",
        rebuild_merged_audio: bool = False,
    ) -> None:
        """Trả kết quả trực tiếp về Editor chính, Timeline & Preview — bảo toàn playhead, zoom, KHÔNG khóa, KHÔNG chạy bước tiếp theo (§06)."""
        self.manual_undo_mgr.push_snapshot(undo_label, list(self.current_segments))
        prev_pos_ms = 0
        prev_zoom = None
        try:
            prev_pos_ms = int(self.tts_view.video_player.current_position_ms())
            prev_zoom = float(self.tts_view.video_player.tracks_widget.canvas.controller.zoom_factor)
        except Exception:
            pass

        self.current_segments = list(new_segments)
        for s in self.current_segments:
            try:
                if s.id is not None:
                    self.db.update_segment(s)
            except Exception:
                pass

        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)

        # Phục hồi nguyên vẹn vị trí playhead & mức zoom Timeline (§06.5 & §06.6)
        try:
            if prev_zoom is not None:
                self.tts_view.video_player.tracks_widget.canvas.controller.zoom_factor = prev_zoom
                self.tts_view.video_player.tracks_widget.canvas.sync_size()
            if prev_pos_ms > 0:
                self.tts_view.video_player.seek_ms(prev_pos_ms)
        except Exception:
            pass

        # Nếu là lồng tiếng thủ công -> ghép đường audio A1 để nghe thử ngay trên Preview (KHÔNG tự Render video!)
        if rebuild_merged_audio:
            clips = [
                (s.start_ms, Path(s.tts_audio_path), s.index)
                for s in self.current_segments
                if s.tts_audio_path and Path(s.tts_audio_path).is_file()
            ]
            if clips:
                try:
                    vid_p = getattr(self.tts_view, "_video_path", None)
                    vid_dur = self.audio_engine.get_duration_ms(Path(vid_p)) if (vid_p and Path(vid_p).is_file()) else 0
                    merged_wav = self._manual_workspace_dir() / "manual_a1_preview.wav"
                    out_m = self.audio_engine.merge_segments_to_timeline(
                        clips,
                        merged_wav,
                        total_duration_ms=(vid_dur if vid_dur > 0 else None),
                    )
                    if out_m is not None and out_m.is_file():
                        self.tts_view.set_merged_output(out_m)
                except Exception:
                    pass

        if hasattr(self.tts_view, "ai_card"):
            st_code = "done" if (report is None or report.state == "completed") else ("done_warning" if report.state == "partial" else "failed")
            note = status_note or (report.summary_text if report is not None else undo_label)
            self.tts_view.ai_card.set_stage_status(stage_idx, st_code, 100 if st_code == "done" else 80, note)
            self.tts_view._sync_ai_card_video_header()
        self.lbl_task_status.setText(status_note or (report.summary_text if report is not None else undo_label))

    def _present_manual_dialog(self, dlg: QDialog) -> None:
        """Mở cửa sổ cấu hình AI thủ công dạng non-modal để KHÔNG khóa hay treo giao diện Editor chính (§07)."""
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        self._active_manual_dialogs.append(dlg)
        dlg.finished.connect(lambda _r, d=dlg: (self._active_manual_dialogs.remove(d) if d in self._active_manual_dialogs else None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_manual_extract_dialog(self) -> None:
        from ui.dialogs.manual_ai_dialogs import ManualExtractSubtitleDialog

        vid = getattr(self.tts_view, "_video_path", None)
        vid_dur = int(getattr(self.tts_view, "_video_duration_ms", 0) or 0)
        trim_rng = self.tts_view.video_player.trim_range_ms() if hasattr(self.tts_view, "video_player") else (0, vid_dur)
        dlg = ManualExtractSubtitleDialog(
            controller=self.manual_ai_controller,
            video_path=vid,
            output_dir=self._manual_workspace_dir(),
            video_duration_ms=vid_dur,
            trim_range_ms=trim_rng,
            config_manager=self.config,
            on_result_committed=lambda segs, rep: self._commit_manual_segments_to_editor(
                segs,
                undo_label="Tách phụ đề thủ công (S1)",
                stage_idx=1,
                report=rep,
            ),
            parent=self,
        )
        self._present_manual_dialog(dlg)

    def open_manual_translate_dialog(self, override_indices: list[int] | None = None) -> None:
        from ui.dialogs.manual_ai_dialogs import ManualTranslateSubtitleDialog

        if not self.current_segments:
            QMessageBox.information(
                self,
                "Chưa có phụ đề S1",
                "Chưa có phụ đề gốc trên track S1.\nHãy nhấn 'Tách phụ đề' hoặc nhập tệp SRT trước khi dịch.",
            )
            return
        sel = list(override_indices) if override_indices is not None else self.tts_view.selected_cue_indices()
        dlg = ManualTranslateSubtitleDialog(
            controller=self.manual_ai_controller,
            registry=self.registry,
            segments=list(self.current_segments),
            selected_indices=sel,
            config_manager=self.config,
            on_result_committed=lambda segs, rep: self._commit_manual_segments_to_editor(
                segs,
                undo_label="Dịch phụ đề thủ công (S2)",
                stage_idx=2,
                report=rep,
            ),
            parent=self,
        )
        self._present_manual_dialog(dlg)

    def open_manual_review_dialog(self) -> None:
        from ui.dialogs.manual_ai_dialogs import ManualReviewTranslationDialog

        if not self.current_segments:
            QMessageBox.information(self, "Chưa có phụ đề", "Vui lòng tách hoặc nhập phụ đề trước khi kiểm duyệt.")
            return
        dlg = ManualReviewTranslationDialog(
            controller=self.manual_ai_controller,
            registry=self.registry,
            segments=list(self.current_segments),
            selected_indices=self.tts_view.selected_cue_indices(),
            on_segments_updated=lambda segs, msg: self._commit_manual_segments_to_editor(
                segs,
                undo_label="Kiểm duyệt bản dịch",
                stage_idx=3,
                status_note=msg,
            ),
            parent=self,
        )
        self._present_manual_dialog(dlg)

    def open_manual_dubbing_dialog(self, override_indices: list[int] | None = None) -> None:
        from ui.dialogs.manual_ai_dialogs import ManualDubbingDialog

        if not self.current_segments:
            QMessageBox.information(
                self,
                "Chưa có lời thoại",
                "Chưa có phụ đề để tạo giọng đọc.\nHãy tách/nhập phụ đề hoặc dịch trước khi mở Lồng tiếng thủ công.",
            )
            return
        sel = list(override_indices) if override_indices is not None else self.tts_view.selected_cue_indices()
        vid_dur = int(getattr(self.tts_view, "_video_duration_ms", 0) or 0)
        dlg = ManualDubbingDialog(
            controller=self.manual_ai_controller,
            registry=self.registry,
            segments=list(self.current_segments),
            voice_map=dict(self.current_voice_map),
            output_dir=self._manual_workspace_dir(),
            video_duration_ms=vid_dur,
            selected_indices=sel,
            config_manager=self.config,
            on_preview_audio=self.play_audio_file,
            on_result_committed=lambda segs, rep: self._commit_manual_segments_to_editor(
                segs,
                undo_label="Lồng tiếng thủ công (A1)",
                stage_idx=4,
                report=rep,
                rebuild_merged_audio=True,
            ),
            parent=self,
        )
        self._present_manual_dialog(dlg)

    def open_manual_error_fix_dialog(self) -> None:
        from ui.dialogs.manual_ai_dialogs import ManualErrorFixDialog

        if not self.current_segments:
            QMessageBox.information(self, "Chưa có dữ liệu", "Chưa có câu thoại nào để kiểm tra lỗi.")
            return
        vid_dur = int(getattr(self.tts_view, "_video_duration_ms", 0) or 0)

        def _retry_selected(idxs: list[int], kind: str) -> None:
            if kind == "translate":
                self.open_manual_translate_dialog(override_indices=idxs)
            else:
                self.open_manual_dubbing_dialog(override_indices=idxs)

        dlg = ManualErrorFixDialog(
            controller=self.manual_ai_controller,
            segments=list(self.current_segments),
            video_duration_ms=vid_dur,
            on_retry_indices=_retry_selected,
            parent=self,
        )
        dlg.goto_cue_requested.connect(lambda _idx, ms: self.tts_view.video_player.seek_ms(ms))
        self._present_manual_dialog(dlg)

    def manual_undo(self) -> bool:
        res = self.manual_undo_mgr.undo(self.current_segments)
        if res is None:
            return False
        lbl, prev_segs = res
        self.current_segments = prev_segs
        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)
        self.lbl_task_status.setText(f"Đã hoàn tác: {lbl}")
        return True

    def manual_redo(self) -> bool:
        res = self.manual_undo_mgr.redo(self.current_segments)
        if res is None:
            return False
        lbl, nxt_segs = res
        self.current_segments = nxt_segs
        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)
        self.lbl_task_status.setText(f"Đã làm lại: {lbl}")
        return True

    def _open_notifications_popup(self) -> None:
        items = self.notify_center.list_all()
        self.notify_center.mark_all_read()
        if not items:
            QMessageBox.information(self, "Trung tâm thông báo", "Chưa có thông báo mới. Hệ thống đang hoạt động ổn định.")
            return
        lines = [f"[{x.timestamp}] ({x.code}) {x.title}: {x.message}" for x in items[:12]]
        QMessageBox.information(self, "Trung tâm thông báo — Demo98 VietSub", "\n\n".join(lines))

    def _send_downloaded_video_to_dubbing(self, video_path: str) -> None:
        self.switch_page(2)
        if hasattr(self.tts_view, "load_video_path") and Path(video_path).is_file():
            try:
                self.tts_view.load_video_path(Path(video_path))
            except Exception:
                pass

    def _open_merged_video_in_editor(self, path: Path) -> None:
        self.switch_page(3)
        if hasattr(self.review_view, "video_player") and path.exists():
            try:
                self.review_view.video_player.load_video(str(path))
            except Exception:
                pass

    def navigate_to_route(self, route_id: str) -> bool:
        """Điều hướng theo ID route thật (không bấm giả lập, không tạo tab trùng, tương thích Lazy View)."""
        route_indices: dict[str, int] = {
            "home": 8,
            "translate": 1,
            "dubbing": 2,
            "review_ai": 3,
            "connections": 4,
            "models": 5,
            "settings": 6,
            "video_merge": 7,
        }
        idx = route_indices.get(route_id)
        if idx is None or idx < 0 or idx >= self.stack.count():
            return False
        self.switch_page(idx)
        return True

    def complete_dubbing_handoff(self, session: DubbingHandoffSession) -> tuple[bool, str]:
        """Bàn giao phiên lồng tiếng vào 'Review phim AI' & chuyển tab 1 lần duy nhất cho mỗi cặp (session_id, batch_id)."""
        self.handoff_coordinator.set_active_session(str(self._active_project_token))
        should_switch, reason = self.handoff_coordinator.should_navigate(session)
        if reason in ("cancelled", "stale_session", "total_failure_no_data"):
            return False, reason
        if session.is_partial_retry:
            self.review_view.update_dubbing_session_inplace(session)
            return False, reason
        if should_switch:
            # Tạm dừng bộ phát video/audio của Lồng tiếng AI TRƯỚC khi mở cùng file HEVC/WAV sang Review Phim AI
            # (tránh xung đột 3 QMediaPlayer giải mã song song gây treo cứng giao diện trên Windows!)
            if hasattr(self.tts_view, "pause_all_media"):
                self.tts_view.pause_all_media()
            # Chia sẻ cache waveform đã trích xuất để ReviewView không phải đọc lại hàng chục file WAV trên UI Thread
            try:
                src_cache = getattr(self.tts_view.video_player.tracks_widget, "_waveform_cache", None)
                dst_cache = getattr(self.review_view.video_player.tracks_widget, "_waveform_cache", None)
                if isinstance(src_cache, dict) and isinstance(dst_cache, dict) and src_cache:
                    dst_cache.update(src_cache)
            except Exception:
                pass
            self.review_view.load_dubbing_session(session)
            if hasattr(self.tts_view, "ai_card"):
                self.tts_view.ai_card.set_reopen_review_visible(True)
            self.navigate_to_route(HandoffCoordinator.TARGET_ROUTE_ID)
            return True, "handoff_ok"
        return False, reason

    def switch_page(self, index: int) -> None:
        prev_idx = self.stack.currentIndex()
        if prev_idx != index:
            # Tạm dừng trình phát của trang rời đi để tránh tranh chấp bộ giải mã HEVC/WASAPI
            prev_w = self.stack.currentWidget()
            rv_loaded = self._lazy_views.get("review_view")
            if prev_w is self.tts_view and hasattr(self.tts_view, "pause_all_media"):
                self.tts_view.pause_all_media()
            elif rv_loaded is not None and prev_w is rv_loaded and hasattr(rv_loaded, "pause_all_media"):
                rv_loaded.pause_all_media()
        self._ensure_page_loaded(index)
        self.stack.setCurrentIndex(index)
        tok = get_theme_manager().tokens()
        page_to_sidebar = {
            0: ("extract_sub", "Dự án"),
            1: ("translate_srt", "Dịch SRT đa ngôn ngữ"),
            2: ("ai_dubbing", "Lồng tiếng AI"),
            3: ("review_ai", "Review Phim AI"),
            4: ("provider_connections", "Kết nối nhà cung cấp"),
            5: ("resource_manager", "Quản lý tài nguyên"),
            6: ("general_settings", "Cài đặt chung"),
            7: ("cut_merge_batch", "Ghép video"),
            8: ("home", "Trang chủ"),
            9: ("download_video", "Tải Video"),
        }
        brand = get_branding()
        sb_id, label = page_to_sidebar.get(index, ("review_ai", brand.app_name))
        self._sidebar.set_active_item(sb_id)
        self.lbl_header_mode.setText(f"<b style='font-size:14px; color:{tok.text_primary};'>{brand.app_name} · {label}</b>")

        # Chuyển trang tức thì (không dùng QGraphicsOpacityEffect gây software-render stall >100ms khi chuyển tab)
        try:
            from core.perf_profiler import get_perf_profiler

            get_perf_profiler().set_runtime_state(active_module=f"Tab:{label}")
        except Exception:
            pass

    def _select_theme(self, theme_id: str) -> None:
        self.config.set("theme", theme_id)
        self.apply_theme(theme_id)

    def apply_appearance(self, appearance: ThemeAppearanceConfig) -> None:
        tm = get_theme_manager()
        tm.set_appearance(appearance)
        tok = tm.tokens()
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_app_palette(tok))
            app.setStyleSheet(get_stylesheet(tok.id, appearance))
        if hasattr(self, "_bg_root"):
            self._bg_root.apply_theme_state(tok, appearance)
        vmv = self._lazy_views.get("video_merge_view")
        if vmv is not None:
            vmv.apply_appearance_settings()

    def _sync_theme_controls_only(self, theme: str) -> None:
        tm = get_theme_manager()
        tok = tm.tokens()
        ap = tm.appearance()
        if hasattr(self, "_bg_root"):
            self._bg_root.apply_theme_state(tok, ap)
        for tid, act in self._theme_actions.items():
            act.setChecked(tid == tok.id)
        sv = self._lazy_views.get("settings_view")
        if sv is not None:
            sv._syncing_ui = True
            idx = sv.theme_combo.findData(tok.id)
            if idx >= 0:
                sv.theme_combo.setCurrentIndex(idx)
            sv._syncing_ui = False
        self.btn_toggle_theme.set_3d_icon("palette", (tok.grad_start, tok.grad_end))
        self.btn_hdr_gemini_web.set_3d_icon("gemini", (tok.grad_start, tok.grad_end))
        if hasattr(self, "_sidebar"):
            self._sidebar.apply_theme_refresh()

    def apply_theme(self, theme: str) -> None:
        tm = get_theme_manager()
        tok = tm.set_theme(theme)
        ap = tm.appearance()
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_app_palette(tok))
            app.setStyleSheet(get_stylesheet(tok.id, ap))
        if hasattr(self, "_bg_root"):
            self._bg_root.apply_theme_state(tok, ap)
        for tid, act in self._theme_actions.items():
            act.setChecked(tid == tok.id)
        sv = self._lazy_views.get("settings_view")
        if sv is not None:
            sv._syncing_ui = True
            idx = sv.theme_combo.findData(tok.id)
            if idx >= 0:
                sv.theme_combo.setCurrentIndex(idx)
            sv._syncing_ui = False
        self.btn_toggle_theme.set_3d_icon("palette", (tok.grad_start, tok.grad_end))
        self.btn_hdr_gemini_web.set_3d_icon("gemini", (tok.grad_start, tok.grad_end))
        if hasattr(self, "_sidebar"):
            self._sidebar.apply_theme_refresh()
        rv = self._lazy_views.get("review_view")
        if rv is not None:
            rv.video_player.tracks_widget.canvas.update()
        if hasattr(self.tts_view, "video_player"):
            self.tts_view.video_player.tracks_widget.canvas.update()
        self.switch_page(self.stack.currentIndex())

    def _open_exports_root(self) -> None:
        import os

        raw_final = str(self.config.get("final_video_dir", "") or "").strip()
        exp = Path(raw_final) if raw_final else self.config.resolve_path("export_dir")
        exp.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(exp))  # type: ignore[attr-defined]

    def _toggle_theme(self) -> None:
        order = ["dark", "black_orange", "light"]
        cur = get_theme_manager().current_theme_id()
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "black_orange"
        self._select_theme(nxt)

    def _apply_runtime_settings(self) -> None:
        self.gpu_manager.set_compute_mode(str(self.config.get("compute_mode", "gpu")))
        self.audio_engine.ffmpeg_path = str(self.config.get("ffmpeg_path", "ffmpeg"))

    # --- Projects ---
    def _refresh_projects(self) -> None:
        projects = self.db.list_projects()
        self.projects_view.set_projects(projects)
        if self.current_project is None and projects:
            if projects[0].id is not None:
                self.open_project(projects[0].id, switch_to_translate=False)

    def import_subtitle_file(self, path: Path) -> None:
        try:
            doc = load_subtitle(path)
        except Exception as exc:
            QMessageBox.warning(self, "Không thể nhập tệp", str(exc))
            return

        project = self.db.create_project(
            Project(
                name=path.stem,
                source_path=str(path),
                source_format=doc.format,
                ass_header=doc.ass_header,
            )
        )
        assert project.id is not None
        self.db.replace_segments(project.id, doc.segments)
        self._refresh_projects()
        self.open_project(project.id, switch_to_translate=True)

    def open_video_extract_srt_dialog(self) -> None:
        dlg = VideoExtractSRTDialog(self.video_extractor, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        video_path = dlg.selected_video
        out_srt = self.config.resolve_path("export_dir") / "extracted_srt" / f"{video_path.stem}.srt"

        if dlg.use_embedded:
            stream_idx = dlg.selected_stream_index

            def _job(control, progress):
                control.check_point()
                return self.video_extractor.extract_embedded_srt(video_path, stream_idx, out_srt, on_progress=progress)

            task_title = f"Tách phụ đề nhúng từ {video_path.name}"
        else:
            model_ref = dlg.selected_model_ref
            lang = dlg.selected_language

            def _job(control, progress):
                return self.video_extractor.transcribe_to_srt(
                    media_path=video_path,
                    output_srt=out_srt,
                    model_ref=model_ref,
                    language=lang,
                    control=control,
                    on_progress=progress,
                )

            task_title = f"Tách SRT bằng Whisper từ {video_path.name}"

        def _done(srt_path: Path):
            self.import_subtitle_file(srt_path)
            QMessageBox.information(
                self,
                "Tách SRT thành công",
                f"Đã tách phụ đề SRT tại:\n{srt_path}\n\nDự án đã được mở sẵn trong mục Dịch.",
            )

        try:
            self.task_manager.submit(task_title, _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def open_project(self, project_id: int, switch_to_translate: bool = True) -> None:
        projects = [p for p in self.db.list_projects() if p.id == project_id]
        if not projects:
            return
        self.current_project = projects[0]
        self.current_segments = self.db.list_segments(project_id)
        self.current_voice_map = self.db.list_character_voices(project_id)
        self.lbl_active_project.setText(
            f"Dự án: <b>{self.current_project.name}</b> ({len(self.current_segments)} dòng)"
        )
        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def _handoff_stt_to_translate(self, segs: list) -> None:
        if segs:
            self.current_segments = list(segs)
            self.translate_view.set_segments(self.current_segments)
        self.switch_page(1)

    def _handoff_text_to_tts_studio(self, text: str) -> None:
        if text:
            self.tts_studio_view.set_text_content(text)
        self.switch_page(14)

    def _handoff_stt_to_dubbing(self, segs: list) -> None:
        if segs:
            self.current_segments = list(segs)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
        self.switch_page(2)

    def open_web_studio(self) -> None:
        """Khởi động máy chủ cục bộ Demo98 Web Studio (dùng chung backend Python hiện tại) và mở trên trình duyệt."""
        import webbrowser

        from core.web_studio_server import StudioBackendContext, WebStudioServer

        try:
            if self._web_studio_server is None:
                ctx = StudioBackendContext(
                    config=self.config,
                    db=self.db,
                    secrets=self.secrets,
                    gpu_manager=self.gpu_manager,
                    registry=self.registry,
                    model_hub=self.model_hub,
                    audio_engine=self.audio_engine,
                    video_extractor=self.video_extractor,
                    translate_pipeline=self.translate_pipeline,
                    cache=self.cache,
                )
                self._web_studio_server = WebStudioServer(ctx, preferred_port=17898)
            url = self._web_studio_server.start()
            webbrowser.open(url)
            self.lbl_task_status.setText(f"Đã mở Demo98 Web Studio tại {url}")
        except Exception as exc:
            QMessageBox.warning(self, "Không thể mở Web Studio", str(exc))
        self.review_view.set_default_movie_title(self.current_project.name)
        self._load_text_layers_for_project(project_id)
        if switch_to_translate:
            self.switch_page(1)

    def delete_project(self, project_id: int) -> None:
        self.db.delete_project(project_id)
        if self.current_project and self.current_project.id == project_id:
            self.current_project = None
            self.current_segments = []
            self.current_voice_map = {}
            self.lbl_active_project.setText("Dự án: Chưa mở")
            self.translate_view.set_segments([])
            self.tts_view.set_data([], {})
        self._refresh_projects()

    def export_current_subtitle(self, out_path: Path) -> None:
        if not self.current_project:
            QMessageBox.information(self, "Chưa mở dự án", "Vui lòng mở hoặc nhập một dự án trước.")
            return
        doc = SubtitleDocument(
            format=self.current_project.source_format,
            source_path=self.current_project.source_path,
            segments=self.current_segments,
            ass_header=self.current_project.ass_header,
        )
        export_subtitle(doc, out_path, use_translated=True)
        QMessageBox.information(self, "Đã xuất phụ đề", f"Đã lưu bản dịch tại:\n{out_path}")

    # --- Translate ---
    def open_glossary_dialog(self) -> None:
        if not self.current_project or self.current_project.id is None:
            QMessageBox.information(self, "Chưa mở dự án", "Vui lòng nhập hoặc mở dự án trước.")
            return
        pid = self.current_project.id
        dlg = GlossaryPronounDialog(self.db.list_glossary(pid), self.db.list_pronouns(pid), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.db.replace_glossary(pid, dlg.get_glossary())
            self.db.replace_pronouns(pid, dlg.get_pronouns())

    def on_translation_edited(self, row: int, new_text: str) -> None:
        if 0 <= row < len(self.current_segments):
            seg = self.current_segments[row]
            seg.translated_text = new_text
            self.db.update_segment(seg)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def start_translate_all(self, provider_id: str, model_id: str) -> None:
        self._run_translation(provider_id, model_id, indices=None)

    def start_translate_selected(self, provider_id: str, model_id: str, rows: list[int]) -> None:
        self._run_translation(provider_id, model_id, indices=rows)

    def _run_translation(self, provider_id: str, model_id: str, indices: list[int] | None) -> None:
        if not self.current_project or self.current_project.id is None or not self.current_segments:
            vid = getattr(self.tts_view, "_video_path", None)
            if vid and Path(vid).is_file():
                self.start_auto_dub_pipeline(Path(vid))
                return
            QMessageBox.information(
                self,
                "Chưa có dữ liệu đầu vào",
                "Chưa chọn video và chưa có phụ đề. Vui lòng chọn tệp video hoặc nhập tệp SRT trước.",
            )
            return
        try:
            provider = self.registry.get_translate_provider(provider_id)
        except ProviderNotImplementedError as exc:
            QMessageBox.information(self, "Chưa triển khai", str(exc))
            return
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhà cung cấp", str(exc))
            return

        pid = self.current_project.id
        glossary = self.db.list_glossary(pid)
        pronouns = self.db.list_pronouns(pid)
        pipeline = TranslatePipeline(
            batch_size=int(self.config.get("translate_batch_size", 15)),
            context_window=int(self.config.get("translate_context_window", 3)),
            max_retries=int(self.config.get("translate_max_retries", 2)),
        )

        vid_id = self.tts_view.current_video_id()

        def _on_seg_translated(seg: Segment) -> None:
            try:
                self.tts_view.tracks_bridge.on_segment_translated(vid_id, seg, auto_save=True)
            except Exception:
                pass

        def _save_batch(saved_segs: list[Segment]) -> None:
            for s in saved_segs:
                self.db.update_segment(s)

        def _job(control, progress):
            return pipeline.translate_segments(
                provider=provider,
                segments=self.current_segments,
                glossary=glossary,
                pronouns=pronouns,
                model=model_id,
                indices=indices,
                skip_completed=(indices is None),
                control=control,
                on_progress=progress,
                on_batch_saved=_save_batch,
                on_segment_translated=_on_seg_translated,
            )

        def _done(_segs):
            for s in self.current_segments:
                self.db.update_segment(s)
            self.translate_view.set_segments(self.current_segments)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            self.translate_view.set_connection_badge("ready", "Đã hoàn tất dịch thuật.")

        def _failed(err_msg: str):
            # Lọc bỏ stacktrace kỹ thuật khi hiển thị cho người dùng
            clean_msg = err_msg.split("\nTraceback (most recent call last):")[0].strip()
            # Cập nhật lại bảng để giữ nguyên tất cả các dòng đã dịch thành công ở các lô trước
            self.translate_view.set_segments(self.current_segments)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            low = clean_msg.lower()
            if "403" in low or "permission denied" in low:
                self.translate_view.set_connection_badge("permission_denied", clean_msg)
                QMessageBox.warning(
                    self,
                    "Tạm dừng dịch — Không có quyền sử dụng model (HTTP 403)",
                    f"{clean_msg}\n\n"
                    "✔ Toàn bộ các dòng đã dịch trước đó đã được tự động lưu.\n"
                    "Sau khi chọn lại model/Project hợp lệ trên Google AI Studio, bấm 'Dịch toàn bộ' để tiếp tục từ dòng chưa dịch.",
                )
            elif "401" in low or "hết hạn" in low or "chưa đăng nhập" in low:
                self.translate_view.set_connection_badge("logged_out", clean_msg)
                QMessageBox.warning(
                    self,
                    "Tạm dừng dịch — Cần đăng nhập lại Google (HTTP 401)",
                    f"{clean_msg}\n\n"
                    "✔ Các dòng đã dịch thành công đã được giữ nguyên. Bấm 'Gemini Web' để đăng nhập lại rồi tiếp tục dịch.",
                )
            elif "429" in low or "giới hạn" in low or "quota" in low:
                self.translate_view.set_connection_badge("rate_limited", clean_msg)
                QMessageBox.warning(self, "Tạm dừng dịch — Đạt giới hạn yêu cầu (HTTP 429)", clean_msg)
            else:
                self.translate_view.set_connection_badge("bridge_offline", clean_msg)
                QMessageBox.warning(self, "Tác vụ dịch bị gián đoạn", f"{clean_msg}\n\n✔ Các dòng đã dịch thành công đã được lưu lại.")

        try:
            self.task_manager.submit("Dịch phụ đề", _job, on_finished=_done, on_failed=_failed)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- TTS ---
    def open_voice_by_id_dialog(self) -> None:
        if not self.current_project or self.current_project.id is None:
            QMessageBox.information(self, "Chưa mở dự án", "Vui lòng nhập hoặc mở dự án trước.")
            return
        speaker_ids = [s.speaker_id for s in self.current_segments]
        dlg = VoiceByIdDialog(
            speaker_ids=speaker_ids,
            voice_map=self.current_voice_map,
            registry=self.registry,
            on_play_audio=self.play_audio_file,
            on_record_consent=self.db.record_clone_consent,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.current_voice_map = dlg.get_voice_map()
            if dlg.is_any_clone_confirmed():
                self.clone_consent_confirmed = True
            for cfg in self.current_voice_map.values():
                self.db.save_character_voice(self.current_project.id, cfg)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def on_speaker_edited(self, row: int, speaker_id: str) -> None:
        if 0 <= row < len(self.current_segments):
            seg = self.current_segments[row]
            seg.speaker_id = speaker_id
            self.db.update_segment(seg)
            self.translate_view.set_segments(self.current_segments)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def preview_tts_row(self, row: int) -> None:
        if not (0 <= row < len(self.current_segments)):
            return
        seg = self.current_segments[row]
        if seg.tts_audio_path and Path(seg.tts_audio_path).exists():
            self.play_audio_file(Path(seg.tts_audio_path))
            return

        vcfg = self.current_voice_map.get(seg.speaker_id) or CharacterVoiceConfig(
            speaker_id=seg.speaker_id, display_name=seg.speaker_id
        )
        try:
            provider = self.registry.get_tts_provider(vcfg.provider_id)
            text = (seg.translated_text or seg.source_text).strip() or "Xin chào"
            opts = SynthesisOptions(
                speed=vcfg.speed,
                pitch=vcfg.pitch,
                compute_mode=str(self.config.get("compute_mode", "gpu")),
            )
            audio_bytes, ext = provider.synthesize(text, vcfg.voice_id, opts)
            tmp_path = Path(tempfile.gettempdir()) / f"hvsub_line_{seg.index}{ext}"
            tmp_path.write_bytes(audio_bytes)
            self.play_audio_file(tmp_path)
        except Exception as exc:
            QMessageBox.warning(self, "Không thể nghe thử", str(exc))

    def _default_dub_voice(self) -> CharacterVoiceConfig:
        """Chọn duy nhất giọng Ngọc Huyền V1 (Local V1 / Piper ONNX) làm giọng mặc định."""
        for pid_cand in ("local_v1", "piper"):
            try:
                prov = self.registry.get_tts_provider(pid_cand)
                vs = prov.list_voices()
                if vs:
                    chosen = next(
                        (v for v in vs if "ngochuyen1-ngoc_huyen" in v.id.lower()),
                        next((v for v in vs if "ngoc_huyen" in v.id.lower() or "ngoc-huyen" in v.id.lower()), vs[0]),
                    )
                    return CharacterVoiceConfig(
                        speaker_id="NV1",
                        display_name=chosen.name,
                        provider_id=pid_cand,
                        voice_id=chosen.id,
                    )
            except Exception:
                continue
        return CharacterVoiceConfig(
            speaker_id="NV1",
            display_name="Edge-TTS HoaiMy",
            provider_id="edge_tts",
            voice_id="vi-VN-HoaiMyNeural",
        )

    def start_tts_batch(self) -> None:
        if not self.current_project or not self.current_segments:
            vid = getattr(self.tts_view, "_video_path", None)
            if vid and Path(vid).is_file():
                self.start_auto_dub_pipeline(Path(vid))
                return
            QMessageBox.information(
                self,
                "Chưa có dữ liệu đầu vào",
                "Chưa chọn video và chưa có phụ đề. Vui lòng chọn tệp video hoặc nhập tệp SRT trước.",
            )
            return

        export_root = self.config.resolve_path("export_dir") / self.current_project.name
        lines_dir = export_root / "lines"
        merged_path = export_root / f"{self.current_project.name}_dubbed.wav"
        default_voice = self._default_dub_voice()

        pipeline = TTSPipeline(
            cache=self.cache,
            audio_engine=self.audio_engine,
            speed_min=float(self.config.get("tts_speed_min", 0.85)),
            speed_max=float(self.config.get("tts_speed_max", 1.35)),
        )
        compute_mode = str(self.config.get("compute_mode", "gpu"))

        def _job(control, progress):
            return pipeline.synthesize_batch(
                provider_resolver=self.registry.get_tts_provider,
                segments=self.current_segments,
                voice_map=self.current_voice_map,
                default_voice=default_voice,
                output_dir=lines_dir,
                merged_output_path=merged_path,
                compute_mode=compute_mode,
                clone_consent_confirmed=self.clone_consent_confirmed,
                control=control,
                on_progress=progress,
            )

        def _done(result):
            _segs, out_merged = result
            for s in self.current_segments:
                self.db.update_segment(s)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            self.tts_view.set_merged_output(out_merged)

        try:
            self.task_manager.submit("Tạo giọng lồng tiếng hàng loạt", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- LỒNG TIẾNG AI STUDIO ---
    def import_subtitle_for_dubbing(self, path: Path) -> None:
        self.import_subtitle_file(path)
        self.switch_page(2)

    def sync_translate_to_dubbing(self) -> None:
        if not self.current_segments:
            QMessageBox.information(self, "Chưa có bản dịch", "Chưa có dữ liệu từ module Dịch thuật. Hãy mở dự án hoặc nhập SRT trước.")
            return
        self.tts_view.set_data(self.current_segments, self.current_voice_map)
        self.lbl_task_status.setText(f"Đã đồng bộ {len(self.current_segments)} câu thoại sang Lồng tiếng AI.")

    def on_dub_segment_text_edited(self, row: int, text: str) -> None:
        if 0 <= row < len(self.current_segments):
            seg = self.current_segments[row]
            seg.translated_text = text
            seg.dubbing_text = text
            seg.manual_edited = True
            seg.translate_status = "manual"
            seg.review_status = "manual"
            self.db.update_segment(seg)
            self.translate_view.set_segments(self.current_segments)

    def _refresh_ai_card_model_badge(self) -> None:
        if not hasattr(self, "tts_view") or not hasattr(self.tts_view, "ai_card"):
            return
        from core.openai_translation_engine import TRANSLATION_QUALITY_MODES

        qm = str(self.config.get("translation_quality_mode", "high") or "high")
        mode_lbl = TRANSLATION_QUALITY_MODES.get(qm, TRANSLATION_QUALITY_MODES["high"])["label"]
        tr_pid, tr_mid = self.translate_view.current_provider_and_model() if hasattr(self, "translate_view") else ("openai", "")
        if tr_pid == "openai" or not tr_mid:
            model_disp = tr_mid or str(self.config.get("openai_translation_model", "gpt-4.1") or "gpt-4.1")
            prov_disp = "OpenAI API"
        else:
            model_disp = tr_mid
            prov_disp = tr_pid
        self.tts_view.ai_card.set_active_model_label(f"{prov_disp}: {model_disp} · {mode_lbl}")

    def _on_translation_quality_mode_changed(self, mode: str) -> None:
        clean = mode if mode in ("fast", "high", "deep") else "high"
        self.config.set("translation_quality_mode", clean, save=True)
        self._refresh_ai_card_model_badge()

    def _handle_ai_qa_action(self, action: str) -> None:
        """Thực thi trực tiếp các nút kiểm định chất lượng AI (§13): Quét lại, Dịch bù, Biên tập, Kiểm tra xưng hô/sai nghĩa, Căn chỉnh thời lượng."""
        if action == "rescan_speech":
            vid = getattr(self.tts_view, "_video_path", None)
            if not vid or not Path(vid).is_file():
                QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước khi quét lại lời thoại.")
                return
            self.current_segments = []
            self.start_auto_dub_pipeline(Path(vid))
            return

        if not self.current_segments:
            QMessageBox.information(self, "Chưa có phụ đề", "Chưa có câu thoại nào để kiểm định hoặc hiệu đính.")
            return

        if action == "check_pronouns":
            self.open_glossary_dialog()
            self.tts_view.run_full_cue_audit()
            return

        tr_pid, tr_mid = self.translate_view.current_provider_and_model()
        if not tr_pid:
            tr_pid = str(self.config.get("default_translate_provider", "openai") or "openai")
        if tr_pid == "openai" and not tr_mid:
            tr_mid = str(self.config.get("openai_translation_model", "gpt-4.1") or "gpt-4.1")

        if action == "fill_missing_trans":
            from core.openai_translation_engine import contains_chinese_chars

            missing = [
                i for i, s in enumerate(self.current_segments)
                if not (s.translated_text or "").strip() or contains_chinese_chars(s.translated_text)
            ]
            if not missing:
                QMessageBox.information(self, "Đủ bản dịch", "Không có câu nào bị thiếu bản dịch hoặc còn sót tiếng Trung.")
                self.tts_view.run_full_cue_audit()
                return
            self._run_translation(tr_pid, tr_mid, indices=missing)
            return

        if action in ("polish_natural", "check_meaning"):
            try:
                prov = self.registry.get_translate_provider(tr_pid)
            except Exception as exc:
                QMessageBox.warning(self, "Chưa cấu hình AI", str(exc))
                return
            if not bool(getattr(prov, "SUPPORTS_STRUCTURED_OUTPUTS", False)):
                self._run_translation(tr_pid, tr_mid, indices=None)
                return
            from core.openai_translation_engine import (
                OpenAICinematicTranslationEngine,
                OpenAIRoleModelConfig,
                ProjectContextMemory,
            )

            rm = OpenAIRoleModelConfig.from_config(self.config)
            if tr_mid:
                rm.translation_model = tr_mid
                rm.review_model = tr_mid
            pid = int(self.current_project.id) if (self.current_project and self.current_project.id is not None) else 0
            glossary = self.db.list_glossary(pid) if pid > 0 else []
            pronouns = self.db.list_pronouns(pid) if pid > 0 else []
            mem = ProjectContextMemory()
            mem.merge_user_overrides(glossary, pronouns)
            eng = OpenAICinematicTranslationEngine(
                prov,
                role_models=rm,
                quality_mode=str(self.config.get("translation_quality_mode", "high") or "high"),
            )

            def _job(_ctrl, progress):
                from core.openai_translation_engine import MultiPassReport

                rep = MultiPassReport(quality_mode=eng.quality_mode, model_used=rm.review_model, review_model=rm.review_model, memory=mem)
                progress(15, 100, "Đang phân tích ngữ cảnh & hồ sơ nhân vật...")
                eng.run_pass1_context(self.current_segments, mem, model_id=rm.context_model, report=rep)
                progress(55, 100, "Đang kiểm duyệt độc lập & biên tập lời thoại tự nhiên...")
                revised = eng.run_pass4_independent_review(
                    self.current_segments,
                    mem,
                    review_model_id=rm.review_model,
                    target_lang="vi",
                    report=rep,
                    only_suspect=False,
                )
                if pid > 0:
                    self.db.update_segments_batch(self.current_segments)
                progress(100, 100, f"Hoàn tất kiểm duyệt — đã cải thiện {len(revised)} câu.")
                return revised

            def _done(revised: list[str]):
                self.translate_view.set_segments(self.current_segments)
                self.tts_view.set_data(self.current_segments, self.current_voice_map)
                self.tts_view.run_full_cue_audit()
                QMessageBox.information(
                    self,
                    "Hoàn tất kiểm duyệt AI",
                    f"Đã đối chiếu nguyên bản và cải thiện {len(revised)} câu thoại (bảo toàn 100% câu sửa thủ công).",
                )

            try:
                self.task_manager.submit("Kiểm duyệt & Biên tập bản dịch AI", _job, on_finished=_done)
            except RuntimeError as exc:
                QMessageBox.warning(self, "Đang bận", str(exc))
            return

        if action == "align_timing":
            tol_ms = int(self.config.get("sync_tolerance_ms", 120) or 120)
            drift_rows = [
                i for i, s in enumerate(self.current_segments)
                if "SYNC_DRIFT" in (getattr(s, "quality_flags", []) or [])
                or (s.tts_duration_ms > 0 and s.target_duration_ms > 0 and s.tts_duration_ms > s.target_duration_ms + tol_ms)
            ]
            if not drift_rows:
                QMessageBox.information(self, "Đồng bộ tốt", f"Tất cả các câu giọng đọc đang nằm trong ngưỡng ±{tol_ms} ms.")
                return
            self._run_smart_dubbing(params=self.tts_view.current_audio_params(), target_indices=drift_rows, only_failed=False)

    def on_dub_voice_map_updated(self, voice_map: dict[str, CharacterVoiceConfig]) -> None:
        self.current_voice_map = dict(voice_map)
        if self.current_project and self.current_project.id is not None:
            for cfg in self.current_voice_map.values():
                self.db.save_character_voice(self.current_project.id, cfg)

    def on_dub_video_loaded(self, video_path: Path) -> None:
        """Cô lập tuyệt đối Project ID + Video ID + Source Fingerprint mỗi khi nạp video mới."""
        from core.project_isolation import compute_source_fingerprint, new_job_id

        self._active_project_token = new_job_id()
        fp = compute_source_fingerprint(video_path)
        fp_marker = f"::fp={fp}"

        # Tìm dự án đã tồn tại khớp ĐÚNG Source Fingerprint nội dung (không so theo tên file!)
        matched: Project | None = None
        for proj in self.db.list_projects():
            if fp_marker in (proj.source_path or ""):
                matched = proj
                break

        if matched is not None and matched.id is not None:
            self.current_project = matched
            self.current_segments = self.db.list_segments(matched.id)
            self.current_voice_map = self.db.list_character_voices(matched.id)
        else:
            # Video mới hoàn toàn (hoặc trùng tên file nhưng khác nội dung) -> tạo Project mới tinh!
            new_proj = self.db.create_project(
                Project(
                    name=f"{video_path.stem}_{fp[:6]}",
                    source_path=f"{video_path}{fp_marker}",
                    source_format="srt",
                    ass_header="",
                )
            )
            self.current_project = new_proj
            self.current_segments = []
            self.current_voice_map = {}
            self.projects_view.set_projects(self.db.list_projects())

        self.lbl_active_project.setText(
            f"Dự án: <b>{self.current_project.name}</b> ({len(self.current_segments)} dòng)"
        )
        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def _handoff_stt_to_translate(self, segs: list) -> None:
        if segs:
            self.current_segments = list(segs)
            self.translate_view.set_segments(self.current_segments)
        self.switch_page(1)

    def _handoff_text_to_tts_studio(self, text: str) -> None:
        if text:
            self.tts_studio_view.set_text_content(text)
        self.switch_page(14)

    def _handoff_stt_to_dubbing(self, segs: list) -> None:
        if segs:
            self.current_segments = list(segs)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
        self.switch_page(2)

    def open_web_studio(self) -> None:
        """Khởi động máy chủ cục bộ Demo98 Web Studio (dùng chung backend Python hiện tại) và mở trên trình duyệt."""
        import webbrowser

        from core.web_studio_server import StudioBackendContext, WebStudioServer

        try:
            if self._web_studio_server is None:
                ctx = StudioBackendContext(
                    config=self.config,
                    db=self.db,
                    secrets=self.secrets,
                    gpu_manager=self.gpu_manager,
                    registry=self.registry,
                    model_hub=self.model_hub,
                    audio_engine=self.audio_engine,
                    video_extractor=self.video_extractor,
                    translate_pipeline=self.translate_pipeline,
                    cache=self.cache,
                )
                self._web_studio_server = WebStudioServer(ctx, preferred_port=17898)
            url = self._web_studio_server.start()
            webbrowser.open(url)
            self.lbl_task_status.setText(f"Đã mở Demo98 Web Studio tại {url}")
        except Exception as exc:
            QMessageBox.warning(self, "Không thể mở Web Studio", str(exc))

    def _on_pipeline_stage_data(self, job_token: str, stage_code: str, segs: list) -> None:
        """Đồng bộ dữ liệu thực tế sau mỗi công đoạn (Tách Sub -> Dịch -> Lồng tiếng) lên UI & Timeline."""
        if self._active_project_token != job_token:
            return  # Người dùng đã chuyển sang video khác -> tuyệt đối không ghi đè!
        self.current_segments = list(segs)
        if self.current_project is not None:
            self.lbl_active_project.setText(
                f"Dự án: <b>{self.current_project.name}</b> ({len(self.current_segments)} dòng)"
            )
        # Ở bước 'dubbing', từng câu đã được stream trực tiếp lên Timeline qua _on_line_saved và sắp vào _done() ngay ->
        # bỏ qua dựng lại toàn bộ QTableWidget/Timeline thừa để tránh nghẽn UI Thread ngay trước khi bàn giao sang Review!
        if stage_code == "dubbing":
            return
        self.translate_view.set_segments(self.current_segments)
        self.tts_view.set_data(self.current_segments, self.current_voice_map)

    def start_auto_dub_pipeline(self, video_path: Path | None = None, *, render_video: bool = False) -> None:
        """Quy trình AI 3 bước (Tách phụ đề -> Dịch -> Lồng tiếng) trả thẳng kết quả về Preview chính.
        KHÔNG bắt buộc tạo/lưu dự án, KHÔNG yêu cầu SRT trước, và KHÔNG tự chạy Render sau TTS."""
        from core.auto_pipeline import AutoPipelineJob, AutoPipelineOrchestrator
        from core.project_isolation import ProjectWorkspace, new_job_id

        vid = Path(video_path) if (video_path and Path(video_path).is_file()) else None
        if vid is None and getattr(self.tts_view, "_video_path", None):
            cand = Path(self.tts_view._video_path)
            if cand.is_file():
                vid = cand

        has_subs = bool(self.current_segments)
        if vid is None and not has_subs:
            QMessageBox.information(
                self,
                "Chưa có dữ liệu đầu vào",
                "Chưa chọn video và chưa có phụ đề.\nVui lòng chọn tệp video (MP4/MKV/MOV) hoặc nhập tệp SRT trước khi bắt đầu.",
            )
            return

        pid = int(self.current_project.id) if (self.current_project is not None and self.current_project.id is not None) else 0
        job_token = self._active_project_token or new_job_id()
        self._active_project_token = job_token
        ws = ProjectWorkspace.create(self.config.resolve_path("export_dir"), pid, vid, job_id=job_token)

        tr_pid, tr_mid = self.translate_view.current_provider_and_model()
        q_mode = (
            self.tts_view.ai_card.current_quality_mode()
            if (hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"))
            else str(self.config.get("translation_quality_mode", "high") or "high")
        )
        if tr_pid == "openai" and not tr_mid:
            tr_mid = str(self.config.get("openai_translation_model", "gpt-4.1") or "gpt-4.1")

        # Chế độ Chuyên sâu hiển thị dự kiến số lượt gọi API & chi phí trước khi chạy (§10)
        if q_mode == "deep" and tr_pid == "openai":
            from core.openai_translation_engine import estimate_translation_cost

            est = estimate_translation_cost(
                num_segments=max(20, len(self.current_segments)),
                quality_mode="deep",
                model_id=tr_mid or "gpt-4.1",
                use_vision=True,
            )
            ans = QMessageBox.question(
                self,
                "Xác nhận chế độ dịch Chuyên sâu (OpenAI API)",
                f"{est['summary_vi']}\n\n"
                "Bao gồm: Ngữ cảnh + Bộ nhớ nhân vật + Dịch chuẩn ID + Biên tập tự nhiên + Kiểm duyệt độc lập + Phân tích khung hình Vision + Tối ưu lời đọc TTS.\n"
                "Bạn có muốn tiếp tục chạy không?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        self._refresh_ai_card_model_badge()
        job = AutoPipelineJob(
            project_id=pid,
            job_id=job_token,
            video_path=vid,
            workspace=ws,
            segments=list(self.current_segments),
            voice_map=dict(self.current_voice_map),
            audio_params=self.tts_view.current_audio_params(),
            mix_config=self.tts_view.current_mix_config(),
            compute_mode=str(self.config.get("compute_mode", "gpu")),
            asr_model_ref=str(self.config.get("asr_model", "base") or "base"),
            source_language="auto",
            translate_provider_id=tr_pid,
            translate_model_id=tr_mid,
            translation_quality_mode=q_mode,
            enable_vision_context=(q_mode == "deep"),
            sync_tolerance_ms=int(self.config.get("sync_tolerance_ms", 120) or 120),
            render_video=bool(render_video and vid is not None),
            hardsub_enabled=True,
            clone_consent_confirmed=self.clone_consent_confirmed,
        )

        orchestrator = AutoPipelineOrchestrator(
            audio_engine=self.audio_engine,
            video_extractor=self.video_extractor,
            translate_pipeline=self.translate_pipeline,
            provider_registry=self.registry,
            cache=self.cache,
            db=self.db,
            glossary_fn=self.db.list_glossary,
            pronouns_fn=self.db.list_pronouns,
            speed_min=float(self.config.get("tts_speed_min", 0.95)),
            speed_max=float(self.config.get("tts_speed_max", 1.15)),
        )

        thumb_cached = ""
        dur_txt = ""
        # Không chạy FFmpeg tạo thumbnail đồng bộ trên UI Thread (gây đơ cửa sổ khi bấm Chạy xử lý AI!)
        _thumb_box: dict[str, str] = {"thumb": "", "dur": ""}

        # Hiển thị tiến độ trực tiếp trên thẻ Xử lý AI nổi bên phải Preview (không mở dialog che vùng làm việc)
        self._active_pipeline_dialog = None
        dlg = None
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "show_right_ai_panel"):
            self.tts_view.show_right_ai_panel()
        if hasattr(self, "tts_view") and hasattr(self.tts_view, "ai_card"):
            self.tts_view.ai_card.start_pipeline(total_cues=len(self.current_segments))

        vid_id = self.tts_view.current_video_id()
        default_voice = self._default_dub_voice()

        def _on_line_saved(seg: Segment) -> None:
            try:
                vcfg = job.voice_map.get(seg.speaker_id, default_voice)
                self.tts_view.tracks_bridge.on_segment_synthesized(
                    vid_id,
                    seg,
                    voice_id=vcfg.voice_id,
                    provider_id=vcfg.provider_id,
                    auto_save=False,
                )
            except Exception:
                pass

        def _on_stage_update(idx: int, st: str, pct: int, msg: str) -> None:
            self._pipeline_stage_update_signal.emit(job_token, int(idx), str(st), int(pct), str(msg))
            if dlg is not None:
                dlg.stage_signal.emit(idx, st, pct, msg)

        def _job(control, progress):
            if vid is not None and vid.is_file() and hasattr(self, "home_view"):
                try:
                    _t, _m = self.home_view.thumb_service.get_or_create_video_thumbnail(vid)
                    if _t is not None and _t.is_file():
                        _thumb_box["thumb"] = str(_t)
                    if _m.duration_sec > 0:
                        from core.home_dashboard_service import format_duration_hms

                        _thumb_box["dur"] = format_duration_hms(_m.duration_sec)
                except Exception:
                    pass
            report = orchestrator.run_auto_pipeline(
                job,
                control=control,
                on_progress=progress,
                on_stage_update=_on_stage_update,
                on_stage_data=lambda code, segs: self._pipeline_stage_data_signal.emit(job_token, code, segs),
                on_line_saved=_on_line_saved,
            )
            return job, report

        def _done(res):
            done_job, report = res
            if self._active_project_token != job_token:
                return  # Người dùng đã chuyển sang video khác -> không ghi đè!
            self.current_segments = list(done_job.segments)
            self.current_voice_map = dict(done_job.voice_map)
            self.translate_view.set_segments(self.current_segments)
            if done_job.output_video_path is not None and Path(done_job.output_video_path).is_file():
                out_v = Path(done_job.output_video_path)
                self.tts_view.dub_syncer.set_baked_video_mode(True)
                self.tts_view.video_player.load_video(out_v)
                self.tts_view.video_player.audio_output.setMuted(False)
                self.tts_view.video_player.audio_output.setVolume(0.90)
                self.tts_view.set_merged_output(out_v)
            elif done_job.dubbed_audio_path is not None:
                self.tts_view.dub_syncer.set_baked_video_mode(False)
                self.tts_view.set_merged_output(done_job.dubbed_audio_path)
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            # Tự mở Preview & Timeline sau khi AI hoàn tất (không tự phát bất ngờ)
            if self.tts_view._video_path and self.tts_view._video_path.is_file():
                self.tts_view._switch_center_mode(1)
            # Kiểm định thực tế từng câu & xác nhận Preview đã nạp audio trước khi báo Sẵn sàng
            summary, prev_ok, prev_msg = self.tts_view.run_full_cue_audit()
            if hasattr(self.tts_view, "ai_card"):
                if done_job.render_video and done_job.output_video_path:
                    self.tts_view.ai_card.finish_pipeline(ok=True, detail=f"Hoàn tất Render: {done_job.output_video_path.name}")
                else:
                    self.tts_view.ai_card.mark_ready_for_editing(
                        total_cues=len(done_job.segments),
                        audit_summary=summary,
                        preview_ready=prev_ok,
                        preview_msg=prev_msg,
                    )
            if dlg is not None:
                out_desc = done_job.output_video_path or done_job.dubbed_audio_path
                dlg.finished_signal.emit(f"{summary.status_line}. {out_desc or ''}")

            # ƯU TIÊN SỐ 1: Tự chuyển sang tab 'Review phim AI' ngay khi kết thúc toàn bộ lượt lồng tiếng (1 lần / session+batch)
            all_cues = self.tts_view.tracks_bridge.store.get_cues(self.tts_view._current_video_id)
            handoff_session = DubbingHandoffSession(
                session_id=str(job_token),
                batch_id=f"batch-{job_token}-{len(done_job.segments)}",
                video_path=Path(done_job.video_path) if done_job.video_path else self.tts_view._video_path,
                segments=list(done_job.segments),
                cues=list(all_cues),
                voice_map=dict(done_job.voice_map),
                dubbed_audio_path=Path(done_job.dubbed_audio_path) if done_job.dubbed_audio_path else None,
                output_video_path=Path(done_job.output_video_path) if done_job.output_video_path else None,
                audit_summary=summary,
                orig_vol_pct=int(self.tts_view.sl_bar_orig.value()),
                dub_vol_pct=int(self.tts_view.sl_bar_dub.value()),
                bgm_vol_pct=int(self.tts_view.sl_bar_bgm.value()),
                listen_mode=str(self.tts_view.cmb_listen_mode.currentData() or "combined"),
                text_layers=list(self.tts_view.text_studio_panel.layers()) if hasattr(self.tts_view, "text_studio_panel") else [],
                s2_default_style=dict(getattr(self.tts_view.video_player.video_canvas, "_subtitle_style", {})),
                s1_default_style=dict(getattr(self.tts_view.video_player.video_canvas, "_s1_subtitle_style", {})),
                is_partial_retry=False,
                cancelled=False,
            )
            switched, _reason = self.complete_dubbing_handoff(handoff_session)
            # Chỉ tua playhead trên Lồng tiếng AI nếu không chuyển sang Review Phim AI (tránh tranh chấp seek HEVC)
            if not switched:
                if summary.first_error_cue_index >= 0 and summary.first_error_cue_index < len(self.current_segments):
                    self.tts_view.video_player.seek_ms(max(0, int(self.current_segments[summary.first_error_cue_index].start_ms)))
                elif summary.first_voiced_cue_index >= 0 and summary.first_voiced_cue_index < len(self.current_segments):
                    self.tts_view.video_player.seek_ms(max(0, int(self.current_segments[summary.first_voiced_cue_index].start_ms)))

        def _failed(err: str):
            first_line = (err or "Lỗi không xác định").splitlines()[0]
            # Bảo toàn mọi câu đã dịch/đã tách trong job dù API dừng giữa chừng (§02/§09)
            if self._active_project_token == job_token and getattr(job, "segments", None):
                self.current_segments = list(job.segments)
                self.tts_view.set_data(self.current_segments, dict(job.voice_map))
            if hasattr(self.tts_view, "_sync_ai_card_video_header"):
                self.tts_view._sync_ai_card_video_header()

            # Đọc thông tin lỗi chi tiết đã phân loại từ OpenAI provider (nếu có)
            oai_err = None
            try:
                p_oai = self.registry.get_translate_provider("openai")
                oai_err = getattr(p_oai, "last_error", None)
            except Exception:
                oai_err = None

            low_err = (err or "").lower()
            is_quota = bool(
                (oai_err is not None and getattr(oai_err, "is_quota_exhausted", False))
                or any(k in low_err for k in ("no credits remaining", "insufficient_quota", "credit balance", "billing", "hết hạn mức", "không đủ hạn mức"))
            )
            is_api_err = is_quota or ("http 429" in low_err) or ("http 401" in low_err) or ("http 403" in low_err) or ("openai" in low_err)

            done_cnt = len(job.valid_translated_indices()) if getattr(job, "segments", None) else 0
            tot_cnt = len(job.segments) if getattr(job, "segments", None) else 0
            pend_cnt = max(0, tot_cnt - done_cnt)

            if hasattr(self.tts_view, "ai_card"):
                if is_api_err:
                    self.tts_view.ai_card.pause_for_api_error(
                        "Tạm dừng – OpenAI API không đủ hạn mức." if is_quota else first_line,
                        stage_code=(oai_err.stage if oai_err and oai_err.stage else "translate"),
                        is_quota=is_quota,
                        done_count=done_cnt,
                        total_count=tot_cnt,
                    )
                else:
                    self.tts_view.ai_card.finish_pipeline(ok=False, detail=first_line)
            if dlg is not None:
                dlg.failed_signal.emit("Tạm dừng – OpenAI API không đủ hạn mức." if is_quota else first_line)

            if is_api_err:
                from ui.dialogs.ai_api_error_dialog import AIAPIErrorDialog

                def _resume_unfinished() -> None:
                    try:
                        p_oai2 = self.registry.get_translate_provider("openai")
                        if hasattr(p_oai2, "reset_quota_circuit_breaker"):
                            p_oai2.reset_quota_circuit_breaker()
                    except Exception:
                        pass
                    if video_path and Path(video_path).is_file():
                        self.start_auto_dub_pipeline(Path(video_path))

                stage_map = {
                    "translate": "03 · Dịch",
                    "review_translation": "04 · Quét lại bản dịch chi tiết",
                    "dubbing": "05 · Lồng tiếng chuẩn",
                }
                st_code = oai_err.stage if (oai_err and oai_err.stage) else "translate"
                AIAPIErrorDialog.show_deduplicated(
                    self,
                    session_key=str(job_token),
                    provider_name=(oai_err.provider_name if oai_err else "OpenAI API"),
                    model_id=(oai_err.model_id if (oai_err and oai_err.model_id) else (job.translate_model_id or "gpt-4.1")),
                    error_code=(f"HTTP {oai_err.http_status} ({oai_err.error_code or oai_err.rate_kind})" if oai_err else "HTTP 429"),
                    rate_kind=(oai_err.rate_kind if oai_err else ("quota_exhausted" if is_quota else "api_error")),
                    stage_label=stage_map.get(st_code, st_code),
                    completed_count=done_cnt,
                    pending_count=pend_cnt,
                    summary_vi=(oai_err.user_summary_vi() if oai_err else first_line),
                    technical_detail=(json.dumps(oai_err.to_diagnostic_dict(), ensure_ascii=False, indent=2) if oai_err else err),
                    masked_key=(oai_err.masked_key if oai_err else ""),
                    timestamp=(oai_err.timestamp if oai_err else ""),
                    on_change_key=lambda: self.navigate_to_route("connections"),
                    on_change_provider=lambda: self.navigate_to_route("translate"),
                    on_resume=_resume_unfinished,
                )

        def _cancelled(_name: str):
            if hasattr(self.tts_view, "ai_card"):
                self.tts_view.ai_card.finish_pipeline(ok=False, detail="Tác vụ đã được người dùng hủy.")
            if dlg is not None:
                dlg.failed_signal.emit("Tác vụ đã được người dùng hủy.")

        try:
            self.task_manager.submit(
                "Quy trình AI (Tách phụ đề → Dịch → Lồng tiếng)",
                _job,
                on_finished=_done,
                on_failed=_failed,
                on_cancelled=_cancelled,
            )
        except RuntimeError as exc:
            if dlg is not None:
                dlg.close()
            QMessageBox.warning(self, "Đang bận", str(exc))

    def _run_smart_dubbing(self, params: DubAudioParams, target_indices: list[int] | None = None, only_failed: bool = False) -> None:
        # Chế độ Manual AI Editor (§01): KHÔNG tự gọi start_auto_dub_pipeline nối tiếp!
        vid = getattr(self.tts_view, "_video_path", None)
        has_vid = bool(vid and Path(vid).is_file())
        if not self.current_segments:
            QMessageBox.information(
                self,
                "Chưa có dữ liệu lời thoại",
                "Chưa có phụ đề để tạo giọng đọc.\nVui lòng dùng 'Tách phụ đề' và 'Dịch phụ đề' thủ công trước khi lồng tiếng.",
            )
            return

        from core.project_isolation import ProjectWorkspace, new_job_id

        pid = int(self.current_project.id or 0)
        job_id = new_job_id()
        captured_token = self._active_project_token
        ws = ProjectWorkspace.create(
            self.config.resolve_path("export_dir"),
            project_id=pid,
            video_path=self.tts_view._video_path,
            job_id=job_id,
        )
        lines_dir = ws.audio_dir
        merged_path = ws.audio_dir / f"{ws.video_id}_dubbed.wav"
        default_voice = self._default_dub_voice()
        compute_mode = str(self.config.get("compute_mode", "gpu"))

        engine = SmartDubbingEngine(
            cache=self.cache,
            audio_engine=self.audio_engine,
            speed_min=float(self.config.get("tts_speed_min", 0.95)),
            speed_max=float(self.config.get("tts_speed_max", 1.15)),
        )

        run_indices = target_indices
        if only_failed:
            run_indices = [
                i for i, s in enumerate(self.current_segments)
                if (s.duration_warning or "").startswith("LỖI") or not (s.tts_audio_path and Path(s.tts_audio_path).is_file())
            ]
            if not run_indices:
                QMessageBox.information(self, "Không có dòng lỗi", "Tất cả các câu thoại đã được tạo giọng thành công.")
                return

        vid_id = self.tts_view.current_video_id()

        def _on_line_saved(seg: Segment) -> None:
            try:
                self.db.update_segment(seg)
            except Exception:
                pass
            try:
                vcfg = self.current_voice_map.get(seg.speaker_id, default_voice)
                self.tts_view.tracks_bridge.on_segment_synthesized(
                    vid_id,
                    seg,
                    voice_id=vcfg.voice_id,
                    provider_id=vcfg.provider_id,
                    auto_save=True,
                )
            except Exception:
                pass

        def _job(control, progress):
            vid_dur_ms = self.audio_engine.get_duration_ms(Path(vid)) if has_vid and vid is not None else 0
            stats = engine.synthesize_batch_resilient(
                provider_resolver=self.registry.get_tts_provider,
                segments=self.current_segments,
                voice_map=self.current_voice_map,
                default_voice=default_voice,
                params=params,
                output_dir=lines_dir,
                indices=run_indices,
                video_duration_ms=vid_dur_ms,
                compute_mode=compute_mode,
                clone_consent_confirmed=self.clone_consent_confirmed,
                control=control,
                on_progress=progress,
                on_line_saved=_on_line_saved,
            )
            clips = [
                (s.start_ms, Path(s.tts_audio_path), s.index)
                for s in self.current_segments
                if s.tts_audio_path and Path(s.tts_audio_path).is_file()
            ]
            out_merged: Path | None = None
            if clips:
                out_merged = self.audio_engine.merge_segments_to_timeline(
                    clips,
                    merged_path,
                    total_duration_ms=(vid_dur_ms if vid_dur_ms > 0 else None),
                    control=control,
                    on_progress=progress,
                )
            return stats, out_merged

        def _done(result):
            stats, out_merged = result
            for s in self.current_segments:
                self.db.update_segment(s)
            if self._active_project_token != captured_token:
                return  # Tác vụ thuộc video cũ -> không ghi đè UI dự án mới!
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            if out_merged is not None:
                self.tts_view.set_merged_output(out_merged)
            if stats.failed > 0:
                QMessageBox.warning(
                    self,
                    "Hoàn tất có câu lỗi",
                    f"Đã tạo thành công {stats.completed}/{stats.total} câu, có {stats.failed} câu lỗi.\n"
                    "Bạn có thể bấm 'Chạy lại dòng lỗi' để thử lại các câu bị lỗi mà không mất câu đã xong.",
                )

        title = "Lồng tiếng AI toàn bộ" if target_indices is None and not only_failed else "Tạo giọng AI theo lựa chọn"
        try:
            self.task_manager.submit(title, _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def start_dub_selected(self, rows: list[int], params: DubAudioParams) -> None:
        self._run_smart_dubbing(params=params, target_indices=rows, only_failed=False)

    def start_dub_all(self, params: DubAudioParams) -> None:
        self._run_smart_dubbing(params=params, target_indices=None, only_failed=False)

    def start_dub_failed(self, params: DubAudioParams) -> None:
        self._run_smart_dubbing(params=params, target_indices=None, only_failed=True)

    def on_save_clone_voice(
        self,
        name: str,
        src_path: Path,
        trim_start: float,
        trim_end: float,
        denoise: bool,
        consent_confirmed: bool,
    ) -> None:
        if self.tts_view.voice_lib is None:
            return
        try:
            profile = self.tts_view.voice_lib.save_custom_voice(
                name=name,
                source_audio=src_path,
                audio_engine=self.audio_engine,
                trim_start_sec=trim_start,
                trim_end_sec=trim_end,
                denoise=denoise,
                owner_consent=consent_confirmed,
            )
            self.clone_consent_confirmed = True
            self.db.record_clone_consent(profile.voice_id, profile.sample_path)
            self.tts_view._refresh_voice_library()
            QMessageBox.information(self, "Đã lưu giọng Clone", f"Đã lưu mẫu giọng cá nhân '{profile.name}' vào thư viện.")
        except Exception as exc:
            QMessageBox.warning(self, "Không thể lưu giọng Clone", str(exc))

    def start_ai_audio_separation(self, video_path: Path, sep_opts: object) -> None:
        """Chạy DEMO98 AI AUDIO SEPARATOR (UVR MDX-Net / HTDemucs ONNX thật) trong Job Workspace độc lập."""
        from core.job_manager import JobManager
        from core.uvr_engine import Demo98AudioSeparator, SeparationOptions

        jm = JobManager()
        opts = sep_opts if isinstance(sep_opts, SeparationOptions) else SeparationOptions(mode="auto")
        job_ctx = jm.create_job(video_path, models_used={"uvr_mode": opts.mode}, always_fresh=True)
        ff = self.audio_engine._resolve_ffmpeg() or "ffmpeg"
        sep = Demo98AudioSeparator(models_root=self.model_hub.models_root, ffmpeg_path=str(ff))

        def _job(control, progress):
            job_ctx.set_stage("uvr_separation", "running", f"mode={opts.mode}")
            res = sep.separate(
                media_path=video_path,
                out_dir=job_ctx.separated_dir,
                options=opts,
                control=control,
                on_progress=progress,
            )
            job_ctx.set_stage("uvr_separation", "done", res.model_used)
            return res

        def _done(res):
            self.tts_view.set_separated_tracks(str(res.clean_vocals_wav), str(res.background_wav))
            if hasattr(self.tts_view, "ai_sep_panel"):
                self.tts_view.ai_sep_panel.set_separation_result(res)
            QMessageBox.information(
                self,
                "Tách âm thanh AI hoàn tất",
                f"Model: {res.model_used} ({res.device_used})\n"
                f"Thời lượng: {res.duration_sec:.1f}s\n"
                f"• Giọng đã làm sạch: {res.clean_vocals_wav}\n"
                f"• Nhạc nền & Hiệu ứng: {res.background_wav}",
            )

        try:
            self.task_manager.submit("DEMO98 AI Audio Separator (UVR)", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def start_separate_vocals(self, video_path: Path) -> None:
        from core.job_manager import JobManager

        job_ctx = JobManager().create_job(video_path, always_fresh=True)
        out_dir = job_ctx.separated_dir
        mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)

        def _job(control, progress):
            vocals_wav, bgm_wav, note = mixer.separate_vocals_and_bgm(
                video_path,
                out_dir,
                on_progress=progress,
                models_root=self.model_hub.models_root,
                control=control,
            )
            return vocals_wav, bgm_wav, note

        def _done(res):
            vocals_wav, bgm_wav, note = res
            self.tts_view.set_separated_tracks(str(vocals_wav), str(bgm_wav))
            QMessageBox.information(
                self,
                "Tách giọng gốc hoàn tất",
                f"{note}\n"
                f"• Nhạc nền (BGM): {bgm_wav}\n"
                f"• Giọng gốc (Vocals): {vocals_wav}",
            )

        try:
            self.task_manager.submit("Tách giọng gốc & giữ nhạc nền", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def start_dub_export(
        self,
        video_path: Path | None,
        mix_cfg: DubMixConfig,
        export_opts: DubExportOptions,
        out_path: Path,
    ) -> None:
        from core.project_isolation import ProjectWorkspace

        pid = int(self.current_project.id) if (self.current_project and self.current_project.id is not None) else 0
        ws = ProjectWorkspace.create(self.config.resolve_path("export_dir"), project_id=pid, video_path=video_path)
        proj_name = ws.video_id
        export_root = ws.render_dir
        merged_dub = self.tts_view._merged_output or (ws.audio_dir / f"{proj_name}_dubbed.wav")
        mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)
        exporter = DubExporter(audio_engine=self.audio_engine)

        def _job(_control, progress):
            progress(10, 100, "Đang chuẩn bị dữ liệu xuất lồng tiếng...")
            final_dub_wav = merged_dub
            if export_opts.export_format not in {"srt", "lines_folder"}:
                # Ưu tiên lấy đúng vị trí & danh sách Audio Clip từ Timeline Auto-Tracks (Preview & Export cùng nguồn)
                timeline_clips = self.tts_view.tracks_bridge.store.build_export_audio_clips(self.tts_view.current_video_id())
                if timeline_clips:
                    final_dub_wav = export_root / f"{proj_name}_dubbed.wav"
                    self.audio_engine.merge_segments_to_timeline(
                        timeline_clips,
                        final_dub_wav,
                        control=_control,
                        on_progress=progress,
                    )
                elif not final_dub_wav or not Path(final_dub_wav).is_file():
                    clips = [
                        (s.start_ms, Path(s.tts_audio_path), s.index)
                        for s in self.current_segments
                        if s.tts_audio_path and Path(s.tts_audio_path).is_file()
                    ]
                    if not clips:
                        raise RuntimeError("Chưa có âm thanh lồng tiếng nào được tạo. Hãy bấm 'Lồng tiếng toàn bộ' trước.")
                    final_dub_wav = export_root / f"{proj_name}_dubbed.wav"
                    self.audio_engine.merge_segments_to_timeline(
                        clips,
                        final_dub_wav,
                        control=_control,
                        on_progress=progress,
                    )

                progress(40, 100, "Đang phối âm (Original / BGM / Dub / Ducking / Limiter)...")
                mixed_wav = export_root / f"{proj_name}_mixed_final.wav"
                final_audio = mixer.mix_final_audio(
                    dub_wav=Path(final_dub_wav),
                    output_wav=mixed_wav,
                    mix=mix_cfg,
                    video_path=video_path,
                    normalize=export_opts.normalize_audio,
                )
            else:
                final_audio = Path(final_dub_wav) if final_dub_wav else export_root / "empty.wav"

            progress(75, 100, f"Đang xuất định dạng {export_opts.export_format}...")
            if export_opts.export_format == "mp4_with_sub" and self.current_segments:
                srt_path = export_root / f"{proj_name}_burn.srt"
                export_subtitle(
                    SubtitleDocument(source_path=str(srt_path), format="srt", segments=self.current_segments),
                    srt_path,
                )
                export_opts.subtitle_srt_path = str(srt_path)
            # Truyền toàn bộ T1 (Text) + S1/S2 (Phụ đề đã chỉnh kiểu/font/hiệu ứng) sang DubExporter để Render = Preview 100%!
            if export_opts.export_format in {"mp4", "mp4_dub", "mp4_with_sub"} and hasattr(self.tts_view.video_player.video_canvas, "build_export_text_layers"):
                want_s2 = export_opts.export_format == "mp4_with_sub" or bool(export_opts.hardsub_enabled)
                export_opts.text_layers = self.tts_view.video_player.video_canvas.build_export_text_layers(include_s2=want_s2)
                export_opts.text_renderer = self.tts_view.video_player.video_canvas.renderer
            res = exporter.export(
                mixed_wav=final_audio,
                output_path=out_path,
                options=export_opts,
                video_path=video_path,
                segments=self.current_segments,
            )
            progress(100, 100, "Xuất lồng tiếng hoàn tất.")
            return res

        def _done(res: Path):
            QMessageBox.information(self, "Xuất lồng tiếng thành công", f"Đã xuất tới:\n{res}")

        try:
            self.task_manager.submit("Xuất Video / Âm thanh Lồng tiếng AI", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def play_audio_file(self, path: Path) -> None:
        play_path = Path(path)
        if sys.platform == "win32":
            if play_path.suffix.lower() == ".wav":
                try:
                    import winsound

                    winsound.PlaySound(str(play_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                    return
                except Exception:
                    pass
            elif self.audio_engine.is_ffmpeg_available():
                ff = self.audio_engine._resolve_ffmpeg()
                if ff:
                    # Chạy FFmpeg chuyển sang WAV ở luồng nền — TUYỆT ĐỐI không chặn UI Thread (§04)
                    import threading
                    from core.subprocess_utils import run_managed_subprocess

                    def _convert_and_play() -> None:
                        wav_tmp = Path(tempfile.gettempdir()) / f"{play_path.stem}_preview.wav"
                        try:
                            proc = run_managed_subprocess(
                                [ff, "-y", "-i", str(play_path), "-ar", "24000", "-ac", "1", str(wav_tmp)],
                                label="preview-wav",
                                timeout=15.0,
                                text=False,
                            )
                            if proc.returncode == 0 and wav_tmp.exists():
                                import winsound

                                winsound.PlaySound(str(wav_tmp), winsound.SND_FILENAME | winsound.SND_ASYNC)
                        except Exception:
                            pass

                    threading.Thread(target=_convert_and_play, name="dm-audio-preview", daemon=True).start()
                    return
        QMessageBox.information(self, "Tệp âm thanh", f"Đã tạo âm thanh tại:\n{path}")

    # --- Review Phim AI (Độc lập hoàn toàn — không phụ thuộc dự án hay file SRT có sẵn) ---
    def _get_review_orchestrator(self):
        if not hasattr(self, "_review_orchestrator"):
            from core.review_job_engine import StandaloneReviewOrchestrator

            self._review_orchestrator = StandaloneReviewOrchestrator(
                review_pipeline=self.review_pipeline,
                video_extractor=self.video_extractor,
                audio_engine=self.audio_engine,
            )
        return self._review_orchestrator

    def start_review_generation(
        self,
        provider_id: str,
        model_id: str,
        style: str,
        target_minutes: int,
        movie_title: str,
        user_notes: str,
    ) -> None:
        # 1. Xác định video đang được chọn trong hàng đợi Review Phim AI (hoặc video duy nhất trong hàng đợi)
        active_video: Path | None = None
        if hasattr(self.review_view, "video_queue_panel"):
            cand = self.review_view.video_queue_panel.active_video_path()
            if cand is None:
                q_items = self.review_view.video_queue_panel.items()
                if len(q_items) == 1:
                    cand = q_items[0].path_obj
            if cand is not None and Path(cand).is_file():
                active_video = Path(cand)

        if active_video is None and hasattr(self, "tts_view") and hasattr(self.tts_view, "current_video_path"):
            cand2 = self.tts_view.current_video_path()
            if cand2 is not None and Path(cand2).is_file():
                active_video = Path(cand2)

        # 2. Chỉ dùng phụ đề dự án hiện tại nếu dự án đó thực sự khớp video đang chọn (chống trộn video A -> B!)
        matched_project_segments: list[Segment] = []
        if self.current_segments:
            if active_video is None:
                matched_project_segments = list(self.current_segments)
            elif self.current_project and self.current_project.source_path:
                try:
                    if Path(self.current_project.source_path).resolve() == active_video.resolve():
                        matched_project_segments = list(self.current_segments)
                except OSError:
                    pass

        if active_video is None and not matched_project_segments:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video cần xử lý.")
            return

        # Ưu tiên dùng Gemini Web (gemini.google.com) nếu chọn gemini mà chưa có API Key
        use_pid = provider_id or "gemini_web"
        use_mid = model_id
        try:
            provider = self.registry.get_translate_provider(use_pid)
            if use_pid == "gemini":
                chk = provider.check_connection()
                if chk.status != ConnectionStatus.CONNECTED:
                    provider = self.registry.get_translate_provider("gemini_web")
                    use_pid = "gemini_web"
                    use_mid = "gemini-web-active"
        except Exception:
            try:
                provider = self.registry.get_translate_provider("gemini_web")
                use_pid = "gemini_web"
                use_mid = "gemini-web-active"
            except Exception as exc:
                QMessageBox.warning(self, "Lỗi nhà cung cấp AI", str(exc))
                return

        orch = self._get_review_orchestrator()
        expected_video_str = str(active_video.resolve()) if active_video is not None else ""

        if active_video is not None:
            job = orch.create_review_job(active_video)
            if matched_project_segments:
                job.source_subtitles = list(matched_project_segments)
                job.has_subtitles = True
            self._active_review_job_id = job.job_id
            whisper_model = str(self.config.get("asr_model", "small") or "small")
            if whisper_model.upper() == "AUTO":
                whisper_model = "small"

            def _job(control, progress):
                return orch.run_review_job(
                    job,
                    provider=provider,
                    style=style,
                    target_minutes=target_minutes,
                    model=use_mid,
                    movie_title=movie_title or active_video.stem,
                    user_notes=user_notes,
                    whisper_model=whisper_model,
                    control=control,
                    on_status=lambda _j, pct, msg: progress(pct, 100, msg),
                )

            def _done(done_job):
                # Chống callback cũ ghi nhầm kịch bản video A sang video B đang chọn!
                if getattr(self, "_active_review_job_id", "") != done_job.job_id:
                    return
                cur_vid = self.review_view.video_queue_panel.active_video_path() if hasattr(self.review_view, "video_queue_panel") else None
                if cur_vid is not None and expected_video_str:
                    try:
                        if str(Path(cur_vid).resolve()) != expected_video_str:
                            return
                    except OSError:
                        pass
                if done_job.review_script is not None:
                    self.review_view.set_script(done_job.review_script)
        else:
            def _job(control, progress):
                return self.review_pipeline.generate_review_script_from_sources(
                    provider=provider,
                    source_subtitles=matched_project_segments,
                    style=style,
                    target_minutes=target_minutes,
                    model=use_mid,
                    movie_title=movie_title or (self.current_project.name if self.current_project else ""),
                    user_notes=user_notes,
                    control=control,
                    on_progress=progress,
                )

            def _done(script: ReviewScript):
                self.review_view.set_script(script)

        title = f"Review Phim AI: {active_video.name}" if active_video else "Tạo kịch bản Review Phim AI"
        try:
            self.task_manager.submit(title, _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def send_review_to_tts(self, script: ReviewScript) -> None:
        segs = script.to_segments()
        if not segs:
            return
        base_name = (self.current_project.name if self.current_project else "Review") + "_ReviewAI"
        proj = self.db.create_project(Project(name=base_name, source_path="", source_format="srt"))
        assert proj.id is not None
        self.db.replace_segments(proj.id, segs)
        self._refresh_projects()
        self.open_project(proj.id, switch_to_translate=False)
        self.switch_page(2)  # Mở thẳng sang mục Lồng tiếng TTS
        QMessageBox.information(
            self,
            "Đã chuyển sang Lồng tiếng TTS",
            f"Đã tạo dự án '{base_name}' gồm {len(segs)} câu lời dẫn Review.\n"
            "Bạn có thể chọn giọng ở 'Cấu hình Giọng theo ID...' và bấm 'Tạo giọng hàng loạt & Ghép file'.",
        )

    def export_review_script(self, script: ReviewScript, out_path: Path) -> None:
        if out_path.suffix.lower() == ".srt":
            self.review_pipeline.export_script_srt(script, out_path)
        else:
            self.review_pipeline.export_script_txt(script, out_path)
        QMessageBox.information(self, "Đã lưu kịch bản Review", f"Đã lưu tại:\n{out_path}")

    def extract_review_thumbnail(self, video_path: Path, out_jpg: Path, at_seconds: float = 3.0) -> None:
        try:
            saved = self.review_pipeline.extract_thumbnail(video_path, out_jpg, at_seconds=at_seconds)
            QMessageBox.information(self, "Đã tạo Thumbnail", f"Đã lưu ảnh Thumbnail tại:\n{saved}")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi tạo Thumbnail", str(exc))

    def start_review_video_render(
        self,
        video_path: Path,
        script: ReviewScript,
        out_mp4: Path,
        render_options: ReviewRenderOptions | None = None,
    ) -> None:
        def _job(control, progress):
            return self.review_pipeline.render_review_video(
                video_path=video_path,
                script=script,
                output_mp4=out_mp4,
                render_options=render_options,
                control=control,
                on_progress=progress,
            )

        def _done(saved: Path):
            QMessageBox.information(self, "Xuất Video Review thành công", f"Đã lưu video Review tại:\n{saved}")

        try:
            self.task_manager.submit(f"Xuất Video Review ({out_mp4.name})", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- Text Studio Pro (SQLite + FFmpeg Export) ---
    def _active_text_project_id(self) -> int:
        return int(self.current_project.id) if (self.current_project and self.current_project.id is not None) else 0

    def _load_text_layers_for_project(self, project_id: int) -> None:
        raw_list = self.db.load_text_layers(project_id)
        layers = [TextLayer.from_dict(item) for item in raw_list]
        self.review_view.set_text_layers(layers)

    def save_text_layers_to_db(self, layers: list[TextLayer]) -> None:
        pid = self._active_text_project_id()
        self.db.save_text_layers(pid, layers)
        self.lbl_task_status.setText(f"Đã lưu {len(layers)} lớp văn bản Text Studio vào dự án.")

    def start_text_video_export(
        self,
        video_path: Path,
        layers: list[TextLayer],
        out_mp4: Path,
        render_options: ReviewRenderOptions | None = None,
    ) -> None:
        opts = render_options or ReviewRenderOptions()
        export_opts = TextExportOptions(
            resolution=opts.resolution if opts.resolution != "original" else "1080p",
            fps=opts.fps if opts.fps in {24, 25, 30, 50, 60} else 30,
            aspect_ratio=opts.aspect_ratio if opts.aspect_ratio != "original" else "source",
            bgm_path=opts.bgm_path,
            bgm_volume=opts.bgm_volume,
            flip_h=opts.flip_horizontal,
            flip_v=opts.flip_vertical,
            prefer_gpu=str(self.config.get("compute_mode", "gpu")) != "cpu",
        )
        # Lưu tự động trước khi xuất
        self.save_text_layers_to_db(layers)
        sub_masks = self.review_view.sub_mask_regions()
        color_stack = self.review_view.color_grade_stack()
        has_color = color_stack.enabled and color_stack.has_any_active_change()

        def _job(control, progress):
            if sub_masks or has_color:
                return export_video_with_full_pipeline(
                    video_path=video_path,
                    output_mp4=out_mp4,
                    color_stack=color_stack if has_color else None,
                    sub_masks=sub_masks,
                    text_layers=layers,
                    options=export_opts,
                    audio_engine=self.audio_engine,
                    color_engine=self.review_view.video_player.video_canvas.color_engine,
                    mask_engine=self.review_view.video_player.video_canvas.mask_engine,
                    text_renderer=self.review_view.video_player.video_canvas.renderer,
                    control=control,
                    on_progress=progress,
                )
            return export_video_with_text_layers(
                video_path=video_path,
                layers=layers,
                output_mp4=out_mp4,
                options=export_opts,
                audio_engine=self.audio_engine,
                renderer=self.review_view.video_player.video_canvas.renderer,
                control=control,
                on_progress=progress,
            )

        def _done(saved: Path):
            QMessageBox.information(self, "Xuất Video thành công", f"Đã xuất video hoàn chỉnh tại:\n{saved}")

        try:
            self.task_manager.submit(f"Xuất Video ({out_mp4.name})", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- Che Sub Pro (Auto OCR Detect + Preview 3–5s) ---
    def start_subtitle_region_detection(self, video_path: Path, scan_mode: str, roi_min: float, roi_max: float, on_done_cb) -> None:
        def _job(_control, progress):
            return detect_subtitle_regions_in_video(
                video_path=video_path,
                scan_mode=scan_mode,
                roi_y_min=roi_min,
                roi_y_max=roi_max,
                project_root=self.config.root_dir,
                cache_root=self.config.data_root / "data" / "cache" / "sub_ocr",
                audio_engine=self.audio_engine,
                on_progress=progress,
            )

        def _finished(res):
            on_done_cb(res.regions, res.message)

        try:
            self.task_manager.submit("Quét phụ đề tự động AI OCR", _job, on_finished=_finished)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def start_sub_mask_3s_preview(
        self,
        video_path: Path,
        regions: list[SubMaskRegion],
        text_layers: list[TextLayer],
        start_sec: float,
        render_options: ReviewRenderOptions | None = None,
    ) -> None:
        opts = render_options or ReviewRenderOptions()
        export_opts = TextExportOptions(
            resolution="720p",
            fps=24,
            aspect_ratio=opts.aspect_ratio if opts.aspect_ratio != "original" else "source",
            prefer_gpu=str(self.config.get("compute_mode", "gpu")) != "cpu",
        )
        out_prev = self.config.data_root / "data" / "cache" / "sub_mask_preview_4s.mp4"

        color_stack = self.review_view.color_grade_stack()

        def _job(control, progress):
            return export_video_with_full_pipeline(
                video_path=video_path,
                output_mp4=out_prev,
                color_stack=color_stack if (color_stack.enabled and color_stack.has_any_active_change()) else None,
                sub_masks=regions,
                text_layers=text_layers,
                options=export_opts,
                audio_engine=self.audio_engine,
                color_engine=self.review_view.video_player.video_canvas.color_engine,
                mask_engine=self.review_view.video_player.video_canvas.mask_engine,
                text_renderer=self.review_view.video_player.video_canvas.renderer,
                preview_start_sec=start_sec,
                preview_duration_sec=4.0,
                control=control,
                on_progress=progress,
            )

        def _done(saved: Path):
            self.review_view.video_player.load_video(saved, auto_play=True)
            QMessageBox.information(self, "Xem thử Che Sub (4 giây)", f"Đã tạo đoạn xem thử tại:\n{saved}")

        try:
            self.task_manager.submit("Xuất xem thử Che Sub (4 giây)", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- Model Hub ---
    def start_model_download(self, asset: ModelAsset) -> None:
        def _job(control, progress):
            return self.model_hub.download_and_extract(asset, control=control, on_progress=progress)

        def _done(_dest):
            self.models_view.refresh_table()

        try:
            self.task_manager.submit(f"Tải model {asset.name}", _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    # --- Connections & Gemini Web Bridge (:2052) ---
    def _ensure_gemini_web_server_started(self) -> None:
        from connectors.gemini_web.server import start_background_server

        start_background_server(wait_ready_sec=4.0)

    def _activate_gemini_web_as_default(self) -> None:
        """Tự động chuyển Tab Dịch & Review Phim AI sang Gemini Web (gemini.google.com) khi đã đăng nhập."""
        idx = self.translate_view.provider_combo.findData("gemini_web")
        if idx >= 0:
            self.translate_view.provider_combo.setCurrentIndex(idx)
            self.translate_view.reload_models()
        self.config.set("default_translate_provider", "gemini_web", save=False)
        self.config.set("default_translate_model", "gemini-web-active", save=False)
        self.review_view._cfg_provider_id = "gemini_web"
        self.review_view._cfg_model_id = "gemini-web-active"
        self.review_view._update_cfg_summary()
        self.lbl_task_status.setText("Đã kết nối Gemini (gemini.google.com) · Tab Dịch & Review Phim AI tự động gửi lên Gemini Web.")

    def open_gemini_web_bridge_window(self) -> None:
        self._ensure_gemini_web_server_started()
        from connectors.gemini_web.test_app import GeminiBridgeTestWindow

        win = getattr(self, "_gemini_web_win", None)
        if win is None:
            win = GeminiBridgeTestWindow()
            win.logged_in_changed.connect(lambda ok: ok and self._activate_gemini_web_as_default())
            self._gemini_web_win = win
        win.show()
        win.raise_()
        win.activateWindow()

    def on_connect_browser_requested(self, spec: ProviderSpec) -> None:
        if spec.id == "gemini_web":
            import threading
            import httpx

            self._ensure_gemini_web_server_started()
            self.lbl_task_status.setText("Đang mở cửa sổ đăng nhập Gemini (gemini.google.com)...")

            def _trigger_login() -> None:
                try:
                    from connectors.gemini_web.server import get_active_base_url

                    with httpx.Client(timeout=45.0) as cli:
                        r = cli.post(f"{get_active_base_url()}/api/login", json={})
                        if r.status_code == 200 and r.json().get("status", {}).get("logged_in"):
                            self._activate_gemini_web_as_default()
                except Exception:
                    pass
                self._browser_closed_signal.emit()

            threading.Thread(target=_trigger_login, daemon=True).start()
            return

        try:
            profile_dir = self.chrome_connector.open_for_provider(
                spec,
                on_closed=lambda _pid: self._browser_closed_signal.emit(),
            )
            self.lbl_task_status.setText(f"Đã mở Chrome cô lập cho {spec.name} (profile: {profile_dir.name}).")
        except WebSessionDisabledError as exc:
            QMessageBox.warning(self, f"Chế độ phiên web đang TẮT — {spec.name}", str(exc))
        except Exception as exc:
            QMessageBox.warning(self, f"Không thể mở Chrome — {spec.name}", str(exc))

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if getattr(self, "ui_watchdog", None) is not None:
            try:
                self.ui_watchdog.stop()
            except Exception:
                pass
        try:
            self.task_manager.cancel()
        except Exception:
            pass
        try:
            from core.subprocess_utils import terminate_managed_processes

            terminate_managed_processes(timeout_sec=1.5)
        except Exception:
            pass
        rv = self._lazy_views.get("review_view")
        if rv is not None:
            rv.save_queue_state()
            rv.stop_playback()
            if hasattr(rv, "pause_all_media"):
                rv.pause_all_media()
        if hasattr(self.tts_view, "pause_all_media"):
            self.tts_view.pause_all_media()
        try:
            self.tts_view.video_player.pause()
            if hasattr(self.tts_view, "source_video_panel"):
                self.tts_view.source_video_panel.safe_stop()
        except Exception:
            pass
        self.chrome_connector.close_all()
        if getattr(self, "_gemini_web_win", None) is not None:
            try:
                self._gemini_web_win.close()
            except Exception:
                pass
        super().closeEvent(event)


def run_app(
    safe_mode: bool = False,
    disable_splash: bool = False,
    software_rendering: bool = False,
) -> int:
    import ctypes
    import os
    from PySide6.QtCore import QObject, QThread, QTimer, Signal
    from ui.widgets.splash_screen import Demo98PixelSplashScreen, SafeSimpleSplashScreen

    cli_args = set(sys.argv[1:])
    safe_mode = safe_mode or ("--safe-mode" in cli_args)
    disable_splash = disable_splash or ("--disable-splash" in cli_args)
    software_rendering = software_rendering or ("--software-rendering" in cli_args)

    if software_rendering:
        os.environ["QT_OPENGL"] = "software"
        os.environ["QT_QUICK_BACKEND"] = "software"
        try:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseSoftwareOpenGL, True)
        except Exception:
            pass

    brand = get_branding()
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Demo98.VietSub.Studio")
        except Exception:
            pass

    app = QApplication.instance() or QApplication(sys.argv)
    # Ép Fusion style để Windows 11 không rơi về giao diện bảng trắng/nút OS mặc định
    app.setStyle("Fusion")
    app.setApplicationName(brand.app_name)
    app.setOrganizationName(brand.developer)
    app.setWindowIcon(get_app_icon())

    def _boot_bridge_async() -> None:
        try:
            from connectors.gemini_web.server import start_background_server

            start_background_server(wait_ready_sec=0.0)
        except Exception:
            pass

    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or disable_splash:
        win = HVSubMainWindow()
        win.show()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QTimer.singleShot(500, _boot_bridge_async)
        return app.exec()

    app_ver = str(load_app_version().get("version", "2.4.0"))
    if safe_mode:
        splash = SafeSimpleSplashScreen(app_version=app_ver)
    else:
        try:
            splash = Demo98PixelSplashScreen(app_version=app_ver)
        except Exception:
            splash = SafeSimpleSplashScreen(app_version=app_ver)
    splash.set_progress(10, "Đang khởi động hệ thống...")
    splash.show()
    app.processEvents()

    # Worker chạy kiểm tra nhẹ trên QThread nền — Event Loop chạy 60 FPS ngay lập tức, KHÔNG đứng 15%!
    class _BootPrecheckWorker(QObject):
        step = Signal(int, str)
        ready = Signal()

        def run(self) -> None:
            import importlib.util
            import shutil

            self.step.emit(22, "Đang đọc cấu hình...")
            _ = ConfigManager()
            self.step.emit(40, "Đang kiểm tra thành phần...")
            _ = shutil.which("ffmpeg")
            self.step.emit(58, "Đang chuẩn bị bộ xử lý video...")
            _ = shutil.which("ffprobe")
            self.step.emit(72, "Đang chuẩn bị bộ xử lý âm thanh...")
            _ = importlib.util.find_spec("onnxruntime")
            self.step.emit(84, "Đang kiểm tra thư viện AI...")
            _ = importlib.util.find_spec("faster_whisper")
            self.ready.emit()

    boot_state: dict[str, object] = {}
    boot_thread = QThread()
    boot_worker = _BootPrecheckWorker()
    boot_worker.moveToThread(boot_thread)
    boot_thread.started.connect(boot_worker.run)
    boot_worker.step.connect(splash.set_progress)

    def _on_precheck_ready() -> None:
        if boot_thread.isRunning():
            boot_thread.quit()

    def _on_boot_thread_finished() -> None:
        boot_worker.deleteLater()
        boot_thread.deleteLater()
        splash.set_progress(92, "Đang tải giao diện...")
        QTimer.singleShot(40, _build_and_show_main_window)

    def _build_and_show_main_window() -> None:
        try:
            win = HVSubMainWindow()
            boot_state["main_window"] = win
            splash.finish_and_transition(win, fade_ms=300)
            QTimer.singleShot(500, _boot_bridge_async)
        except Exception as exc:
            splash.close()
            QMessageBox.critical(
                None,
                "Lỗi khởi động — Demo98 VietSub",
                f"Không thể khởi tạo giao diện chính:\n{exc}",
            )
            app.quit()

    boot_worker.ready.connect(_on_precheck_ready)
    boot_thread.finished.connect(_on_boot_thread_finished)
    boot_state["thread"] = boot_thread
    boot_state["worker"] = boot_worker
    QTimer.singleShot(80, boot_thread.start)

    return app.exec()
