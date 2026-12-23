from __future__ import annotations

import sys
import tempfile
from pathlib import Path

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
from core.gpu_manager import GPUManager
from core.model_hub import ModelAsset, ModelHubManager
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
from ui.widgets.compact_ui import make_horizontal_scroll_strip
from ui.widgets.sidebar_nav import HVSubSidebar
from ui.views.connections_view import ConnectionsView
from ui.views.models_view import ModelsView
from ui.views.projects_view import ProjectsView
from ui.views.review_view import ReviewView
from ui.views.settings_view import SettingsView
from ui.views.translate_view import TranslateView
from ui.views.tts_view import TTSView
from ui.views.video_merge_view import VideoMergeView


class HVSubMainWindow(QMainWindow):
    """Cửa sổ chính của HVSub — Dịch thuật & Lồng tiếng TTS."""

    _browser_closed_signal = Signal()

    def __init__(self, root_dir: Path | None = None) -> None:
        super().__init__()
        brand = get_branding()
        self.setWindowTitle(f"{brand.app_name} — {brand.slogan}")
        self.setWindowIcon(get_app_icon())
        self.setMinimumSize(960, 620)
        self._fit_initial_window_geometry()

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
        self.review_pipeline = ReviewPhimPipeline(self.audio_engine)
        self.task_manager = BackgroundTaskManager(self)

        # Trạng thái dự án đang mở
        self.current_project: Project | None = None
        self.current_segments: list[Segment] = []
        self.current_voice_map: dict[str, CharacterVoiceConfig] = {}
        self.clone_consent_confirmed: bool = False

        self._build_ui()
        self._browser_closed_signal.connect(self.connections_view.refresh_cards, Qt.ConnectionType.QueuedConnection)
        self._bind_task_signals()
        get_theme_manager().set_appearance(ThemeAppearanceConfig.from_config(self.config))
        self.apply_theme(str(self.config.get("theme", "dark")))
        self._refresh_projects()
        # Nếu đã đăng nhập Google AI Studio từ trước -> tự động chọn Gemini Web cho Tab Dịch & Review Phim AI
        try:
            from connectors.gemini_web.browser_session import GoogleBrowserSession

            if GoogleBrowserSession()._load_saved_login_flag():
                self._activate_gemini_web_as_default()
        except Exception:
            pass

    def _fit_initial_window_geometry(self) -> None:
        """Đảm bảo cửa sổ khởi động luôn vừa vặn trong vùng khả dụng của màn hình."""
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1240, 760)
            return
        avail = screen.availableGeometry()
        w = min(1360, max(960, avail.width() - 32))
        h = min(820, max(620, avail.height() - 32))
        self.resize(w, h)
        self.move(
            avail.x() + max(0, (avail.width() - w) // 2),
            avail.y() + max(0, (avail.height() - h) // 2),
        )

    def _build_ui(self) -> None:
        brand = get_branding()
        self._bg_root = DynamicGradientBackground()
        self.setCentralWidget(self._bg_root)
        outer = QVBoxLayout(self._bg_root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ===== THANH TIÊU ĐỀ STUDIO TRÊN CÙNG (theo bố cục mẫu) =====
        top_header = QFrame()
        top_header.setObjectName("TopHeader")
        top_header.setFixedHeight(40)
        th_layout = QHBoxLayout(top_header)
        th_layout.setContentsMargins(14, 4, 12, 4)
        th_layout.setSpacing(6)

        self.lbl_header_mode = QLabel(f"<b style='font-size:14px; color:#F5F5F5;'>{brand.app_name}</b>")
        self.lbl_active_project = QLabel("Dự án: Chưa mở")
        self.lbl_active_project.setStyleSheet("color: #A1A1AA; font-size: 11px; padding-left: 8px;")
        th_layout.addWidget(self.lbl_header_mode)
        th_layout.addWidget(self.lbl_active_project)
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
        self.btn_hdr_gemini_web.setToolTip("Mở nhanh cửa sổ Đăng nhập Google AI Studio & Dịch văn bản / ảnh (:2052)")
        self.btn_hdr_gemini_web.clicked.connect(self.open_gemini_web_bridge_window)
        btn_hdr_gemini_web = self.btn_hdr_gemini_web

        btn_hdr_ai = Animated3DButton(f" {brand.short_name} AI", "connections", ("#FFFFFF", "#FFD1D9"), base_icon_size=18)
        btn_hdr_ai.setProperty("primary", True)
        btn_hdr_ai.clicked.connect(lambda: self.switch_page(4))

        for hb in (
            self.btn_toggle_theme,
            btn_hdr_tools,
            btn_hdr_history,
            btn_hdr_exports,
            btn_hdr_models,
            btn_hdr_settings,
            btn_hdr_gemini_web,
            btn_hdr_ai,
        ):
            th_layout.addWidget(hb)
        outer.addWidget(make_horizontal_scroll_strip(top_header))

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
        )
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
        self.review_view = ReviewView(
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
        self.connections_view = ConnectionsView(
            registry=self.registry,
            session_manager=self.session_manager,
            on_connect_browser=self.on_connect_browser_requested,
        )
        self.connections_view.models_synced.connect(self.translate_view.reload_models)
        self.models_view = ModelsView(
            hub=self.model_hub,
            on_download_asset=self.start_model_download,
            registry=self.registry,
            session_manager=self.session_manager,
            audio_engine=self.audio_engine,
            is_app_busy_fn=lambda: bool(self.task_manager.is_running()),
        )
        self.models_view.resources_changed.connect(self.translate_view.reload_models)
        self.settings_view = SettingsView(
            config=self.config,
            on_theme_changed=self.apply_theme,
            on_settings_saved=self._apply_runtime_settings,
            on_clear_cache=self.cache.clear,
            on_appearance_changed=self.apply_appearance,
        )
        self.video_merge_view = VideoMergeView(
            config=self.config,
            on_continue_editing=self._open_merged_video_in_editor,
        )

        self.stack.addWidget(self.projects_view)
        self.stack.addWidget(self.translate_view)
        self.stack.addWidget(self.tts_view)
        self.stack.addWidget(self.review_view)
        self.stack.addWidget(self.connections_view)
        self.stack.addWidget(self.models_view)
        self.stack.addWidget(self.settings_view)
        self.stack.addWidget(self.video_merge_view)
        self._main_splitter.addWidget(self.stack)
        self._main_splitter.setStretchFactor(0, 0)
        self._main_splitter.setStretchFactor(1, 1)
        saved_sb_w = int(self.config.get("sidebar_width", 240))
        init_w = 64 if self._sidebar.is_collapsed() else max(200, min(300, saved_sb_w))
        self._main_splitter.setSizes([init_w, 1000])
        self._main_splitter.splitterMoved.connect(self._on_sidebar_resized)

        # Thanh tác vụ nền (tiến độ, Tạm dừng, Chạy tiếp, Hủy)
        task_bar = QFrame()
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
        outer.addWidget(task_bar)

        self.switch_page(0)

    def _bind_task_signals(self) -> None:
        self.task_manager.task_started.connect(self._on_task_started)
        self.task_manager.task_progress.connect(self._on_task_progress)
        self.task_manager.task_finished.connect(self._on_task_finished)
        self.task_manager.task_failed.connect(self._on_task_failed)
        self.task_manager.task_cancelled.connect(self._on_task_cancelled)
        self.task_manager.pause_state_changed.connect(self._on_pause_changed)

    def _on_task_started(self, name: str) -> None:
        self.lbl_task_status.setText(f"Đang chạy: {name}...")
        self.progress_bar.setValue(0)
        self.btn_pause.setEnabled(True)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(True)

    def _on_task_progress(self, cur: int, total: int, msg: str) -> None:
        pct = int(round((cur / total) * 100)) if total > 0 else 0
        self.progress_bar.setValue(max(0, min(100, pct)))
        self.lbl_task_status.setText(msg)

    def _on_task_finished(self, _res: object) -> None:
        self.progress_bar.setValue(100)
        self.lbl_task_status.setText("Hoàn tất tác vụ.")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(False)

    def _on_task_failed(self, err: str) -> None:
        self.lbl_task_status.setText("Tác vụ gặp lỗi.")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        if hasattr(self, "_bg_root"):
            self._bg_root.set_heavy_work_paused(False)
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
        if item_id in ("ai_dubbing", "vt_tts", "vt_voices", "vt_clone", "vt_sep", "vt_export"):
            self.switch_page(2)
            tab_map = {"vt_voices": 0, "vt_clone": 2, "vt_sep": 3}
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
        elif item_id == "cut_merge_batch":
            self.switch_page(7)
        elif item_id == "translate_srt":
            self.switch_page(1)
        elif item_id in ("extract_sub", "vt_stt"):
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
            AccountInfoDialog(
                self.config,
                registry=self.registry,
                session_manager=self.session_manager,
                on_open_connections=lambda: self.switch_page(4),
                parent=self,
            ).exec()

    def _open_merged_video_in_editor(self, path: Path) -> None:
        self.switch_page(3)
        if hasattr(self.review_view, "video_player") and path.exists():
            try:
                self.review_view.video_player.load_video(str(path))
            except Exception:
                pass

    def switch_page(self, index: int) -> None:
        prev_idx = self.stack.currentIndex()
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
        }
        brand = get_branding()
        sb_id, label = page_to_sidebar.get(index, ("review_ai", brand.app_name))
        self._sidebar.set_active_item(sb_id)
        self.lbl_header_mode.setText(f"<b style='font-size:14px; color:{tok.text_primary};'>{brand.app_name} · {label}</b>")

        # Chuyển module mượt 250ms EaseOut khi hiệu ứng giao diện đang bật
        ap = get_theme_manager().appearance()
        if prev_idx != index and ap.bg_motion_enabled and (not ap.reduced_motion):
            target = self.stack.currentWidget()
            if target is not None and target.isVisible():
                eff = QGraphicsOpacityEffect(target)
                eff.setOpacity(0.15)
                target.setGraphicsEffect(eff)
                anim = QPropertyAnimation(eff, b"opacity", self)
                anim.setDuration(250)
                anim.setStartValue(0.15)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)

                def _clear_eff() -> None:
                    target.setGraphicsEffect(None)

                anim.finished.connect(_clear_eff)
                self._page_fade_anim = anim
                anim.start()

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
        if hasattr(self, "video_merge_view"):
            self.video_merge_view.apply_appearance_settings()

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
        if hasattr(self, "settings_view"):
            self.settings_view._syncing_ui = True
            idx = self.settings_view.theme_combo.findData(tok.id)
            if idx >= 0:
                self.settings_view.theme_combo.setCurrentIndex(idx)
            self.settings_view._syncing_ui = False
        self.btn_toggle_theme.set_3d_icon("palette", (tok.grad_start, tok.grad_end))
        self.btn_hdr_gemini_web.set_3d_icon("gemini", (tok.grad_start, tok.grad_end))
        if hasattr(self, "_sidebar"):
            self._sidebar.apply_theme_refresh()
        self.review_view.video_player.tracks_widget.canvas.update()
        if hasattr(self.tts_view, "video_player"):
            self.tts_view.video_player.tracks_widget.canvas.update()
        self.switch_page(self.stack.currentIndex())

    def _open_exports_root(self) -> None:
        import os

        exp = self.config.resolve_path("export_dir")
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
            QMessageBox.information(self, "Chưa có dữ liệu", "Vui lòng nhập tệp phụ đề/kịch bản trước.")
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

    def start_tts_batch(self) -> None:
        if not self.current_project or not self.current_segments:
            QMessageBox.information(self, "Chưa có dữ liệu", "Vui lòng nhập tệp phụ đề/kịch bản trước.")
            return

        export_root = self.config.resolve_path("export_dir") / self.current_project.name
        lines_dir = export_root / "lines"
        merged_path = export_root / f"{self.current_project.name}_dubbed.wav"
        default_voice = CharacterVoiceConfig(speaker_id="NV1", display_name="Mặc định")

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
            self.db.update_segment(seg)
            self.translate_view.set_segments(self.current_segments)

    def on_dub_voice_map_updated(self, voice_map: dict[str, CharacterVoiceConfig]) -> None:
        self.current_voice_map = dict(voice_map)
        if self.current_project and self.current_project.id is not None:
            for cfg in self.current_voice_map.values():
                self.db.save_character_voice(self.current_project.id, cfg)

    def _default_dub_voice(self) -> CharacterVoiceConfig:
        """Ưu tiên giọng TTS cục bộ (Piper ONNX tiếng Việt) nếu đã tải model trong models/piper/."""
        try:
            piper = self.registry.get_tts_provider("piper")
            voices = piper.list_voices()
            if voices:
                chosen = next((v for v in voices if "vais1000" in v.name.lower()), voices[0])
                return CharacterVoiceConfig(
                    speaker_id="NV1",
                    display_name=f"Local {chosen.name}",
                    provider_id="piper",
                    voice_id=chosen.id,
                )
        except Exception:
            pass
        return CharacterVoiceConfig(speaker_id="NV1", display_name="Mặc định")

    def _run_smart_dubbing(self, params: DubAudioParams, target_indices: list[int] | None = None, only_failed: bool = False) -> None:
        if not self.current_project or not self.current_segments:
            QMessageBox.information(self, "Chưa có dữ liệu", "Vui lòng nhập tệp phụ đề hoặc lấy bản dịch trước.")
            return

        export_root = self.config.resolve_path("export_dir") / self.current_project.name
        lines_dir = export_root / "dub_lines"
        merged_path = export_root / f"{self.current_project.name}_dubbed.wav"
        default_voice = self._default_dub_voice()
        active_video = self.tts_view.current_video_path()
        mix_cfg = self.tts_view.current_mix_config()
        burn_sub = self.tts_view.subtitle_burn_enabled()
        sub_style = self.tts_view.build_subtitle_force_style()
        compute_mode = str(self.config.get("compute_mode", "gpu"))

        engine = SmartDubbingEngine(
            cache=self.cache,
            audio_engine=self.audio_engine,
            speed_min=float(self.config.get("tts_speed_min", 0.5)),
            speed_max=float(self.config.get("tts_speed_max", 2.0)),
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
            stats = engine.synthesize_batch_resilient(
                provider_resolver=self.registry.get_tts_provider,
                segments=self.current_segments,
                voice_map=self.current_voice_map,
                default_voice=default_voice,
                params=params,
                output_dir=lines_dir,
                indices=run_indices,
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
            out_video: Path | None = None
            if clips:
                out_merged = self.audio_engine.merge_segments_to_timeline(
                    clips,
                    merged_path,
                    control=control,
                    on_progress=progress,
                )
                if active_video is not None and out_merged is not None and out_merged.is_file():
                    progress(92, 100, "Đang phối âm & ghép giọng lồng vào video MP4...")
                    mixed_wav = export_root / f"{self.current_project.name}_mixed_final.wav"
                    mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)
                    final_audio = mixer.mix_final_audio(
                        dub_wav=out_merged,
                        output_wav=mixed_wav,
                        mix=mix_cfg,
                        video_path=active_video,
                        normalize=True,
                    )
                    out_mp4 = export_root / f"{self.current_project.name}_dubbed.mp4"
                    exporter = DubExporter(audio_engine=self.audio_engine)
                    vi_srt = export_root / f"{self.current_project.name}_vi.srt"
                    export_subtitle(
                        SubtitleDocument(format="srt", source_path=str(vi_srt), segments=self.current_segments),
                        vi_srt,
                        use_translated=True,
                    )
                    exp_opts = DubExportOptions(
                        export_format="mp4_with_sub" if burn_sub else "mp4",
                        subtitle_srt_path=str(vi_srt) if burn_sub else "",
                        subtitle_force_style=sub_style if burn_sub else "",
                    )
                    out_video = exporter.export(
                        mixed_wav=final_audio,
                        output_path=out_mp4,
                        options=exp_opts,
                        video_path=active_video,
                        segments=self.current_segments,
                    )
            return stats, out_merged, out_video

        def _done(result):
            stats, out_merged, out_video = result
            for s in self.current_segments:
                self.db.update_segment(s)
            if out_video is not None and out_video.is_file():
                self.tts_view.video_player.load_video(out_video)
                self.tts_view.set_merged_output(out_video)
                self.tts_view.lbl_video_status.setText(f"{out_video.name} · Đã ghép giọng lồng")
            elif out_merged is not None:
                self.tts_view.set_merged_output(out_merged)
            # Nạp lại dữ liệu & Auto-Tracks SAU load_video để giữ nguyên các clip phụ đề & giọng lồng trên Timeline
            self.tts_view.set_data(self.current_segments, self.current_voice_map)
            if stats.failed > 0:
                QMessageBox.warning(
                    self,
                    "Hoàn tất có câu lỗi",
                    f"Đã tạo thành công {stats.completed}/{stats.total} câu, có {stats.failed} câu lỗi.\n"
                    "Bạn có thể bấm 'Chạy lại dòng lỗi' để thử lại các câu bị lỗi mà không mất câu đã xong.",
                )
            elif out_video is not None and out_video.is_file():
                QMessageBox.information(
                    self,
                    "Đã ghép giọng lồng vào video",
                    f"Hoàn tất tạo giọng local và ghép vào video:\n{out_video}",
                )

        title = "Lồng tiếng AI toàn bộ" if target_indices is None and not only_failed else "Tạo giọng AI theo lựa chọn"
        try:
            self.task_manager.submit(title, _job, on_finished=_done)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

    def start_dub_selected(self, rows: list[int], params: DubAudioParams) -> None:
        self._run_smart_dubbing(params=params, target_indices=rows, only_failed=False)

    def start_dub_all(self, params: DubAudioParams) -> None:
        video_path = self.tts_view.current_video_path()
        has_segments = bool(self.current_project and self.current_segments)
        is_different_video = bool(
            video_path is not None
            and self.tts_view.is_auto_stt_enabled()
            and (self.current_project is None or self.current_project.name != video_path.stem)
        )
        has_untranslated = has_segments and any(
            not (s.translated_text or "").strip() for s in self.current_segments
        )

        # Nếu chưa có SRT hoặc vừa đổi sang video mới -> luôn bắt đầu từ Bước 1: Lấy SRT -> Dịch -> Tạo giọng khớp SRT -> Ghép video
        if (not has_segments) or is_different_video:
            if video_path is not None:
                self._run_auto_video_dub_pipeline(video_path=video_path, params=params, force_extract=is_different_video)
                return
            QMessageBox.information(
                self,
                "Chưa có dữ liệu",
                "Vui lòng chọn video hoặc nhập tệp phụ đề trước.",
            )
            return

        # Nếu đã có phụ đề nhưng chưa dịch và đang bật "Tự động dịch" -> dịch rồi tạo giọng khớp SRT & ghép video
        if has_untranslated and self.tts_view.is_auto_translate_enabled():
            self._run_auto_video_dub_pipeline(video_path=None, params=params, force_extract=False)
            return

        self._run_smart_dubbing(params=params, target_indices=None, only_failed=False)

    def _run_auto_video_dub_pipeline(
        self,
        video_path: Path | None,
        params: DubAudioParams,
        force_extract: bool = False,
    ) -> None:
        """Quy trình tự động 4 bước: Lấy SRT -> Dịch SRT -> Tạo giọng local khớp SRT -> Ghép vào video MP4."""
        provider_id = str(self.translate_view.provider_combo.currentData() or "")
        model_id = str(self.translate_view.model_combo.currentData() or "")
        src_lang = self.tts_view.selected_source_language()
        auto_tr = self.tts_view.is_auto_translate_enabled()
        vid_id = self.tts_view.current_video_id()
        active_video = video_path or self.tts_view.current_video_path()
        mix_cfg = self.tts_view.current_mix_config()
        burn_sub = self.tts_view.subtitle_burn_enabled()
        sub_style = self.tts_view.build_subtitle_force_style()
        compute_mode = str(self.config.get("compute_mode", "gpu"))

        state: dict[str, object] = {
            "project": self.current_project,
            "segments": list(self.current_segments),
            "voice_map": dict(self.current_voice_map),
            "used_provider": provider_id,
        }

        def _scale_progress(progress, start_pct: int, end_pct: int, prefix: str):
            span = max(1, end_pct - start_pct)

            def _cb(cur: int, tot: int, msg: str) -> None:
                ratio = (cur / tot) if tot and tot > 0 else 0.0
                pct = start_pct + int(min(1.0, max(0.0, ratio)) * span)
                progress(pct, 100, f"{prefix}: {msg}" if msg else prefix)

            return _cb

        def _resolve_translate_provider():
            # 1. Nếu người dùng đã cấu hình Gemini API Key ở tab Dịch -> dùng Google AI Studio API
            if provider_id == "gemini":
                try:
                    prov = self.registry.get_translate_provider("gemini")
                    chk = prov.check_connection()
                    if chk.status == ConnectionStatus.CONNECTED:
                        return prov, model_id, "gemini"
                except Exception:
                    pass

            # 2. Luôn ưu tiên gửi trực tiếp lên Google AI Studio (Gemini Web Bridge)
            from connectors.gemini_web.server import get_active_base_url, start_background_server

            if not start_background_server(wait_ready_sec=4.0):
                raise RuntimeError(
                    "Không thể khởi động cầu nối Google AI Studio nội bộ. Vui lòng thử lại."
                )
            base_url = get_active_base_url()
            try:
                import httpx

                r = httpx.get(f"{base_url}/api/status", timeout=3.0)
                st = r.json() if r.status_code == 200 else {}
            except Exception as exc:
                raise RuntimeError(f"Không thể kiểm tra trạng thái Google AI Studio: {exc}") from exc

            if not st.get("logged_in"):
                raise RuntimeError(
                    "CHUA_DANG_NHAP_AI_STUDIO: Chưa đăng nhập Google AI Studio.\n"
                    "Hãy đăng nhập trong cửa sổ Google AI Studio vừa mở, sau đó bấm 'Bắt đầu xử lý' để tiếp tục dịch & lồng tiếng (SRT đã được lưu sẵn)."
                )

            prov = self.registry.get_translate_provider("gemini_web")
            use_m = model_id if (provider_id == "gemini_web" and model_id) else "gemini-web-active"
            return prov, use_m, "gemini_web"

        def _job(control, progress):
            control.check_point()
            project: Project | None = state["project"]  # type: ignore[assignment]
            segments: list[Segment] = state["segments"]  # type: ignore[assignment]
            voice_map: dict[str, CharacterVoiceConfig] = state["voice_map"]  # type: ignore[assignment]

            # ===== BƯỚC 1: LẤY SRT TỪ VIDEO =====
            if video_path is not None and (force_extract or not segments):
                progress(2, 100, f"Bước 1/4 · Đang lấy phụ đề SRT từ {video_path.name}...")
                out_srt = self.config.resolve_path("export_dir") / "extracted_srt" / f"{video_path.stem}.srt"
                embedded = self.video_extractor.probe_subtitle_streams(video_path)
                if embedded:
                    srt_path = self.video_extractor.extract_embedded_srt(
                        video_path,
                        embedded[0].stream_index,
                        out_srt,
                        on_progress=_scale_progress(progress, 2, 35, "Bước 1/4 · Tách phụ đề nhúng SRT"),
                    )
                else:
                    models = self.video_extractor.list_available_whisper_models()
                    model_ref = models[0][1] if models else "small"
                    srt_path = self.video_extractor.transcribe_to_srt(
                        media_path=video_path,
                        output_srt=out_srt,
                        model_ref=model_ref,
                        language=src_lang,
                        control=control,
                        on_progress=_scale_progress(progress, 2, 35, "Bước 1/4 · Bóc băng lấy SRT (Whisper)"),
                    )

                doc = load_subtitle(srt_path)
                if not doc.segments:
                    raise RuntimeError("Không nhận dạng được lời thoại nào trong video.")

                project = self.db.create_project(
                    Project(
                        name=video_path.stem,
                        source_path=str(srt_path),
                        source_format=doc.format,
                        ass_header=doc.ass_header,
                    )
                )
                assert project.id is not None
                self.db.replace_segments(project.id, doc.segments)
                segments = self.db.list_segments(project.id)
                voice_map = self.db.list_character_voices(project.id)
                state["project"] = project
                state["segments"] = segments
                state["voice_map"] = voice_map

            if project is None or project.id is None or not segments:
                raise RuntimeError("Không có dữ liệu phụ đề để xử lý.")

            # ===== BƯỚC 2: DỊCH PHỤ ĐỀ TỰ ĐỘNG =====
            untranslated = [s for s in segments if not (s.translated_text or "").strip()]
            if auto_tr and untranslated:
                control.check_point()
                prov, use_model, used_pid = _resolve_translate_provider()
                state["used_provider"] = used_pid
                tr_label = "Google AI Studio (Gemini Web)" if used_pid == "gemini_web" else used_pid
                progress(36, 100, f"Bước 2/4 · Đang gửi {len(untranslated)} câu lên {tr_label}...")

                pid = project.id
                glossary = self.db.list_glossary(pid)
                pronouns = self.db.list_pronouns(pid)
                tr_pipeline = TranslatePipeline(
                    batch_size=int(self.config.get("translate_batch_size", 15)),
                    context_window=int(self.config.get("translate_context_window", 3)),
                    max_retries=int(self.config.get("translate_max_retries", 2)),
                )

                def _on_seg_tr(seg: Segment) -> None:
                    try:
                        self.tts_view.tracks_bridge.on_segment_translated(vid_id, seg, auto_save=True)
                    except Exception:
                        pass

                def _save_batch(saved_segs: list[Segment]) -> None:
                    for s in saved_segs:
                        self.db.update_segment(s)

                tr_pipeline.translate_segments(
                    provider=prov,
                    segments=segments,
                    glossary=glossary,
                    pronouns=pronouns,
                    model=use_model,
                    indices=None,
                    skip_completed=True,
                    control=control,
                    on_progress=_scale_progress(progress, 36, 65, "Bước 2/3 · Dịch phụ đề"),
                    on_batch_saved=_save_batch,
                    on_segment_translated=_on_seg_tr,
                )
                for s in segments:
                    self.db.update_segment(s)

            # Lưu file SRT tiếng Việt đã dịch ngay trong thư mục xuất của dự án
            export_root = self.config.resolve_path("export_dir") / project.name
            export_root.mkdir(parents=True, exist_ok=True)
            vi_srt_path = export_root / f"{project.name}_vi.srt"
            export_subtitle(
                SubtitleDocument(
                    format="srt",
                    source_path=str(vi_srt_path),
                    segments=segments,
                ),
                vi_srt_path,
                use_translated=True,
            )

            # ===== BƯỚC 3: LỒNG TIẾNG AI LOCAL (TTS) KHỚP THỜI GIAN SRT & GHÉP TIMELINE =====
            control.check_point()
            progress(66, 100, f"Bước 3/4 · Đang tạo giọng local khớp SRT ({len(segments)} câu)...")
            lines_dir = export_root / "dub_lines"
            merged_path = export_root / f"{project.name}_dubbed.wav"
            default_voice = self._default_dub_voice()

            engine = SmartDubbingEngine(
                cache=self.cache,
                audio_engine=self.audio_engine,
                speed_min=float(self.config.get("tts_speed_min", 0.5)),
                speed_max=float(self.config.get("tts_speed_max", 2.0)),
            )

            def _on_line_saved(seg: Segment) -> None:
                try:
                    self.db.update_segment(seg)
                except Exception:
                    pass
                try:
                    vcfg = voice_map.get(seg.speaker_id, default_voice)
                    self.tts_view.tracks_bridge.on_segment_synthesized(
                        vid_id,
                        seg,
                        voice_id=vcfg.voice_id,
                        provider_id=vcfg.provider_id,
                        auto_save=True,
                    )
                except Exception:
                    pass

            stats = engine.synthesize_batch_resilient(
                provider_resolver=self.registry.get_tts_provider,
                segments=segments,
                voice_map=voice_map,
                default_voice=default_voice,
                params=params,
                output_dir=lines_dir,
                indices=None,
                compute_mode=compute_mode,
                clone_consent_confirmed=self.clone_consent_confirmed,
                control=control,
                on_progress=_scale_progress(progress, 66, 86, "Bước 3/4 · Lồng tiếng AI"),
                on_line_saved=_on_line_saved,
            )

            clips = [
                (s.start_ms, Path(s.tts_audio_path), s.index)
                for s in segments
                if s.tts_audio_path and Path(s.tts_audio_path).is_file()
            ]
            out_merged: Path | None = None
            out_video: Path | None = None
            if clips:
                out_merged = self.audio_engine.merge_segments_to_timeline(
                    clips,
                    merged_path,
                    control=control,
                    on_progress=_scale_progress(progress, 86, 92, "Bước 3/4 · Ghép âm thanh"),
                )
                # ===== BƯỚC 4: PHỐI ÂM & GHÉP GIỌNG LỒNG VÀO VIDEO MP4 =====
                if active_video is not None and out_merged is not None and out_merged.is_file():
                    control.check_point()
                    progress(93, 100, "Bước 4/4 · Đang phối âm & ghép giọng lồng vào video MP4...")
                    mixed_wav = export_root / f"{project.name}_mixed_final.wav"
                    mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)
                    final_audio = mixer.mix_final_audio(
                        dub_wav=out_merged,
                        output_wav=mixed_wav,
                        mix=mix_cfg,
                        video_path=active_video,
                        normalize=True,
                    )
                    out_mp4 = export_root / f"{project.name}_dubbed.mp4"
                    exporter = DubExporter(audio_engine=self.audio_engine)
                    exp_opts = DubExportOptions(
                        export_format="mp4_with_sub" if burn_sub else "mp4",
                        subtitle_srt_path=str(vi_srt_path) if burn_sub else "",
                        subtitle_force_style=sub_style if burn_sub else "",
                    )
                    out_video = exporter.export(
                        mixed_wav=final_audio,
                        output_path=out_mp4,
                        options=exp_opts,
                        video_path=active_video,
                        segments=segments,
                    )
                    progress(100, 100, f"Hoàn tất ghép video: {out_mp4.name}")
            return project, segments, voice_map, stats, out_merged, out_video

        def _sync_ui_state(project: Project | None, segments: list[Segment], voice_map: dict[str, CharacterVoiceConfig]) -> None:
            if project is not None:
                self.current_project = project
                self.current_segments = segments
                self.current_voice_map = voice_map
                self.lbl_active_project.setText(
                    f"Dự án: <b>{project.name}</b> ({len(segments)} dòng)"
                )
                self._refresh_projects()
                self.translate_view.set_segments(segments)
                self.tts_view.set_data(segments, voice_map)
                self.review_view.set_default_movie_title(project.name)

        def _done(result):
            project, segments, voice_map, stats, out_merged, out_video = result
            for s in segments:
                self.db.update_segment(s)
            if out_video is not None and out_video.is_file():
                self.tts_view.video_player.load_video(out_video)
                self.tts_view.set_merged_output(out_video)
                self.tts_view.lbl_video_status.setText(f"{out_video.name} · Đã ghép giọng lồng")
            elif out_merged is not None:
                self.tts_view.set_merged_output(out_merged)
            # Nạp lại dữ liệu & Auto-Tracks SAU load_video để Timeline luôn hiển thị đủ clip phụ đề + giọng lồng
            _sync_ui_state(project, segments, voice_map)
            if stats.failed > 0:
                QMessageBox.warning(
                    self,
                    "Hoàn tất có câu lỗi",
                    f"Đã bóc băng, dịch và tạo giọng {stats.completed}/{stats.total} câu (có {stats.failed} câu lỗi).\n"
                    "Bạn có thể bấm 'Chạy lại dòng lỗi' để thử lại các câu bị lỗi.",
                )
            elif out_video is not None and out_video.is_file():
                QMessageBox.information(
                    self,
                    "Hoàn tất ghép video lồng tiếng",
                    f"Đã lấy SRT, dịch, tạo giọng local (Piper) và ghép vào video:\n{out_video}",
                )

        def _failed(err_msg: str):
            _sync_ui_state(
                state.get("project"),  # type: ignore[arg-type]
                state.get("segments") or [],  # type: ignore[arg-type]
                state.get("voice_map") or {},  # type: ignore[arg-type]
            )
            clean_msg = err_msg.split("\nTraceback (most recent call last):")[0].strip()
            if "CHUA_DANG_NHAP_AI_STUDIO" in clean_msg:
                clean_msg = clean_msg.replace("CHUA_DANG_NHAP_AI_STUDIO:", "").strip()
                self.open_gemini_web_bridge_window()
                QMessageBox.information(
                    self,
                    "Cần đăng nhập Google AI Studio",
                    clean_msg,
                )
                return
            QMessageBox.warning(
                self,
                "Lỗi quy trình tự động",
                f"Quy trình lấy SRT → dịch (Google AI Studio) → lồng tiếng gặp lỗi:\n\n{clean_msg}",
            )

        title = f"Tự động xử lý: {video_path.name}" if video_path is not None else "Dịch & Lồng tiếng AI tự động"
        try:
            self.task_manager.submit(title, _job, on_finished=_done, on_failed=_failed)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Đang bận", str(exc))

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

    def start_separate_vocals(self, video_path: Path) -> None:
        out_dir = self.config.resolve_path("export_dir") / (self.current_project.name if self.current_project else "dubbing") / "separated"
        mixer = VocalSeparatorAndMixer(audio_engine=self.audio_engine)

        def _job(_control, progress):
            vocals_wav, bgm_wav, note = mixer.separate_vocals_and_bgm(video_path, out_dir, on_progress=progress)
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
        proj_name = self.current_project.name if self.current_project else "dubbing"
        export_root = self.config.resolve_path("export_dir") / proj_name
        merged_dub = self.tts_view._merged_output or (export_root / f"{proj_name}_dubbed.wav")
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
                if not export_opts.subtitle_force_style:
                    export_opts.subtitle_force_style = self.tts_view.build_subtitle_force_style()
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
            if play_path.suffix.lower() != ".wav" and self.audio_engine.is_ffmpeg_available():
                import subprocess

                wav_tmp = Path(tempfile.gettempdir()) / f"{play_path.stem}_preview.wav"
                ff = self.audio_engine._resolve_ffmpeg()
                if ff:
                    proc = subprocess.run(
                        [ff, "-y", "-i", str(play_path), "-ar", "24000", "-ac", "1", str(wav_tmp)],
                        capture_output=True,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    if proc.returncode == 0 and wav_tmp.exists():
                        play_path = wav_tmp
            if play_path.suffix.lower() == ".wav":
                try:
                    import winsound

                    winsound.PlaySound(str(play_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                    return
                except Exception:
                    pass
        QMessageBox.information(self, "Tệp âm thanh", f"Đã tạo âm thanh tại:\n{path}")

    # --- Review Phim AI ---
    def start_review_generation(
        self,
        provider_id: str,
        model_id: str,
        style: str,
        target_minutes: int,
        movie_title: str,
        user_notes: str,
    ) -> None:
        if not self.current_segments:
            QMessageBox.information(self, "Chưa có phụ đề", "Vui lòng mở dự án hoặc tách SRT từ video trước.")
            return
        try:
            provider = self.registry.get_translate_provider(provider_id)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhà cung cấp AI", str(exc))
            return

        def _job(control, progress):
            return self.review_pipeline.generate_review_script(
                provider=provider,
                segments=self.current_segments,
                style=style,
                target_minutes=target_minutes,
                model=model_id,
                movie_title=movie_title or (self.current_project.name if self.current_project else ""),
                user_notes=user_notes,
                control=control,
                on_progress=progress,
            )

        def _done(script: ReviewScript):
            self.review_view.set_script(script)

        try:
            self.task_manager.submit("Tạo kịch bản Review Phim AI", _job, on_finished=_done)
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
        """Tự động chuyển Tab Dịch & Review Phim AI sang Google AI Studio (Gemini Web :2052) khi đã đăng nhập."""
        idx = self.translate_view.provider_combo.findData("gemini_web")
        if idx >= 0:
            self.translate_view.provider_combo.setCurrentIndex(idx)
            self.translate_view.reload_models()
        self.review_view._cfg_provider_id = "gemini_web"
        self.review_view._cfg_model_id = "gemini-web-default"
        self.review_view._update_cfg_summary()
        self.lbl_task_status.setText("Đã kết nối Google AI Studio · Tab Dịch & Review Phim AI tự động gửi lên Gemini Web (:2052).")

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
            self.lbl_task_status.setText("Đang mở cửa sổ đăng nhập Google AI Studio (./data/google_profile)...")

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
        self.review_view.save_queue_state()
        self.review_view.stop_playback()
        self.chrome_connector.close_all()
        if getattr(self, "_gemini_web_win", None) is not None:
            try:
                self._gemini_web_win.close()
            except Exception:
                pass
        super().closeEvent(event)


def run_app() -> int:
    import ctypes
    import os
    from PySide6.QtCore import QTimer
    from ui.widgets.splash_screen import Demo98PixelSplashScreen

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

    splash: Demo98PixelSplashScreen | None = None
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        app_ver = str(load_app_version().get("version", "2.4.0"))
        splash = Demo98PixelSplashScreen(app_version=app_ver)
        splash.set_progress(15)
        splash.show()
        app.processEvents()

    win = HVSubMainWindow()
    if splash is not None:
        splash.set_progress(100)
        app.processEvents()
    win.show()
    if splash is not None:
        QTimer.singleShot(420, splash.close)

    # Khởi chạy Local Gemini Web Bridge (:2052) bất đồng bộ SAU khi cửa sổ chính đã hiển thị
    # để lỗi mạng / xung đột cổng không bao giờ chặn khởi động giao diện chính!
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        def _boot_bridge_async() -> None:
            try:
                from connectors.gemini_web.server import start_background_server

                start_background_server(wait_ready_sec=0.0)
            except Exception:
                pass

        QTimer.singleShot(500, _boot_bridge_async)

    return app.exec()
