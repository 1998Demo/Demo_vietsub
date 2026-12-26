from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.bridge import AutoTracksBridge
from core.dub_preview_sync import TimelineDubAudioSyncer, VUMeterBar
from core.dubbing import (
    DUB_EMOTIONS,
    EXPORT_FORMATS,
    MIX_MODES,
    SYNC_MODES,
    VOICE_CATEGORIES,
    CastingPreset,
    DubAudioParams,
    DubExportOptions,
    DubMixConfig,
    DubVoiceProfile,
    VoiceLibraryManager,
    get_audio_sep_model_status,
    get_diarization_model_status,
)
from core.hv_tracks import AutoTrackCue, SyncIssue, make_cue_id, make_video_id
from core.models import CharacterVoiceConfig, Segment
from core.subtitle_io import ms_to_srt_time
from ui.icons import get_icon_manager, make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.premium_ui_kit import show_toast
from ui.widgets.ai_processing_card import AIProcessingCard
from ui.widgets.color_grade import ColorFilterPanel
from ui.widgets.compact_ui import CompactSliderRow
from ui.widgets.cue_inspector_card import CueInspectorCard
from ui.widgets.dual_subtitle_bar import DualSubtitleInlineBar
from ui.widgets.dub_tool_panels import (
    OverlayStudioPanel,
    SubtitleStudioPanel,
    ThumbnailStudioPanel,
    WatermarkStudioPanel,
)
from ui.widgets.resizable_panels import ProSplitter
from ui.widgets.robot_assistant import AIAssistantPanel
from ui.widgets.source_video_panel import SourceVideoComparisonPanel
from ui.widgets.studio_tool_rail import DMTextEffectQuickPanel, StudioToolRail
from ui.widgets.sub_mask_panel import SubMaskPanel
from ui.widgets.text_studio import TextStudioPanel
from ui.widgets.video_player import VideoTimelinePlayer
from ui.widgets.video_queue_panel import VideoQueuePanel

_VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".ts", ".flv"}


class _AccordionGroup(QFrame):
    """Nhóm tùy chọn có thể thu gọn / mở rộng mượt mà (không nhấp nháy)."""

    def __init__(self, title: str, icon_name: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DubAccordionCard")
        self.setStyleSheet(
            "QFrame#DubAccordionCard { background-color: #151619; border: 1px solid #303236; border-radius: 10px; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(4)

        self.btn_hdr = QPushButton(f"  {title}")
        self.btn_hdr.setIcon(make_svg_icon(icon_name, "#D4D4DC", 16))
        self.btn_hdr.setIconSize(QSize(16, 16))
        self.btn_hdr.setCheckable(True)
        self.btn_hdr.setChecked(expanded)
        self.btn_hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hdr.setStyleSheet(
            "QPushButton { background: transparent; border: none; text-align: left; font-size: 12.5px; "
            "font-weight: 700; color: #F5F5F5; padding: 3px 2px; }"
        )
        self.btn_hdr.toggled.connect(self._on_toggled)
        outer.addWidget(self.btn_hdr)

        self.body = QWidget()
        self.body.setStyleSheet("background: transparent;")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(2, 2, 2, 2)
        self.body_layout.setSpacing(5)
        self.body.setVisible(expanded)
        outer.addWidget(self.body)

    def _on_toggled(self, checked: bool) -> None:
        self.body.setVisible(checked)


class TTSView(QWidget):
    """Studio Lồng tiếng AI thiết kế lại theo bố cục tham chiếu:
    - Panel tùy chọn bên trái (320px, kéo giãn) với 4 nhóm Accordion:
      1) Tùy chọn xử lý  2) Nâng cao (mặc định thu gọn)  3) Phụ đề & Nhạc nền  4) Hàng đợi video.
    - Khu vực trung tâm: Thanh công cụ Video phía trên -> Vùng Kéo-thả / Video Preview + Timeline / Bảng Lời thoại 11 cột.
    - Thanh Phối âm 3 kênh (Âm thanh gốc 20% · Giọng lồng 100% · Nhạc nền 15%).
    - Footer cố định (Trạng thái · Tỷ lệ · Độ phân giải · FPS · Áp dụng · Bắt đầu xử lý).
    - Bảng cấu hình Giọng & Phân vai (4 tab Compact UI) ẩn/hiện bên phải khi cần.
    """

    import_srt_requested = Signal(Path)
    sync_from_translate_requested = Signal()
    segment_text_edited = Signal(int, str)
    voice_map_updated = Signal(dict)
    dub_selected_requested = Signal(list, object)          # (row_indices, DubAudioParams)
    dub_all_requested = Signal(object)                     # DubAudioParams
    dub_failed_requested = Signal(object)                  # DubAudioParams
    clone_voice_save_requested = Signal(str, Path, float, float, bool, bool)
    separate_vocals_requested = Signal(Path)
    export_dub_requested = Signal(object, object, object, Path)
    retranslate_cue_requested = Signal(int)  # row index for single-line re-translation
    video_changed = Signal(Path)  # phát khi nạp video mới để MainWindow cô lập Project/Video ID
    auto_pipeline_requested = Signal(Path)  # nút "Dịch & Lồng tiếng tự động"
    diarize_requested = Signal(Path)  # phân vai nhân vật theo âm thanh gốc
    ai_separate_requested = Signal(Path, object)  # (video_path, SeparationOptions)
    play_audio_file_requested = Signal(Path)
    ai_pause_toggled = Signal(bool)
    ai_stop_requested = Signal()
    qa_action_requested = Signal(str)  # rescan_speech | fill_missing_trans | polish_natural | check_pronouns | check_meaning | align_timing
    translation_quality_mode_changed = Signal(str)  # fast | high | deep
    # 6 tín hiệu mở cửa sổ cấu hình AI THỦ CÔNG độc lập (Chế độ Manual AI Video Editor · §01–§14)
    manual_extract_requested = Signal()
    manual_translate_requested = Signal()
    manual_review_requested = Signal()
    manual_dubbing_requested = Signal()
    manual_error_fix_requested = Signal()
    manual_export_requested = Signal()

    def __init__(
        self,
        on_open_voice_by_id: Callable[[], None],
        on_preview_row: Callable[[int], None],
        on_synthesize_all: Callable[[], None],
        on_speaker_edited: Callable[[int, str], None],
        registry: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.on_open_voice_by_id = on_open_voice_by_id
        self.on_preview_row = on_preview_row
        self.on_synthesize_all = on_synthesize_all
        self.on_speaker_edited = on_speaker_edited
        self.registry = registry
        self.voice_lib = VoiceLibraryManager(registry) if registry is not None else None

        self._segments: list[Segment] = []
        self._voice_map: dict[str, CharacterVoiceConfig] = {}
        self._merged_output: Path | None = None
        self._video_path: Path | None = None
        self._predub_audio_path: Path | None = None
        self._bgm_path: Path | None = None
        self._suppress_edit = False
        self._all_voices: list[DubVoiceProfile] = []
        self._casting_mode: str = "multi"
        self._mix_cfg = DubMixConfig(orig_voice_pct=20, ai_voice_pct=100, bgm_pct=15)
        self._clone_src_path: Path | None = None

        # Lưu mức âm lượng trước khi Mute cho 3 kênh mixer độc lập
        self._orig_last = 20
        self._dub_last = 100
        self._bgm_last = 15
        self._duck_red_pct = 70
        self._duck_att_ms = 150
        self._duck_rel_ms = 500
        self._option_checkboxes: dict[str, QCheckBox] = {}
        self.active_panel: str | None = None
        self._panel_indices: dict[str, int] = {}

        # Auto-Tracks Bridge (luồng dịch + TTS tự động đổ xuống Timeline từng câu)
        self.tracks_bridge = AutoTracksBridge(parent=self)
        self.dub_syncer = TimelineDubAudioSyncer(parent=self)
        self._current_video_id: str = "default_project"
        self._selected_cue_id: str = ""
        self._sync_issues: list[SyncIssue] = []
        self._issue_cursor: int = 0
        self._cue_loop_active: bool = False
        self._cue_audio_out = QAudioOutput(self)
        self._cue_player = QMediaPlayer(self)
        self._cue_player.setAudioOutput(self._cue_audio_out)
        self._cue_player.mediaStatusChanged.connect(self._on_cue_player_status)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        # ===== BỐ CỤC CHÍNH DM TOOL: VIDEO GỐC TRÁI (18-20%) | DRAWER | PREVIEW + TIMELINE | CỘT PHẢI (XỬ LÝ AI / TRỢ LÝ AI) =====
        studio_row = QHBoxLayout()
        studio_row.setContentsMargins(0, 0, 0, 0)
        studio_row.setSpacing(6)

        # Giữ thuộc tính tool_rail ở trạng thái ẩn để tương thích ngược; các công cụ chỉnh sửa nằm ở hàng ngang phía trên Timeline
        self.tool_rail = StudioToolRail()
        self.tool_rail.setVisible(False)

        _ff_cfg = getattr(self.registry, "config", None) if self.registry is not None else None
        _ff_path = str(_ff_cfg.get("ffmpeg_path", "ffmpeg") or "ffmpeg") if _ff_cfg is not None else "ffmpeg"
        self.source_video_panel = SourceVideoComparisonPanel(ffmpeg_path=_ff_path)
        self.source_video_panel.collapse_requested.connect(self._collapse_source_video_panel)
        self.source_video_panel.sync_toggled.connect(self._on_source_sync_toggled)
        self.source_video_panel.source_seek_requested.connect(self._on_source_seek_requested)
        self.source_video_panel.source_play_toggled.connect(self._on_source_play_toggled)
        self.source_video_panel.source_audio_activated.connect(self._on_source_audio_activated)

        self.main_splitter = ProSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)

        self.left_panel = self._build_left_accordion_panel()
        self.center_studio = self._build_center_studio()
        self.right_panel = self._build_right_tool_dock()
        self.right_panel.setVisible(False)  # mở khi bấm công cụ nâng cao, mặc định đóng để tối đa Preview

        # Drawer xổ trái cho công cụ khi cần
        self.left_tool_drawer = self._build_left_tool_drawer()
        self.left_tool_drawer.setVisible(False)

        # Cột phải thống nhất 2 tab: Xử lý AI (index 0) | Lời thoại (index 1) | Trợ lý AI (index 2)
        self._cue_versions: dict[int, int] = {}
        self._dirty_cue_rows: set[int] = set()
        self.ai_card = AIProcessingCard()
        self.ai_card.run_requested.connect(self._open_next_manual_dialog)
        self.ai_card.manual_stage_requested.connect(self._on_manual_stage_requested)
        self.ai_card.pause_toggled.connect(self.ai_pause_toggled.emit)
        self.ai_card.stop_requested.connect(self.ai_stop_requested.emit)
        self.ai_card.retry_failed_requested.connect(lambda: self.dub_failed_requested.emit(self.current_audio_params()))
        self.ai_card.preview_play_requested.connect(self._play_dubbed_preview)
        self.ai_card.reinit_preview_requested.connect(self._reinit_preview_audio)
        self.ai_card.reaudit_requested.connect(self.run_full_cue_audit)
        self.ai_card.issue_goto_requested.connect(self._goto_audit_issue)
        self.ai_card.issue_preview_requested.connect(self.on_preview_row)
        self.ai_card.issue_edit_requested.connect(self._edit_audit_issue)
        self.ai_card.issue_retry_requested.connect(self._retry_single_audit_issue)
        # Nối chế độ chất lượng dịch & đủ 11 nút kiểm định chất lượng AI thực tế (§10, §13)
        self.ai_card.quality_mode_changed.connect(self.translation_quality_mode_changed.emit)
        self.ai_card.rescan_speech_requested.connect(lambda: self.qa_action_requested.emit("rescan_speech"))
        self.ai_card.fill_missing_trans_requested.connect(lambda: self.qa_action_requested.emit("fill_missing_trans"))
        self.ai_card.retranslate_selected_requested.connect(self._qa_retranslate_selected)
        self.ai_card.polish_natural_requested.connect(lambda: self.qa_action_requested.emit("polish_natural"))
        self.ai_card.check_pronouns_requested.connect(lambda: self.qa_action_requested.emit("check_pronouns"))
        self.ai_card.check_meaning_requested.connect(lambda: self.qa_action_requested.emit("check_meaning"))
        self.ai_card.regen_voice_requested.connect(self._qa_regen_voice)
        self.ai_card.align_timing_requested.connect(lambda: self.qa_action_requested.emit("align_timing"))
        self.ai_card.preview_selected_requested.connect(self._qa_preview_selected)
        self.ai_card.goto_next_error_requested.connect(self._qa_goto_next_error)
        self.ai_card.undo_edit_requested.connect(self._qa_undo_edit)

        self.cue_inspector = CueInspectorCard()
        self.cue_inspector.switch_to_ai_requested.connect(self.show_right_ai_panel)
        self.cue_inspector.prev_cue_requested.connect(lambda: self._step_cue_inspector(-1))
        self.cue_inspector.next_cue_requested.connect(lambda: self._step_cue_inspector(1))
        self.cue_inspector.text_edited.connect(self._on_inspector_text_edited)
        self.cue_inspector.preview_cue_requested.connect(self.on_preview_row)
        self.cue_inspector.regenerate_cue_requested.connect(self._on_inspector_regen_cue)

        _sec = getattr(self.registry, "secrets", None) if self.registry is not None else None
        _cfg = getattr(self.registry, "config", None) if self.registry is not None else None
        self.ai_assistant_panel = AIAssistantPanel(secrets=_sec, config=_cfg, parent=self)
        self.ai_assistant_panel.closed_or_minimized.connect(self.show_right_ai_panel)

        self.right_context_stack = QStackedWidget()
        self.right_context_stack.addWidget(self.ai_card)             # 0: Xử lý AI
        self.right_context_stack.addWidget(self.cue_inspector)       # 1: Lời thoại
        self.right_context_stack.addWidget(self.ai_assistant_panel)  # 2: Trợ lý AI
        self.right_context_stack.setCurrentIndex(0)

        self.right_column_wrap = QFrame()
        self.right_column_wrap.setObjectName("DM_RightTabbedColumn")
        self.right_column_wrap.setMinimumWidth(300)
        self.right_column_wrap.setMaximumWidth(440)
        self.right_column_wrap.setStyleSheet(
            "QFrame#DM_RightTabbedColumn { background-color: #0C0D12; border: 1px solid #2A2B35; border-radius: 12px; }"
        )
        rc_lay = QVBoxLayout(self.right_column_wrap)
        rc_lay.setContentsMargins(4, 4, 4, 4)
        rc_lay.setSpacing(4)

        tab_bar = QHBoxLayout()
        tab_bar.setContentsMargins(2, 0, 2, 0)
        tab_bar.setSpacing(4)
        self.btn_right_tab_ai = QPushButton("Xử lý AI")
        self.btn_right_tab_ai.setCheckable(True)
        self.btn_right_tab_ai.setChecked(True)
        self.btn_right_tab_ai.setFixedHeight(34)
        self.btn_right_tab_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_tab_ai.clicked.connect(self.show_right_ai_panel)

        self.btn_right_tab_assistant = QPushButton(" Trợ lý AI")
        self.btn_right_tab_assistant.setIcon(make_svg_icon("bot", "#E4E4EC", 16))
        self.btn_right_tab_assistant.setCheckable(True)
        self.btn_right_tab_assistant.setFixedHeight(34)
        self.btn_right_tab_assistant.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_tab_assistant.clicked.connect(self.show_right_assistant_panel)

        tab_bar.addWidget(self.btn_right_tab_ai, 1)
        tab_bar.addWidget(self.btn_right_tab_assistant, 1)
        rc_lay.addLayout(tab_bar)
        rc_lay.addWidget(self.right_context_stack, 1)
        try:
            from ui.widgets.system_perf_panel import SystemPerformancePanel

            self.system_perf_panel = SystemPerformancePanel(
                ffmpeg_path=self.audio_engine._resolve_ffmpeg() if hasattr(self.audio_engine, "_resolve_ffmpeg") else "ffmpeg",
                start_expanded=False,
                compact=True,
                parent=self.right_column_wrap,
            )
            self.system_perf_panel.preview_quality_changed.connect(
                lambda q: self.video_player.video_canvas.set_preview_quality(q)
                if hasattr(self.video_player.video_canvas, "set_preview_quality")
                else None
            )
            rc_lay.addWidget(self.system_perf_panel)
        except Exception:
            self.system_perf_panel = None
        self._refresh_right_tab_styles()

        self.tool_rail.tool_selected.connect(self._on_rail_tool_selected)
        self.tool_rail.robot_toggled.connect(self._toggle_ai_assistant_panel)

        self.main_splitter.addWidget(self.source_video_panel)
        self.main_splitter.addWidget(self.left_tool_drawer)
        self.main_splitter.addWidget(self.center_studio)
        self.main_splitter.addWidget(self.right_panel)
        self.main_splitter.addWidget(self.right_column_wrap)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.setStretchFactor(2, 1)
        self.main_splitter.setStretchFactor(3, 0)
        self.main_splitter.setStretchFactor(4, 0)
        self.main_splitter.setSizes([250, 0, 820, 0, 320])
        self.main_splitter.splitterMoved.connect(self._save_layout_state)
        self._saved_focus_sizes: list[int] | None = None
        studio_row.addWidget(self.main_splitter, 1)
        root.addLayout(studio_row, 1)

        # Phím ESC đóng bảng điều chỉnh khi không đang nhập liệu
        self._esc_sc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._esc_sc.activated.connect(self._on_esc_pressed)

        # ===== FOOTER CỐ ĐỊNH =====
        root.addWidget(self._build_footer())

        # Kết nối Auto-Tracks Bridge & Timeline trực tiếp trên UI Thread
        self.tracks_bridge.subtitle_cue_ready.connect(self._on_bridge_subtitle_ready)
        self.tracks_bridge.audio_cue_ready.connect(self._on_bridge_audio_ready)
        self.tracks_bridge.cue_updated.connect(self._on_bridge_cue_updated)
        self.tracks_bridge.sync_issues_updated.connect(self._on_bridge_sync_issues)

        tl = self.video_player.tracks_widget
        tl.cue_selected.connect(self._on_timeline_cue_selected)
        tl.cue_double_clicked.connect(self._on_timeline_cue_double_clicked)
        tl.cue_timing_edited.connect(self._on_timeline_cue_timing_edited)
        tl.audio_clip_context_action.connect(self._on_audio_clip_context_action)
        tl.batch_deleted.connect(self._on_timeline_batch_deleted)
        tl.batch_cue_action.connect(self._on_timeline_batch_cue_action)
        tl.play_pause_requested.connect(self.video_player.toggle_play)
        tl.save_project_requested.connect(lambda: self.tracks_bridge.store.save_video_state(self._current_video_id))

        # P0: Đồng bộ phát giọng lồng AI, VU Meter & khung đối chiếu Video gốc trực tiếp theo VideoTimelinePlayer
        self.video_player.player.positionChanged.connect(self._on_video_pos_sync_dub)
        self.video_player.player.durationChanged.connect(lambda _d: self._sync_ai_card_video_header())
        self.video_player.player.playbackStateChanged.connect(self._on_preview_playback_state_changed)
        self.dub_syncer.vu_levels_updated.connect(self._on_vu_levels_updated)
        if hasattr(self.dub_syncer, "player_error"):
            self.dub_syncer.player_error.connect(
                lambda msg: self.ai_card.set_preview_audio_status(False, msg)
            )

        # P0: Nối 2 chiều đầy đủ cả 6 Studio chỉnh sửa (Text, Che Sub, Bộ lọc, Phụ đề, Watermark, Lớp phủ) <-> VideoPreviewCanvas <-> Timeline
        self._wire_all_editing_studios()

        self._sync_mixer_to_dub_syncer()
        self._refresh_voice_library()
        self._restore_layout_state()

    def _build_left_tool_drawer(self) -> QFrame:
        """Drawer xổ mượt bên trái cho 4 công cụ chính (Bộ lọc · Text · Che sub · Lớp phủ) + Tùy chọn xử lý."""
        drawer = QFrame()
        drawer.setObjectName("DM_LeftToolDrawer")
        drawer.setMinimumWidth(264)
        drawer.setMaximumWidth(360)
        drawer.setStyleSheet(
            "QFrame#DM_LeftToolDrawer {"
            "  background-color: #111116; border: 1px solid #23232C; border-radius: 12px;"
            "}"
        )
        dl = QVBoxLayout(drawer)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)

        hdr = QFrame()
        hdr.setFixedHeight(40)
        hdr.setStyleSheet("background: transparent; border-bottom: 1px solid #22222A;")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 4, 8, 4)
        self._drawer_title = QLabel("Text")
        self._drawer_title.setStyleSheet("color: #FAFAFA; font-size: 14px; font-weight: 700; border: none;")
        btn_close = QPushButton("«")
        btn_close.setFixedSize(26, 26)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setToolTip("Thu gọn thanh công cụ để tối đa hóa Preview")
        btn_close.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #A1A1AA; font-size: 15px; font-weight: 700; }"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        btn_close.clicked.connect(lambda: self._on_rail_tool_selected(""))
        hl.addWidget(self._drawer_title)
        hl.addStretch()
        hl.addWidget(btn_close)
        dl.addWidget(hdr)

        self._drawer_stack = QStackedWidget()
        self._drawer_indices: dict[str, int] = {}

        # Chỉ đặt bảng Tùy chọn/Hàng đợi vào drawer trái; KHÔNG đánh cắp các panel Text/Bộ lọc/Che sub/Lớp phủ khỏi right_tool_stack!
        self._drawer_indices["options"] = self._drawer_stack.addWidget(self.left_panel)

        dl.addWidget(self._drawer_stack, 1)
        return drawer

    def _on_rail_tool_selected(self, key: str) -> None:
        titles = {
            "filter": "Bộ lọc màu",
            "text": "T  Text",
            "sub_mask": "Che phụ đề",
            "overlay": "Lớp phủ",
            "options": "Tùy chọn xử lý & Hàng đợi",
        }
        if not key or key not in self._drawer_indices:
            self.left_tool_drawer.setVisible(False)
            self.tool_rail.set_active_tool("")
            return
        self._drawer_title.setText(titles.get(key, key))
        self._drawer_stack.setCurrentIndex(self._drawer_indices[key])
        self.left_tool_drawer.setVisible(True)
        self.tool_rail.set_active_tool(key)
        # Nếu mở công cụ trái khi Trợ lý AI chưa ghim -> thu Trợ lý để tránh che nhau (§3.2)
        if hasattr(self, "ai_assistant_panel") and self.ai_assistant_panel.isVisible() and not self.ai_assistant_panel.is_pinned:
            self.ai_assistant_panel.setVisible(False)
            self.tool_rail.btn_robot.setChecked(False)

    def _toggle_ai_assistant_panel(self) -> None:
        if self.right_context_stack.currentIndex() == 2:
            self.show_right_ai_panel()
        else:
            self.show_right_assistant_panel()

    def _refresh_right_tab_styles(self) -> None:
        if not hasattr(self, "btn_right_tab_ai"):
            return
        is_assist = self.right_context_stack.currentIndex() == 2
        self.btn_right_tab_ai.setChecked(not is_assist)
        self.btn_right_tab_assistant.setChecked(is_assist)
        act_qss = (
            "QPushButton { background-color: transparent; color: #F5F6FA; "
            "border: none; border-bottom: 2.5px solid #FF1744; border-radius: 0px; font-size: 13px; font-weight: 700; }"
        )
        idle_qss = (
            "QPushButton { background-color: transparent; color: #A0A3B1; "
            "border: none; border-bottom: 1px solid #2A2B35; border-radius: 0px; font-size: 13px; font-weight: 600; }"
            "QPushButton:hover { color: #F5F6FA; }"
        )
        self.btn_right_tab_ai.setStyleSheet(idle_qss if is_assist else act_qss)
        self.btn_right_tab_assistant.setStyleSheet(act_qss if is_assist else idle_qss)

    def show_right_ai_panel(self) -> None:
        self.right_context_stack.setCurrentIndex(0)
        self._refresh_right_tab_styles()

    def show_right_assistant_panel(self) -> None:
        self.right_context_stack.setCurrentIndex(2)
        self._refresh_right_tab_styles()

    def _collapse_source_video_panel(self) -> None:
        # Thu gọn khung Video gốc nhường chỗ cho Preview (không dừng tác vụ AI)
        self.source_video_panel.setVisible(False)
        self.source_video_panel.player.pause()
        if hasattr(self, "btn_open_source_video"):
            self.btn_open_source_video.setVisible(True)

    def _expand_source_video_panel(self) -> None:
        self.source_video_panel.setVisible(True)
        if hasattr(self, "btn_open_source_video"):
            self.btn_open_source_video.setVisible(False)
        if self.source_video_panel.is_sync_enabled and self._video_path is not None:
            is_playing = self.video_player.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            self.source_video_panel.sync_from_preview(self.video_player.player.position(), is_playing, force_seek=True)

    def _on_source_sync_toggled(self, enabled: bool) -> None:
        if enabled and self._video_path is not None:
            # Bật lại Đồng bộ Preview -> bám ngay vị trí & trạng thái phát của Preview
            self.source_video_panel.set_muted_silent(True)
            is_playing = self.video_player.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            self.source_video_panel.sync_from_preview(self.video_player.player.position(), is_playing, force_seek=True)

    def _on_source_seek_requested(self, pos_ms: int) -> None:
        if self._video_path is not None:
            self.video_player.player.setPosition(max(0, int(pos_ms)))

    def _on_source_play_toggled(self, playing: bool) -> None:
        if self._video_path is None:
            return
        if playing:
            self.video_player.player.play()
        else:
            self.video_player.player.pause()

    def _on_source_audio_activated(self) -> None:
        # Chỉ phát 1 đường âm thanh tại một thời điểm: mở loa Video gốc -> tắt loa Preview
        self.video_player.audio_output.setMuted(True)

    def _on_preview_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.dub_syncer.on_playback_state_changed(state)
        if hasattr(self, "source_video_panel") and self.source_video_panel.isVisible() and self.source_video_panel.is_sync_enabled:
            is_playing = state == QMediaPlayer.PlaybackState.PlayingState
            self.source_video_panel.sync_from_preview(self.video_player.player.position(), is_playing)

    def show_right_cue_panel(self, row_idx: int) -> None:
        if row_idx < 0 or row_idx >= len(self._segments):
            return
        seg = self._segments[row_idx]
        ver = self._cue_versions.get(row_idx, 1)
        vcfg = self._voice_map.get(seg.speaker_id)
        vlabel = vcfg.voice_id if vcfg is not None else (seg.speaker_id or "Mặc định")
        self.cue_inspector.load_cue(
            row_idx=row_idx,
            total_rows=len(self._segments),
            cue_id=str(getattr(seg, "id", row_idx)),
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            text=seg.translated_text or seg.source_text or "",
            voice_label=vlabel,
            dirty=row_idx in self._dirty_cue_rows,
            content_version=ver,
        )
        self.right_context_stack.setCurrentIndex(1)

    def _step_cue_inspector(self, delta: int) -> None:
        nxt = self.cue_inspector._row_idx + int(delta)
        if 0 <= nxt < len(self._segments):
            self.show_right_cue_panel(nxt)
            self.video_player.seek_ms(self._segments[nxt].start_ms)

    def _on_inspector_text_edited(self, row_idx: int, new_text: str, version: int, sync_subtitle: bool) -> None:
        if not (0 <= row_idx < len(self._segments)):
            return
        self._cue_versions[row_idx] = version
        self._dirty_cue_rows.add(row_idx)
        seg = self._segments[row_idx]
        seg.translated_text = new_text
        cid = make_cue_id(seg.index, getattr(seg, "id", None))
        self.tracks_bridge.mark_translation_edited(self._current_video_id, cid, new_text)
        if hasattr(self, "table") and row_idx < self.table.rowCount():
            it = self.table.item(row_idx, 4)
            if it is not None:
                self._suppress_edit = True
                it.setText(new_text)
                self._suppress_edit = False
        self._refresh_preview_subtitles_and_audio()
        if sync_subtitle:
            self.segment_text_edited.emit(row_idx, new_text)

    def is_cue_version_current(self, row_idx: int, version: int) -> bool:
        return self._cue_versions.get(row_idx, 1) == int(version)

    def _on_inspector_regen_cue(self, row_idx: int, text: str, version: int, speed: float, volume_pct: int) -> None:
        if not (0 <= row_idx < len(self._segments)):
            return
        self._cue_versions[row_idx] = version
        self._segments[row_idx].translated_text = text
        params = self.current_audio_params()
        params.speed = float(speed)
        self._dirty_cue_rows.discard(row_idx)
        self.dub_selected_requested.emit([row_idx], params)

    def _on_dm_text_effect_applied(self, payload: dict) -> None:
        """Đồng bộ tức thì Text Layer vừa chỉnh sang VideoPreviewCanvas và Track T1 (Text) trên Timeline."""
        text_label = str(payload.get("text") or "Text").strip() or "Text"
        try:
            tl = self.video_player.tracks_widget
            cur_ms = max(0, int(self.video_player.player.position()))
            dur_ms = max(3000, int(self.video_player.player.duration() or 15000))
            end_ms = min(dur_ms, cur_ms + 5000)
            if hasattr(tl, "add_or_update_text_clip"):
                tl.add_or_update_text_clip(text_label, cur_ms, end_ms)
            elif hasattr(tl, "tracks"):
                from ui.widgets.tracks_timeline import TimelineClip

                for tr in tl.tracks:
                    if tr.track_id == "T1" or tr.kind == "T":
                        if tr.clips:
                            tr.clips[-1].label = text_label
                        else:
                            tr.clips.append(
                                TimelineClip(
                                    clip_id=f"txt_{cur_ms}",
                                    label=text_label,
                                    start_ms=cur_ms,
                                    end_ms=end_ms,
                                    color_hex="#1D6FE2",
                                )
                            )
                        tl.update()
                        break
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 1. PANEL TÙY CHỌN XỬ LÝ BÊN TRÁI (4 NHÓM ACCORDION)
    # ------------------------------------------------------------------
    def _make_opt_row(self, key: str, label: str, tip: str, checked: bool = False, gear_slot=None) -> QWidget:
        row_w = QWidget()
        row_w.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(row_w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(4)
        chk = QCheckBox(label)
        chk.setChecked(checked)
        chk.setToolTip(tip)
        chk.setStyleSheet("font-size: 12px;")
        self._option_checkboxes[key] = chk
        hl.addWidget(chk, 1)

        btn_g = QPushButton("")
        btn_g.setIcon(make_svg_icon("settings", "#A1A1AA", 13))
        btn_g.setIconSize(QSize(13, 13))
        btn_g.setFixedSize(22, 22)
        btn_g.setToolTip(f"Cấu hình chi tiết: {label}")
        btn_g.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 4px; } QPushButton:hover { background-color: rgba(255,255,255,0.08); }")
        if gear_slot is not None:
            btn_g.clicked.connect(gear_slot)
        else:
            btn_g.clicked.connect(lambda _=False, t=label, d=tip: QMessageBox.information(self, t, d))
        hl.addWidget(btn_g)
        return row_w

    def _build_left_accordion_panel(self) -> QWidget:
        wrap = QWidget()
        wrap.setMinimumWidth(260)
        wrap.setMaximumWidth(420)
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(2, 2, 4, 6)
        bl.setSpacing(8)

        # --- NHÓM 1: TÙY CHỌN XỬ LÝ ---
        g1 = _AccordionGroup("Tùy chọn xử lý", "sliders_horizontal", expanded=True)
        run_row = QHBoxLayout()
        run_row.addWidget(QLabel("Cách chạy:"))
        self.cmb_run_mode = QComboBox()
        self.cmb_run_mode.addItem("1 · Tuần tự (ổn định 4GB VRAM)", "sequential")
        self.cmb_run_mode.addItem("2 · Song song (nhanh hơn)", "parallel")
        run_row.addWidget(self.cmb_run_mode, 1)
        g1.body_layout.addLayout(run_row)

        g1.body_layout.addWidget(self._make_opt_row("opt_sync_time", "Khớp thời gian", "Tự động điều chỉnh tốc độ giọng đọc vừa khớp khung phụ đề.", True, lambda: self._open_voice_config_tab(1)))
        g1.body_layout.addWidget(self._make_opt_row("opt_sep_audio", "Tách âm thanh", "Tách giọng gốc khỏi nhạc nền trước khi lồng tiếng.", False, self._trigger_separate_vocals))
        g1.body_layout.addWidget(self._make_opt_row("opt_save_proj", "Lưu file dự án", "Tự động lưu cấu hình & tiến trình từng câu thoại vào SQLite.", True))
        g1.body_layout.addWidget(self._make_opt_row("opt_multi_voice", "Lồng đa giọng", "Gán giọng riêng cho từng nhân vật NV1, NV2, NV3...", True, self.on_open_voice_by_id))
        g1.body_layout.addWidget(self._make_opt_row("opt_auto_sub", "Căn phụ đề tự động", "Tự động căn vị trí phụ đề hợp lý khi xuất video.", False))
        g1.body_layout.addWidget(self._make_opt_row("opt_ducking", "Auto Ducking", "Tự giảm âm thanh gốc khi có giọng lồng và khôi phục mềm mại.", True, self._open_ducking_cfg))
        bl.addWidget(g1)

        # --- NHÓM 2: NÂNG CAO (MẶC ĐỊNH THU GỌN) ---
        g2 = _AccordionGroup("Nâng cao", "settings_2", expanded=False)
        adv_items = [
            ("adv_rerender", "Re-Render", "Mã hóa lại toàn bộ khung hình khi xuất video."),
            ("adv_title_desc", "Tiêu đề và mô tả", "Tạo tiêu đề & mô tả cho tập phim khi xuất."),
            ("adv_preview_srt", "Xem trước và chỉnh sửa SRT", "Mở bảng lời thoại 11 cột để rà soát trước khi tạo giọng."),
            ("adv_edit_before_exp", "Chỉnh sửa trước khi xuất", "Tạm dừng để kiểm tra trên Timeline trước bước ghép cuối."),
            ("adv_translate_fname", "Dịch tên file video", "Tự dịch tên file đầu ra sang tiếng Việt."),
            ("adv_karaoke", "Phụ đề Karaoke và Safe Zone", "Hiển thị vùng an toàn cho TikTok/Reels/Shorts."),
            ("adv_lufs14", "Chuẩn hóa âm lượng -14 LUFS", "Chuẩn hóa độ lớn âm thanh chuẩn YouTube/TikTok."),
            ("adv_reframe_916", "Auto Reframe 9:16", "Tự động căn khung dọc 9:16 cho video ngắn."),
            ("adv_lut", "Chỉnh màu LUT", "Áp dụng bộ lọc màu điện ảnh khi xuất."),
            ("adv_ai_diar", "Nhận diện đa nhân vật AI", "Phân tách người nói bằng mô hình Diarization ONNX."),
            ("adv_watch_folder", "Theo dõi thư mục tự động", "Tự nhận video mới thêm vào thư mục đầu vào."),
            ("adv_notify_done", "Thông báo hoàn thành", "Hiện thông báo ngay khi hoàn tất lồng tiếng."),
            ("adv_char_intro", "Dịch giới thiệu nhân vật", "Giữ nhất quán tên & danh xưng giới thiệu nhân vật."),
        ]
        for k, lbl, tip in adv_items:
            g2.body_layout.addWidget(self._make_opt_row(k, lbl, tip, k == "adv_lufs14"))
        bl.addWidget(g2)

        # --- NHÓM 3: PHỤ ĐỀ VÀ NHẠC NỀN ---
        g3 = _AccordionGroup("Phụ đề & Nhạc nền", "captions", expanded=True)
        sub_row1 = QHBoxLayout()
        btn_imp_srt = QPushButton(" Nhập SRT/TXT")
        btn_imp_srt.setIcon(make_svg_icon("upload", "#D4D4DC", 14))
        btn_imp_srt.clicked.connect(self._pick_srt)
        btn_sync_tr = QPushButton(" Lấy bản dịch")
        btn_sync_tr.setIcon(make_svg_icon("languages", "#D4D4DC", 14))
        btn_sync_tr.clicked.connect(self.sync_from_translate_requested.emit)
        sub_row1.addWidget(btn_imp_srt)
        sub_row1.addWidget(btn_sync_tr)
        g3.body_layout.addLayout(sub_row1)

        auto_row = QHBoxLayout()
        self.chk_auto_stt = QCheckBox("Tự nhận dạng từ video")
        self.chk_auto_tr = QCheckBox("Tự động dịch")
        auto_row.addWidget(self.chk_auto_stt)
        auto_row.addWidget(self.chk_auto_tr)
        g3.body_layout.addLayout(auto_row)

        quick_row = QHBoxLayout()
        btn_edit_srt = QPushButton("Sửa SRT")
        btn_edit_srt.clicked.connect(lambda: self._switch_center_mode(2))
        btn_dict = QPushButton("Từ điển")
        btn_dict.clicked.connect(self._open_glossary_hint)
        btn_read = QPushButton("Cách đọc")
        btn_read.clicked.connect(lambda: self._open_voice_config_tab(0))
        self.cmb_src_lang = QComboBox()
        self.cmb_src_lang.addItems(["Nguồn: Trung", "Nguồn: Anh", "Nguồn: Nhật", "Nguồn: Hàn", "Tự động"])
        for w in (btn_edit_srt, btn_dict, btn_read, self.cmb_src_lang):
            quick_row.addWidget(w)
        g3.body_layout.addLayout(quick_row)

        # Nhạc nền
        bgm_row = QHBoxLayout()
        self.btn_add_bgm = QPushButton(" Thêm nhạc nền")
        self.btn_add_bgm.setIcon(make_svg_icon("music", "#D4D4DC", 14))
        self.btn_add_bgm.clicked.connect(self._pick_bgm_file)
        btn_clr_bgm = QPushButton("")
        btn_clr_bgm.setIcon(make_svg_icon("x", "#A1A1AA", 13))
        btn_clr_bgm.setFixedSize(24, 24)
        btn_clr_bgm.setToolTip("Xóa nhạc nền đã chọn")
        btn_clr_bgm.clicked.connect(self._clear_bgm_file)
        bgm_row.addWidget(self.btn_add_bgm, 1)
        bgm_row.addWidget(btn_clr_bgm)
        g3.body_layout.addLayout(bgm_row)

        bgm_opts = QHBoxLayout()
        self.chk_bgm_orig_spd = QCheckBox("Giữ tốc độ gốc")
        self.chk_bgm_orig_spd.setChecked(True)
        self.chk_bgm_loop = QCheckBox("Lặp nhạc")
        self.chk_bgm_loop.setChecked(True)
        bgm_opts.addWidget(self.chk_bgm_orig_spd)
        bgm_opts.addWidget(self.chk_bgm_loop)
        g3.body_layout.addLayout(bgm_opts)

        # Nhập giọng lồng có sẵn
        predub_row = QHBoxLayout()
        self.btn_imp_predub = QPushButton(" Nhập giọng lồng có sẵn")
        self.btn_imp_predub.setIcon(make_svg_icon("audio_lines", "#D4D4DC", 14))
        self.btn_imp_predub.clicked.connect(self._pick_predub_audio)
        predub_row.addWidget(self.btn_imp_predub, 1)
        g3.body_layout.addLayout(predub_row)

        self.chk_skip_tts = QCheckBox("Bỏ qua bước tạo TTS khi dùng giọng có sẵn")
        g3.body_layout.addWidget(self.chk_skip_tts)
        bl.addWidget(g3)

        # --- NHÓM 4: HÀNG ĐỢI VIDEO ---
        g4 = _AccordionGroup("Hàng đợi", "list_ordered", expanded=True)
        self.video_queue_panel = VideoQueuePanel()
        self.video_queue_panel.setMinimumHeight(210)
        self.video_queue_panel.active_item_changed.connect(lambda _prev, new_id: self._on_queue_video_selected(new_id))
        g4.body_layout.addWidget(self.video_queue_panel)
        bl.addWidget(g4)

        bl.addStretch()
        scroll.setWidget(body)
        wl.addWidget(scroll, 1)
        return wrap

    # ------------------------------------------------------------------
    # 2. KHU VỰC TRUNG TÂM: THANH CÔNG CỤ VIDEO · PREVIEW/DROP/TABLE · AUDIO MIXER
    # ------------------------------------------------------------------
    def _build_center_studio(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(6)

        # --- THANH CÔNG CỤ MANUAL AI (HÀNG TRÊN: 7 BƯỚC ĐỘC LẬP + XUẤT MP4 · §02A) ---
        manual_bar = QFrame()
        manual_bar.setFixedHeight(34)
        manual_bar.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #282B36; border-radius: 8px; }")
        mbl = QHBoxLayout(manual_bar)
        mbl.setContentsMargins(8, 2, 8, 2)
        mbl.setSpacing(5)

        manual_btn_qss = (
            "QPushButton { background-color: #191B24; border: 1px solid #2C3040; border-radius: 6px; "
            "color: #E4E4EE; font-size: 11.5px; font-weight: 600; padding: 3px 9px; min-height: 24px; }"
            "QPushButton:hover { background-color: rgba(255,23,68,0.16); border-color: #FF486D; color: #FFFFFF; }"
        )
        export_btn_qss = (
            "QPushButton { background-color: #FF1744; border: 1px solid #FF486D; border-radius: 6px; "
            "color: #FFFFFF; font-size: 11.5px; font-weight: 700; padding: 3px 11px; min-height: 24px; }"
            "QPushButton:hover { background-color: #FF335B; }"
        )
        self._manual_toolbar_buttons: dict[str, QPushButton] = {}
        manual_specs = (
            ("import_video", "Nhập video", "film_play", "Chọn video đầu vào (KHÔNG tự động chạy AI)", self._pick_video),
            ("extract_sub", "Tách phụ đề", "subtitles", "Mở cửa sổ Tách phụ đề thủ công (tạo track S1)", self.manual_extract_requested.emit),
            ("translate_sub", "Dịch phụ đề", "languages", "Mở cửa sổ Dịch phụ đề thủ công (tạo/cập nhật track S2)", self.manual_translate_requested.emit),
            ("review_sub", "Kiểm duyệt", "search", "Mở cửa sổ Kiểm duyệt bản dịch thủ công (12 tiêu chí)", self.manual_review_requested.emit),
            ("dubbing_ai", "Lồng tiếng", "mic", "Mở cửa sổ Lồng tiếng thủ công (tạo clip độc lập track A1)", self.manual_dubbing_requested.emit),
            ("error_fix", "Xử lý lỗi", "refresh_cw", "Mở cửa sổ Kiểm tra và xử lý lại từng câu lỗi", self.manual_error_fix_requested.emit),
        )
        for mkey, mlbl, mic, mtip, mslot in manual_specs:
            mb = QPushButton(f" {mlbl}")
            mb.setIcon(make_svg_icon(mic, "#FF486D" if mkey == "import_video" else "#E4E4EE", 15))
            mb.setToolTip(mtip)
            mb.setCursor(Qt.CursorShape.PointingHandCursor)
            mb.setStyleSheet(manual_btn_qss)
            mb.clicked.connect(mslot)
            self._manual_toolbar_buttons[mkey] = mb
            mbl.addWidget(mb)

        mbl.addStretch(1)
        self.btn_toolbar_export_mp4 = QPushButton(" Xuất MP4")
        self.btn_toolbar_export_mp4.setIcon(make_svg_icon("download", "#FFFFFF", 15))
        self.btn_toolbar_export_mp4.setToolTip("Mở cửa sổ Xuất Video thủ công (MP4 / Vietsub / Lồng tiếng / SRT / ASS)")
        self.btn_toolbar_export_mp4.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toolbar_export_mp4.setStyleSheet(export_btn_qss)
        self.btn_toolbar_export_mp4.clicked.connect(self.manual_export_requested.emit)
        self._manual_toolbar_buttons["export_mp4"] = self.btn_toolbar_export_mp4
        mbl.addWidget(self.btn_toolbar_export_mp4)
        lay.addWidget(manual_bar)

        # --- THANH CÔNG CỤ VIDEO PHÍA TRÊN (ĐÚNG THỨ TỰ 8 CÔNG CỤ · 38px) ---
        tb = QFrame()
        tb.setFixedHeight(38)
        tb.setStyleSheet("QFrame { background-color: #151619; border: 1px solid #303236; border-radius: 8px; }")
        tbl = QHBoxLayout(tb)
        tbl.setContentsMargins(10, 2, 10, 2)
        tbl.setSpacing(8)

        self.btn_open_source_video = QPushButton(" Video gốc")
        self.btn_open_source_video.setIcon(make_svg_icon("file_video", "#FF1744", 15))
        self.btn_open_source_video.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_source_video.setToolTip("Mở lại khung đối chiếu Video gốc bên trái")
        self.btn_open_source_video.setVisible(False)
        self.btn_open_source_video.setStyleSheet(
            "QPushButton { background-color: rgba(255,23,68,0.14); color: #FFFFFF; border: 1px solid #FF1744; "
            "border-radius: 6px; padding: 3px 9px; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: rgba(255,23,68,0.26); }"
        )
        self.btn_open_source_video.clicked.connect(self._expand_source_video_panel)
        tbl.addWidget(self.btn_open_source_video)

        self.lbl_video_status = QLabel("Chưa chọn video · Sẵn sàng")
        self.lbl_video_status.setStyleSheet("color: #A1A1AA; font-size: 12px; border: none; background: transparent;")
        tbl.addWidget(self.lbl_video_status)

        self.btn_mode_preview = QPushButton(" Preview")
        self.btn_mode_preview.setIcon(make_svg_icon("monitor_play", "#D4D4DC", 16))
        self.btn_mode_preview.setCheckable(True)
        self.btn_mode_preview.setChecked(True)
        self.btn_mode_preview.clicked.connect(lambda: self._switch_center_mode(1 if self._video_path else 0))

        self.btn_mode_table = QPushButton(" Lời thoại (0)")
        self.btn_mode_table.setIcon(make_svg_icon("captions", "#D4D4DC", 16))
        self.btn_mode_table.setCheckable(True)
        self.btn_mode_table.clicked.connect(lambda: self._switch_center_mode(2))

        tbl.addWidget(self.btn_mode_preview)
        tbl.addWidget(self.btn_mode_table)
        tbl.addStretch()

        def _vsep() -> QFrame:
            s = QFrame()
            s.setFixedSize(1, 18)
            s.setStyleSheet("background-color: #303236; border: none;")
            return s

        self._top_tool_buttons: dict[str, QPushButton] = {}
        top_tools = [
            ("thumbnail", "Thumbnail", "image", "Tạo & xuất ảnh bìa video (PNG/JPG)"),
            ("filter", "Bộ lọc", "sliders_horizontal", "Điều chỉnh hình ảnh 15 thông số (Màu sắc · Ánh sáng · Hiệu ứng)"),
            ("subtitle", "Phụ đề", "captions", "Subtitle Studio (Song ngữ · Karaoke · Safe Zone · Preset)"),
            ("text", "Text", "type", "Chèn nhiều lớp văn bản Unicode, hiệu ứng IN/LOOP/OUT & Chữ chạy"),
            ("watermark", "Watermark", "stamp", "Chèn logo thương hiệu / chữ, lưới 9 vị trí (mặc định tắt)"),
            ("overlay", "Lớp phủ", "layers", "Chèn ảnh/video/GIF lớp phủ, PIP, Chroma Key & 5 Blend Mode"),
            ("coverSub", "Che Sub", "blend", "Che phụ đề gốc (Gaussian · Mosaic · Pixelate · Kính mờ · AI Inpaint)"),
            ("voiceRole", "Giọng_Vai", "mic", "Phân vai nhân vật NV1/NV2..., chọn giọng Offline/Online & Preset"),
        ]
        for idx, (pid, lbl, icon_name, tip) in enumerate(top_tools):
            if idx > 0:
                tbl.addWidget(_vsep())
            b = QPushButton(f" {lbl}")
            b.setIcon(make_svg_icon(icon_name, "#D4D4DC", 18))
            b.setIconSize(QSize(18, 18))
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { border: 1px solid transparent; border-radius: 6px; background: transparent; padding: 4px 7px; font-size: 12px; }"
                "QPushButton:hover { background-color: rgba(255,255,255,0.06); color: #FFFFFF; }"
            )
            b.clicked.connect(lambda _=False, key=pid: self.toggle_tool_panel(key))
            self._top_tool_buttons[pid] = b
            tbl.addWidget(b)

        self.btn_toggle_voice_panel = self._top_tool_buttons["voiceRole"]

        tbl.addWidget(_vsep())
        self.btn_focus_preview = QPushButton(" Phóng lớn")
        self.btn_focus_preview.setCheckable(True)
        self.btn_focus_preview.setToolTip("Ẩn tạm các bảng bên để phóng lớn tối đa vùng Preview & Timeline")
        self.btn_focus_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_focus_preview.setStyleSheet(
            "QPushButton { border: 1px solid transparent; border-radius: 6px; background: transparent; padding: 4px 7px; font-size: 11.5px; color: #D4D4DC; }"
            "QPushButton:hover { background-color: rgba(255,255,255,0.06); color: #FFFFFF; }"
            "QPushButton:checked { background-color: rgba(255,23,68,0.18); border-color: #FF1744; color: #FFFFFF; }"
        )
        self.btn_focus_preview.toggled.connect(self._toggle_focus_preview)
        tbl.addWidget(self.btn_focus_preview)

        self.btn_reset_layout = QPushButton("↺ Bố cục")
        self.btn_reset_layout.setToolTip("Khôi phục bố cục mặc định (Video gốc · Preview · Xử lý AI · Timeline)")
        self.btn_reset_layout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_layout.setStyleSheet(
            "QPushButton { border: 1px solid transparent; border-radius: 6px; background: transparent; padding: 4px 6px; font-size: 11.5px; color: #A1A1AA; }"
            "QPushButton:hover { background-color: rgba(255,255,255,0.06); color: #FFFFFF; }"
        )
        self.btn_reset_layout.clicked.connect(self.reset_default_layout)
        tbl.addWidget(self.btn_reset_layout)

        lay.addWidget(tb)

        # --- VÙNG HIỂN THỊ TRUNG TÂM (0=Kéo-thả | 1=Video Preview + Timeline | 2=Bảng lời thoại 11 cột) ---
        self.center_stack = QStackedWidget()
        self.center_stack.addWidget(self._build_drop_zone())

        self.video_player = VideoTimelinePlayer()
        self.center_stack.addWidget(self.video_player)
        self.center_stack.addWidget(self._build_dialogue_table_page())
        lay.addWidget(self.center_stack, 1)

        # --- HAI HÀNG CHỈNH SỬA TRỰC TIẾP CHỮ GỐC (S1) & BẢN DỊCH (S2) NGAY DƯỚI PREVIEW (§06) ---
        self.dual_sub_bar = DualSubtitleInlineBar()
        self.dual_sub_bar.source_edited.connect(self._on_dual_bar_source_edited)
        self.dual_sub_bar.translation_edited.connect(self._on_dual_bar_translation_edited)
        self.dual_sub_bar.dubbing_text_synced.connect(self._on_dual_bar_dubbing_synced)
        self.dual_sub_bar.retranslate_requested.connect(self._on_dual_bar_retranslate)
        self.dual_sub_bar.preview_voice_requested.connect(self.on_preview_row)
        self.dual_sub_bar.regen_voice_requested.connect(self._on_dual_bar_regen_voice)
        self.dual_sub_bar.visibility_changed.connect(self._on_dual_bar_visibility_changed)
        lay.addWidget(self.dual_sub_bar)

        # --- THANH NGHE THỬ & ĐỐI CHIẾU AUTO-TRACKS (THU GỌN 1 DÒNG) ---
        lay.addWidget(self._build_auto_tracks_preview_bar())

        # --- THANH PHỐI ÂM AUDIO MIXER 3 KÊNH (THU GỌN) ---
        lay.addWidget(self._build_audio_mixer_bar())
        return w

    def _build_drop_zone(self) -> QWidget:
        zone = QFrame()
        zone.setObjectName("DubDropZone")
        zone.setStyleSheet(
            "QFrame#DubDropZone { background-color: rgba(16, 17, 20, 0.78); "
            "border: 1.5px dashed #2E3039; border-radius: 14px; }"
        )
        zl = QVBoxLayout(zone)
        zl.setSpacing(10)
        zl.addStretch()

        self._lbl_drop_ico = QLabel()
        self._lbl_drop_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_drop_ico.setFixedSize(76, 76)
        self._lbl_drop_ico.setStyleSheet(
            "QLabel { background-color: rgba(255, 0, 51, 0.08); "
            "border: 1px solid rgba(255, 0, 51, 0.30); border-radius: 16px; }"
        )
        self._refresh_drop_icon()
        get_theme_manager().theme_changed.connect(lambda _t: self._refresh_drop_icon())

        ico_wrap = QHBoxLayout()
        ico_wrap.addStretch()
        ico_wrap.addWidget(self._lbl_drop_ico)
        ico_wrap.addStretch()
        zl.addLayout(ico_wrap)

        title = QLabel("<h2 style='margin:4px 0 2px 0; color:#F5F5F5; font-weight:600;'>Kéo thả video vào đây</h2>")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("background: transparent; border: none;")
        zl.addWidget(title)

        flat_btn_qss = (
            "QPushButton { background-color: rgba(24, 24, 24, 0.88); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 11px; "
            "color: #FFFFFF; font-size: 13px; font-weight: 600; padding: 0 16px; }"
            "QPushButton:hover { background-color: rgba(255, 0, 51, 0.12); border-color: #FF0033; color: #FFFFFF; }"
            "QPushButton:pressed { background-color: rgba(204, 0, 41, 0.22); }"
        )
        primary_btn_qss = (
            "QPushButton { background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF0033, stop:1 #D90035); "
            "border: 1px solid #FF2851; border-radius: 11px; "
            "color: #FFFFFF; font-size: 13px; font-weight: 600; padding: 0 18px; }"
            "QPushButton:hover { background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF2851, stop:1 #FF0033); border-color: #FF4D6D; }"
            "QPushButton:pressed { background-color: #CC0029; }"
        )

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        btn_vid = QPushButton("  Chọn video")
        btn_vid.setIcon(make_svg_icon("film_play", "#FFFFFF", 22))
        btn_vid.setIconSize(QSize(22, 22))
        btn_vid.setMinimumHeight(40)
        btn_vid.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_vid.setStyleSheet(primary_btn_qss)
        btn_vid.clicked.connect(self._pick_video)

        btn_dir = QPushButton("  Chọn thư mục")
        btn_dir.setIcon(make_svg_icon("folder_open", "#FACC15", 22))
        btn_dir.setIconSize(QSize(22, 22))
        btn_dir.setMinimumHeight(40)
        btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_dir.setStyleSheet(flat_btn_qss)
        btn_dir.clicked.connect(self._pick_video_folder)

        btn_dl = QPushButton("  Tải video")
        btn_dl.setIcon(make_svg_icon("cloud_download", "#FFFFFF", 22))
        btn_dl.setIconSize(QSize(22, 22))
        btn_dl.setMinimumHeight(40)
        btn_dl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_dl.setStyleSheet(flat_btn_qss)
        btn_dl.clicked.connect(lambda: QMessageBox.information(self, "Tải video", "Chức năng tải video từ URL đang được hoàn thiện. Bạn có thể chọn video hoặc thư mục từ máy tính ngay bây giờ."))

        for b in (btn_vid, btn_dir, btn_dl):
            btn_row.addWidget(b)
        btn_row.addStretch()
        zl.addLayout(btn_row)

        drop_pill = QFrame()
        drop_pill.setStyleSheet(
            "QFrame { background-color: rgba(34, 211, 238, 0.06); "
            "border: 1px solid rgba(34, 211, 238, 0.22); border-radius: 10px; }"
        )
        dp_lay = QHBoxLayout(drop_pill)
        dp_lay.setContentsMargins(12, 6, 14, 6)
        dp_lay.setSpacing(8)
        dp_ico = QLabel()
        dp_ico.setPixmap(make_svg_icon("file_video", "#22D3EE", 22).pixmap(22, 22))
        dp_ico.setStyleSheet("background: transparent; border: none;")
        dp_txt = QLabel("Kéo thả video trực tiếp · Hỗ trợ MP4 · MKV · MOV · WEBM · AVI")
        dp_txt.setStyleSheet("color: #A1A1AA; font-size: 12px; background: transparent; border: none;")
        dp_lay.addWidget(dp_ico)
        dp_lay.addWidget(dp_txt)

        dp_wrap = QHBoxLayout()
        dp_wrap.addStretch()
        dp_wrap.addWidget(drop_pill)
        dp_wrap.addStretch()
        zl.addLayout(dp_wrap)
        zl.addStretch()
        return zone

    def _refresh_drop_icon(self) -> None:
        if hasattr(self, "_lbl_drop_ico"):
            self._lbl_drop_ico.setPixmap(make_svg_icon("film_play", get_theme_manager().tokens().accent, 54).pixmap(54, 54))

    def _build_dialogue_table_page(self) -> QWidget:
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)

        bar = QHBoxLayout()
        btn_sel = QPushButton(" Tạo giọng dòng chọn")
        btn_sel.setIcon(make_svg_icon("mic", "#D4D4DC", 15))
        btn_sel.clicked.connect(self._trigger_dub_selected)
        btn_retry = QPushButton(" Chạy lại dòng lỗi")
        btn_retry.setIcon(make_svg_icon("refresh_cw", "#F59E0B", 15))
        btn_retry.clicked.connect(lambda: self.dub_failed_requested.emit(self.current_audio_params()))
        btn_cast = QPushButton(" Phân vai AI")
        btn_cast.setIcon(make_svg_icon("audio_waveform", "#D4D4DC", 15))
        btn_cast.clicked.connect(self.on_open_voice_by_id)
        btn_exp = QPushButton(" Xuất đa định dạng")
        btn_exp.setIcon(make_svg_icon("download", "#D4D4DC", 15))
        btn_exp.clicked.connect(self._open_export_dialog)
        for b in (btn_sel, btn_retry, btn_cast, btn_exp):
            bar.addWidget(b)
        bar.addStretch()
        pl.addLayout(bar)

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels([
            "✓", "STT", "Thời gian", "Nhân vật", "Nội dung lời thoại (sửa trực tiếp)",
            "Giọng đọc", "Tốc độ", "Thời lượng", "Trạng thái", "Nghe", "Tạo lại",
        ])
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 32)
        self.table.setColumnWidth(1, 40)
        self.table.setColumnWidth(2, 145)
        self.table.setColumnWidth(3, 72)
        self.table.setColumnWidth(4, 240)
        self.table.setColumnWidth(5, 130)
        self.table.setColumnWidth(6, 58)
        self.table.setColumnWidth(7, 70)
        self.table.setColumnWidth(8, 95)
        self.table.setColumnWidth(9, 44)
        self.table.setColumnWidth(10, 52)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.currentCellChanged.connect(self._on_table_row_selected)
        pl.addWidget(self.table, 1)
        return page

    def _build_auto_tracks_preview_bar(self) -> QFrame:
        """Thanh nghe thử & đối chiếu Auto-Tracks thu gọn 1 hàng để ưu tiên diện tích Video Preview."""
        bar = QFrame()
        bar.setFixedHeight(28)
        bar.setStyleSheet(
            "QFrame { background-color: #13141a; border: 1px solid #2b2d38; border-radius: 6px; }"
            "QComboBox, QPushButton { font-size: 11px; padding: 1px 6px; min-height: 20px; max-height: 22px; }"
            "QCheckBox { font-size: 11px; spacing: 4px; }"
        )
        top = QHBoxLayout(bar)
        top.setContentsMargins(6, 2, 6, 2)
        top.setSpacing(5)

        self.cmb_listen_mode = QComboBox()
        self.cmb_listen_mode.addItem("Nghe: Kết hợp", "combined")
        self.cmb_listen_mode.addItem("Nghe: Âm thanh gốc", "orig_only")
        self.cmb_listen_mode.addItem("Nghe: Giọng lồng", "dub_only")
        self.cmb_listen_mode.setToolTip("Chọn chế độ nghe thử (không phát trùng âm thanh gốc và giọng lồng)")
        self.cmb_listen_mode.currentIndexChanged.connect(self._apply_listen_mode)
        top.addWidget(self.cmb_listen_mode)

        self.cmb_solo_speaker = QComboBox()
        self.cmb_solo_speaker.addItem("Solo NV: Tắt", "")
        self.cmb_solo_speaker.setToolTip("Solo riêng giọng của một nhân vật trên Timeline")
        self.cmb_solo_speaker.currentIndexChanged.connect(
            lambda _i: self.video_player.tracks_widget.set_solo_speaker(str(self.cmb_solo_speaker.currentData() or ""))
        )
        top.addWidget(self.cmb_solo_speaker)

        btn_prev_cue = QPushButton("◀ Câu trước")
        btn_prev_cue.setToolTip("Chuyển đến câu thoại trước")
        btn_prev_cue.clicked.connect(lambda: self._step_cue(-1))

        self.btn_loop_cue = QPushButton(" Lặp câu")
        self.btn_loop_cue.setIcon(make_svg_icon("repeat", "#D4D4DC", 11))
        self.btn_loop_cue.setCheckable(True)
        self.btn_loop_cue.setToolTip("Phát lặp lại riêng câu thoại đang chọn")
        self.btn_loop_cue.toggled.connect(self._on_toggle_cue_loop)

        btn_next_cue = QPushButton("Câu sau ▶")
        btn_next_cue.setToolTip("Chuyển đến câu thoại tiếp theo")
        btn_next_cue.clicked.connect(lambda: self._step_cue(1))

        self.chk_show_orig_track = QCheckBox("Phụ đề gốc")
        self.chk_show_orig_track.setChecked(True)
        self.chk_show_orig_track.setToolTip("Bật/tắt Track Chữ gốc tách riêng trên Timeline")
        self.chk_show_orig_track.toggled.connect(
            lambda on: self.video_player.tracks_widget.set_show_original_subtitle_track(
                on, self.tracks_bridge.store.get_cues(self._current_video_id)
            )
        )

        self.btn_sync_issues = QPushButton("● 0 cảnh báo")
        self.btn_sync_issues.setToolTip("Nhấp để nhảy tới câu bị lỗi đồng bộ (quá dài, chồng lấn, thiếu file...)")
        self.btn_sync_issues.setStyleSheet("QPushButton { color: #22C55E; border: 1px solid #2b2d38; border-radius: 5px; padding: 1px 6px; font-size: 11px; }")
        self.btn_sync_issues.clicked.connect(self._jump_next_sync_issue)

        self.btn_regen_dirty = QPushButton(" Tạo lại câu sửa (0)")
        self.btn_regen_dirty.setIcon(make_svg_icon("refresh_cw", "#F59E0B", 11))
        self.btn_regen_dirty.setVisible(False)
        self.btn_regen_dirty.setToolTip("Chỉ tạo lại TTS cho các câu vừa chỉnh sửa bản dịch, giữ nguyên câu khác")
        self.btn_regen_dirty.clicked.connect(self._regen_dirty_cues)

        for w in (btn_prev_cue, self.btn_loop_cue, btn_next_cue, self.chk_show_orig_track, self.btn_sync_issues, self.btn_regen_dirty):
            top.addWidget(w)

        self.lbl_cue_compare = QLabel("")
        self.lbl_cue_compare.setStyleSheet("color: #A1A1AA; font-size: 10px; border: none; background: transparent;")
        self.lbl_cue_compare.setMaximumWidth(360)
        top.addStretch()
        top.addWidget(self.lbl_cue_compare)
        return bar

    def _build_audio_mixer_bar(self) -> QFrame:
        bar = QFrame()
        bar.setStyleSheet("QFrame { background-color: #151619; border: 1px solid #303236; border-radius: 7px; }")
        bar.setFixedHeight(32)
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(8, 2, 8, 2)
        hl.setSpacing(8)

        def _make_channel(
            icon_name: str,
            label: str,
            max_val: int,
            default_val: int,
            on_val: Callable[[int], None],
            on_mute: Callable[[bool], None],
        ) -> tuple[QPushButton, QSlider, QSpinBox]:
            box = QHBoxLayout()
            box.setSpacing(4)
            btn_m = QPushButton("")
            btn_m.setIcon(make_svg_icon(icon_name, "#D4D4DC", 13))
            btn_m.setFixedSize(21, 21)
            btn_m.setCheckable(True)
            btn_m.setToolTip(f"Bật / tắt {label}")
            btn_m.toggled.connect(on_mute)

            lbl = QLabel(label)
            lbl.setStyleSheet("border: none; background: transparent; font-size: 11px; font-weight: 600;")

            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(0, max_val)
            sl.setValue(default_val)
            sl.setFixedWidth(82)
            sl.setToolTip(f"{label} (0–{max_val}% · Nhấp đúp để đặt lại {default_val}%)")
            sl.mouseDoubleClickEvent = lambda _e, s=sl, d=default_val: s.setValue(d)  # type: ignore[assignment]

            sp = QSpinBox()
            sp.setRange(0, max_val)
            sp.setValue(default_val)
            sp.setSuffix("%")
            sp.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.setFixedSize(44, 21)
            sp.setStyleSheet(
                "QSpinBox { padding: 0 2px; background-color: #101116; "
                "border: 1px solid #2A2C34; border-radius: 5px; color: #F5F5F7; "
                "font-size: 11px; font-weight: 600; }"
                "QSpinBox:focus { border-color: #FF0033; }"
                "QSpinBox::up-button, QSpinBox::down-button { width: 0px; border: none; }"
            )

            sl.valueChanged.connect(lambda v, s=sp, fn=on_val: (s.blockSignals(True), s.setValue(v), s.blockSignals(False), fn(v)))
            sp.valueChanged.connect(lambda v, s=sl: s.setValue(v) if s.value() != v else None)

            for w in (btn_m, lbl, sl, sp):
                box.addWidget(w)
            vu = VUMeterBar()
            box.addWidget(vu)
            hl.addLayout(box)
            return btn_m, sl, sp, vu

        self.btn_mix_orig_mute, self.sl_bar_orig, self.sp_bar_orig, self.vu_orig = _make_channel(
            "volume_2", "Âm thanh gốc", 200, 20, self._on_bar_orig_changed, self._on_bar_orig_muted
        )
        self.btn_mix_dub_mute, self.sl_bar_dub, self.sp_bar_dub, self.vu_dub = _make_channel(
            "mic", "Giọng lồng AI", 200, 100, self._on_bar_dub_changed, self._on_bar_dub_muted
        )
        self.btn_mix_bgm_mute, self.sl_bar_bgm, self.sp_bar_bgm, self.vu_bgm = _make_channel(
            "music", "Nhạc nền", 200, 15, self._on_bar_bgm_changed, self._on_bar_bgm_muted
        )
        compact_btn_qss = "QPushButton { font-size: 11px; padding: 1px 7px; }"
        self.btn_solo_ai = QPushButton(" Chỉ nghe giọng AI")
        self.btn_solo_ai.setCheckable(True)
        self.btn_solo_ai.setFixedHeight(22)
        self.btn_solo_ai.setStyleSheet(compact_btn_qss)
        self.btn_solo_ai.setIcon(make_svg_icon("headphones", "#E4E4E7", 12))
        self.btn_solo_ai.setToolTip("Tắt tạm thời âm thanh gốc và nhạc nền để kiểm tra riêng giọng lồng AI")
        self.btn_solo_ai.toggled.connect(self._toggle_solo_ai_voice)

        self.btn_check_audio = QPushButton(" Kiểm tra âm thanh")
        self.btn_check_audio.setFixedHeight(22)
        self.btn_check_audio.setStyleSheet(compact_btn_qss)
        self.btn_check_audio.setIcon(make_svg_icon("audio_waveform", "#E4E4E7", 12))
        self.btn_check_audio.setToolTip("Kiểm định tín hiệu RMS/Peak của toàn bộ file giọng lồng AI hiện tại")
        self.btn_check_audio.clicked.connect(self._run_audio_health_check)

        self.btn_auto_pipeline = QPushButton(" Dịch thủ công")
        self.btn_auto_pipeline.setProperty("primary", True)
        self.btn_auto_pipeline.setFixedHeight(22)
        self.btn_auto_pipeline.setStyleSheet(compact_btn_qss)
        self.btn_auto_pipeline.setIcon(make_svg_icon("languages", "#FFFFFF", 12))
        self.btn_auto_pipeline.setToolTip("Mở cửa sổ Dịch phụ đề thủ công (chọn nhà cung cấp, model, phạm vi & prompt bổ sung)")
        self.btn_auto_pipeline.clicked.connect(self.manual_translate_requested.emit)

        hl.addStretch()
        hl.addWidget(self.btn_solo_ai)
        hl.addWidget(self.btn_check_audio)
        hl.addWidget(self.btn_auto_pipeline)
        return bar

    def _build_footer(self) -> QFrame:
        ft = QFrame()
        ft.setStyleSheet(
            "QFrame { background-color: #151619; border: 1px solid #303236; border-radius: 7px; }"
            "QComboBox, QPushButton { font-size: 11px; padding: 1px 6px; min-height: 22px; max-height: 24px; }"
        )
        ft.setFixedHeight(32)
        fl = QHBoxLayout(ft)
        fl.setContentsMargins(8, 2, 8, 2)
        fl.setSpacing(6)

        self.lbl_footer_status = QLabel("● Sẵn sàng")
        self.lbl_footer_status.setStyleSheet("color: #22C55E; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        self.footer_progress = QProgressBar()
        self.footer_progress.setRange(0, 100)
        self.footer_progress.setFixedWidth(140)
        self.footer_progress.setVisible(False)
        fl.addWidget(self.lbl_footer_status)
        fl.addWidget(self.footer_progress)
        fl.addStretch()

        self.cmb_exp_ratio = QComboBox()
        for lbl, code in (("Tỷ lệ: Gốc", "original"), ("16:9", "16:9"), ("9:16", "9:16"), ("1:1", "1:1"), ("4:5", "4:5")):
            self.cmb_exp_ratio.addItem(lbl, code)
        self.cmb_exp_res = QComboBox()
        for lbl, code in (("1080p", "1080p"), ("720p", "720p"), ("2K", "2k"), ("4K", "4k"), ("Gốc", "source")):
            self.cmb_exp_res.addItem(lbl, code)
        self.cmb_exp_fps = QComboBox()
        for lbl, val in (("60 fps", 60), ("30 fps", 30), ("24 fps", 24), ("Gốc", 0)):
            self.cmb_exp_fps.addItem(lbl, val)

        btn_apply = QPushButton(" Áp dụng")
        btn_apply.setIcon(make_svg_icon("check", "#D4D4DC", 15))
        btn_apply.clicked.connect(self._apply_dub_settings)

        self.btn_start_process = QPushButton(" Lồng tiếng thủ công")
        self.btn_start_process.setIcon(make_svg_icon("mic", "#FFFFFF", 15))
        self.btn_start_process.setProperty("primary", True)
        self.btn_start_process.setToolTip("Mở cửa sổ Lồng tiếng thủ công độc lập (không tự động dịch hay Render)")
        self.btn_start_process.clicked.connect(self.manual_dubbing_requested.emit)

        for w in (self.cmb_exp_ratio, self.cmb_exp_res, self.cmb_exp_fps, btn_apply, self.btn_start_process):
            fl.addWidget(w)
        return ft

    # ------------------------------------------------------------------
    # 3. DOCK BÊN PHẢI THỐNG NHẤT CHO CẢ 8 CÔNG CỤ (activePanel · 350px · 300-480px)
    # ------------------------------------------------------------------
    def _build_right_tool_dock(self) -> QFrame:
        dock = QFrame()
        dock.setObjectName("CompactPanelRoot")
        dock.setMinimumWidth(300)
        dock.setMaximumWidth(480)
        dl = QVBoxLayout(dock)
        dl.setContentsMargins(6, 6, 6, 6)
        dl.setSpacing(6)

        # Header bảng đang mở + nút đóng X (ẩn khi panel con như TextStudioPanel đã có sẵn header/footer riêng)
        self._right_dock_header = QWidget()
        self._right_dock_header.setStyleSheet("background: transparent;")
        hdr = QHBoxLayout(self._right_dock_header)
        hdr.setContentsMargins(4, 0, 2, 0)
        self.lbl_panel_title = QLabel("<b>Công cụ chỉnh sửa</b>")
        self.lbl_panel_title.setStyleSheet("font-size: 13px; color: #F5F5F5;")
        btn_close = QPushButton("")
        btn_close.setIcon(make_svg_icon("x", "#A1A1AA", 15))
        btn_close.setFixedSize(26, 26)
        btn_close.setToolTip("Đóng bảng điều chỉnh (ESC)")
        btn_close.clicked.connect(self.close_tool_panel)
        hdr.addWidget(self.lbl_panel_title, 1)
        hdr.addWidget(btn_close)
        dl.addWidget(self._right_dock_header)

        # Stack 8 công cụ thực tế (tái sử dụng tối đa module của Video Editor & Review AI)
        self.right_tool_stack = QStackedWidget()

        self.thumbnail_panel = ThumbnailStudioPanel(
            get_video_info_fn=lambda: (self._video_path, self.video_player.current_position_ms(), self.video_player.duration_ms()),
        )
        self.color_filter_panel = ColorFilterPanel(engine=self.video_player.video_canvas.color_engine)
        self.color_filter_panel.stack_changed.connect(self._on_dub_color_changed)
        self.color_filter_panel.close_requested.connect(self.close_tool_panel)

        self.subtitle_panel = SubtitleStudioPanel()
        self.subtitle_panel.import_requested.connect(self._pick_srt)
        self.subtitle_panel.sync_translate_requested.connect(self.sync_from_translate_requested.emit)
        self.subtitle_panel.open_editor_requested.connect(lambda: self._switch_center_mode(2))

        self.text_studio_panel = TextStudioPanel(renderer=self.video_player.video_canvas.renderer)
        self.text_studio_panel.layers_changed.connect(self._on_dub_text_layers_changed)
        if hasattr(self.text_studio_panel, "close_requested"):
            self.text_studio_panel.close_requested.connect(self.close_tool_panel)

        self.watermark_panel = WatermarkStudioPanel()
        self.overlay_panel = OverlayStudioPanel()

        self.sub_mask_panel = SubMaskPanel()
        self.sub_mask_panel.regions_changed.connect(self._on_dub_mask_regions_changed)
        if hasattr(self.sub_mask_panel, "close_requested"):
            self.sub_mask_panel.close_requested.connect(self.close_tool_panel)

        self.voice_role_widget = self._build_right_voice_panel()

        ordered_panels = [
            ("thumbnail", "Thumbnail — Ảnh bìa Video", self.thumbnail_panel),
            ("filter", "Bộ lọc — Điều chỉnh hình ảnh (15 thông số)", self.color_filter_panel),
            ("subtitle", "Phụ đề — Subtitle Studio", self.subtitle_panel),
            ("text", "Text — Chèn văn bản & Chữ chạy", self.text_studio_panel),
            ("watermark", "Watermark — Logo thương hiệu", self.watermark_panel),
            ("overlay", "Lớp phủ — Overlay & PIP", self.overlay_panel),
            ("coverSub", "Che Sub — Che phụ đề gốc", self.sub_mask_panel),
            ("voiceRole", "Giọng_Vai — Phân vai Lồng tiếng AI", self.voice_role_widget),
        ]
        self._panel_titles: dict[str, str] = {}
        self._panel_widgets: dict[str, QWidget] = {}
        for idx, (pid, title, widget) in enumerate(ordered_panels):
            self._panel_indices[pid] = idx
            self._panel_titles[pid] = title
            self._panel_widgets[pid] = widget
            self.right_tool_stack.addWidget(widget)
        dl.addWidget(self.right_tool_stack, 1)

        # Footer cố định cuối Panel: Phạm vi + [ Đặt lại ] [ Hủy ] [ Áp dụng ]
        ft = QFrame()
        self._right_dock_footer = ft
        ft.setStyleSheet("QFrame { border-top: 1px solid #303236; padding-top: 6px; }")
        ftl = QVBoxLayout(ft)
        ftl.setContentsMargins(2, 4, 2, 2)
        ftl.setSpacing(6)

        self.cmb_panel_scope = QComboBox()
        self.cmb_panel_scope.addItem("Áp dụng: Video hiện tại", "current")
        self.cmb_panel_scope.addItem("Áp dụng: Toàn bộ hàng đợi", "all_queue")
        self.cmb_panel_scope.addItem("Lưu cấu hình mẫu", "save_preset")
        ftl.addWidget(self.cmb_panel_scope)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Đặt lại")
        btn_reset.clicked.connect(self._reset_active_panel)
        btn_cancel = QPushButton("Hủy")
        btn_cancel.clicked.connect(self.close_tool_panel)
        btn_apply = QPushButton("Áp dụng")
        btn_apply.setProperty("primary", True)
        btn_apply.clicked.connect(self._apply_active_panel)
        btn_row.addWidget(btn_reset)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_apply, 1)
        ftl.addLayout(btn_row)
        dl.addWidget(ft)
        return dock

    def _wire_all_editing_studios(self) -> None:
        """Đồng bộ 2 chiều đầy đủ giữa 6 Studio (Text, Che Sub, Bộ lọc, Phụ đề, Watermark, Lớp phủ), VideoPreviewCanvas & Timeline."""
        canvas = self.video_player.video_canvas
        tracks = self.video_player.tracks_widget

        # 1. Text Studio <-> Canvas <-> Timeline
        tp = self.text_studio_panel
        tp.selection_changed.connect(canvas.set_selected_layer)
        if hasattr(tp, "eyedropper_requested"):
            tp.eyedropper_requested.connect(lambda: canvas.set_eyedropper_mode(True))
        if hasattr(tp, "safe_area_toggled"):
            tp.safe_area_toggled.connect(canvas.set_safe_area_visible)
        if hasattr(tp, "seek_requested"):
            tp.seek_requested.connect(self.video_player.seek_ms)
        if hasattr(tp, "apply_clicked"):
            def _on_tp_apply() -> None:
                if hasattr(tp, "target_mode") and tp.target_mode() == "subtitle":
                    canvas.set_subtitle_style(tp.export_subtitle_style())
                    show_toast(self, "Đã áp dụng định dạng Text cho Phụ đề dịch.", "success")
                else:
                    show_toast(self, f"Đã áp dụng {len(tp.layers())} lớp Text lên video.", "success")
            tp.apply_clicked.connect(_on_tp_apply)
        if hasattr(tp, "subtitle_style_changed"):
            tp.subtitle_style_changed.connect(canvas.set_subtitle_style)
        if hasattr(tp, "subtitle_style_scoped"):
            tp.subtitle_style_scoped.connect(self._on_subtitle_style_scoped)
        if hasattr(tp, "subtitle_text_changed"):
            tp.subtitle_text_changed.connect(lambda cid, txt: self._on_canvas_subtitle_text_edited(cid, txt, live=True))
        if hasattr(tp, "source_subtitle_text_changed"):
            tp.source_subtitle_text_changed.connect(self._on_source_subtitle_text_edited)
        if hasattr(tp, "cue_locks_changed"):
            tp.cue_locks_changed.connect(self._on_cue_locks_changed)
        tp.layers_changed.connect(self._persist_text_layers_to_store)

        def _on_canvas_text_layer_clicked(lid: str) -> None:
            if lid:
                tp.set_target_mode("layer")
                tp.select_layer(lid)
                if self.active_panel != "text":
                    self.open_tool_panel("text", target_mode="layer")

        canvas.layer_selected.connect(_on_canvas_text_layer_clicked)
        canvas.layer_changed.connect(lambda _lid: (tp._sync_ui_from_selected(), tracks.load_text_layers(tp.layers())))
        canvas.layer_delete_requested.connect(tp.delete_layer)
        canvas.layer_duplicate_requested.connect(tp.duplicate_layer)
        canvas.undo_requested.connect(tp.undo)
        canvas.redo_requested.connect(tp.redo)
        canvas.color_picked.connect(tp.apply_eyedropper_color)

        if hasattr(tracks, "canvas"):
            def _on_tl_clip_clicked(tid: str, cid: str) -> None:
                if tid.startswith("T"):
                    tp.set_target_mode("layer")
                    tp.select_layer(cid)
                    if self.active_panel != "text":
                        self.open_tool_panel("text", target_mode="layer")
                elif tid in ("SUB_ORIG", "S1"):
                    raw_cid = cid[5:] if cid.startswith("orig_") else cid
                    self._on_timeline_cue_selected(raw_cid, "s1")
                elif tid in ("SUB_VI", "S2"):
                    raw_cid = cid[4:] if cid.startswith("sub_") else cid
                    self._on_timeline_cue_selected(raw_cid, "s2")
                elif tid in ("C1", "M1"):
                    self.open_tool_panel("coverSub")
                elif tid in ("V2", "O1"):
                    self.open_tool_panel("overlay")
                elif tid == "F1":
                    self.open_tool_panel("filter")
            tracks.canvas.clip_selected.connect(_on_tl_clip_clicked)
            def _on_tl_text_moved(clip_id: str, start_ms: int, end_ms: int) -> None:
                for ly in tp.layers():
                    if ly.layer_id == clip_id:
                        ly.start_ms = start_ms
                        ly.end_ms = end_ms
                        canvas.update()
                        if tp.selected_layer() is ly:
                            tp._sync_ui_from_selected()
                        break
            tracks.canvas.clip_timing_changed.connect(_on_tl_text_moved)

        # 2. Che Sub Studio <-> Canvas <-> Timeline
        mp = self.sub_mask_panel
        mp.selection_changed.connect(canvas.set_selected_mask)
        mp.draw_mode_toggled.connect(canvas.set_mask_draw_mode)
        mp.apply_clicked.connect(lambda: show_toast(self, f"Đã áp dụng {len(mp.regions())} vùng Che Sub.", "success"))

        canvas.mask_selected.connect(mp.select_region)
        canvas.mask_changed.connect(lambda _rid: (mp._sync_ui_from_selected(), tracks.load_sub_mask_regions(mp.regions())))
        canvas.mask_drawn.connect(lambda x, y, w, h: (mp.add_region(x, y, w, h), mp.btn_draw.setChecked(False)))
        canvas.mask_delete_requested.connect(mp.delete_region)
        canvas.mask_duplicate_requested.connect(mp.duplicate_region)
        canvas.mask_undo_requested.connect(mp.undo)
        canvas.mask_quick_action.connect(mp.handle_quick_action)
        canvas.frame_sampled.connect(mp.set_sample_frame)

        # 3. Bộ lọc màu <-> Canvas
        fp = self.color_filter_panel
        if hasattr(fp, "set_sample_frame"):
            canvas.frame_sampled.connect(fp.set_sample_frame)
        if hasattr(fp, "apply_clicked"):
            fp.apply_clicked.connect(lambda: show_toast(self, "Đã áp dụng Bộ lọc màu lên video.", "success"))

        # 4. Phụ đề <-> Canvas (kể cả sửa trực tiếp bằng nhấp đúp / thanh nổi trên video)
        self.subtitle_panel.style_changed.connect(canvas.set_subtitle_style)
        if hasattr(canvas, "subtitle_text_edited"):
            canvas.subtitle_text_edited.connect(self._on_canvas_subtitle_text_edited)
        elif hasattr(canvas, "subtitle_edited"):
            canvas.subtitle_edited.connect(self._on_canvas_subtitle_edited)
        if hasattr(canvas, "subtitle_cue_clicked"):
            canvas.subtitle_cue_clicked.connect(lambda cid: self._on_timeline_cue_selected(cid, "sub"))
        if hasattr(canvas, "subtitle_regen_requested"):
            canvas.subtitle_regen_requested.connect(self._on_canvas_subtitle_regen)
        if hasattr(canvas, "subtitle_position_changed") and hasattr(self.subtitle_panel, "set_bottom_margin_pct"):
            canvas.subtitle_position_changed.connect(self.subtitle_panel.set_bottom_margin_pct)
        if hasattr(canvas, "subtitle_transform_changed"):
            canvas.subtitle_transform_changed.connect(self._on_canvas_subtitle_transform_changed)
        if hasattr(canvas, "subtitle_delete_requested"):
            canvas.subtitle_delete_requested.connect(self._on_canvas_subtitle_delete)

        # 5. Watermark <-> Canvas
        self.watermark_panel.watermarks_changed.connect(canvas.set_watermarks)

        # 6. Lớp phủ (Overlay) <-> Canvas <-> Timeline V2
        def _on_overlays_changed(ov_list: list) -> None:
            canvas.set_overlays(ov_list)
            if hasattr(tracks, "load_overlay_layers"):
                tracks.load_overlay_layers(ov_list)
        self.overlay_panel.overlays_changed.connect(_on_overlays_changed)

        # 7. Đồng bộ thời gian phát cho các studio (KHÔNG ghi đè nội dung/style khi người dùng đang gõ!)
        if hasattr(canvas, "raw_frame_ready") and hasattr(self, "source_video_panel"):
            canvas.raw_frame_ready.connect(
                lambda img: self.source_video_panel.display_shared_frame(
                    img, self.video_player.current_position_ms(), self.video_player.duration_ms()
                )
            )

        def _sync_ctx(pos_ms: int, dur_ms: int) -> None:
            for p in (tp, mp, fp):
                if hasattr(p, "set_playback_context"):
                    p.set_playback_context(pos_ms, dur_ms)
            if hasattr(canvas, "active_subtitle_cue_at"):
                cid, txt = canvas.active_subtitle_cue_at(pos_ms)
                if cid and cid != getattr(self, "_last_synced_play_cid", ""):
                    self._last_synced_play_cid = cid
                    cue_now = self.tracks_bridge.store.get_cue(self._current_video_id, cid)
                    if cue_now is not None and hasattr(self, "dual_sub_bar"):
                        if not self.dual_sub_bar.edt_orig.hasFocus() and not self.dual_sub_bar.edt_tr.hasFocus():
                            row_now = self._find_segment_row_by_cue(cid)
                            if row_now >= 0:
                                self.dual_sub_bar.load_cue(row_now, cue_now.source_text, cue_now.translated_text)
                    if hasattr(tp, "target_mode") and tp.target_mode() in ("subtitle", "source_subtitle"):
                        if not (hasattr(tp, "text_edit") and tp.text_edit.hasFocus()):
                            is_orig_m = tp.target_mode() == "source_subtitle"
                            st_now = (
                                {**dict(getattr(canvas, "_s1_subtitle_style", {})), **dict(cue_now.s1_style or {})}
                                if (is_orig_m and cue_now)
                                else ({**dict(getattr(canvas, "_subtitle_style", {})), **dict(cue_now.s2_style or {})} if cue_now else None)
                            )
                            tp.sync_active_subtitle(
                                cid,
                                (cue_now.source_text if (is_orig_m and cue_now) else txt),
                                style=st_now,
                                track_kind=("S1" if is_orig_m else "S2"),
                            )
        self.video_player.time_updated.connect(_sync_ctx)

    def _persist_text_layers_to_store(self) -> None:
        if not self._current_video_id:
            return
        try:
            serialized = [ly.to_dict() for ly in self.text_studio_panel.layers()]
            self.tracks_bridge.store.set_text_layers(self._current_video_id, serialized, auto_save=False)
        except Exception:
            pass

    def _on_subtitle_style_scoped(self, scope: str, track_kind: str, style_dict: dict) -> None:
        """Áp dụng trực tiếp kiểu chữ (S2 hoặc S1) theo phạm vi chọn — cập nhật Preview tức thì (<5ms),
        debounce lưu đĩa JSON 350ms để kéo slider/đổi cỡ chữ mượt 60 FPS kể cả với 1.000 câu (§10)."""
        canvas = self.video_player.video_canvas
        is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG")
        if is_orig:
            canvas.set_s1_subtitle_style({**style_dict, "enabled": True})
        elif scope == "all_s2":
            canvas.set_subtitle_style(style_dict)

        selected_ids = [
            cid.replace("sub_", "").replace("orig_", "")
            for cid in self.video_player.tracks_widget.canvas.selected_clip_ids
            if cid.startswith(("sub_", "orig_"))
        ]
        active_cid = self._selected_cue_id or (canvas.active_subtitle_cue_at(canvas._time_ms)[0] if hasattr(canvas, "active_subtitle_cue_at") else "")
        cue_obj = self.tracks_bridge.store.get_cue(self._current_video_id, active_cid) if active_cid else None
        spk = cue_obj.speaker_id if cue_obj is not None else ""

        if self._current_video_id:
            self.tracks_bridge.apply_style_scope(
                self._current_video_id,
                scope,
                "S1" if is_orig else "S2",
                style_dict,
                cue_id=active_cid,
                selected_cue_ids=selected_ids,
                speaker_id=spk,
                auto_save=False,
                emit_updates=False,
            )
            if not getattr(canvas, "_subtitle_cues", None):
                canvas.set_subtitle_cues(self.tracks_bridge.store.get_cues(self._current_video_id))
            if not hasattr(self, "_style_save_timer"):
                self._style_save_timer = QTimer(self)
                self._style_save_timer.setSingleShot(True)
                self._style_save_timer.timeout.connect(self._flush_pending_style_save)
            self._style_save_timer.start(350)
        canvas.update()

    def _flush_pending_style_save(self) -> None:
        if self._current_video_id:
            try:
                self.tracks_bridge.store.save_video_state(self._current_video_id)
            except Exception:
                pass

    def _on_source_subtitle_text_edited(self, cue_id: str, new_src: str) -> None:
        clean = (new_src or "").strip()
        if self._current_video_id:
            self.tracks_bridge.update_cue_source_text(self._current_video_id, cue_id, clean)
        row = self._find_segment_row_by_cue(cue_id)
        if 0 <= row < len(self._segments):
            self._segments[row].source_text = clean
        self.video_player.video_canvas.update()

    def _on_cue_locks_changed(self, cue_id: str, content_locked: bool, style_locked: bool, timing_locked: bool) -> None:
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is not None:
            cue.content_locked = bool(content_locked)
            cue.style_locked = bool(style_locked)
            cue.timing_locked = bool(timing_locked)
            self.tracks_bridge.store.upsert_cue(cue, auto_save=True)

    def _on_canvas_subtitle_transform_changed(self, cue_id: str, pos_x: float, pos_y: float) -> None:
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is not None and not cue.style_locked:
            st = dict(cue.s2_style or {})
            st["pos_x"] = pos_x
            st["pos_y"] = pos_y
            st["bottom_margin_pct"] = round(max(2.0, min(85.0, (1.0 - pos_y - 0.04) * 100.0)), 1)
            cue.s2_style = st
            cue.style_overridden = True
            self.tracks_bridge.store.upsert_cue(cue, auto_save=False)

    def _on_canvas_subtitle_text_edited(self, cue_id: str, new_text: str, *, live: bool = False) -> None:
        clean = (new_text or "").strip()
        if live:
            # Cập nhật tức thì trên bộ nhớ + Preview + Timeline (0ms, không ghi đĩa/DB hay bắn toast trên từng phím gõ!)
            cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
            if cue is not None:
                cue.translated_text = clean
                cue.manual_text_edited = True
                if cue.has_valid_audio():
                    cue.dirty_tts = True
                self.video_player.tracks_widget.upsert_subtitle_cue(cue)
            row = self._find_segment_row_by_cue(cue_id)
            if row < 0 and cue is not None:
                row = max(0, int(cue.index) - 1) if (1 <= int(cue.index) <= len(self._segments)) else -1
            if 0 <= row < len(self._segments):
                self._segments[row].translated_text = clean
            self.video_player.video_canvas.update()
            self._pending_live_sub_edit = (cue_id, row, clean)
            if not hasattr(self, "_live_sub_save_timer"):
                self._live_sub_save_timer = QTimer(self)
                self._live_sub_save_timer.setSingleShot(True)
                self._live_sub_save_timer.timeout.connect(self._flush_live_subtitle_edit)
            self._live_sub_save_timer.start(350)
            return
        cue = self.tracks_bridge.mark_translation_edited(self._current_video_id, cue_id, clean)
        row = self._find_segment_row_by_cue(cue_id)
        if row < 0 and cue is not None:
            row = max(0, int(cue.index) - 1) if (1 <= int(cue.index) <= len(self._segments)) else -1
        if 0 <= row < len(self._segments):
            self._segments[row].translated_text = clean
            if hasattr(self, "table") and row < self.table.rowCount():
                it = self.table.item(row, 4)
                if it is not None:
                    self._suppress_edit = True
                    it.setText(clean)
                    self._suppress_edit = False
            self.segment_text_edited.emit(row, clean)
        self._refresh_preview_subtitles_and_audio()
        show_toast(self, f"Đã lưu bản dịch câu #{(row + 1) if row >= 0 else cue_id}.", "success")

    def _flush_live_subtitle_edit(self) -> None:
        pending = getattr(self, "_pending_live_sub_edit", None)
        if not pending:
            return
        self._pending_live_sub_edit = None
        cue_id, row, clean = pending
        self.tracks_bridge.store.save_video_state(self._current_video_id)
        if 0 <= row < len(self._segments):
            if hasattr(self, "table") and row < self.table.rowCount():
                it = self.table.item(row, 4)
                if it is not None:
                    self._suppress_edit = True
                    it.setText(clean)
                    self._suppress_edit = False
            self.segment_text_edited.emit(row, clean)
        self._refresh_dirty_badge()

    def _on_canvas_subtitle_regen(self, cue_id: str) -> None:
        row = self._find_segment_row_by_cue(cue_id)
        if 0 <= row < len(self._segments):
            self.dub_selected_requested.emit([row], self.current_audio_params())

    def _on_canvas_subtitle_edited(self, cue_idx: int, new_text: str) -> None:
        cues = self.tracks_bridge.store.get_cues(self._current_video_id)
        if 0 <= cue_idx < len(cues):
            self._on_canvas_subtitle_text_edited(cues[cue_idx].cue_id, new_text)
        elif 0 <= cue_idx < len(self._segments):
            cid = make_cue_id(self._segments[cue_idx].index, getattr(self._segments[cue_idx], "id", None))
            self._on_canvas_subtitle_text_edited(cid, new_text)

    # ------------------------------------------------------------------
    # KIỂM ĐỊNH THỰC TẾ KẾT QUẢ AI, PREVIEW AUDIO & GHI NHỚ BỐ CỤC
    # ------------------------------------------------------------------
    def run_full_cue_audit(self):
        """Kiểm định toàn bộ câu thoại, file audio thực tế và trạng thái Preview (không báo giả 100%)."""
        from core.dubbing.cue_audit import audit_dubbing_cues

        cues = self.tracks_bridge.store.get_cues(self._current_video_id)
        if not cues and self._segments:
            cues = list(self._segments)
        dur_ms = max(0, int(self.video_player.duration_ms()))
        ignored = self.ai_card.ignored_issue_ids() if hasattr(self, "ai_card") else set()
        summary = audit_dubbing_cues(cues, video_duration_ms=dur_ms, ignored_issue_ids=ignored)
        prev_ok, prev_msg = self.dub_syncer.is_preview_audio_ready()

        # Cập nhật tóm tắt video thực tế lên AIProcessingCard
        if self._video_path and self._video_path.is_file():
            mm, ss = divmod(max(0, dur_ms // 1000), 60)
            spk_set = {str(getattr(c, "speaker_id", "NV1") or "NV1") for c in cues} if cues else set()
            self.ai_card.set_video_summary(
                f"Video: {self._video_path.name} · {mm:02d}:{ss:02d} · {summary.total} câu · {len(spk_set)} vai"
            )
        else:
            self.ai_card.set_video_summary("Video: Chưa có")

        self.ai_card.set_audit_summary(summary)
        self.ai_card.set_preview_audio_status(prev_ok, prev_msg)
        return summary, prev_ok, prev_msg

    def _play_dubbed_preview(self) -> None:
        if self._video_path and self._video_path.is_file():
            self._switch_center_mode(1)
        self._sync_mixer_to_dub_syncer()
        self.video_player.toggle_play()

    def _reinit_preview_audio(self) -> None:
        self.dub_syncer.reset_player()
        if self._merged_output is not None and self._merged_output.is_file():
            self.set_merged_output(self._merged_output)
        self._sync_mixer_to_dub_syncer()
        summary, prev_ok, prev_msg = self.run_full_cue_audit()
        self.ai_card.mark_ready_for_editing(
            total_cues=summary.total,
            audit_summary=summary,
            preview_ready=prev_ok,
            preview_msg=prev_msg,
        )
        show_toast(self, f"Đã khởi tạo lại Preview: {prev_msg}", "success" if prev_ok else "warning")

    def _goto_audit_issue(self, cue_idx: int, start_ms: int) -> None:
        self._switch_center_mode(1)
        self.video_player.seek_ms(max(0, int(start_ms)))
        if hasattr(self, "table") and 0 <= cue_idx < self.table.rowCount():
            self.table.selectRow(cue_idx)
        cues = self.tracks_bridge.store.get_cues(self._current_video_id)
        if 0 <= cue_idx < len(cues):
            cid = cues[cue_idx].cue_id
            if hasattr(self.video_player.tracks_widget, "select_cue"):
                self.video_player.tracks_widget.select_cue(cid)

    def _edit_audit_issue(self, cue_idx: int) -> None:
        self._switch_center_mode(2)
        if hasattr(self, "table") and 0 <= cue_idx < self.table.rowCount():
            self.table.selectRow(cue_idx)
            it = self.table.item(cue_idx, 4)
            if it is not None:
                self.table.setCurrentItem(it)
                self.table.editItem(it)

    def _retry_single_audit_issue(self, cue_idx: int) -> None:
        if 0 <= cue_idx < len(self._segments):
            self.dub_selected_requested.emit([cue_idx], self.current_audio_params())
            show_toast(self, f"Đang chạy lại riêng câu #{cue_idx + 1} (giữ nguyên các câu đã đạt)...", "info")

    def _qa_selected_row_index(self) -> int:
        if self._selected_cue_id:
            r = self._find_segment_row_by_cue(self._selected_cue_id)
            if 0 <= r < len(self._segments):
                return r
        if hasattr(self, "table"):
            r = self.table.currentRow()
            if 0 <= r < len(self._segments):
                return r
        return 0 if self._segments else -1

    def _qa_retranslate_selected(self) -> None:
        r = self._qa_selected_row_index()
        if 0 <= r < len(self._segments):
            self.retranslate_cue_requested.emit(r)
            show_toast(self, f"Đang dịch lại câu #{r + 1}...", "info")
        else:
            show_toast(self, "Chưa có câu thoại nào để dịch lại.", "warning")

    def _qa_regen_voice(self) -> None:
        dirty = [
            r for r, s in enumerate(self._segments)
            if (s.duration_warning or "").startswith("LỖI")
            or not (s.tts_audio_path and Path(s.tts_audio_path).is_file())
        ]
        if dirty:
            self.dub_selected_requested.emit(dirty, self.current_audio_params())
            show_toast(self, f"Đang tạo lại giọng cho {len(dirty)} câu thiếu/lỗi...", "info")
            return
        r = self._qa_selected_row_index()
        if 0 <= r < len(self._segments):
            self.dub_selected_requested.emit([r], self.current_audio_params())
            show_toast(self, f"Đang tạo lại giọng cho câu #{r + 1}...", "info")
        else:
            show_toast(self, "Chưa có câu thoại nào để tạo giọng.", "warning")

    def _qa_preview_selected(self) -> None:
        r = self._qa_selected_row_index()
        if 0 <= r < len(self._segments) and self._segments[r].tts_audio_path and Path(self._segments[r].tts_audio_path).is_file():
            self.on_preview_row(r)
        else:
            self._play_dubbed_preview()

    def _qa_goto_next_error(self) -> None:
        summ = getattr(self.ai_card, "_audit_summary", None)
        if summ is not None and summ.issues:
            active_issues = [it for it in summ.issues if not it.ignored]
            if active_issues:
                iss = active_issues[self._issue_cursor % len(active_issues)]
                self._issue_cursor += 1
                self._goto_audit_issue(iss.index, iss.start_ms)
                return
        self._jump_next_sync_issue()

    def _qa_undo_edit(self) -> None:
        if hasattr(self, "text_studio_panel") and hasattr(self.text_studio_panel, "undo"):
            self.text_studio_panel.undo()
            show_toast(self, "Đã hoàn tác chỉnh sửa gần nhất.", "info")

    def _save_layout_state(self, *_args) -> None:
        try:
            from PySide6.QtCore import QSettings

            s = QSettings("Demo98", "VietSubStudio")
            sizes = self.main_splitter.sizes()
            if len(sizes) == 5 and sum(sizes) > 200:
                s.setValue("tts_main_splitter_sizes", [int(x) for x in sizes])
            if hasattr(self.video_player, "video_ratio"):
                s.setValue("tts_video_ratio", float(self.video_player.video_ratio()))
        except Exception:
            pass

    def _restore_layout_state(self) -> None:
        try:
            from PySide6.QtCore import QSettings

            s = QSettings("Demo98", "VietSubStudio")
            raw = s.value("tts_main_splitter_sizes", None)
            if isinstance(raw, list) and len(raw) == 5:
                vals = [max(0, int(x)) for x in raw]
                if vals[2] >= 320:
                    vals[3] = 0  # Dock công cụ bắt đầu đóng gọn
                    self.main_splitter.setSizes(vals)
            vr = s.value("tts_video_ratio", None)
            if vr is not None and hasattr(self.video_player, "set_video_ratio"):
                self.video_player.set_video_ratio(float(vr))
        except Exception:
            pass

    def _toggle_focus_preview(self, focused: bool) -> None:
        sizes = list(self.main_splitter.sizes())
        if len(sizes) != 5:
            return
        if focused:
            self._saved_focus_sizes = list(sizes)
            total = max(800, sum(sizes))
            self.source_video_panel.setVisible(False)
            self.right_column_wrap.setVisible(False)
            self.close_tool_panel()
            self.main_splitter.setSizes([0, 0, total, 0, 0])
        else:
            self.source_video_panel.setVisible(True)
            self.right_column_wrap.setVisible(True)
            self.main_splitter.setSizes(self._saved_focus_sizes or [250, 0, 820, 0, 320])
            self._saved_focus_sizes = None

    def reset_default_layout(self) -> None:
        if hasattr(self, "btn_focus_preview") and self.btn_focus_preview.isChecked():
            self.btn_focus_preview.setChecked(False)
        self.source_video_panel.setVisible(True)
        self.right_column_wrap.setVisible(True)
        self.close_tool_panel()
        self.main_splitter.setSizes([250, 0, 820, 0, 320])
        if hasattr(self.video_player, "reset_split_ratio"):
            self.video_player.reset_split_ratio()
        self._save_layout_state()
        show_toast(self, "Đã khôi phục bố cục mặc định.", "info")

    def _on_dub_color_changed(self, stack=None) -> None:
        st = stack if stack is not None else getattr(self.color_filter_panel, "_stack", None)
        if st is not None:
            self.video_player.video_canvas.set_color_stack(st)
            if hasattr(self.video_player.tracks_widget, "load_color_filters"):
                self.video_player.tracks_widget.load_color_filters(st)

    def _on_dub_text_layers_changed(self, layers=None) -> None:
        lyrs = layers if layers is not None else (self.text_studio_panel.layers() if hasattr(self.text_studio_panel, "layers") else getattr(self.text_studio_panel, "_layers", []))
        sel_ly = self.text_studio_panel.selected_layer() if hasattr(self.text_studio_panel, "selected_layer") else None
        sel_id = sel_ly.layer_id if sel_ly is not None else (self.text_studio_panel.selected_layer_id() if hasattr(self.text_studio_panel, "selected_layer_id") else "")
        cur_ms = self.video_player.current_position_ms()
        dur_ms = max(5000, self.video_player.duration_ms())
        for ly in lyrs:
            if getattr(ly, "start_ms", 0) == 0 and getattr(ly, "end_ms", 5000) == 5000 and cur_ms > 4500:
                ly.start_ms = cur_ms
                ly.end_ms = min(dur_ms, cur_ms + 5000)
        self.video_player.video_canvas.set_layers(lyrs, sel_id)
        if hasattr(self.video_player.tracks_widget, "load_text_layers"):
            self.video_player.tracks_widget.load_text_layers(lyrs)

    def _on_dub_mask_regions_changed(self, regs=None) -> None:
        rg = regs if regs is not None else (self.sub_mask_panel.regions() if hasattr(self.sub_mask_panel, "regions") else [])
        sel_r = self.sub_mask_panel.selected_region() if hasattr(self.sub_mask_panel, "selected_region") else None
        sel_id = sel_r.region_id if sel_r is not None else (self.sub_mask_panel.selected_region_id() if hasattr(self.sub_mask_panel, "selected_region_id") else "")
        self.video_player.video_canvas.set_mask_regions(rg, sel_id)
        if hasattr(self.video_player.tracks_widget, "load_sub_mask_regions"):
            self.video_player.tracks_widget.load_sub_mask_regions(rg)

    def _set_right_tool_dock_width(self, target_w: int) -> None:
        """Mở rộng hoặc thu gọn thực sự cột công cụ (index 3) trong main_splitter để bảng luôn hiển thị rõ ràng."""
        sizes = list(self.main_splitter.sizes())
        if len(sizes) != 5:
            return
        cur_w = sizes[3]
        delta = target_w - cur_w
        if delta == 0:
            return
        sizes[3] = target_w
        sizes[2] = max(360, sizes[2] - delta)
        self.main_splitter.setSizes(sizes)

    def open_tool_panel(self, panel_id: str, *, target_mode: str | None = None) -> None:
        """Mở trực tiếp bảng thuộc tính công cụ (không đóng nếu đang mở) — dùng cho chọn 1 chạm trên Preview/Timeline."""
        if panel_id not in self._panel_indices:
            return
        canvas = self.video_player.video_canvas
        if panel_id != "coverSub" and hasattr(canvas, "is_mask_draw_mode") and canvas.is_mask_draw_mode():
            canvas.set_mask_draw_mode(False)
            if hasattr(self.sub_mask_panel, "btn_draw"):
                self.sub_mask_panel.btn_draw.setChecked(False)

        self.active_panel = panel_id
        target_w = self._panel_widgets.get(panel_id)
        if target_w is not None:
            self.right_tool_stack.setCurrentWidget(target_w)
        else:
            self.right_tool_stack.setCurrentIndex(self._panel_indices[panel_id])
        self.lbl_panel_title.setText(f"<b>{self._panel_titles.get(panel_id, panel_id)}</b>")

        has_own_chrome = panel_id in ("text", "filter", "coverSub")
        if hasattr(self, "_right_dock_header"):
            self._right_dock_header.setVisible(not has_own_chrome)
        if hasattr(self, "_right_dock_footer"):
            self._right_dock_footer.setVisible(not has_own_chrome)

        self.right_panel.setVisible(True)
        self._set_right_tool_dock_width(350 if panel_id == "coverSub" else 340)

        canvas.set_mask_edit_active(panel_id == "coverSub")
        if panel_id == "text":
            has_subs = bool(self._segments or self.tracks_bridge.store.get_cues(self._current_video_id))
            desired_mode = target_mode or ("subtitle" if has_subs else "layer")
            if desired_mode in ("subtitle", "source_subtitle") and has_subs and hasattr(self.text_studio_panel, "set_target_mode"):
                self.text_studio_panel.set_target_mode(desired_mode)
                cid = self._selected_cue_id or (canvas.active_subtitle_cue_at(canvas._time_ms)[0] if hasattr(canvas, "active_subtitle_cue_at") else "")
                cue_obj = self.tracks_bridge.store.get_cue(self._current_video_id, cid) if cid else None
                if cue_obj is None and self._segments:
                    s0 = self._segments[0]
                    cid = make_cue_id(s0.index, getattr(s0, "id", None))
                    cue_obj = self.tracks_bridge.store.get_cue(self._current_video_id, cid)
                if cue_obj is not None:
                    is_s1 = desired_mode == "source_subtitle"
                    merged_st = (
                        {**dict(getattr(canvas, "_s1_subtitle_style", {})), **dict(cue_obj.s1_style or {})}
                        if is_s1
                        else {**dict(getattr(canvas, "_subtitle_style", {})), **dict(cue_obj.s2_style or {})}
                    )
                    self.text_studio_panel.sync_active_subtitle(
                        cue_obj.cue_id,
                        (cue_obj.source_text if is_s1 else (cue_obj.translated_text or cue_obj.source_text or "")),
                        style=merged_st,
                        track_kind=("S1" if is_s1 else "S2"),
                        speaker_id=cue_obj.speaker_id,
                    )
            elif hasattr(self.text_studio_panel, "layers"):
                if hasattr(self.text_studio_panel, "set_target_mode"):
                    self.text_studio_panel.set_target_mode("layer")
                if not self.text_studio_panel.layers():
                    self.text_studio_panel.add_layer("Nhập văn bản tiếng Việt...", name="Tiêu đề chính")
        elif panel_id == "coverSub" and hasattr(self.sub_mask_panel, "all_regions") and not self.sub_mask_panel.all_regions():
            self.sub_mask_panel.add_region()
        self._sync_top_tool_buttons()

    def toggle_tool_panel(self, panel_id: str) -> None:
        """Trạng thái activePanel duy nhất: bấm cùng nút để đóng, bấm nút khác để chuyển mượt không gián đoạn video."""
        if panel_id not in self._panel_indices:
            return
        if self.active_panel == panel_id:
            self.close_tool_panel()
            return
        self.open_tool_panel(panel_id)

    def close_tool_panel(self) -> None:
        canvas = self.video_player.video_canvas
        if hasattr(canvas, "set_mask_draw_mode"):
            canvas.set_mask_draw_mode(False)
        if hasattr(canvas, "set_mask_edit_active"):
            canvas.set_mask_edit_active(False)
        if hasattr(self.sub_mask_panel, "btn_draw"):
            self.sub_mask_panel.btn_draw.setChecked(False)
        self.active_panel = None
        self._set_right_tool_dock_width(0)
        self.right_panel.setVisible(False)
        self._sync_top_tool_buttons()

    def _sync_top_tool_buttons(self) -> None:
        tok = get_theme_manager().tokens()
        for pid, btn in self._top_tool_buttons.items():
            is_act = pid == self.active_panel
            btn.blockSignals(True)
            btn.setChecked(is_act)
            btn.blockSignals(False)
            if is_act:
                btn.setStyleSheet(
                    f"QPushButton {{ border: 1px solid rgba({tok.accent_rgb}, 0.50); border-radius: 6px; "
                    f"background-color: rgba({tok.accent_rgb}, 0.14); color: {tok.accent_hover}; padding: 4px 7px; font-size: 12px; font-weight: 700; }}"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { border: 1px solid transparent; border-radius: 6px; background: transparent; padding: 4px 7px; font-size: 12px; color: #D4D4DC; }"
                    "QPushButton:hover { background-color: rgba(255,255,255,0.06); color: #FFFFFF; }"
                )

    def _on_esc_pressed(self) -> None:
        if self.active_panel is None:
            return
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QSpinBox, QDoubleSpinBox)):
            return
        self.close_tool_panel()

    def _reset_active_panel(self) -> None:
        w = self.right_tool_stack.currentWidget()
        if hasattr(w, "reset_defaults"):
            w.reset_defaults()  # type: ignore[attr-defined]
        elif self.active_panel == "filter" and hasattr(self.color_filter_panel, "reset_all"):
            self.color_filter_panel.reset_all()
        self.lbl_footer_status.setText(f"● Đã đặt lại cấu hình {self.active_panel or ''}.")

    def _apply_active_panel(self) -> None:
        scope = self.cmb_panel_scope.currentText()
        self.lbl_footer_status.setText(f"● Đã áp dụng {self._panel_titles.get(self.active_panel or '', '')} ({scope}).")

    def _build_right_voice_panel(self) -> QFrame:
        panel = QFrame()
        rp = QVBoxLayout(panel)
        rp.setContentsMargins(0, 0, 0, 0)

        self.right_tabs = QTabWidget()
        self.right_tabs.addTab(self._build_voices_and_casting_tab(), "Giọng & Vai")
        self.right_tabs.addTab(self._build_params_tab(), "Thông số")
        self.right_tabs.addTab(self._build_clone_tab(), "Clone")
        self.right_tabs.addTab(self._build_mixer_tab(), "Tách & Phối")
        from ui.widgets.ai_audio_separator_panel import AIAudioSeparatorPanel

        self.ai_sep_panel = AIAudioSeparatorPanel(models_root=Path("models"), parent=self)
        self.ai_sep_panel.separate_requested.connect(self._on_ai_separate_clicked)
        self.ai_sep_panel.play_audio_requested.connect(self.play_audio_file_requested.emit)
        self.right_tabs.addTab(self.ai_sep_panel, "Âm thanh AI (UVR)")
        rp.addWidget(self.right_tabs, 1)
        return panel

    def _on_ai_separate_clicked(self, sep_opts: object) -> None:
        if self._video_path is None or not self._video_path.is_file():
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video trước khi tách âm thanh AI.")
            return
        self.ai_separate_requested.emit(self._video_path, sep_opts)

    def _build_voices_and_casting_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        m_row = QHBoxLayout()
        self.btn_mode_single = QPushButton("1 Giọng")
        self.btn_mode_single.setCheckable(True)
        self.btn_mode_multi = QPushButton("Nhiều nhân vật")
        self.btn_mode_multi.setCheckable(True)
        self.btn_mode_multi.setChecked(True)
        self.btn_mode_single.clicked.connect(lambda: self._set_casting_mode("single"))
        self.btn_mode_multi.clicked.connect(lambda: self._set_casting_mode("multi"))
        m_row.addWidget(self.btn_mode_single)
        m_row.addWidget(self.btn_mode_multi)
        lay.addLayout(m_row)

        self.edt_voice_search = QLineEdit()
        self.edt_voice_search.setPlaceholderText("Tìm giọng theo tên, vùng miền, engine...")
        self.edt_voice_search.textChanged.connect(self._filter_voice_list)
        lay.addWidget(self.edt_voice_search)

        f_row = QHBoxLayout()
        self.cmb_engine_group = QComboBox()
        self.cmb_engine_group.addItems(["Tất cả Engine", "Offline", "Online"])
        self.cmb_engine_group.currentIndexChanged.connect(self._filter_voice_list)
        self.cmb_voice_cat = QComboBox()
        self.cmb_voice_cat.addItem("Tất cả")
        for c in VOICE_CATEGORIES:
            self.cmb_voice_cat.addItem(c)
        self.cmb_voice_cat.currentIndexChanged.connect(self._filter_voice_list)
        f_row.addWidget(self.cmb_engine_group)
        f_row.addWidget(self.cmb_voice_cat)
        lay.addLayout(f_row)

        self.voice_list = QListWidget()
        self.voice_list.setAlternatingRowColors(True)
        lay.addWidget(self.voice_list, 1)

        va = QHBoxLayout()
        btn_assign = QPushButton("Chọn giọng")
        btn_assign.setProperty("primary", True)
        btn_assign.clicked.connect(self._assign_selected_voice)
        btn_fav = QPushButton("Yêu thích")
        btn_fav.clicked.connect(self._toggle_selected_voice_fav)
        va.addWidget(btn_assign, 1)
        va.addWidget(btn_fav)
        lay.addLayout(va)

        p_row = QHBoxLayout()
        self.cmb_preset = QComboBox()
        btn_save_p = QPushButton("Lưu Preset")
        btn_save_p.clicked.connect(self._save_casting_preset)
        btn_load_p = QPushButton("Áp dụng")
        btn_load_p.clicked.connect(self._apply_casting_preset)
        p_row.addWidget(self.cmb_preset, 1)
        p_row.addWidget(btn_save_p)
        p_row.addWidget(btn_load_p)
        lay.addLayout(p_row)
        return w

    def _build_params_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self.sl_speed = CompactSliderRow("Tốc độ", 0.5, 2.0, 1.0, step=0.05, decimals=2, suffix="x")
        self.sl_vol = CompactSliderRow("Âm lượng", 0, 200, 100, step=5, suffix="%")
        self.sl_pitch = CompactSliderRow("Cao độ", -12.0, 12.0, 0.0, step=0.5, decimals=1, suffix="st")
        self.sl_pause_s = CompactSliderRow("Nghỉ câu", 0, 1500, 200, step=20, suffix="ms")
        self.sl_pause_c = CompactSliderRow("Nghỉ phẩy", 0, 800, 120, step=10, suffix="ms")
        self.sl_pause_p = CompactSliderRow("Nghỉ chấm", 0, 1200, 260, step=20, suffix="ms")
        self.sl_fade_in = CompactSliderRow("Fade In", 0, 500, 20, step=5, suffix="ms")
        self.sl_fade_out = CompactSliderRow("Fade Out", 0, 500, 30, step=5, suffix="ms")
        for s in (self.sl_speed, self.sl_vol, self.sl_pitch, self.sl_pause_s, self.sl_pause_c, self.sl_pause_p, self.sl_fade_in, self.sl_fade_out):
            lay.addWidget(s)

        self.cmb_emotion = QComboBox()
        for code, lbl in DUB_EMOTIONS:
            self.cmb_emotion.addItem(lbl, code)
        self.cmb_sync_mode = QComboBox()
        for code, lbl in SYNC_MODES:
            self.cmb_sync_mode.addItem(lbl, code)
        self.cmb_sync_mode.setCurrentIndex(1)
        lay.addWidget(QLabel("Cảm xúc giọng đọc:"))
        lay.addWidget(self.cmb_emotion)
        lay.addWidget(QLabel("Chế độ khớp thời lượng:"))
        lay.addWidget(self.cmb_sync_mode)
        lay.addStretch()
        return w

    def _build_clone_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self.edt_clone_name = QLineEdit()
        self.edt_clone_name.setPlaceholderText("Tên giọng cá nhân (VD: Giọng Reviewer A)...")
        btn_pick = QPushButton("Chọn mẫu WAV/MP3/M4A...")
        btn_pick.clicked.connect(self._pick_clone_sample)
        self.lbl_clone_file = QLabel("Chưa chọn mẫu âm thanh.")
        self.lbl_clone_file.setStyleSheet("color: #A1A1AA; font-size: 11px;")

        trim_row = QHBoxLayout()
        self.sp_clone_start = QDoubleSpinBox()
        self.sp_clone_start.setRange(0.0, 300.0)
        self.sp_clone_start.setPrefix("Từ ")
        self.sp_clone_start.setSuffix("s")
        self.sp_clone_end = QDoubleSpinBox()
        self.sp_clone_end.setRange(0.0, 300.0)
        self.sp_clone_end.setPrefix("Đến ")
        self.sp_clone_end.setSuffix("s")
        trim_row.addWidget(self.sp_clone_start)
        trim_row.addWidget(self.sp_clone_end)

        self.chk_clone_denoise = QCheckBox("Lọc nhiễu nền FFmpeg")
        self.chk_clone_denoise.setChecked(True)
        self.chk_clone_consent = QCheckBox("Tôi xác nhận đã được chủ giọng nói cho phép sử dụng.")
        btn_save = QPushButton("Lưu vào thư viện giọng cá nhân")
        btn_save.setProperty("primary", True)
        btn_save.clicked.connect(self._save_clone_voice)

        self.custom_voice_list = QListWidget()
        btn_del = QPushButton("Xóa giọng đã chọn")
        btn_del.setProperty("danger", True)
        btn_del.clicked.connect(self._delete_custom_voice)

        for x in (self.edt_clone_name, btn_pick, self.lbl_clone_file):
            lay.addWidget(x)
        lay.addLayout(trim_row)
        for x in (self.chk_clone_denoise, self.chk_clone_consent, btn_save, self.custom_voice_list, btn_del):
            lay.addWidget(x)
        return w

    def _build_mixer_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        sep_stat = get_audio_sep_model_status()
        diar_ok, diar_msg = get_diarization_model_status()
        lbl_m = QLabel(
            f"• <b>Tách Vocal/BGM:</b> {sep_stat['htdemucs'][1]}<br>"
            f"• <b>Phân vai AI:</b> {diar_msg}"
        )
        lbl_m.setWordWrap(True)
        lbl_m.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(lbl_m)

        self.cmb_mix_mode = QComboBox()
        for code, lbl in MIX_MODES:
            self.cmb_mix_mode.addItem(lbl, code)
        self.cmb_mix_mode.setCurrentIndex(2)
        lay.addWidget(self.cmb_mix_mode)

        self.btn_run_sep = QPushButton("Tách giọng gốc & giữ nhạc nền")
        self.btn_run_sep.setProperty("primary", True)
        self.btn_run_sep.clicked.connect(self._trigger_separate_vocals)
        lay.addWidget(self.btn_run_sep)
        self.lbl_sep_status = QLabel("Chưa tách track giọng gốc.")
        self.lbl_sep_status.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(self.lbl_sep_status)
        lay.addStretch()
        return w

    # ------------------------------------------------------------------
    # Drag & Drop Video
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in _VIDEO_EXTS]
        if paths:
            self.video_queue_panel.add_video_paths(paths)
            self._load_video_into_preview(paths[0])

    # ------------------------------------------------------------------
    # Public API (100% tương thích HVSubMainWindow)
    # ------------------------------------------------------------------
    def set_data(self, segments: list[Segment], voice_map: dict[str, CharacterVoiceConfig]) -> None:
        self._segments = segments
        self._voice_map = dict(voice_map)
        self.btn_mode_table.setText(f" Lời thoại ({len(segments)})")
        self._suppress_edit = True
        self.table.setRowCount(0)
        for seg in segments:
            r = self.table.rowCount()
            self.table.insertRow(r)

            it_chk = QTableWidgetItem("")
            it_chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            it_chk.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(r, 0, it_chk)

            it_idx = QTableWidgetItem(str(seg.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 1, it_idx)

            it_time = QTableWidgetItem(f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 2, it_time)

            self.table.setItem(r, 3, QTableWidgetItem(seg.speaker_id))
            # Tách biệt S1/S2 (§05): KHÔNG sao chép nguyên văn chữ Trung sang cột Bản dịch khi chưa dịch!
            self.table.setItem(r, 4, QTableWidgetItem((seg.translated_text or "").strip()))

            vcfg = self._voice_map.get(seg.speaker_id)
            v_str = f"{vcfg.provider_id} / {vcfg.voice_id}" if vcfg else "Mặc định"
            it_v = QTableWidgetItem(v_str)
            it_v.setFlags(it_v.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 5, it_v)

            it_spd = QTableWidgetItem(f"{seg.tts_speed_applied:.2f}x")
            it_spd.setFlags(it_spd.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 6, it_spd)

            it_dur = QTableWidgetItem(f"{seg.tts_duration_ms / 1000.0:.2f}s" if seg.tts_duration_ms else "—")
            it_dur.setFlags(it_dur.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 7, it_dur)

            has_wav = bool(seg.tts_audio_path and Path(seg.tts_audio_path).is_file())
            st = "Lỗi" if (seg.duration_warning or "").startswith("LỖI") else ("Hoàn thành" if has_wav else "Chờ tạo")
            it_st = QTableWidgetItem(st)
            it_st.setFlags(it_st.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, 8, it_st)

            btn_play = QPushButton("")
            btn_play.setIcon(make_svg_icon("play", "#D4D4DC", 13))
            btn_play.setToolTip("Nghe thử câu này")
            btn_play.clicked.connect(lambda _=False, row=r: self.on_preview_row(row))
            self.table.setCellWidget(r, 9, btn_play)

            btn_reg = QPushButton("")
            btn_reg.setIcon(make_svg_icon("refresh_cw", "#D4D4DC", 13))
            btn_reg.setToolTip("Tạo lại giọng câu này")
            btn_reg.clicked.connect(lambda _=False, row=r: self.dub_selected_requested.emit([row], self.current_audio_params()))
            self.table.setCellWidget(r, 10, btn_reg)
        self._suppress_edit = False
        # Đồng bộ & khôi phục Auto-Tracks cho video hiện tại (giữ nguyên chỉnh sửa thủ công)
        cues = self.tracks_bridge.load_video_timeline(
            self._current_video_id,
            segments,
            voice_map=self._voice_map,
            video_duration_ms=self.video_player.duration_ms(),
        )
        self._populate_timeline_from_cues(cues)
        self._refresh_solo_speakers(cues)
        self._refresh_dirty_badge()

    def current_video_id(self) -> str:
        return self._current_video_id

    def pause_all_media(self) -> None:
        """Tạm dừng toàn bộ trình phát video/audio của Lồng tiếng AI (chống xung đột khi chuyển sang Review Phim AI)."""
        try:
            self.video_player.pause()
        except Exception:
            pass
        try:
            if hasattr(self, "source_video_panel"):
                self.source_video_panel.pause()
        except Exception:
            pass
        try:
            self.dub_syncer.stop_dub_audio()
        except Exception:
            pass
        try:
            if hasattr(self, "_cue_player"):
                self._cue_player.stop()
        except Exception:
            pass

    def _populate_timeline_from_cues(self, cues: list[AutoTrackCue]) -> None:
        tl = self.video_player.tracks_widget
        # Xóa sạch clip cũ của video trước để tuyệt đối không còn dư clip kéo dài vượt thời lượng video hiện tại!
        tl.clear_auto_tracks()
        vid_dur_ms = int(self.video_player.duration_ms() or 0)
        if vid_dur_ms <= 0 and hasattr(self, "source_video_panel") and self.source_video_panel._duration_ms > 0:
            vid_dur_ms = int(self.source_video_panel._duration_ms)
        if vid_dur_ms > 0:
            tl.canvas.duration_ms = vid_dur_ms
            tl.canvas.sync_size()

        clean_cues: list[AutoTrackCue] = []
        for cue in cues:
            if vid_dur_ms > 0:
                if cue.sub_start_ms >= vid_dur_ms - 50:
                    continue
                if cue.sub_end_ms > vid_dur_ms:
                    cue.sub_end_ms = vid_dur_ms
                if cue.orig_end_ms > vid_dur_ms:
                    cue.orig_end_ms = vid_dur_ms
            clean_cues.append(cue)
            if (cue.translated_text or cue.source_text or "").strip():
                tl.upsert_subtitle_cue(cue, defer_redraw=True)
            if cue.has_valid_audio():
                tl.upsert_audio_cue(cue, defer_redraw=True)
        if hasattr(tl, "finish_batch_update"):
            tl.finish_batch_update()
        self._refresh_preview_subtitles_and_audio(clean_cues)
        if hasattr(self, "dual_sub_bar") and self._segments:
            self.dual_sub_bar.load_cue(0, self._segments[0].source_text, self._segments[0].translated_text)
        self._sync_ai_card_video_header()

    def _sync_ai_card_video_header(self) -> None:
        """Đồng bộ nguồn dữ liệu phiên duy nhất giữa Video gốc · Preview · Timeline · Xử lý AI (§03)."""
        if not hasattr(self, "ai_card"):
            return
        vpath = self._video_path
        if vpath is None or not Path(vpath).is_file():
            self.ai_card.set_video_context("", 0, 0, 0)
            return
        dur_ms = int(self.video_player.duration_ms() or 0)
        if dur_ms <= 0 and hasattr(self, "source_video_panel"):
            dur_ms = int(getattr(self.source_video_panel, "_duration_ms", 0) or 0)
        cues = self.tracks_bridge.store.get_cues(self._current_video_id) if self._current_video_id else []
        cue_cnt = max(len(self._segments), len(cues))
        if cues:
            spks = {str(c.speaker_id or "NV1") for c in cues}
        elif self._segments:
            spks = {str(s.speaker_id or "NV1") for s in self._segments}
        else:
            spks = set()
        self.ai_card.set_video_context(Path(vpath).name, dur_ms, cue_cnt, len(spks))

    def _on_dual_source_edited(self, row_idx: int, new_src: str) -> None:
        """Sửa thủ công Chữ gốc: cập nhật riêng track Chữ gốc và bảng dữ liệu, KHÔNG ghi đè Bản dịch."""
        if not (0 <= row_idx < len(self._segments)):
            return
        seg = self._segments[row_idx]
        seg.source_text = new_src
        cid = make_cue_id(seg.index, seg.id)
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cid)
        if cue is not None:
            cue.source_text = new_src
            self.video_player.tracks_widget.upsert_subtitle_cue(cue)
            self._refresh_preview_subtitles_and_audio()

    def _on_dual_translation_edited(self, row_idx: int, new_tr: str) -> None:
        """Sửa thủ công Bản dịch: cập nhật Preview, Timeline và đánh dấu cần tạo lại giọng."""
        if not (0 <= row_idx < len(self._segments)):
            return
        self._on_inspector_text_edited(row_idx, new_tr, True, self._cue_versions.get(row_idx, 1))

    def _on_dual_sub_visibility_changed(self, show_orig: bool, show_tr: bool) -> None:
        tl = self.video_player.tracks_widget
        cues = self.tracks_bridge.store.get_cues(self._current_video_id)
        if hasattr(self, "chk_show_orig_track"):
            self.chk_show_orig_track.blockSignals(True)
            self.chk_show_orig_track.setChecked(show_orig)
            self.chk_show_orig_track.blockSignals(False)
        tl.set_show_original_subtitle_track(show_orig, cues)
        tr_vi = tl._find_track("SUB_VI")
        if tr_vi is not None:
            tr_vi.visible = bool(show_tr)
            tl.canvas.update()

    def _refresh_preview_subtitles_and_audio(self, cues: list[AutoTrackCue] | None = None) -> None:
        """Đồng bộ tức thì Phụ đề lên VideoPreviewCanvas và Audio Clip vào bộ phát giọng lồng."""
        all_cues = cues if cues is not None else self.tracks_bridge.store.get_cues(self._current_video_id)
        self.video_player.video_canvas.set_subtitle_cues(all_cues)
        self.dub_syncer.set_cues(all_cues)

    def _sync_mixer_to_dub_syncer(self) -> None:
        if not hasattr(self, "sl_bar_orig"):
            return
        mode = str(self.cmb_listen_mode.currentData() or "combined") if hasattr(self, "cmb_listen_mode") else "combined"
        solo = str(self.cmb_solo_speaker.currentData() or "") if hasattr(self, "cmb_solo_speaker") else ""
        dub_tr = self.video_player.tracks_widget._find_track("DUB_AI")
        dub_tr_muted = bool(dub_tr.muted) if dub_tr is not None else False
        self.dub_syncer.set_mixer_state(
            listen_mode=mode,
            orig_vol_pct=int(self.sl_bar_orig.value()),
            dub_vol_pct=int(self.sl_bar_dub.value()),
            bgm_vol_pct=int(self.sl_bar_bgm.value()),
            orig_muted=self.btn_mix_orig_mute.isChecked(),
            dub_muted=self.btn_mix_dub_mute.isChecked(),
            bgm_muted=self.btn_mix_bgm_mute.isChecked(),
            solo_speaker=solo,
            dub_track_muted=dub_tr_muted,
        )
        # Áp âm lượng gốc trực tiếp lên QAudioOutput của VideoTimelinePlayer (không phát trùng!)
        if getattr(self.dub_syncer, "_baked_video_mode", False):
            self.video_player.audio_output.setVolume(max(0.0, min(1.0, self.sl_bar_dub.value() / 100.0)))
        else:
            self.video_player.audio_output.setVolume(self.dub_syncer.effective_orig_volume())

    def _on_video_pos_sync_dub(self, pos_ms: int) -> None:
        """Mỗi khi Video Player tiến tới mốc pos_ms -> đồng bộ ngay giọng lồng AI và VU Meter."""
        orig_peak = 0.0
        tl = self.video_player.tracks_widget
        v_tr = tl._find_track("V1")
        if v_tr and v_tr.clips:
            media = tl.canvas._media_for(v_tr.clips[0])
            if media and media.waveform_peaks:
                slc = media.waveform_slice(max(0, pos_ms - 40), pos_ms + 40, 1)
                if slc:
                    orig_peak = slc[0]
        self.dub_syncer.sync_to_position(pos_ms, orig_peak=orig_peak)
        if hasattr(self, "source_video_panel") and self.source_video_panel.isVisible() and self.source_video_panel.is_sync_enabled:
            self.source_video_panel.sync_from_preview(pos_ms)

    def _on_vu_levels_updated(self, orig_lv: float, dub_lv: float, bgm_lv: float) -> None:
        if hasattr(self, "vu_orig"):
            self.vu_orig.set_level(orig_lv)
            self.vu_dub.set_level(dub_lv)
            self.vu_bgm.set_level(bgm_lv)

    def _on_timeline_batch_deleted(self, deleted_items: list[tuple[str, str, str]], _ripple: bool) -> None:
        """Xử lý xóa hàng loạt Clip: ghi tombstone để nền không tự khôi phục, dừng audio đã xóa, ẩn phụ đề ngay."""
        sub_deleted_cues: set[str] = set()
        aud_deleted_cues: set[str] = set()
        for track_id, clip_id, cue_id in deleted_items:
            if not cue_id:
                continue
            if track_id in ("DUB_AI", "A1") or clip_id.startswith("aud_"):
                aud_deleted_cues.add(cue_id)
            elif track_id in ("SUB_VI", "S1", "SUB_ORIG", "S2") or clip_id.startswith("sub_"):
                sub_deleted_cues.add(cue_id)

        for cid in sub_deleted_cues | aud_deleted_cues:
            cue = self.tracks_bridge.store.get_cue(self._current_video_id, cid)
            if cue is None:
                continue
            if cid in sub_deleted_cues and cid in aud_deleted_cues:
                # Xóa cả phụ đề lẫn giọng lồng -> đánh dấu tombstone
                self.tracks_bridge.store.remove_cue(self._current_video_id, cid, auto_save=True, mark_deleted=True)
            elif cid in aud_deleted_cues:
                # Chỉ xóa Audio Clip -> giữ file gốc trên ổ cứng, bỏ khỏi bản phối/Export & dừng phát
                cue.audio_path = ""
                cue.audio_duration_ms = 0
                self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
            elif cid in sub_deleted_cues:
                # Chỉ xóa Phụ đề -> ẩn phụ đề trên Preview, KHÔNG xóa giọng lồng nếu chưa chọn
                cue.translated_text = ""
                cue.source_text = ""
                if not cue.has_valid_audio():
                    self.tracks_bridge.store.remove_cue(self._current_video_id, cid, auto_save=True, mark_deleted=True)
                else:
                    self.tracks_bridge.store.upsert_cue(cue, auto_save=True)

        self._refresh_preview_subtitles_and_audio()
        self._refresh_dirty_badge()

    def _on_timeline_batch_cue_action(self, action: str, cue_ids: list[str]) -> None:
        rows = [self._find_segment_row_by_cue(cid) for cid in cue_ids]
        rows = sorted({r for r in rows if r >= 0})
        if not rows:
            return
        if action == "batch_resynthesize":
            self.dub_selected_requested.emit(rows, self.current_audio_params())
        elif action == "batch_retranslate":
            for r in rows:
                self.retranslate_cue_requested.emit(r)

    def _refresh_solo_speakers(self, cues: list[AutoTrackCue]) -> None:
        cur = str(self.cmb_solo_speaker.currentData() or "")
        speakers = sorted({c.speaker_id for c in cues if c.speaker_id})
        self.cmb_solo_speaker.blockSignals(True)
        self.cmb_solo_speaker.clear()
        self.cmb_solo_speaker.addItem("Solo NV: Tắt", "")
        for spk in speakers:
            self.cmb_solo_speaker.addItem(f"Solo: {spk}", spk)
        idx = self.cmb_solo_speaker.findData(cur)
        self.cmb_solo_speaker.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_solo_speaker.blockSignals(False)

    def _refresh_dirty_badge(self) -> None:
        dirty = [c for c in self.tracks_bridge.store.get_cues(self._current_video_id) if c.dirty_tts]
        self.btn_regen_dirty.setVisible(len(dirty) > 0)
        self.btn_regen_dirty.setText(f" Tạo lại giọng câu sửa ({len(dirty)})")

    # --- Handlers nhận sự kiện streaming từ AutoTracksBridge (trên UI Thread) ---
    def _on_bridge_subtitle_ready(self, video_id: str, cue: AutoTrackCue) -> None:
        if video_id != self._current_video_id:
            return
        self.video_player.tracks_widget.upsert_subtitle_cue(cue)
        cues = self.tracks_bridge.store.get_cues(video_id)
        self._refresh_preview_subtitles_and_audio(cues)
        self._refresh_solo_speakers(cues)
        self._refresh_dirty_badge()

    def _on_bridge_audio_ready(self, video_id: str, cue: AutoTrackCue) -> None:
        if video_id != self._current_video_id:
            return
        self.video_player.tracks_widget.upsert_audio_cue(cue)
        self.video_player.tracks_widget.upsert_subtitle_cue(cue)
        self._refresh_preview_subtitles_and_audio()
        self._refresh_dirty_badge()

    def _on_bridge_cue_updated(self, video_id: str, cue: AutoTrackCue) -> None:
        if video_id != self._current_video_id:
            return
        self.video_player.tracks_widget.upsert_subtitle_cue(cue)
        if cue.audio_path:
            self.video_player.tracks_widget.upsert_audio_cue(cue)
        self._refresh_preview_subtitles_and_audio()
        self._refresh_dirty_badge()
        if cue.cue_id == self._selected_cue_id:
            self._update_cue_compare_bar(cue)

    def _on_bridge_sync_issues(self, video_id: str, issues: list[SyncIssue]) -> None:
        if video_id != self._current_video_id:
            return
        self._sync_issues = list(issues)
        # Phân biệt lỗi đồng bộ thực tế vs trạng thái chờ tạo giọng/chờ dịch (§11)
        real_sync = [it for it in self._sync_issues if it.code in ("overlap", "tts_longer_than_sub", "exceeds_video", "missing_audio_file")]
        wait_tts = [it for it in self._sync_issues if it.code in ("missing_tts", "waiting_tts")]
        wait_tr = [it for it in self._sync_issues if it.code in ("untranslated", "waiting_translation", "waiting_api")]

        if real_sync:
            has_err = any(it.severity == "error" for it in real_sync)
            col = "#EF4444" if has_err else "#F59E0B"
            self.btn_sync_issues.setText(f"⚠ {len(real_sync)} cảnh báo đồng bộ")
            self.btn_sync_issues.setStyleSheet(f"QPushButton {{ color: {col}; border: 1px solid {col}; border-radius: 5px; padding: 2px 8px; font-weight: 600; }}")
        elif wait_tts:
            self.btn_sync_issues.setText(f"● {len(wait_tts)} câu đang chờ tạo giọng")
            self.btn_sync_issues.setStyleSheet("QPushButton { color: #38BDF8; border: 1px solid #1E3A5F; border-radius: 5px; padding: 2px 8px; font-weight: 600; }")
        elif wait_tr:
            self.btn_sync_issues.setText(f"● {len(wait_tr)} câu đang chờ dịch")
            self.btn_sync_issues.setStyleSheet("QPushButton { color: #F59E0B; border: 1px solid #4A3718; border-radius: 5px; padding: 2px 8px; font-weight: 600; }")
        else:
            self.btn_sync_issues.setText("● 0 cảnh báo")
            self.btn_sync_issues.setStyleSheet("QPushButton { color: #22C55E; border: 1px solid #2b2d38; border-radius: 5px; padding: 2px 8px; }")

    def _find_segment_row_by_cue(self, cue_id: str) -> int:
        for r, seg in enumerate(self._segments):
            if make_cue_id(seg.index, seg.id) == cue_id:
                return r
        return -1

    def _update_cue_compare_bar(self, cue: AutoTrackCue) -> None:
        orig = (cue.source_text or "—").replace("\n", " ")[:70]
        vi = (cue.translated_text or "Chưa dịch").replace("\n", " ")[:85]
        voice_txt = cue.voice_id or "Mặc định"
        warn_txt = f"  |  ⚠ {cue.warnings[0]}" if cue.warnings else ""
        self.lbl_cue_compare.setText(f"[{cue.speaker_id} · #{cue.index} · {voice_txt}]  Việt: {vi}  |  Gốc: {orig}{warn_txt}")
        # Đồng bộ 1-chạm câu đang chọn vào Text Inspector (giữ nguyên style riêng của từng câu)
        if hasattr(self, "text_studio_panel") and hasattr(self.text_studio_panel, "sync_active_subtitle"):
            canvas = self.video_player.video_canvas
            merged_s2 = {**dict(getattr(canvas, "_subtitle_style", {})), **dict(cue.s2_style or {})}
            merged_s1 = {**dict(getattr(canvas, "_s1_subtitle_style", {})), **dict(cue.s1_style or {})}
            self.text_studio_panel.sync_active_subtitle(
                cue.cue_id,
                cue.translated_text or cue.source_text or "",
                style=merged_s2,
                track_kind="S2",
                speaker_id=cue.speaker_id,
                locks=(cue.content_locked, cue.style_locked, cue.timing_locked),
            )
            self.text_studio_panel.sync_active_subtitle(
                cue.cue_id,
                cue.source_text or "",
                style=merged_s1,
                track_kind="S1",
                speaker_id=cue.speaker_id,
                locks=(cue.content_locked, cue.style_locked, cue.timing_locked),
            )

    # --- Handlers cho 2 hàng chỉnh sửa trực tiếp Chữ gốc (S1) & Bản dịch (S2) dưới Preview (§06 & §10) ---
    def _ensure_dual_bar_flush_timer(self) -> QTimer:
        if not hasattr(self, "_dual_bar_flush_timer"):
            self._dual_bar_flush_timer = QTimer(self)
            self._dual_bar_flush_timer.setSingleShot(True)
            self._dual_bar_flush_timer.timeout.connect(self._flush_dual_bar_edits)
            self._pending_dual_tr: tuple[int, str, str] | None = None
            self._pending_dual_src: tuple[int, str, str] | None = None
        return self._dual_bar_flush_timer

    def _on_dual_bar_source_edited(self, row: int, new_text: str) -> None:
        if not (0 <= row < len(self._segments)):
            return
        seg = self._segments[row]
        seg.source_text = new_text
        cid = make_cue_id(seg.index, getattr(seg, "id", None))
        # Cập nhật tức thì trên RAM + Preview + Clip tương ứng (<2ms, KHÔNG ghi đĩa hay rebuild 1.000 câu mỗi phím!)
        cue = self.tracks_bridge.update_cue_source_text(self._current_video_id, cid, new_text, auto_save=False)
        if cue is not None:
            self.video_player.tracks_widget.upsert_subtitle_cue(cue, defer_redraw=True)
            self.video_player.tracks_widget.canvas.update()
        self.video_player.video_canvas.update()
        self._ensure_dual_bar_flush_timer()
        self._pending_dual_src = (row, cid, new_text)
        self._dual_bar_flush_timer.start(300)

    def _on_dual_bar_translation_edited(self, row: int, new_text: str) -> None:
        if not (0 <= row < len(self._segments)):
            return
        seg = self._segments[row]
        seg.translated_text = new_text
        seg.manual_edited = True
        seg.translate_status = "manual"
        cid = make_cue_id(seg.index, getattr(seg, "id", None))
        # Cập nhật tức thì trên RAM + Preview + Clip tương ứng (<2ms, KHÔNG ghi JSON 1.000 câu hay SQLite trên từng ký tự!)
        cue = self.tracks_bridge.mark_translation_edited(
            self._current_video_id, cid, new_text, auto_save=False, run_audit=False
        )
        if cue is not None:
            self.video_player.tracks_widget.upsert_subtitle_cue(cue, defer_redraw=True)
            self.video_player.tracks_widget.canvas.update()
        self.video_player.video_canvas.update()
        self._ensure_dual_bar_flush_timer()
        self._pending_dual_tr = (row, cid, new_text)
        self._dual_bar_flush_timer.start(300)

    def _flush_dual_bar_edits(self) -> None:
        pending_tr = getattr(self, "_pending_dual_tr", None)
        pending_src = getattr(self, "_pending_dual_src", None)
        self._pending_dual_tr = None
        self._pending_dual_src = None
        if not (pending_tr or pending_src):
            return
        if self._current_video_id:
            try:
                self.tracks_bridge.store.save_video_state(self._current_video_id)
            except Exception:
                pass
        if pending_tr is not None:
            row, _cid, new_text = pending_tr
            if hasattr(self, "table") and 0 <= row < self.table.rowCount():
                it = self.table.item(row, 4)
                if it is not None:
                    self._suppress_edit = True
                    it.setText(new_text)
                    self._suppress_edit = False
            self.segment_text_edited.emit(row, new_text)
            self._refresh_dirty_badge()

    def _on_dual_bar_dubbing_synced(self, row: int, new_text: str) -> None:
        if not (0 <= row < len(self._segments)):
            return
        seg = self._segments[row]
        seg.dubbing_text = new_text
        cid = make_cue_id(seg.index, getattr(seg, "id", None))
        self.tracks_bridge.mark_translation_edited(self._current_video_id, cid, seg.translated_text or new_text, sync_dubbing_text=True)

    def _on_dual_bar_retranslate(self, row: int) -> None:
        if 0 <= row < len(self._segments):
            self.table.selectRow(row)
            self._qa_retranslate_selected()

    def _on_dual_bar_regen_voice(self, row: int) -> None:
        if 0 <= row < len(self._segments):
            self.dub_selected_requested.emit([row], self.current_audio_params())

    def _on_dual_bar_visibility_changed(self, show_orig: bool, show_tr: bool) -> None:
        canvas = self.video_player.video_canvas
        if hasattr(canvas, "set_s1_subtitle_style"):
            s1 = dict(getattr(canvas, "_s1_subtitle_style", {}))
            s1["enabled"] = bool(show_orig)
            canvas.set_s1_subtitle_style(s1)
        if hasattr(canvas, "set_subtitle_style"):
            s2 = dict(getattr(canvas, "_subtitle_style", {}))
            s2["enabled"] = bool(show_tr)
            canvas.set_subtitle_style(s2)

    # --- Handlers tương tác trực tiếp trên Timeline (1 chạm mở ngay Inspector & nạp DualBar) ---
    def _on_timeline_cue_selected(self, cue_id: str, kind: str) -> None:
        self._selected_cue_id = cue_id
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is None:
            return
        self._update_cue_compare_bar(cue)
        row = self._find_segment_row_by_cue(cue_id)
        if 0 <= row < self.table.rowCount():
            self.table.blockSignals(True)
            self.table.selectRow(row)
            self.table.blockSignals(False)
            if hasattr(self, "dual_sub_bar"):
                self.dual_sub_bar.load_cue(row, cue.source_text, cue.translated_text)
        k_low = (kind or "").lower()
        if k_low in ("sub", "s2", "s1"):
            target_m = "source_subtitle" if k_low == "s1" else "subtitle"
            self.open_tool_panel("text", target_mode=target_m)
            self.video_player.seek_ms(cue.sub_start_ms)
        elif 0 <= row < len(self._segments):
            self.show_right_cue_panel(row)

    def _on_timeline_cue_double_clicked(self, cue_id: str, _kind: str) -> None:
        self._edit_cue_translation_dialog(cue_id)

    def _on_timeline_cue_timing_edited(self, cue_id: str, is_audio: bool, start_ms: int, end_ms: int) -> None:
        self.tracks_bridge.update_cue_timing(self._current_video_id, cue_id, is_audio, start_ms, end_ms)

    def _edit_cue_translation_dialog(self, cue_id: str) -> None:
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is None:
            return
        new_txt, ok = QInputDialog.getMultiLineText(
            self,
            f"Chỉnh sửa bản dịch · Câu #{cue.index} ({cue.speaker_id})",
            f"Lời gốc:\n{cue.source_text or '(trống)'}\n\nBản dịch tiếng Việt:",
            cue.translated_text or "",
        )
        if not ok:
            return
        self.tracks_bridge.mark_translation_edited(self._current_video_id, cue_id, new_txt.strip())
        row = self._find_segment_row_by_cue(cue_id)
        if 0 <= row < len(self._segments):
            self._segments[row].translated_text = new_txt.strip()
            self.segment_text_edited.emit(row, new_txt.strip())

    def _play_single_cue(self, cue_id: str, loop: bool = False) -> None:
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is None or not cue.has_valid_audio():
            QMessageBox.information(self, "Chưa có giọng đọc", "Câu thoại này chưa có file âm thanh TTS hợp lệ.")
            return
        self._cue_loop_active = loop
        self.btn_loop_cue.blockSignals(True)
        self.btn_loop_cue.setChecked(loop)
        self.btn_loop_cue.blockSignals(False)
        # Dừng video preview nếu đang phát để tránh phát trùng âm thanh gốc và giọng lồng
        if hasattr(self.video_player, "player"):
            self.video_player.player.pause()
        self._cue_audio_out.setVolume(max(0.0, min(1.0, cue.volume * (self.sl_bar_dub.value() / 100.0))))
        self._cue_player.setSource(QUrl.fromLocalFile(str(Path(cue.audio_path).resolve())))
        self._cue_player.play()

    def _on_cue_player_status(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._cue_loop_active:
            self._cue_player.setPosition(0)
            self._cue_player.play()

    def _on_toggle_cue_loop(self, checked: bool) -> None:
        self._cue_loop_active = checked
        if checked and self._selected_cue_id:
            self._play_single_cue(self._selected_cue_id, loop=True)
        elif not checked:
            self._cue_player.stop()

    def _apply_listen_mode(self) -> None:
        mode = str(self.cmb_listen_mode.currentData() or "combined")
        if mode == "orig_only":
            self.btn_mix_orig_mute.setChecked(False)
            self.btn_mix_dub_mute.setChecked(True)
            self._cue_player.stop()
        elif mode == "dub_only":
            self.btn_mix_orig_mute.setChecked(True)
            self.btn_mix_dub_mute.setChecked(False)
        else:
            self.btn_mix_orig_mute.setChecked(False)
            self.btn_mix_dub_mute.setChecked(False)
        self._sync_mixer_to_dub_syncer()

    def _step_cue(self, delta: int) -> None:
        cues = self.tracks_bridge.store.get_cues(self._current_video_id)
        if not cues:
            return
        ids = [c.cue_id for c in cues]
        idx = ids.index(self._selected_cue_id) if self._selected_cue_id in ids else -1
        nxt = max(0, min(len(cues) - 1, idx + delta))
        cue = cues[nxt]
        self._selected_cue_id = cue.cue_id
        self.video_player.tracks_widget.select_cue(cue.cue_id, move_playhead=True)
        self._update_cue_compare_bar(cue)

    def _jump_next_sync_issue(self) -> None:
        if not self._sync_issues:
            QMessageBox.information(self, "Đồng bộ tốt", "Không phát hiện lỗi đồng bộ nào trên Timeline hiện tại.")
            return
        issue = self._sync_issues[self._issue_cursor % len(self._sync_issues)]
        self._issue_cursor += 1
        self._selected_cue_id = issue.cue_id
        self.video_player.tracks_widget.select_cue(issue.cue_id, move_playhead=True)
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, issue.cue_id)
        if cue:
            self._update_cue_compare_bar(cue)

    def _regen_dirty_cues(self) -> None:
        dirty_rows = []
        for c in self.tracks_bridge.store.get_cues(self._current_video_id):
            if c.dirty_tts:
                r = self._find_segment_row_by_cue(c.cue_id)
                if r >= 0:
                    dirty_rows.append(r)
        if dirty_rows:
            self.dub_selected_requested.emit(dirty_rows, self.current_audio_params())

    def _on_audio_clip_context_action(self, action: str, cue_id: str) -> None:
        """Xử lý đầy đủ 14 thao tác menu chuột phải trên Audio Clip."""
        cue = self.tracks_bridge.store.get_cue(self._current_video_id, cue_id)
        if cue is None:
            return
        row = self._find_segment_row_by_cue(cue_id)

        if action == "preview_cue":
            self._play_single_cue(cue_id, loop=False)
        elif action == "loop_cue":
            self._play_single_cue(cue_id, loop=True)
        elif action == "show_source":
            QMessageBox.information(
                self,
                f"Lời thoại gốc · Câu #{cue.index} ({cue.speaker_id})",
                f"Lời gốc:\n{cue.source_text or '(trống)'}\n\nBản dịch:\n{cue.translated_text or '(chưa dịch)'}",
            )
        elif action == "edit_translation":
            self._edit_cue_translation_dialog(cue_id)
        elif action == "retranslate_cue":
            if row >= 0:
                self.retranslate_cue_requested.emit(row)
        elif action == "resynthesize_cue":
            if row >= 0:
                self.dub_selected_requested.emit([row], self.current_audio_params())
        elif action == "change_speaker":
            spk, ok = QInputDialog.getText(self, "Thay đổi nhân vật", "Nhập mã nhân vật (VD: NV1, NV2, NV3):", text=cue.speaker_id)
            if ok and spk.strip():
                cue.speaker_id = spk.strip()
                self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
                self.tracks_bridge.cue_updated.emit(self._current_video_id, cue)
                if row >= 0:
                    self.on_speaker_edited(row, cue.speaker_id)
        elif action == "change_voice":
            self._open_voice_config_tab(0)
        elif action == "adjust_speed":
            val, ok = QInputDialog.getDouble(self, "Điều chỉnh tốc độ", "Tốc độ giọng đọc (0.5x – 2.0x):", cue.speed, 0.5, 2.0, 2)
            if ok:
                cue.speed = float(val)
                self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
                self.tracks_bridge.cue_updated.emit(self._current_video_id, cue)
        elif action == "adjust_volume":
            val, ok = QInputDialog.getInt(self, "Điều chỉnh âm lượng Clip", "Âm lượng (0 – 200%):", int(round(cue.volume * 100)), 0, 200, 5)
            if ok:
                cue.volume = round(val / 100.0, 2)
                self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
                self.tracks_bridge.cue_updated.emit(self._current_video_id, cue)
        elif action == "adjust_delay":
            val, ok = QInputDialog.getInt(self, "Điều chỉnh độ trễ âm thanh", "Độ trễ (mili giây, âm = sớm hơn, dương = trễ hơn):", cue.delay_ms, -5000, 5000, 50)
            if ok:
                cue.delay_ms = int(val)
                self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
                self.tracks_bridge.cue_updated.emit(self._current_video_id, cue)
        elif action == "fit_to_sub":
            self.tracks_bridge.fit_audio_to_subtitle(self._current_video_id, cue_id)
        elif action == "toggle_link":
            cue.linked = not cue.linked
            self.tracks_bridge.store.upsert_cue(cue, auto_save=True)
            self.tracks_bridge.cue_updated.emit(self._current_video_id, cue)
        elif action == "restore_pos":
            self.tracks_bridge.restore_original_timing(self._current_video_id, cue_id)
        elif action == "delete_clip":
            self.tracks_bridge.store.remove_cue(self._current_video_id, cue_id, auto_save=True)
            self.video_player.tracks_widget.remove_cue_clips(cue_id)
            self._refresh_dirty_badge()

    def set_merged_output(self, path: Path | None) -> None:
        self._merged_output = path
        if path is not None and path.is_file():
            ext = path.suffix.lower()
            if ext in {".mp4", ".mkv", ".mov", ".webm", ".avi"}:
                self.dub_syncer.set_baked_video_mode(True)
                self.dub_syncer.set_merged_dub_audio(None)
                self.video_player.audio_output.setMuted(False)
                self.video_player.audio_output.setVolume(max(0.0, min(1.0, self.sl_bar_dub.value() / 100.0)))
            elif ext in {".wav", ".mp3", ".m4a", ".aac", ".ogg"}:
                self.dub_syncer.set_baked_video_mode(False)
                self.dub_syncer.set_merged_dub_audio(path)
            self.lbl_footer_status.setText(f"● Đã ghép giọng lồng: {path.name}")
        else:
            self.dub_syncer.set_baked_video_mode(False)
            self.dub_syncer.set_merged_dub_audio(None)
            self.lbl_footer_status.setText("● Sẵn sàng")

    def set_separated_tracks(self, vocals_path: str, bgm_path: str) -> None:
        self._mix_cfg.separated_vocals_path = vocals_path
        self._mix_cfg.separated_bgm_path = bgm_path
        self.lbl_sep_status.setText(f"Đã tách BGM: {Path(bgm_path).name}")

    def current_audio_params(self) -> DubAudioParams:
        return DubAudioParams(
            speed=float(self.sl_speed.value()),
            volume_pct=int(self.sl_bar_dub.value()),
            pitch_semitones=float(self.sl_pitch.value()),
            pause_sentence_ms=int(self.sl_pause_s.value()),
            pause_comma_ms=int(self.sl_pause_c.value()),
            pause_period_ms=int(self.sl_pause_p.value()),
            fade_in_ms=int(self.sl_fade_in.value()),
            fade_out_ms=int(self.sl_fade_out.value()),
            emotion=str(self.cmb_emotion.currentData() or "tự nhiên"),
            sync_mode=str(self.cmb_sync_mode.currentData() or "auto_fit"),
        )

    def current_mix_config(self) -> DubMixConfig:
        self._mix_cfg.mode = str(self.cmb_mix_mode.currentData() or "duck_orig")
        self._mix_cfg.orig_voice_pct = 0 if self.btn_mix_orig_mute.isChecked() else int(self.sl_bar_orig.value())
        self._mix_cfg.ai_voice_pct = 0 if self.btn_mix_dub_mute.isChecked() else int(self.sl_bar_dub.value())
        self._mix_cfg.bgm_pct = 0 if self.btn_mix_bgm_mute.isChecked() else int(self.sl_bar_bgm.value())
        self._mix_cfg.ducking_pct = self._duck_red_pct if self._option_checkboxes["opt_ducking"].isChecked() else 0
        self._mix_cfg.bgm_file = str(self._bgm_path) if self._bgm_path else ""
        return self._mix_cfg

    # ------------------------------------------------------------------
    # Handlers nội bộ
    # ------------------------------------------------------------------
    def _switch_center_mode(self, idx: int) -> None:
        self.center_stack.setCurrentIndex(idx)
        self.btn_mode_preview.setChecked(idx in (0, 1))
        self.btn_mode_table.setChecked(idx == 2)

    def _open_voice_config_tab(self, tab_idx: int) -> None:
        if self.active_panel != "voiceRole":
            self.toggle_tool_panel("voiceRole")
        self.right_tabs.setCurrentIndex(tab_idx)

    def reset_for_new_video(self, path: Path) -> None:
        """Reset sạch hoàn toàn trạng thái, Audio Player, Timeline và bản dịch cũ trước khi nạp video mới."""
        # 1. Dừng & giải phóng Audio Player cũ
        try:
            self.dub_syncer.stop()
            self.dub_syncer.set_cues([])
            self.dub_syncer.set_bgm_path(None)
        except Exception:
            pass
        if hasattr(self, "_cue_player"):
            try:
                self._cue_player.stop()
            except Exception:
                pass

        # 2. Reset biến trạng thái dự án hiện tại
        self._segments = []
        self._merged_output = None
        self._predub_audio_path = None
        self._bgm_path = None

        # 3. Reset Timeline & Preview Canvas (xóa sạch phụ đề & audio của video cũ)
        try:
            self.video_player.video_canvas.set_subtitle_cues([])
            self.video_player.tracks_widget.clear_auto_tracks()
        except Exception:
            pass
        if hasattr(self, "table"):
            self.table.setRowCount(0)

    def _load_video_into_preview(self, path: Path) -> None:
        self.reset_for_new_video(path)
        self.video_player.video_canvas.clear_frame()
        # Giới hạn cache waveform cũ khi chuyển qua nhiều video liên tiếp (§12)
        wf_cache = getattr(self.video_player.tracks_widget, "_waveform_cache", None)
        if isinstance(wf_cache, dict) and len(wf_cache) > 160:
            wf_cache.clear()
        self.dub_syncer.set_baked_video_mode(False)
        self.dub_syncer.set_merged_dub_audio(None)
        self._video_path = path
        self._current_video_id = make_video_id(path)
        self.video_player.load_video(path)
        if hasattr(self, "source_video_panel"):
            self.source_video_panel.load_video(path)
        self.lbl_video_status.setText(f"{path.name} · Sẵn sàng")
        self._switch_center_mode(1)
        # Thông báo cho MainWindow cô lập Project ID / Fingerprint & chặn ghi đè từ tác vụ cũ
        self.video_changed.emit(path)
        # Chỉ khôi phục Timeline độc lập khi khớp ĐÚNG video_id (đã gắn Source Fingerprint SHA-256)
        cues = self.tracks_bridge.store.load_video_state(self._current_video_id)
        # Khôi phục kiểu S2 / S1 & các lớp Text T1 đã lưu của đúng video này
        s2_def = self.tracks_bridge.store.get_default_sub_style(self._current_video_id, "S2")
        if s2_def:
            self.video_player.video_canvas.set_subtitle_style(s2_def)
        s1_def = self.tracks_bridge.store.get_default_sub_style(self._current_video_id, "S1")
        if s1_def:
            self.video_player.video_canvas.set_s1_subtitle_style(s1_def)
        saved_tl = self.tracks_bridge.store.get_text_layers(self._current_video_id)
        if saved_tl and hasattr(self, "text_studio_panel"):
            from core.text_engine.models import TextLayer as _TL
            self.text_studio_panel.set_layers([_TL.from_dict(d) for d in saved_tl if isinstance(d, dict)])
        if cues:
            self._populate_timeline_from_cues(cues)
            self._refresh_solo_speakers(cues)
            self._refresh_dirty_badge()
        self._sync_ai_card_video_header()

    def _toggle_solo_ai_voice(self, checked: bool) -> None:
        if checked:
            self.btn_mix_orig_mute.setChecked(True)
            self.btn_mix_bgm_mute.setChecked(True)
            self.btn_mix_dub_mute.setChecked(False)
            if self.sl_bar_dub.value() < 80:
                self.sl_bar_dub.setValue(100)
        else:
            self.btn_mix_orig_mute.setChecked(False)
            self.btn_mix_bgm_mute.setChecked(False)

    def _run_audio_health_check(self) -> None:
        from core.project_isolation import validate_audio_signal

        if not self._segments:
            QMessageBox.information(self, "Kiểm tra âm thanh", "Chưa có câu thoại nào trong dự án hiện tại.")
            return
        ok_cnt = 0
        bad_lines: list[str] = []
        for seg in self._segments:
            if not seg.tts_audio_path:
                bad_lines.append(f"#{seg.index}: Chưa tạo file TTS")
                continue
            r = validate_audio_signal(seg.tts_audio_path)
            if r.valid:
                ok_cnt += 1
            else:
                bad_lines.append(f"#{seg.index}: {r.reason}")
        if not bad_lines:
            QMessageBox.information(
                self,
                "Kiểm tra âm thanh đạt chuẩn",
                f"Toàn bộ {ok_cnt}/{len(self._segments)} câu lồng tiếng AI đều có tín hiệu âm thanh hợp lệ (không im lặng, không hỏng).",
            )
        else:
            preview_err = "\n".join(bad_lines[:10])
            if len(bad_lines) > 10:
                preview_err += f"\n... và {len(bad_lines) - 10} câu khác."
            QMessageBox.warning(
                self,
                "Phát hiện câu âm thanh lỗi",
                f"Hợp lệ: {ok_cnt}/{len(self._segments)} câu · Lỗi: {len(bad_lines)} câu:\n\n{preview_err}\n\n"
                "Hãy bấm 'Chạy lại dòng lỗi' để tạo lại các câu này.",
            )

    def _on_manual_stage_requested(self, stage_code: str) -> None:
        if stage_code == "read_video":
            self._pick_video()
        elif stage_code == "extract_sub":
            self.manual_extract_requested.emit()
        elif stage_code == "translate":
            self.manual_translate_requested.emit()
        elif stage_code == "review_translation":
            self.manual_review_requested.emit()
        elif stage_code == "dubbing":
            self.manual_dubbing_requested.emit()
        elif stage_code == "retry_errors":
            self.manual_error_fix_requested.emit()
        elif stage_code == "render":
            self.manual_export_requested.emit()

    def _open_next_manual_dialog(self) -> None:
        """Mở đúng cửa sổ cấu hình thủ công phù hợp trạng thái hiện tại — KHÔNG tự chạy chuỗi AI tự động (§01)."""
        if self._video_path is None or not self._video_path.is_file():
            self._pick_video()
            return
        if not self._segments:
            self.manual_extract_requested.emit()
        elif any(not (s.translated_text or "").strip() for s in self._segments):
            self.manual_translate_requested.emit()
        else:
            self.manual_dubbing_requested.emit()

    def selected_cue_indices(self) -> list[int]:
        """Trả về danh sách chỉ mục câu (0-based) người dùng đang chọn trên Timeline hoặc Bảng lời thoại."""
        found: set[int] = set()
        # 1. Lấy từ các clip đang chọn trên Timeline (S1/S2/A1)
        try:
            tl = self.video_player.tracks_widget
            sel_ids = set(getattr(tl.canvas, "selected_clip_ids", set()) or set())
            cur_id = str(getattr(tl.canvas, "selected_clip_id", "") or "")
            if cur_id:
                sel_ids.add(cur_id)
            if sel_ids:
                cue_ids_sel: set[str] = set()
                for tr in tl.tracks:
                    for cl in tr.clips:
                        if cl.clip_id in sel_ids and cl.cue_id:
                            cue_ids_sel.add(cl.cue_id)
                for idx, seg in enumerate(self._segments):
                    cid = make_cue_id(seg.index, getattr(seg, "id", None))
                    if cid in cue_ids_sel or seg.stable_id in cue_ids_sel:
                        found.add(idx)
        except Exception:
            pass
        # 2. Lấy thêm từ các dòng được tích chọn trong Bảng lời thoại
        if not found and hasattr(self, "table"):
            for r in range(min(self.table.rowCount(), len(self._segments))):
                it = self.table.item(r, 0)
                if it is not None and it.checkState() == Qt.CheckState.Checked:
                    found.add(r)
        return sorted(found)

    def _on_canvas_subtitle_delete(self, cue_id: str) -> None:
        """Xóa nội dung phụ đề của câu đang chọn khi bấm nút × trên Cyan Bounding Box (§12)."""
        for idx, seg in enumerate(self._segments):
            cid = make_cue_id(seg.index, getattr(seg, "id", None))
            if cid == cue_id or seg.stable_id == cue_id:
                seg.translated_text = ""
                seg.manual_edited = True
                self._refresh_preview_subtitles_and_audio()
                self.segment_text_edited.emit(idx, "")
                break

    def _trigger_auto_pipeline(self) -> None:
        # Chuyển hướng sang chế độ Manual AI Editor: mở cửa sổ cấu hình thay vì chạy nối tiếp tự động
        self._open_next_manual_dialog()

    def _on_queue_video_selected(self, item_id: str) -> None:
        it = self.video_queue_panel.store.get(item_id)
        if it and it.video_path and Path(it.video_path).is_file():
            self._load_video_into_preview(Path(it.video_path))

    def _pick_video(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn video cần lồng tiếng", "", "Video (*.mp4 *.mkv *.mov *.avi *.webm)")
        if files:
            paths = [Path(f) for f in files]
            self.video_queue_panel.add_video_paths(paths)
            self._load_video_into_preview(paths[0])

    def _pick_video_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video")
        if not folder:
            return
        vids = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in _VIDEO_EXTS)
        if not vids:
            QMessageBox.information(self, "Thư mục trống", "Không tìm thấy tệp video hợp lệ trong thư mục đã chọn.")
            return
        self.video_queue_panel.add_video_paths(vids)
        self._load_video_into_preview(vids[0])

    def _pick_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập tệp phụ đề / kịch bản", "", "Phụ đề (*.srt *.ass *.vtt *.txt)")
        if path:
            self.import_srt_requested.emit(Path(path))

    def _pick_bgm_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn nhạc nền bổ sung", "", "Âm thanh (*.mp3 *.wav *.m4a *.flac)")
        if path:
            self._bgm_path = Path(path)
            self.btn_add_bgm.setText(f" {self._bgm_path.name[:20]}")
            self.dub_syncer.set_bgm_path(self._bgm_path, loop=self.chk_bgm_loop.isChecked())

    def _clear_bgm_file(self) -> None:
        self._bgm_path = None
        self.btn_add_bgm.setText(" Thêm nhạc nền")
        self.dub_syncer.set_bgm_path(None)

    def _pick_predub_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file giọng lồng có sẵn", "", "Âm thanh (*.wav *.mp3 *.m4a *.aac)")
        if path:
            self._predub_audio_path = Path(path)
            self._merged_output = self._predub_audio_path
            self.chk_skip_tts.setChecked(True)
            self.btn_imp_predub.setText(f" {self._predub_audio_path.name[:20]}")
            self.lbl_footer_status.setText(f"● Dùng giọng có sẵn: {self._predub_audio_path.name}")

    def _open_glossary_hint(self) -> None:
        win = self.window()
        if hasattr(win, "open_glossary_dialog"):
            win.open_glossary_dialog()  # type: ignore[attr-defined]

    def _open_ducking_cfg(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Cấu hình Auto Ducking")
        fl = QFormLayout(dlg)
        sp_r = QSpinBox()
        sp_r.setRange(10, 95)
        sp_r.setValue(self._duck_red_pct)
        sp_r.setSuffix("%")
        sp_a = QSpinBox()
        sp_a.setRange(20, 1000)
        sp_a.setValue(self._duck_att_ms)
        sp_a.setSuffix(" ms")
        sp_rel = QSpinBox()
        sp_rel.setRange(50, 2000)
        sp_rel.setValue(self._duck_rel_ms)
        sp_rel.setSuffix(" ms")
        fl.addRow("Mức giảm nền:", sp_r)
        fl.addRow("Attack:", sp_a)
        fl.addRow("Release:", sp_rel)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        fl.addRow(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._duck_red_pct = int(sp_r.value())
            self._duck_att_ms = int(sp_a.value())
            self._duck_rel_ms = int(sp_rel.value())

    # --- 3-Channel Mixer live handlers ---
    def _on_bar_orig_changed(self, v: int) -> None:
        if v > 0:
            self._orig_last = v
        self._sync_mixer_to_dub_syncer()

    def _on_bar_orig_muted(self, muted: bool) -> None:
        if muted:
            if self.sl_bar_orig.value() > 0:
                self._orig_last = self.sl_bar_orig.value()
            self.sl_bar_orig.setValue(0)
            self.btn_mix_orig_mute.setIcon(make_svg_icon("volume_x", "#EF4444", 16))
        else:
            self.sl_bar_orig.setValue(self._orig_last if self._orig_last > 0 else 20)
            self.btn_mix_orig_mute.setIcon(make_svg_icon("volume_2", "#D4D4DC", 16))
        self._sync_mixer_to_dub_syncer()

    def _on_bar_dub_changed(self, v: int) -> None:
        if v > 0:
            self._dub_last = v
        self._sync_mixer_to_dub_syncer()

    def _on_bar_dub_muted(self, muted: bool) -> None:
        if muted:
            if self.sl_bar_dub.value() > 0:
                self._dub_last = self.sl_bar_dub.value()
            self.sl_bar_dub.setValue(0)
            self.btn_mix_dub_mute.setIcon(make_svg_icon("volume_x", "#EF4444", 16))
        else:
            self.sl_bar_dub.setValue(self._dub_last if self._dub_last > 0 else 100)
            self.btn_mix_dub_mute.setIcon(make_svg_icon("mic", "#D4D4DC", 16))
        self._sync_mixer_to_dub_syncer()

    def _on_bar_bgm_changed(self, v: int) -> None:
        if v > 0:
            self._bgm_last = v
        self._sync_mixer_to_dub_syncer()

    def _on_bar_bgm_muted(self, muted: bool) -> None:
        if muted:
            if self.sl_bar_bgm.value() > 0:
                self._bgm_last = self.sl_bar_bgm.value()
            self.sl_bar_bgm.setValue(0)
            self.btn_mix_bgm_mute.setIcon(make_svg_icon("volume_x", "#EF4444", 16))
        else:
            self.sl_bar_bgm.setValue(self._bgm_last if self._bgm_last > 0 else 15)
            self.btn_mix_bgm_mute.setIcon(make_svg_icon("music", "#D4D4DC", 16))
        self._sync_mixer_to_dub_syncer()

    def _apply_dub_settings(self) -> None:
        self.lbl_footer_status.setText(
            f"● Đã áp dụng: {self.cmb_exp_ratio.currentText()} · {self.cmb_exp_res.currentText()} · {self.cmb_exp_fps.currentText()}"
        )

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit:
            return
        row = item.row()
        if item.column() == 3:
            self.on_speaker_edited(row, item.text().strip() or "NV1")
        elif item.column() == 4:
            new_txt = item.text().strip()
            if 0 <= row < len(self._segments):
                seg = self._segments[row]
                seg.translated_text = new_txt
                cid = make_cue_id(seg.index, getattr(seg, "id", None))
                self.tracks_bridge.mark_translation_edited(self._current_video_id, cid, new_txt)
                self._refresh_preview_subtitles_and_audio()
            self.segment_text_edited.emit(row, new_txt)

    def _on_table_row_selected(self, row: int, _col: int, _prev_r: int, _prev_c: int) -> None:
        if 0 <= row < len(self._segments):
            self.video_player.seek_ms(self._segments[row].start_ms)

    def _trigger_dub_selected(self) -> None:
        rows = [r for r in range(self.table.rowCount()) if self.table.item(r, 0) and self.table.item(r, 0).checkState() == Qt.CheckState.Checked]
        if not rows:
            QMessageBox.information(self, "Chưa chọn câu thoại", "Hãy tick chọn ít nhất một dòng lời thoại.")
            return
        self.dub_selected_requested.emit(rows, self.current_audio_params())

    def _trigger_dub_all(self) -> None:
        if self.chk_skip_tts.isChecked() and self._predub_audio_path and self._predub_audio_path.is_file():
            self._open_export_dialog()
            return
        # Nếu đã nạp video nguồn -> luôn chạy qua Auto Pipeline 5 công đoạn (tự bỏ qua bước đã hoàn thành)
        if self._video_path and self._video_path.is_file():
            self.auto_pipeline_requested.emit(self._video_path)
            return
        self.dub_all_requested.emit(self.current_audio_params())

    def _set_casting_mode(self, mode: str) -> None:
        self._casting_mode = mode
        self.btn_mode_single.setChecked(mode == "single")
        self.btn_mode_multi.setChecked(mode == "multi")

    def _refresh_voice_library(self) -> None:
        if self.voice_lib is None:
            return
        self._all_voices = self.voice_lib.list_all_voices()
        self._filter_voice_list()
        self._refresh_custom_voices()
        self._refresh_casting_presets()

    def _filter_voice_list(self) -> None:
        self.voice_list.clear()
        q = self.edt_voice_search.text().strip().lower()
        grp = self.cmb_engine_group.currentIndex()
        cat = self.cmb_voice_cat.currentText()
        for v in self._all_voices:
            if grp == 1 and not v.is_offline:
                continue
            if grp == 2 and v.is_offline:
                continue
            if cat == "Giọng yêu thích" and not v.is_favorite:
                continue
            elif cat == "Giọng cá nhân" and not v.is_custom:
                continue
            elif cat != "Tất cả" and cat.lower() not in f"{v.category} {v.gender} {v.region}".lower():
                continue
            if q and q not in f"{v.name} {v.region} {v.engine_label} {v.voice_id}".lower():
                continue
            tag = "Offline" if v.is_offline else "Online"
            it = QListWidgetItem(f"{v.name} · {v.gender} · {v.region} [{tag} · {v.engine_label}]")
            it.setData(Qt.ItemDataRole.UserRole, v)
            self.voice_list.addItem(it)

    def _assign_selected_voice(self) -> None:
        it = self.voice_list.currentItem()
        if it is None:
            return
        vp: DubVoiceProfile = it.data(Qt.ItemDataRole.UserRole)
        targets = (sorted({s.speaker_id for s in self._segments}) or ["NV1"]) if self._casting_mode == "single" else [
            self._segments[self.table.currentRow()].speaker_id if (0 <= self.table.currentRow() < len(self._segments)) else "NV1"
        ]
        for spk in targets:
            extra = {"clone_reference_path": vp.sample_path} if vp.is_custom and vp.sample_path else {}
            self._voice_map[spk] = CharacterVoiceConfig(
                speaker_id=spk, display_name=spk, provider_id=vp.provider_id, voice_id=vp.voice_id,
                speed=float(self.sl_speed.value()), pitch=float(self.sl_pitch.value()), extra_options=extra,
            )
        self.voice_map_updated.emit(dict(self._voice_map))
        self.set_data(self._segments, self._voice_map)

    def _toggle_selected_voice_fav(self) -> None:
        if self.voice_lib is None or self.voice_list.currentItem() is None:
            return
        vp: DubVoiceProfile = self.voice_list.currentItem().data(Qt.ItemDataRole.UserRole)
        self.voice_lib.toggle_favorite(vp.unique_key)
        self._refresh_voice_library()

    def _refresh_casting_presets(self) -> None:
        if self.voice_lib is None:
            return
        self.cmb_preset.clear()
        for p in self.voice_lib.list_casting_presets():
            self.cmb_preset.addItem(p.name, p)

    def _save_casting_preset(self) -> None:
        if self.voice_lib is None:
            return
        name, ok = QInputDialog.getText(self, "Lưu Preset phân vai", "Nhập tên Preset:")
        if not ok or not name.strip():
            return
        sv = {k: {"provider_id": v.provider_id, "voice_id": v.voice_id, "speed": v.speed, "pitch": v.pitch} for k, v in self._voice_map.items()}
        self.voice_lib.save_casting_preset(CastingPreset(name=name.strip(), mode=self._casting_mode, speaker_voices=sv))
        self._refresh_casting_presets()

    def _apply_casting_preset(self) -> None:
        preset: CastingPreset | None = self.cmb_preset.currentData()
        if preset is None:
            return
        for spk, d in preset.speaker_voices.items():
            self._voice_map[spk] = CharacterVoiceConfig(
                speaker_id=spk, display_name=spk,
                provider_id=str(d.get("provider_id", "edge_tts")), voice_id=str(d.get("voice_id", "")),
                speed=float(d.get("speed", 1.0)), pitch=float(d.get("pitch", 0.0)),
            )
        self.voice_map_updated.emit(dict(self._voice_map))
        self.set_data(self._segments, self._voice_map)

    def _pick_clone_sample(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn mẫu giọng Clone", "", "Âm thanh (*.wav *.mp3 *.m4a *.flac)")
        if path:
            self._clone_src_path = Path(path)
            self.lbl_clone_file.setText(self._clone_src_path.name)

    def _save_clone_voice(self) -> None:
        if self._clone_src_path is None:
            QMessageBox.information(self, "Thiếu mẫu giọng", "Vui lòng chọn tệp âm thanh trước.")
            return
        if not self.chk_clone_consent.isChecked():
            QMessageBox.warning(self, "Yêu cầu xác nhận", "Bạn phải xác nhận đã được chủ giọng nói cho phép.")
            return
        self.clone_voice_save_requested.emit(
            self.edt_clone_name.text().strip() or self._clone_src_path.stem,
            self._clone_src_path, float(self.sp_clone_start.value()), float(self.sp_clone_end.value()),
            self.chk_clone_denoise.isChecked(), True,
        )

    def _refresh_custom_voices(self) -> None:
        if self.voice_lib is None:
            return
        self.custom_voice_list.clear()
        for cv in self.voice_lib.list_custom_voices():
            it = QListWidgetItem(f"{cv.name} ({Path(cv.sample_path).name})")
            it.setData(Qt.ItemDataRole.UserRole, cv.voice_id)
            self.custom_voice_list.addItem(it)

    def _delete_custom_voice(self) -> None:
        if self.voice_lib is None or self.custom_voice_list.currentItem() is None:
            return
        vid = str(self.custom_voice_list.currentItem().data(Qt.ItemDataRole.UserRole) or "")
        if vid and self.voice_lib.delete_custom_voice(vid):
            self._refresh_voice_library()

    def _trigger_separate_vocals(self) -> None:
        if self._video_path is None or not self._video_path.is_file():
            QMessageBox.information(self, "Chưa nhập video", "Vui lòng chọn video trước khi tách giọng gốc.")
            return
        self.separate_vocals_requested.emit(self._video_path)

    def _open_export_dialog(self) -> None:
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QSpinBox
        from core.hardsub_ass import HardSubStyle

        dlg = QDialog(self)
        dlg.setWindowTitle("Xuất Video Lồng Tiếng & Phụ Đề HardSub — Demo98 VietSub")
        dlg.setMinimumWidth(460)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        form = QFormLayout()
        cmb_fmt = QComboBox()
        for code, lbl in EXPORT_FORMATS:
            cmb_fmt.addItem(lbl, code)
        idx_sub = cmb_fmt.findData("mp4_with_sub")
        if idx_sub >= 0:
            cmb_fmt.setCurrentIndex(idx_sub)
        form.addRow("Định dạng xuất:", cmb_fmt)

        chk_vi_hard = QCheckBox("Hiển thị & Xuất video có phụ đề tiếng Việt (HardSub libass)")
        chk_vi_hard.setChecked(True)
        chk_orig = QCheckBox("Hiển thị phụ đề gốc")
        chk_biling = QCheckBox("Hiển thị phụ đề song ngữ (Gốc + Việt)")
        chk_srt = QCheckBox("Xuất riêng file SRT")
        chk_ass = QCheckBox("Xuất riêng file ASS")
        chk_soft = QCheckBox("Nhúng phụ đề có thể bật/tắt (SoftSub)")
        chk_nosub = QCheckBox("Xuất video không phụ đề")

        for cb in (chk_vi_hard, chk_orig, chk_biling, chk_srt, chk_ass, chk_soft, chk_nosub):
            lay.addWidget(cb)

        cmb_font = QComboBox()
        for fn in ("Be Vietnam Pro SemiBold", "Segoe UI", "Arial", "Roboto", "Tahoma"):
            cmb_font.addItem(fn)
        sp_size = QSpinBox()
        sp_size.setRange(20, 80)
        sp_size.setValue(44)
        sp_margin = QSpinBox()
        sp_margin.setRange(2, 25)
        sp_margin.setValue(8)
        sp_margin.setSuffix("%")
        cmb_pos = QComboBox()
        cmb_pos.addItem("Căn giữa phía dưới (Mặc định)", "bottom")
        cmb_pos.addItem("Giữa khung hình", "middle")
        cmb_pos.addItem("Phía trên", "top")
        chk_bg = QCheckBox("Bật nền đen bán trong suốt sau phụ đề")

        form.addRow("Font tiếng Việt:", cmb_font)
        form.addRow("Kích thước chữ:", sp_size)
        form.addRow("Vị trí hiển thị:", cmb_pos)
        form.addRow("Khoảng cách mép dưới:", sp_margin)
        lay.addLayout(form)
        lay.addWidget(chk_bg)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        fmt_code = str(cmb_fmt.currentData() or "mp4_with_sub")
        ext_map = {
            "mp4": "MP4 (*.mp4)",
            "mp4_with_sub": "MP4 (*.mp4)",
            "mkv_multi": "MKV (*.mkv)",
            "wav": "WAV (*.wav)",
            "mp3": "MP3 (*.mp3)",
            "aac": "AAC (*.aac)",
            "srt": "SRT (*.srt)",
        }
        default_stem = f"{self._video_path.stem}_vietsub" if self._video_path else "dubbed_output"
        if fmt_code == "lines_folder":
            folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất từng câu thoại")
            if not folder:
                return
            out_p = Path(folder)
        else:
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Lưu file thành phẩm",
                f"{default_stem}.{fmt_code.split('_')[0]}",
                ext_map.get(fmt_code, "*.*"),
            )
            if not path:
                return
            out_p = Path(path)

        if chk_nosub.isChecked():
            sub_mode = "none"
            hard_on = False
            if fmt_code == "mp4_with_sub":
                fmt_code = "mp4"
        elif chk_biling.isChecked():
            sub_mode = "bilingual"
            hard_on = True
        elif chk_orig.isChecked():
            sub_mode = "orig"
            hard_on = True
        elif chk_vi_hard.isChecked():
            sub_mode = "vi"
            hard_on = True
        else:
            sub_mode = "none"
            hard_on = False

        style = HardSubStyle(
            font_name=cmb_font.currentText(),
            font_size=int(sp_size.value()),
            position=str(cmb_pos.currentData() or "bottom"),
            margin_bottom_pct=float(sp_margin.value()),
            bg_box_enabled=chk_bg.isChecked(),
        )
        opts = DubExportOptions(
            export_format=fmt_code,
            resolution=str(self.cmb_exp_res.currentData() or "source"),
            keep_fps=(int(self.cmb_exp_fps.currentData() or 0) == 0),
            normalize_audio=self._option_checkboxes.get("adv_lufs14", QCheckBox()).isChecked(),
            hardsub_enabled=hard_on,
            subtitle_mode=sub_mode,
            embed_softsub=chk_soft.isChecked(),
            export_srt_sidecar=chk_srt.isChecked(),
            export_ass_sidecar=chk_ass.isChecked(),
            hardsub_style=style,
        )
        self.export_dub_requested.emit(self._video_path, self.current_mix_config(), opts, out_p)
