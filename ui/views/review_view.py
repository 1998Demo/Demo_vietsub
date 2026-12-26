from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.color_grade import ColorGradeStack
from core.dub_preview_sync import TimelineDubAudioSyncer
from core.dubbing.handoff import DubbingHandoffSession
from core.review_pipeline import REVIEW_STYLES, ReviewRenderOptions, ReviewScene, ReviewScript
from core.review_studio import REVIEW_STYLE_LIBRARY, ReviewProConfig
from core.subtitle_io import ms_to_srt_time
from core.sub_mask import SubMaskRegion
from core.text_engine.models import TextLayer
from core.video_queue import VideoItemConfig, VideoQueueItem
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.dialogs.review_config_pro_dialog import ReviewConfigProDialog
from ui.icons import make_3d_icon, make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.animated_button import Animated3DButton
from ui.widgets.color_grade import ColorFilterPanel
from ui.widgets.dub_tool_panels import (
    OverlayStudioPanel,
    SubtitleStudioPanel,
    WatermarkStudioPanel,
)
from ui.widgets.resizable_panels import ProSplitter
from ui.widgets.sub_mask_panel import SubMaskPanel
from ui.widgets.text_studio import TextStudioPanel
from ui.widgets.video_player import VideoTimelinePlayer, format_hms
from ui.widgets.video_queue_panel import VideoQueuePanel

_VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".ts", ".flv"}


def natural_sort_key(path_str: str) -> list[int | str]:
    """Khóa sắp xếp tự nhiên 1→9 (ví dụ Tập 2 đứng trước Tập 10)."""
    parts = re.split(r"(\d+)", Path(path_str).name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


class ReviewConfigDialog(QDialog):
    """Hộp thoại Cấu hình Review (Nguồn AI, Model, Phong cách, Thời lượng, Tên phim & Ghi chú)."""

    def __init__(
        self,
        registry: ProviderRegistry,
        provider_id: str,
        model_id: str,
        style: str,
        minutes: int,
        movie_title: str,
        notes: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Review Phim AI")
        self.setMinimumWidth(520)
        self.registry = registry

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.provider_combo = QComboBox()
        for spec in self.registry.list_specs(kind="translate"):
            if spec.implemented:
                self.provider_combo.addItem(spec.name, spec.id)
        p_idx = self.provider_combo.findData(provider_id)
        if p_idx >= 0:
            self.provider_combo.setCurrentIndex(p_idx)

        self.model_combo = QComboBox()
        self.style_combo = QComboBox()
        for code, label in REVIEW_STYLES:
            self.style_combo.addItem(label, code)
        s_idx = self.style_combo.findData(style)
        if s_idx >= 0:
            self.style_combo.setCurrentIndex(s_idx)

        self.minutes_spin = QSpinBox()
        self.minutes_spin.setRange(1, 15)
        self.minutes_spin.setValue(minutes)
        self.minutes_spin.setSuffix(" phút")

        self.title_edit = QLineEdit(movie_title)
        self.title_edit.setPlaceholderText("VD: S01E009 — Đại gia ẩn danh...")
        self.notes_edit = QLineEdit(notes)
        self.notes_edit.setPlaceholderText("Nhân vật chính, cú twist cần nhấn mạnh, phong cách kể...")

        form.addRow("Nguồn AI viết kịch bản:", self.provider_combo)
        form.addRow("Model AI:", self.model_combo)
        form.addRow("Phong cách Review:", self.style_combo)
        form.addRow("Thời lượng mục tiêu:", self.minutes_spin)
        form.addRow("Tên phim / tập:", self.title_edit)
        form.addRow("Ghi chú đạo diễn:", self.notes_edit)
        layout.addLayout(form)

        self.provider_combo.currentIndexChanged.connect(lambda: self._reload_models())
        self._reload_models(select_model=model_id)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Lưu cấu hình")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Đóng")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _reload_models(self, select_model: str = "") -> None:
        self.model_combo.clear()
        pid = self.provider_combo.currentData()
        if not pid:
            return
        try:
            prov = self.registry.get_translate_provider(pid)
            models = prov.list_models()
            for m in models:
                self.model_combo.addItem(m.name, m.id)
            if not models:
                self.model_combo.addItem("(Cần nhập API key / chạy Ollama)", "")
        except ProviderNotImplementedError as exc:
            self.model_combo.addItem(str(exc), "")
        except Exception as exc:
            self.model_combo.addItem(f"Lỗi: {exc}", "")
        if select_model:
            m_idx = self.model_combo.findData(select_model)
            if m_idx >= 0:
                self.model_combo.setCurrentIndex(m_idx)

    def values(self) -> dict:
        return {
            "provider_id": str(self.provider_combo.currentData() or "gemini"),
            "model_id": str(self.model_combo.currentData() or ""),
            "style": str(self.style_combo.currentData() or "youtube_hook"),
            "minutes": int(self.minutes_spin.value()),
            "movie_title": self.title_edit.text().strip(),
            "notes": self.notes_edit.text().strip(),
        }


class ReviewView(QWidget):
    """Màn hình Review Phim AI chuẩn studio:
    - Cột trái: Cấu hình Review, Nhạc nền bổ sung (âm lượng 30%), Hàng đợi video (▲ ▼ ⬆ ↕1→9).
    - Cột phải: Thanh công cụ (Thumbnail, Tất cả, Bộ lọc, Phụ đề, Text, Watermark, Che Sub, Lớp phủ),
      khung kéo-thả video / biên tập kịch bản, thanh tốc độ 1.00x, thanh Giọng Review 120%,
      Tỷ lệ / 1080p / 60 fps / Áp dụng, Tích lũy 10p/phần và nút Bắt đầu Review.
    """

    retry_failed_requested = Signal()

    def __init__(
        self,
        registry: ProviderRegistry,
        on_generate_review: Callable[[str, str, str, int, str, str], None],
        on_send_to_tts: Callable[[ReviewScript], None],
        on_export_script: Callable[[ReviewScript, Path], None],
        on_render_video: Callable[[Path, ReviewScript, Path, ReviewRenderOptions], None],
        on_extract_thumbnail: Callable[[Path, Path, float], None] | None = None,
        on_import_subtitle: Callable[[Path], None] | None = None,
        on_open_translate: Callable[[], None] | None = None,
        on_open_glossary: Callable[[], None] | None = None,
        on_open_voices: Callable[[], None] | None = None,
        on_save_text_layers: Callable[[list[TextLayer]], None] | None = None,
        on_export_text_video: Callable[[Path, list[TextLayer], Path, ReviewRenderOptions], None] | None = None,
        on_get_project_subtitles: Callable[[], list[Any]] | None = None,
        on_detect_subtitles: Callable[[Path, str, float, float, Callable[[list[SubMaskRegion], str], None]], None] | None = None,
        on_preview_sub_mask: Callable[[Path, list[SubMaskRegion], list[TextLayer], float, ReviewRenderOptions], None] | None = None,
        config: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.registry = registry
        self.config = config
        self.on_detect_subtitles = on_detect_subtitles
        self.on_preview_sub_mask = on_preview_sub_mask
        self.on_generate_review = on_generate_review
        self.on_send_to_tts = on_send_to_tts
        self.on_export_script = on_export_script
        self.on_render_video = on_render_video
        self.on_extract_thumbnail = on_extract_thumbnail
        self.on_import_subtitle = on_import_subtitle
        self.on_open_translate = on_open_translate
        self.on_open_glossary = on_open_glossary
        self.on_open_voices = on_open_voices
        self.on_save_text_layers = on_save_text_layers
        self.on_export_text_video = on_export_text_video
        self.on_get_project_subtitles = on_get_project_subtitles

        self._script: ReviewScript | None = None
        self._suppress_edit = False
        self._bgm_path: Path | None = None
        self._video_queue: list[Path] = []
        self._dub_session: DubbingHandoffSession | None = None
        self._suppress_queue_switch: bool = False
        self._sub_undo_stack: list[tuple[str, str, int, int, str, int, int]] = []
        self._sub_redo_stack: list[tuple[str, str, int, int, str, int, int]] = []
        self.dub_syncer = TimelineDubAudioSyncer(self)

        # Trạng thái cấu hình Review & hiệu ứng
        self._cfg_provider_id = "gemini"
        self._cfg_model_id = ""
        self._cfg_style = "youtube_hook"
        self._cfg_minutes = 3
        self._cfg_movie_title = ""
        self._cfg_notes = ""
        self._overlay_text = ""
        self._watermark_text = ""
        self._flip_h = False
        self._flip_v = False
        self._active_panel: str | None = None  # Nguồn trạng thái duy nhất: None | "filter" | "text" | "coverSub"

        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(0)

        # Bộ chia ngang chính: cho phép kéo chỉnh chiều rộng cột trái (ew-resize) & Double-click khôi phục
        self.main_h_splitter = ProSplitter(Qt.Orientation.Horizontal)

        # ================= CỘT TRÁI: ĐIỀU KHIỂN REVIEW PHIM AI =================
        self.left_panel = QWidget()
        self.left_panel.setMinimumWidth(220)
        self.left_panel.setMaximumWidth(460)
        left_panel = self.left_panel
        left_col = QVBoxLayout(left_panel)
        left_col.setContentsMargins(2, 2, 4, 2)
        left_col.setSpacing(8)

        lbl_head = QLabel("<h2 style='margin:0;'>Review phim AI</h2>")
        lbl_head.setToolTip("Tạo video review từ phim dài bằng AI")
        left_col.addWidget(lbl_head)

        self.btn_config_review = Animated3DButton(
            "  Cấu hình Review",
            icon_name="sliders",
            accent=("#FF0033", "#FF4455"),
            base_icon_size=18,
        )
        self.btn_config_review.setMinimumHeight(38)
        self.btn_config_review.clicked.connect(self._open_config_dialog)
        left_col.addWidget(self.btn_config_review)
        get_theme_manager().theme_changed.connect(self._apply_review_theme_tokens)

        # Thẻ 1: PHỤ ĐỀ & NHẠC NỀN (bố cục logic theo ảnh mẫu)
        bgm_card = QFrame()
        bgm_card.setObjectName("ReviewCard")
        bgm_card.setStyleSheet("QFrame#ReviewCard { background-color: #151517; border: 1px solid #303035; border-radius: 10px; padding: 8px; }")
        bgm_layout = QVBoxLayout(bgm_card)
        bgm_layout.setSpacing(7)

        bgm_hdr = QHBoxLayout()
        bgm_ico = QLabel()
        bgm_ico.setPixmap(make_3d_icon("book", "#F5F5F5", "#A1A1AA", 18).pixmap(18, 18))
        bgm_hdr.addWidget(bgm_ico)
        bgm_hdr.addWidget(QLabel("<b>Phụ đề & Nhạc nền</b>"))
        bgm_hdr.addStretch()
        bgm_layout.addLayout(bgm_hdr)

        btn_imp_srt = Animated3DButton(" Nhập SRT/TXT", "import", ("#F5F5F5", "#A1A1AA"), base_icon_size=17)
        btn_imp_srt.setMinimumHeight(30)
        btn_imp_srt.clicked.connect(self._pick_subtitle_file)
        bgm_layout.addWidget(btn_imp_srt)

        sub_grid = QHBoxLayout()
        sub_grid.setSpacing(4)
        btn_edit_srt = QPushButton(" Sửa SRT")
        btn_edit_srt.setIcon(make_svg_icon("translate", "#93c5fd", 13))
        btn_edit_srt.setStyleSheet("QPushButton { padding: 4px 6px; font-size: 11px; }")
        btn_edit_srt.clicked.connect(lambda: self.on_open_translate() if self.on_open_translate else None)

        btn_dict = QPushButton(" Từ điển")
        btn_dict.setIcon(make_svg_icon("book", "#c4b5fd", 13))
        btn_dict.setStyleSheet("QPushButton { padding: 4px 6px; font-size: 11px; }")
        btn_dict.clicked.connect(lambda: self.on_open_glossary() if self.on_open_glossary else None)

        btn_voices = QPushButton(" Giọng")
        btn_voices.setIcon(make_svg_icon("tts", "#34d399", 13))
        btn_voices.setStyleSheet("QPushButton { padding: 4px 6px; font-size: 11px; }")
        btn_voices.clicked.connect(lambda: self.on_open_voices() if self.on_open_voices else None)

        sub_grid.addWidget(btn_edit_srt)
        sub_grid.addWidget(btn_dict)
        sub_grid.addWidget(btn_voices)
        bgm_layout.addLayout(sub_grid)

        bgm_btn_row = QHBoxLayout()
        btn_add_bgm = Animated3DButton(" Thêm âm thanh", "music", ("#FF0033", "#FF4455"), base_icon_size=17)
        btn_add_bgm.setMinimumHeight(30)
        btn_add_bgm.clicked.connect(self._pick_bgm)

        btn_clear_bgm = QPushButton()
        btn_clear_bgm.setIcon(make_svg_icon("trash", "#fb7185", 14))
        btn_clear_bgm.setFixedSize(32, 30)
        btn_clear_bgm.setProperty("danger", True)
        btn_clear_bgm.setToolTip("Xóa nhạc nền")
        btn_clear_bgm.clicked.connect(self._clear_bgm)
        bgm_btn_row.addWidget(btn_add_bgm, 1)
        bgm_btn_row.addWidget(btn_clear_bgm)
        bgm_layout.addLayout(bgm_btn_row)

        bgm_opts_row = QHBoxLayout()
        self.chk_keep_speed = QCheckBox("Giữ tốc độ gốc")
        self.chk_keep_speed.setStyleSheet("font-size: 11px; color: #a89fc4;")
        self.chk_loop_bgm = QCheckBox("Lặp")
        self.chk_loop_bgm.setChecked(True)
        self.chk_loop_bgm.setStyleSheet("font-size: 11px; color: #a89fc4;")
        bgm_opts_row.addWidget(self.chk_keep_speed)
        bgm_opts_row.addStretch()
        bgm_opts_row.addWidget(self.chk_loop_bgm)
        bgm_layout.addLayout(bgm_opts_row)

        self.bgm_name_edit = QLineEdit()
        self.bgm_name_edit.setReadOnly(True)
        self.bgm_name_edit.setPlaceholderText("Chưa thêm nhạc nền")
        bgm_layout.addWidget(self.bgm_name_edit)

        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("Âm lượng"))
        self.bgm_slider = self._make_purple_slider(0, 100, 30)
        self.lbl_bgm_vol = QLabel("30%")
        self.lbl_bgm_vol.setFixedWidth(36)
        self.lbl_bgm_vol.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.bgm_slider.valueChanged.connect(lambda v: self.lbl_bgm_vol.setText(f"{v}%"))
        vol_row.addWidget(self.bgm_slider, 1)
        vol_row.addWidget(self.lbl_bgm_vol)
        bgm_layout.addLayout(vol_row)
        left_col.addWidget(bgm_card)

        # Thẻ 2: HÀNG ĐỢI VIDEO (chuẩn dark-red #111113 / #FF1744, Video Card + Thumbnail + Batch)
        q_storage = (Path(self.config.data_root) / "data" / "video_queue.json") if self.config is not None else None
        q_thumb_cache = (Path(self.config.data_root) / "data" / "cache" / "queue_thumbs") if self.config is not None else None
        self.video_queue_panel = VideoQueuePanel(storage_path=q_storage, thumb_cache_dir=q_thumb_cache)
        self.queue_list = self.video_queue_panel.list_widget  # Giữ bí danh tương thích ngược
        self.video_queue_panel.active_item_changed.connect(self._on_queue_item_switched)
        self.video_queue_panel.queue_changed.connect(self._sync_top_status)
        self.video_queue_panel.preview_requested.connect(lambda _iid: self._switch_stage_tab(1))
        self.video_queue_panel.config_pasted_to_active.connect(self._restore_item_config)
        self.video_queue_panel.batch_start_requested.connect(self._start_batch_queue)
        self.video_queue_panel.batch_pause_toggled.connect(self._on_batch_pause_toggled)
        self.video_queue_panel.batch_cancel_requested.connect(self._on_batch_cancel)
        self.video_queue_panel.reprocess_requested.connect(lambda iid: self._start_batch_queue(only_item_id=iid))
        left_col.addWidget(self.video_queue_panel, 1)
        self.main_h_splitter.addWidget(left_panel)

        # ================= CỘT PHẢI: WORKSPACE STUDIO REVIEW PHIM AI =================
        right_container = QWidget()
        right_col = QVBoxLayout(right_container)
        right_col.setContentsMargins(4, 2, 2, 2)
        right_col.setSpacing(4)

        # 1) Thanh công cụ trên cùng (Thumbnail, Tất cả, Bộ lọc, Phụ đề, Text, Watermark, Che Sub, Lớp phủ)
        top_bar = QFrame()
        top_bar.setObjectName("ReviewTopBar")
        top_bar.setStyleSheet("QFrame#ReviewTopBar { border: 1px solid #303030; border-radius: 10px; padding: 4px 8px; }")
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(4, 2, 4, 2)
        tb.setSpacing(6)

        self.lbl_video_status = QLabel("Chưa chọn video · Sẵn sàng")
        self.lbl_video_status.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        tb.addWidget(self.lbl_video_status)
        tb.addStretch()

        btn_thumb = QPushButton(" Thumbnail")
        btn_thumb.setIcon(make_svg_icon("image", "#D4D4D8", 14))
        btn_thumb.clicked.connect(self._trigger_thumbnail)
        tb.addWidget(btn_thumb)

        self.btn_all_fx = QPushButton("⚡ Tất cả")
        self.btn_all_fx.setCheckable(True)
        self.btn_all_fx.setStyleSheet(
            "QPushButton { border: 1px solid #0284c7; border-radius: 12px; padding: 4px 10px; color: #38bdf8; }"
            "QPushButton:checked { background-color: rgba(2, 132, 199, 0.25); }"
        )
        self.btn_all_fx.toggled.connect(self._toggle_all_fx)
        tb.addWidget(self.btn_all_fx)

        self.btn_fx_filter = self._make_fx_toggle("Bộ lọc", "sliders_horizontal")
        self.btn_fx_sub = self._make_fx_toggle("Phụ đề", "captions")
        self.btn_fx_text = self._make_fx_toggle("Text", "type")
        self.btn_fx_watermark = self._make_fx_toggle("Watermark", "stamp")
        self.btn_fx_chesub = self._make_fx_toggle("Che Sub", "blend")
        self.btn_fx_overlay = self._make_fx_toggle("Lớp phủ", "layers")

        self.btn_fx_filter.clicked.connect(lambda: self.toggle_panel("filter"))
        self.btn_fx_sub.clicked.connect(lambda: self.toggle_panel("subtitle"))
        self.btn_fx_text.clicked.connect(lambda: self.toggle_panel("text"))
        self.btn_fx_watermark.clicked.connect(lambda: self.toggle_panel("watermark"))
        self.btn_fx_chesub.clicked.connect(lambda: self.toggle_panel("coverSub"))
        self.btn_fx_overlay.clicked.connect(lambda: self.toggle_panel("overlay"))

        for b in (
            self.btn_fx_filter,
            self.btn_fx_sub,
            self.btn_fx_text,
            self.btn_fx_watermark,
            self.btn_fx_chesub,
            self.btn_fx_overlay,
        ):
            tb.addWidget(b)
        right_col.addWidget(top_bar)

        # 2) Khung giữa: Stacked (0 = Chọn video / Kéo-thả, 1 = Xem & Phát Video 80/20, 2 = Kịch bản phân cảnh)
        stage_frame = QFrame()
        stage_frame.setObjectName("ReviewStage")
        stage_frame.setStyleSheet("QFrame#ReviewStage { border: 1px solid #303030; border-radius: 10px; }")
        stage_layout = QVBoxLayout(stage_frame)
        stage_layout.setContentsMargins(6, 4, 6, 4)
        stage_layout.setSpacing(4)

        stage_switch_row = QHBoxLayout()
        self.btn_tab_stage = QPushButton(" Chọn / Kéo-thả")
        self.btn_tab_stage.setIcon(make_svg_icon("folder_open", "#D4D4DC", 15))
        self.btn_tab_player = QPushButton(" Xem & Phát Video")
        self.btn_tab_player.setIcon(make_svg_icon("monitor_play", "#D4D4DC", 15))
        self.btn_tab_script = QPushButton(" Kịch bản phân cảnh")
        self.btn_tab_script.setIcon(make_svg_icon("clapperboard", "#D4D4DC", 15))
        for b in (self.btn_tab_stage, self.btn_tab_player, self.btn_tab_script):
            b.setCheckable(True)
        self.btn_tab_stage.setChecked(True)
        self.btn_tab_stage.clicked.connect(lambda: self._switch_stage_tab(0))
        self.btn_tab_player.clicked.connect(lambda: self._switch_stage_tab(1))
        self.btn_tab_script.clicked.connect(lambda: self._switch_stage_tab(2))
        stage_switch_row.addWidget(self.btn_tab_stage)
        stage_switch_row.addWidget(self.btn_tab_player)
        stage_switch_row.addWidget(self.btn_tab_script)
        stage_switch_row.addStretch()

        btn_tts = QPushButton(" Đẩy sang TTS")
        btn_tts.setIcon(make_svg_icon("speech", "#D4D4DC", 15))
        btn_tts.clicked.connect(self._trigger_send_to_tts)
        btn_save_script = QPushButton(" Lưu kịch bản")
        btn_save_script.setIcon(make_svg_icon("save", "#D4D4DC", 15))
        btn_save_script.clicked.connect(self._trigger_export_script)
        stage_switch_row.addWidget(btn_tts)
        stage_switch_row.addWidget(btn_save_script)
        stage_layout.addLayout(stage_switch_row)

        self.stage_stack = QStackedWidget()

        # Trang 0: Màn hình "Chọn video để bắt đầu" (2D Flat Design phong cách Linear / Figma / Vercel)
        empty_page = QWidget()
        ep_layout = QVBoxLayout(empty_page)
        ep_layout.setSpacing(10)
        ep_layout.addStretch()

        hero_ico = QLabel()
        hero_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_ico.setFixedSize(76, 76)
        hero_ico.setStyleSheet(
            "QLabel { background-color: rgba(255, 0, 51, 0.08); "
            "border: 1px solid rgba(255, 0, 51, 0.30); border-radius: 16px; }"
        )
        hero_ico.setPixmap(make_svg_icon("film_play", "#FF0033", 54).pixmap(54, 54))
        hero_ico_row = QHBoxLayout()
        hero_ico_row.addStretch()
        hero_ico_row.addWidget(hero_ico)
        hero_ico_row.addStretch()
        ep_layout.addLayout(hero_ico_row)

        hero_title = QLabel("<h2 style='margin:4px 0; color:#F5F5F5; font-weight:600;'>Chọn video để bắt đầu</h2>")
        hero_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_title.setStyleSheet("background: transparent; border: none;")
        ep_layout.addWidget(hero_title)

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

        hero_btns = QHBoxLayout()
        hero_btns.setSpacing(10)
        hero_btns.addStretch()
        btn_pick_video = QPushButton("  Chọn video")
        btn_pick_video.setIcon(make_svg_icon("film_play", "#FFFFFF", 22))
        btn_pick_video.setIconSize(QSize(22, 22))
        btn_pick_video.setMinimumSize(156, 40)
        btn_pick_video.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_video.setStyleSheet(primary_btn_qss)
        btn_pick_video.clicked.connect(self._add_videos_to_queue)

        btn_pick_folder = QPushButton("  Chọn thư mục")
        btn_pick_folder.setIcon(make_svg_icon("folder_open", "#FACC15", 22))
        btn_pick_folder.setIconSize(QSize(22, 22))
        btn_pick_folder.setMinimumSize(166, 40)
        btn_pick_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_folder.setStyleSheet(flat_btn_qss)
        btn_pick_folder.clicked.connect(self._add_folder_to_queue)
        hero_btns.addWidget(btn_pick_video)
        hero_btns.addWidget(btn_pick_folder)
        hero_btns.addStretch()
        ep_layout.addLayout(hero_btns)

        dl_row = QHBoxLayout()
        dl_row.addStretch()
        btn_dl_url = QPushButton("  Tải video")
        btn_dl_url.setIcon(make_svg_icon("cloud_download", "#FFFFFF", 22))
        btn_dl_url.setIconSize(QSize(22, 22))
        btn_dl_url.setMinimumSize(196, 40)
        btn_dl_url.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_dl_url.setStyleSheet(flat_btn_qss)
        btn_dl_url.clicked.connect(self._prompt_download_video_url)
        dl_row.addWidget(btn_dl_url)
        dl_row.addStretch()
        ep_layout.addLayout(dl_row)

        lbl_hint = QLabel("Hỗ trợ tải video lẻ và quét toàn bộ kênh")
        lbl_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_hint.setStyleSheet("color: #A1A1AA; font-size: 12px; margin-top: 2px; background: transparent; border: none;")
        ep_layout.addWidget(lbl_hint)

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
        lbl_drop = QLabel("Kéo-thả video trực tiếp · MP4 · MKV · MOV · WEBM")
        lbl_drop.setStyleSheet("color: #A1A1AA; font-size: 12px; background: transparent; border: none;")
        dp_lay.addWidget(dp_ico)
        dp_lay.addWidget(lbl_drop)

        drop_row = QHBoxLayout()
        drop_row.addStretch()
        drop_row.addWidget(drop_pill)
        drop_row.addStretch()
        ep_layout.addLayout(drop_row)
        ep_layout.addStretch()

        # Trang 1: Trình phát Video + Timeline điều chỉnh
        self.video_player = VideoTimelinePlayer()
        self.video_player.time_updated.connect(self._on_player_time_updated)
        self.video_player.player.positionChanged.connect(self._on_review_dub_pos_changed)
        self.video_player.player.playbackStateChanged.connect(self._on_review_dub_state_changed)
        self.dub_syncer.player_error.connect(self._on_review_dub_player_error)
        self.video_player.tracks_widget.cue_double_clicked.connect(self._on_review_cue_double_clicked)
        if hasattr(self.video_player.video_canvas, "subtitle_text_edited"):
            self.video_player.video_canvas.subtitle_text_edited.connect(self._on_review_canvas_subtitle_text_edited)
        elif hasattr(self.video_player.video_canvas, "subtitle_edited"):
            self.video_player.video_canvas.subtitle_edited.connect(self._on_review_canvas_subtitle_edited)

        # Trang 2: Kịch bản phân cảnh Review AI
        script_page = QWidget()
        sp_layout = QVBoxLayout(script_page)
        sp_layout.setContentsMargins(0, 0, 0, 0)
        res_form = QFormLayout()
        self.title_out = QLineEdit()
        self.title_out.setPlaceholderText("Tiêu đề gợi ý sẽ hiện ở đây...")
        self.hook_out = QLineEdit()
        self.hook_out.setPlaceholderText("Câu mở đầu (Hook 3 giây) sẽ hiện ở đây...")
        res_form.addRow("Tiêu đề Review:", self.title_out)
        res_form.addRow("Hook 3 giây đầu:", self.hook_out)
        sp_layout.addLayout(res_form)

        scene_tools = QHBoxLayout()
        btn_seek_scene = QPushButton(" Xem cảnh đang chọn trên Video")
        btn_seek_scene.setIcon(make_svg_icon("play", "#D4D4D8", 14))
        btn_seek_scene.clicked.connect(self._preview_selected_scene_on_player)
        btn_apply_trim = QPushButton(" Áp mốc Timeline (In→Out) vào cảnh chọn")
        btn_apply_trim.setIcon(make_svg_icon("sliders_horizontal", "#D4D4D8", 14))
        btn_apply_trim.clicked.connect(self._apply_timeline_trim_to_selected_scene)
        scene_tools.addWidget(btn_seek_scene)
        scene_tools.addWidget(btn_apply_trim)
        scene_tools.addStretch()
        sp_layout.addLayout(scene_tools)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Mốc video gốc", "Nhịp / Phân cảnh", "Lời dẫn Review (sửa trực tiếp)"])
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 180)
        self.table.setColumnWidth(2, 150)
        self.table.itemChanged.connect(self._on_scene_edited)
        sp_layout.addWidget(self.table, 1)

        # Thanh trạng thái bàn giao phiên Lồng tiếng AI -> Review phim AI (ẩn mặc định, hiện ngay khi bàn giao)
        self._dub_handoff_bar = QFrame()
        self._dub_handoff_bar.setVisible(False)
        self._dub_handoff_bar.setFixedHeight(32)
        self._dub_handoff_bar.setStyleSheet(
            "QFrame { background-color: #14151E; border: 1px solid #2C2F3E; border-radius: 7px; }"
            "QPushButton { font-size: 11px; padding: 2px 8px; min-height: 22px; background: #1E202C; border: 1px solid #323548; border-radius: 5px; color: #F5F6FA; }"
            "QPushButton:hover { border-color: #FF1744; background: #2D1620; }"
        )
        hbl = QHBoxLayout(self._dub_handoff_bar)
        hbl.setContentsMargins(8, 2, 8, 2)
        hbl.setSpacing(6)
        self.lbl_dub_handoff_status = QLabel("Đang nạp bản lồng tiếng...")
        self.lbl_dub_handoff_status.setStyleSheet("color: #22D3EE; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")
        self.btn_dub_goto_err = QPushButton("Đi tới lỗi đầu")
        self.btn_dub_goto_err.setVisible(False)
        self.btn_dub_goto_err.clicked.connect(self._goto_first_dub_error)
        self.btn_dub_retry_err = QPushButton("↻ Chạy lại lỗi")
        self.btn_dub_retry_err.setVisible(False)
        self.btn_dub_retry_err.clicked.connect(self.retry_failed_requested.emit)
        self.btn_dub_reload_audio = QPushButton("↻ Nạp lại audio")
        self.btn_dub_reload_audio.clicked.connect(self._reload_dubbing_audio_only)
        hbl.addWidget(self.lbl_dub_handoff_status, 1)
        hbl.addWidget(self.btn_dub_goto_err)
        hbl.addWidget(self.btn_dub_retry_err)
        hbl.addWidget(self.btn_dub_reload_audio)
        stage_layout.addWidget(self._dub_handoff_bar)

        self.stage_stack.addWidget(empty_page)
        self.stage_stack.addWidget(self.video_player)
        self.stage_stack.addWidget(script_page)
        stage_layout.addWidget(self.stage_stack, 1)

        # Bộ chia ngang tích hợp bảng Text Studio Pro, Che Sub Pro & Bộ lọc màu Pro bên phải vùng xem video
        self.text_studio_panel = TextStudioPanel(renderer=self.video_player.video_canvas.renderer)
        mask_preset_path = (Path(self.config.data_root) / "data" / "sub_mask_presets.json") if self.config is not None else None
        self.sub_mask_panel = SubMaskPanel(preset_storage=mask_preset_path)
        color_preset_path = (Path(self.config.data_root) / "data" / "color_presets.json") if self.config is not None else None
        lut_lib_path = (Path(self.config.data_root) / "data" / "lut_library.json") if self.config is not None else None
        self.color_filter_panel = ColorFilterPanel(
            engine=self.video_player.video_canvas.color_engine,
            preset_storage=color_preset_path,
            lut_storage=lut_lib_path,
        )

        self.subtitle_panel = SubtitleStudioPanel()
        self.subtitle_panel.style_changed.connect(self.video_player.video_canvas.set_subtitle_style)
        self.subtitle_panel.import_requested.connect(self._pick_subtitle_file)
        self.subtitle_panel.open_editor_requested.connect(lambda: self._switch_stage_tab(2))

        self.watermark_panel = WatermarkStudioPanel()
        self.overlay_panel = OverlayStudioPanel()

        self.right_tool_stack = QStackedWidget()
        self.right_tool_stack.setMinimumWidth(300)
        self.right_tool_stack.setMaximumWidth(450)
        self.right_tool_stack.addWidget(self.text_studio_panel)   # 0: Text Studio Pro
        self.right_tool_stack.addWidget(self.sub_mask_panel)      # 1: Che Sub Pro
        self.right_tool_stack.addWidget(self.color_filter_panel)  # 2: Bộ lọc màu
        self.right_tool_stack.addWidget(self.subtitle_panel)      # 3: Phụ đề Studio
        self.right_tool_stack.addWidget(self.watermark_panel)     # 4: Watermark Studio
        self.right_tool_stack.addWidget(self.overlay_panel)       # 5: Lớp phủ Studio
        self.right_tool_stack.hide()

        self._wire_text_studio()
        self._wire_sub_mask_studio()
        self._wire_color_filter_studio()

        self.stage_splitter = ProSplitter(Qt.Orientation.Horizontal)
        self.stage_splitter.addWidget(stage_frame)
        self.stage_splitter.addWidget(self.right_tool_stack)
        self.stage_splitter.setCollapsible(0, False)
        self.stage_splitter.setCollapsible(1, False)
        self.stage_splitter.setStretchFactor(0, 7)
        self.stage_splitter.setStretchFactor(1, 3)
        self.stage_splitter.splitterMoved.connect(self._save_layout_preferences)
        self.stage_splitter.handle_double_clicked.connect(self._reset_text_panel_width)
        right_col.addWidget(self.stage_splitter, 1)

        # Phím ESC đóng bảng điều khiển bên phải (chỉ khi đang mở)
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._esc_shortcut.activated.connect(self._on_escape_pressed)

        # 3) Khung chân trang siêu gọn: Lật hình + Tốc độ + Giọng Review + Tỷ lệ/1080p/60fps/Áp dụng + Bắt đầu xử lý
        footer_box = QFrame()
        footer_box.setObjectName("ReviewFooter")
        footer_box.setStyleSheet(
            "QFrame#ReviewFooter { border: 1px solid #262038; border-radius: 8px; padding: 3px 6px; }"
            "QFrame#ReviewFooter QPushButton { padding: 2px 7px; font-size: 11px; min-height: 20px; max-height: 24px; }"
            "QFrame#ReviewFooter QComboBox { padding: 2px 6px; font-size: 11px; min-height: 20px; max-height: 24px; }"
            "QFrame#ReviewFooter QLabel { font-size: 11px; }"
        )
        f_layout = QVBoxLayout(footer_box)
        f_layout.setContentsMargins(4, 2, 4, 2)
        f_layout.setSpacing(4)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(5)
        self.lbl_timecode = QLabel("00:00:00 - 00:00:00")
        self.lbl_timecode.setStyleSheet("color: #beb4d6; font-family: Consolas, monospace; font-size: 11px;")
        ctrl_row.addWidget(self.lbl_timecode)

        def _vsep() -> QFrame:
            s = QFrame()
            s.setFixedWidth(1)
            s.setFixedHeight(20)
            s.setStyleSheet("background-color: rgba(255, 255, 255, 0.10);")
            return s

        self.btn_flip_h = QPushButton(" Lật ngang")
        self.btn_flip_h.setIcon(make_svg_icon("flip_horizontal", "#D4D4DC", 15))
        self.btn_flip_h.setCheckable(True)
        self.btn_flip_h.toggled.connect(lambda c: (setattr(self, "_flip_h", c), self.video_player.video_canvas.set_flip(c, self._flip_v)))
        self.btn_flip_v = QPushButton(" Lật dọc")
        self.btn_flip_v.setIcon(make_svg_icon("flip_vertical", "#D4D4DC", 15))
        self.btn_flip_v.setCheckable(True)
        self.btn_flip_v.toggled.connect(lambda c: (setattr(self, "_flip_v", c), self.video_player.video_canvas.set_flip(self._flip_h, c)))
        ctrl_row.addWidget(self.btn_flip_h)
        ctrl_row.addWidget(self.btn_flip_v)
        ctrl_row.addWidget(_vsep())

        # --- TỐC ĐỘ VIDEO ---
        ico_spd = QLabel()
        ico_spd.setPixmap(make_svg_icon("gauge", "#D4D4DC", 15).pixmap(15, 15))
        ctrl_row.addWidget(ico_spd)
        ctrl_row.addWidget(QLabel("Tốc độ"))
        btn_spd_dec = QPushButton("−")
        btn_spd_dec.setFixedWidth(22)
        self.vid_speed_slider = self._make_purple_slider(50, 200, 100)
        self.vid_speed_slider.setFixedWidth(86)
        btn_spd_inc = QPushButton("+")
        btn_spd_inc.setFixedWidth(22)
        self.lbl_vid_speed = QLabel("1.00×")
        self.lbl_vid_speed.setFixedWidth(36)
        btn_spd_reset = QPushButton()
        btn_spd_reset.setIcon(make_svg_icon("rotate_ccw", "#D4D4DC", 13))
        btn_spd_reset.setFixedWidth(24)
        btn_spd_reset.setToolTip("Khôi phục tốc độ 1.00×")

        self.vid_speed_slider.valueChanged.connect(self._on_video_speed_changed)
        btn_spd_dec.clicked.connect(lambda: self.vid_speed_slider.setValue(max(50, self.vid_speed_slider.value() - 5)))
        btn_spd_inc.clicked.connect(lambda: self.vid_speed_slider.setValue(min(200, self.vid_speed_slider.value() + 5)))
        btn_spd_reset.clicked.connect(lambda: self.vid_speed_slider.setValue(100))

        ctrl_row.addWidget(btn_spd_dec)
        ctrl_row.addWidget(self.vid_speed_slider)
        ctrl_row.addWidget(btn_spd_inc)
        ctrl_row.addWidget(self.lbl_vid_speed)
        ctrl_row.addWidget(btn_spd_reset)
        ctrl_row.addWidget(_vsep())

        # --- A. GIỌNG REVIEW (0–200%, mặc định 120%, Mute độc lập, Double-click Reset) ---
        self._voice_last_vol = 120
        self.btn_voice_mute = QPushButton()
        self.btn_voice_mute.setIcon(make_svg_icon("mic", "#D4D4DC", 15))
        self.btn_voice_mute.setFixedSize(24, 24)
        self.btn_voice_mute.setCheckable(True)
        self.btn_voice_mute.setToolTip("Bật / tắt Giọng Review (nhớ mức âm lượng trước khi tắt)")
        self.btn_voice_mute.toggled.connect(self._on_review_voice_mute_toggled)

        btn_v_dec = QPushButton("−")
        btn_v_dec.setFixedWidth(22)
        self.voice_speed_slider = self._make_purple_slider(0, 200, 120)
        self.voice_speed_slider.setFixedWidth(100)
        self.voice_speed_slider.setToolTip("Âm lượng Giọng Review (0–200% · Nhấp đúp để đặt lại 120%)")
        self.voice_speed_slider.mouseDoubleClickEvent = lambda _e: self.voice_speed_slider.setValue(120)  # type: ignore[assignment]
        btn_v_inc = QPushButton("+")
        btn_v_inc.setFixedWidth(22)
        self.sp_voice_pct = QSpinBox()
        self.sp_voice_pct.setRange(0, 200)
        self.sp_voice_pct.setValue(120)
        self.sp_voice_pct.setSuffix("%")
        self.sp_voice_pct.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.sp_voice_pct.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_voice_pct.setFixedWidth(52)
        self.lbl_voice_speed = QLabel("120%")
        self.lbl_voice_speed.setVisible(False)  # giữ tương thích code cũ đọc .text()

        self.voice_speed_slider.valueChanged.connect(self._on_review_voice_vol_changed)
        self.sp_voice_pct.valueChanged.connect(lambda v: self.voice_speed_slider.setValue(v) if self.voice_speed_slider.value() != v else None)
        btn_v_dec.clicked.connect(lambda: self.voice_speed_slider.setValue(max(0, self.voice_speed_slider.value() - 5)))
        btn_v_inc.clicked.connect(lambda: self.voice_speed_slider.setValue(min(200, self.voice_speed_slider.value() + 5)))

        ctrl_row.addWidget(self.btn_voice_mute)
        ctrl_row.addWidget(QLabel("Giọng Review"))
        ctrl_row.addWidget(btn_v_dec)
        ctrl_row.addWidget(self.voice_speed_slider)
        ctrl_row.addWidget(btn_v_inc)
        ctrl_row.addWidget(self.sp_voice_pct)
        ctrl_row.addWidget(_vsep())

        # --- B. ÂM THANH GỐC (0–200%, mặc định 20%, Mute độc lập, nhập trực tiếp, Double-click Reset) ---
        self._orig_last_vol = 20
        self.btn_orig_mute = QPushButton()
        self.btn_orig_mute.setIcon(make_svg_icon("volume_2", "#D4D4DC", 15))
        self.btn_orig_mute.setFixedSize(24, 24)
        self.btn_orig_mute.setCheckable(True)
        self.btn_orig_mute.setToolTip("Bật / tắt Âm thanh gốc của video (nhớ mức âm lượng trước khi tắt)")
        self.btn_orig_mute.toggled.connect(self._on_orig_audio_mute_toggled)

        btn_o_dec = QPushButton("−")
        btn_o_dec.setFixedWidth(22)
        self.orig_audio_slider = self._make_purple_slider(0, 200, 20)
        self.orig_audio_slider.setFixedWidth(100)
        self.orig_audio_slider.setToolTip("Âm thanh gốc video (0–200% · Nhấp đúp để đặt lại 20%)")
        self.orig_audio_slider.mouseDoubleClickEvent = lambda _e: self.orig_audio_slider.setValue(20)  # type: ignore[assignment]
        btn_o_inc = QPushButton("+")
        btn_o_inc.setFixedWidth(22)
        self.sp_orig_pct = QSpinBox()
        self.sp_orig_pct.setRange(0, 200)
        self.sp_orig_pct.setValue(20)
        self.sp_orig_pct.setSuffix("%")
        self.sp_orig_pct.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.sp_orig_pct.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_orig_pct.setFixedWidth(52)

        self.orig_audio_slider.valueChanged.connect(self._on_orig_audio_vol_changed)
        self.sp_orig_pct.valueChanged.connect(lambda v: self.orig_audio_slider.setValue(v) if self.orig_audio_slider.value() != v else None)
        btn_o_dec.clicked.connect(lambda: self.orig_audio_slider.setValue(max(0, self.orig_audio_slider.value() - 5)))
        btn_o_inc.clicked.connect(lambda: self.orig_audio_slider.setValue(min(200, self.orig_audio_slider.value() + 5)))

        ctrl_row.addWidget(self.btn_orig_mute)
        ctrl_row.addWidget(QLabel("Âm thanh gốc"))
        ctrl_row.addWidget(btn_o_dec)
        ctrl_row.addWidget(self.orig_audio_slider)
        ctrl_row.addWidget(btn_o_inc)
        ctrl_row.addWidget(self.sp_orig_pct)

        # --- C. AUTO DUCKING (Mặc định TẮT + Popup thông số nâng cao 70% / 150ms / 500ms) ---
        self._ducking_reduction_pct = 70
        self._ducking_attack_ms = 150
        self._ducking_release_ms = 500
        self.chk_auto_ducking = QCheckBox("Auto Ducking")
        self.chk_auto_ducking.setChecked(False)
        self.chk_auto_ducking.setToolTip("Tự động giảm âm thanh gốc khi có giọng Review và khôi phục mềm mại khi kết thúc")
        self.btn_ducking_cfg = QPushButton()
        self.btn_ducking_cfg.setIcon(make_svg_icon("settings_2", "#D4D4DC", 14))
        self.btn_ducking_cfg.setFixedSize(24, 24)
        self.btn_ducking_cfg.setToolTip("Cấu hình Auto Ducking (Mức giảm, Attack, Release)")
        self.btn_ducking_cfg.clicked.connect(self._open_ducking_popup)
        ctrl_row.addWidget(self.chk_auto_ducking)
        ctrl_row.addWidget(self.btn_ducking_cfg)
        ctrl_row.addStretch()

        self.ratio_combo = QComboBox()
        for label, code in [
            ("Tỷ lệ: Gốc", "original"),
            ("16:9 (YouTube)", "16:9"),
            ("9:16 (TikTok/Shorts)", "9:16"),
            ("1:1 (Vuông)", "1:1"),
            ("4:5 (Instagram)", "4:5"),
        ]:
            self.ratio_combo.addItem(label, code)

        self.res_combo = QComboBox()
        for label, code in [
            ("1080p", "1080p"),
            ("2K (1440p)", "2K"),
            ("4K (2160p)", "4K"),
            ("720p", "720p"),
            ("480p", "480p"),
            ("Gốc", "original"),
        ]:
            self.res_combo.addItem(label, code)

        self.fps_combo = QComboBox()
        for label, val in [
            ("60 fps", 60),
            ("50 fps", 50),
            ("30 fps", 30),
            ("25 fps", 25),
            ("24 fps", 24),
            ("Gốc", 0),
        ]:
            self.fps_combo.addItem(label, val)

        btn_apply = QPushButton("✓ Áp dụng")
        btn_apply.setProperty("success", True)
        btn_apply.clicked.connect(self._on_apply_settings)

        ctrl_row.addWidget(self.ratio_combo)
        ctrl_row.addWidget(self.res_combo)
        ctrl_row.addWidget(self.fps_combo)
        ctrl_row.addWidget(btn_apply)
        f_layout.addLayout(ctrl_row)

        # Hàng nút cuối siêu gọn
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.lbl_cfg_summary = QLabel()
        self.lbl_cfg_summary.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        bottom_row.addWidget(self.lbl_cfg_summary, 1)

        self.chunk_combo = QComboBox()
        for label, mins in [
            ("Tích lũy · 10p/phần", 10),
            ("Tích lũy · 5p/phần", 5),
            ("Tích lũy · 15p/phần", 15),
            ("Không chia phần", 0),
        ]:
            self.chunk_combo.addItem(label, mins)
        bottom_row.addWidget(self.chunk_combo)

        btn_export_mp4 = QPushButton(" Xuất Video MP4")
        btn_export_mp4.setIcon(make_svg_icon("download", "#D4D4D8", 13))
        btn_export_mp4.clicked.connect(self._trigger_render_video)
        bottom_row.addWidget(btn_export_mp4)

        self.btn_start_review = Animated3DButton(
            " Bắt đầu xử lý",
            icon_name="review",
            accent=("#ffffff", "#fbcfe8"),
            base_icon_size=14,
            glow_color="#ec4899",
        )
        self.btn_start_review.setProperty("primary", True)
        self.btn_start_review.setMinimumSize(145, 28)
        self.btn_start_review.clicked.connect(self._trigger_generate)
        bottom_row.addWidget(self.btn_start_review)
        f_layout.addLayout(bottom_row)
        right_col.addWidget(footer_box)

        self.main_h_splitter.addWidget(right_container)
        self.main_h_splitter.setStretchFactor(0, 0)
        self.main_h_splitter.setStretchFactor(1, 1)
        self.main_h_splitter.splitterMoved.connect(self._save_layout_preferences)
        self.main_h_splitter.handle_double_clicked.connect(self._reset_left_panel_width)
        root.addWidget(self.main_h_splitter, 1)

        # Kết nối lưu kích thước & kéo góc đồng thời rộng/cao
        self.video_player.video_ratio_changed.connect(self._save_layout_preferences)
        self.video_player.tracks_widget.header_width_changed.connect(self._save_layout_preferences)
        self.video_player.corner_resized.connect(self._on_stage_corner_resized)
        self._restore_layout_preferences()
        self._update_cfg_summary()

    def _apply_review_theme_tokens(self, tok=None) -> None:
        t = tok or get_theme_manager().tokens()
        self.btn_config_review.set_3d_icon("sliders", (t.grad_start, t.grad_end))
        self.btn_config_review.setStyleSheet(
            f"QPushButton {{ background-color: rgba({t.accent_rgb}, 0.14); border: 1px solid {t.accent}; "
            f"border-radius: 8px; font-weight: 600; font-size: 12px; color: {t.text_primary}; }}"
            f"QPushButton:hover {{ background-color: rgba({t.accent_rgb}, 0.24); border-color: {t.accent_hover}; }}"
        )

    # --- Helpers ---
    @staticmethod
    def _make_purple_slider(min_v: int, max_v: int, val: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(min_v, max_v)
        s.setValue(val)
        return s

    @staticmethod
    def _make_fx_toggle(label: str, icon_name: str) -> QPushButton:
        b = QPushButton(f" {label}")
        b.setIcon(make_svg_icon(icon_name, "#D4D4D8", 14))
        b.setIconSize(QSize(14, 14))
        b.setCheckable(True)
        b.setStyleSheet(
            "QPushButton { padding: 4px 8px; font-size: 12px; border-radius: 8px; }"
            "QPushButton:checked { background-color: rgba(255, 23, 68, 0.24); border-color: #FF1744; color: #ffffff; }"
        )
        return b

    def _switch_stage_tab(self, idx: int) -> None:
        self.stage_stack.setCurrentIndex(idx)
        self.btn_tab_stage.setChecked(idx == 0)
        self.btn_tab_player.setChecked(idx == 1)
        self.btn_tab_script.setChecked(idx == 2)

    def _on_video_speed_changed(self, value: int) -> None:
        rate = value / 100.0
        self.lbl_vid_speed.setText(f"{rate:.2f}×")
        self.video_player.set_playback_rate(rate)

    def _on_player_time_updated(self, pos_ms: int, dur_ms: int) -> None:
        self.lbl_timecode.setText(f"{format_hms(pos_ms)} - {format_hms(dur_ms)}")
        self.text_studio_panel.set_playback_context(pos_ms, dur_ms)
        self.sub_mask_panel.set_playback_context(pos_ms, dur_ms)
        self.color_filter_panel.set_playback_context(pos_ms, dur_ms)

    # ------------------------------------------------------------------
    # BÀN GIAO PHIÊN LỒNG TIẾNG AI -> REVIEW PHIM AI (ƯU TIÊN SỐ 1)
    # ------------------------------------------------------------------
    def _on_review_dub_pos_changed(self, pos_ms: int) -> None:
        if self._dub_session is not None:
            self.dub_syncer.sync_to_position(int(pos_ms))

    def _on_review_dub_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        if self._dub_session is not None:
            self.dub_syncer.on_playback_state_changed(state)

    def _on_review_dub_player_error(self, msg: str) -> None:
        self._dub_handoff_bar.setVisible(True)
        self.lbl_dub_handoff_status.setText(f"⚠ Lỗi nạp audio Preview: {msg} — Bấm 'Nạp lại audio' (không cần gọi lại TTS).")
        self.lbl_dub_handoff_status.setStyleSheet("color: #FFB84D; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")

    def _reload_dubbing_audio_only(self) -> None:
        if self._dub_session is None:
            return
        self.dub_syncer.reset_player()
        self._attach_session_audio(self._dub_session)

    def _goto_first_dub_error(self) -> None:
        if self._dub_session is None or self._dub_session.audit_summary is None:
            return
        idx = self._dub_session.audit_summary.first_error_cue_index
        if 0 <= idx < len(self._dub_session.segments):
            self.video_player.seek_ms(max(0, int(getattr(self._dub_session.segments[idx], "start_ms", 0))))

    def _attach_session_audio(self, session: DubbingHandoffSession) -> None:
        self.dub_syncer.set_cues(list(session.cues))
        self.dub_syncer.set_mixer_state(
            listen_mode=session.listen_mode,
            orig_vol_pct=session.orig_vol_pct,
            dub_vol_pct=session.dub_vol_pct,
            bgm_vol_pct=session.bgm_vol_pct,
        )
        if session.output_video_path is not None and Path(session.output_video_path).is_file():
            self.dub_syncer.set_baked_video_mode(True)
            self.dub_syncer.set_merged_dub_audio(None)
            self.video_player.audio_output.setMuted(False)
            self.video_player.audio_output.setVolume(max(0.0, min(1.0, session.dub_vol_pct / 100.0)))
        elif session.dubbed_audio_path is not None and Path(session.dubbed_audio_path).is_file():
            self.dub_syncer.set_baked_video_mode(False)
            self.dub_syncer.set_merged_dub_audio(session.dubbed_audio_path)
            self.video_player.audio_output.setVolume(self.dub_syncer.effective_orig_volume())
        else:
            self.dub_syncer.set_baked_video_mode(False)
            self.dub_syncer.set_merged_dub_audio(None)

        ready, msg = self.dub_syncer.is_preview_audio_ready()
        summ = session.audit_summary
        err_cnt = summ.error_count if summ is not None else 0
        ok_cnt = summ.ok_count if summ is not None else len(session.segments)
        tot = summ.total if summ is not None else len(session.segments)

        self._dub_handoff_bar.setVisible(True)
        self.btn_dub_goto_err.setVisible(err_cnt > 0)
        self.btn_dub_retry_err.setVisible(err_cnt > 0)
        if err_cnt > 0:
            self.lbl_dub_handoff_status.setText(
                f"⚠ Phiên lồng tiếng: {ok_cnt}/{tot} câu đạt · {err_cnt} câu lỗi — có thể nghe câu đạt và chạy lại từng câu lỗi."
            )
            self.lbl_dub_handoff_status.setStyleSheet("color: #FFB84D; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        elif ready:
            self.lbl_dub_handoff_status.setText(f"✔ Sẵn sàng nghe lồng tiếng ({ok_cnt}/{tot} câu · {msg})")
            self.lbl_dub_handoff_status.setStyleSheet("color: #26D7A0; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        else:
            self.lbl_dub_handoff_status.setText(f"⚠ Chưa nạp được audio lồng ({msg}) — Bấm 'Nạp lại audio'.")
            self.lbl_dub_handoff_status.setStyleSheet("color: #FFB84D; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")

    def pause_all_media(self) -> None:
        """Tạm dừng toàn bộ trình phát video/audio của Review Phim AI khi rời tab."""
        try:
            self.video_player.pause()
        except Exception:
            pass
        try:
            self.dub_syncer.stop_dub_audio()
        except Exception:
            pass

    def load_dubbing_session(self, session: DubbingHandoffSession) -> None:
        """Nhận bàn giao toàn bộ phiên lồng tiếng từ Xử lý AI vào Review phim AI (không tạo phiên trống, không hỏi lưu dự án)."""
        self._dub_session = session
        self._dub_handoff_bar.setVisible(True)
        self.lbl_dub_handoff_status.setText("Đang nạp bản lồng tiếng...")
        self.lbl_dub_handoff_status.setStyleSheet("color: #22D3EE; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")

        vid = session.output_video_path if (session.output_video_path and Path(session.output_video_path).is_file()) else session.video_path
        if vid is not None and Path(vid).is_file():
            self.stage_stack.setCurrentIndex(1)
            cur_vid = getattr(self.video_player, "_video_path", None)
            if cur_vid is None or Path(cur_vid).resolve() != Path(vid).resolve():
                self.video_player.load_video(Path(vid), auto_play=False)
            if Path(vid) not in self._video_queue:
                self._video_queue.append(Path(vid))
            # Đăng ký vào video_queue_panel (chặn reload thừa) để tiêu đề & mọi nút công cụ đều nhận đúng video đích
            if hasattr(self, "video_queue_panel"):
                existing = [it.path_obj.resolve() for it in self.video_queue_panel.items() if it.path_obj.exists()]
                if Path(vid).resolve() not in existing:
                    self._suppress_queue_switch = True
                    try:
                        self.video_queue_panel.add_video_paths([Path(vid)])
                    finally:
                        self._suppress_queue_switch = False

        tw = self.video_player.tracks_widget
        canvas = self.video_player.video_canvas
        if session.s2_default_style:
            canvas.set_subtitle_style(session.s2_default_style)
        if session.s1_default_style:
            canvas.set_s1_subtitle_style(session.s1_default_style)
        if session.text_layers and hasattr(self, "text_studio_panel"):
            from core.text_engine.models import TextLayer as _TL
            restored_layers = [
                ly if isinstance(ly, _TL) else _TL.from_dict(ly)
                for ly in session.text_layers
                if isinstance(ly, (_TL, dict))
            ]
            if restored_layers:
                self.text_studio_panel.set_layers(restored_layers)
        cues = list(session.cues or [])
        for c in cues:
            if hasattr(c, "align_subtitle_to_audio_tail"):
                c.align_subtitle_to_audio_tail()
        self.video_player.video_canvas.set_subtitle_cues(list(cues or session.segments))
        tw.clear_auto_tracks()
        # Bật track S1 trước (không nạp lặp 2 lần!), rồi nạp toàn bộ S1 + S2 + A1 trong 1 vòng lặp duy nhất (defer_redraw)
        tw.set_show_original_subtitle_track(True, [])
        per_cue_audio_added = 0
        for c in cues:
            tw.upsert_subtitle_cue(c, defer_redraw=True)
            if getattr(c, "audio_path", "") and Path(str(c.audio_path)).is_file():
                if tw.upsert_audio_cue(c, defer_redraw=True) is not None:
                    per_cue_audio_added += 1
        if per_cue_audio_added == 0:
            dur_ms = max(0, int(self.video_player.duration_ms()))
            if session.dubbed_audio_path and Path(session.dubbed_audio_path).is_file():
                tw.set_merged_audio_clip(session.dubbed_audio_path, duration_ms=dur_ms)
            else:
                tw.set_merged_audio_clip(None, error_msg="Chưa có tệp WAV")
        elif hasattr(tw, "finish_batch_update"):
            tw.finish_batch_update()

        self._attach_session_audio(session)

        # Đặt playhead ở câu lỗi đầu tiên (nếu có), nếu không thì câu đầu có giọng, và chỉ chọn ĐÚNG 1 clip S2
        summ = session.audit_summary
        target_idx = -1
        if summ is not None and 0 <= summ.first_error_cue_index < len(session.segments):
            target_idx = summ.first_error_cue_index
        elif summ is not None and 0 <= summ.first_voiced_cue_index < len(session.segments):
            target_idx = summ.first_voiced_cue_index
        elif cues:
            target_idx = 0

        if 0 <= target_idx < len(session.segments):
            self.video_player.seek_ms(max(0, int(getattr(session.segments[target_idx], "start_ms", 0))))
        if 0 <= target_idx < len(cues):
            tw.canvas.selected_clip_ids = {f"sub_{cues[target_idx].cue_id}"}
            tw.canvas.selected_clip_id = f"sub_{cues[target_idx].cue_id}"
            tw.canvas.update()
        else:
            tw.canvas.selected_clip_ids.clear()
            tw.canvas.selected_clip_id = ""
            tw.canvas.update()

        self._sync_top_status()

    def update_dubbing_session_inplace(self, session: DubbingHandoffSession) -> None:
        """Cập nhật tại chỗ khi chạy lại 1 câu hoặc nhóm câu — giữ nguyên playhead, mức zoom, hai lớp phụ đề và bố cục."""
        self._dub_session = session
        tw = self.video_player.tracks_widget
        canvas = self.video_player.video_canvas
        if session.s2_default_style:
            canvas.set_subtitle_style(session.s2_default_style)
        if session.s1_default_style:
            canvas.set_s1_subtitle_style(session.s1_default_style)
        if session.text_layers and hasattr(self, "text_studio_panel"):
            from core.text_engine.models import TextLayer as _TL
            restored_layers = [
                ly if isinstance(ly, _TL) else _TL.from_dict(ly)
                for ly in session.text_layers
                if isinstance(ly, (_TL, dict))
            ]
            if restored_layers:
                self.text_studio_panel.set_layers(restored_layers)
        cues = list(session.cues or [])
        for c in cues:
            if hasattr(c, "align_subtitle_to_audio_tail"):
                c.align_subtitle_to_audio_tail()
        self.video_player.video_canvas.set_subtitle_cues(list(cues or session.segments))
        per_cue = 0
        for c in cues:
            tw.upsert_subtitle_cue(c, defer_redraw=True)
            if getattr(c, "audio_path", "") and Path(str(c.audio_path)).is_file():
                if tw.upsert_audio_cue(c, defer_redraw=True) is not None:
                    per_cue += 1
        if per_cue == 0 and session.dubbed_audio_path and Path(session.dubbed_audio_path).is_file():
            tw.set_merged_audio_clip(session.dubbed_audio_path, duration_ms=max(0, int(self.video_player.duration_ms())))
        elif hasattr(tw, "finish_batch_update"):
            tw.finish_batch_update()
        self._attach_session_audio(session)

    def _find_session_cue_by_id(self, cue_id: str):
        if self._dub_session is None:
            return None
        for c in self._dub_session.cues:
            if str(getattr(c, "cue_id", "")) == str(cue_id):
                return c
        return None

    def _apply_s2_cue_edit(self, cue_id: str, new_text: str, start_ms: int, end_ms: int, *, record_undo: bool = True) -> bool:
        cue = self._find_session_cue_by_id(cue_id)
        if cue is None:
            return False
        old_text = str(getattr(cue, "translated_text", "") or "")
        old_s = int(getattr(cue, "sub_start_ms", getattr(cue, "start_ms", 0)) or 0)
        old_e = int(getattr(cue, "sub_end_ms", getattr(cue, "end_ms", old_s)) or old_s)
        if new_text == old_text and start_ms == old_s and end_ms == old_e:
            return False
        if record_undo:
            self._sub_undo_stack.append((cue_id, old_text, old_s, old_e, new_text, start_ms, end_ms))
            self._sub_redo_stack.clear()
        cue.translated_text = new_text
        if hasattr(cue, "sub_start_ms"):
            cue.sub_start_ms = start_ms
        if hasattr(cue, "sub_end_ms"):
            cue.sub_end_ms = max(start_ms + 100, end_ms)
        if hasattr(cue, "manual_edited"):
            cue.manual_edited = True
        if hasattr(cue, "dirty_tts"):
            cue.dirty_tts = True
        # Đồng bộ ngược sang segment tương ứng theo cue_id / index mà KHÔNG sửa S1 (source_text)
        if self._dub_session is not None:
            for seg in self._dub_session.segments:
                if str(getattr(seg, "index", "")) == str(getattr(cue, "index", "")):
                    seg.translated_text = new_text
                    seg.start_ms = start_ms
                    seg.end_ms = max(start_ms + 100, end_ms)
                    break
        self.video_player.tracks_widget.upsert_subtitle_cue(cue)
        self.video_player.video_canvas.set_subtitle_cues(list(self._dub_session.cues))
        self.video_player.video_canvas.update()
        return True

    def undo_s2_edit(self) -> bool:
        if not self._sub_undo_stack:
            return False
        cue_id, old_text, old_s, old_e, new_text, new_s, new_e = self._sub_undo_stack.pop()
        self._sub_redo_stack.append((cue_id, old_text, old_s, old_e, new_text, new_s, new_e))
        return self._apply_s2_cue_edit(cue_id, old_text, old_s, old_e, record_undo=False)

    def redo_s2_edit(self) -> bool:
        if not self._sub_redo_stack:
            return False
        cue_id, old_text, old_s, old_e, new_text, new_s, new_e = self._sub_redo_stack.pop()
        self._sub_undo_stack.append((cue_id, old_text, old_s, old_e, new_text, new_s, new_e))
        return self._apply_s2_cue_edit(cue_id, new_text, new_s, new_e, record_undo=False)

    def _on_review_subtitle_style_scoped(self, scope: str, track_kind: str, style_dict: dict) -> None:
        canvas = self.video_player.video_canvas
        is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG")
        if is_orig:
            canvas.set_s1_subtitle_style({**style_dict, "enabled": True})
        elif scope == "all_s2":
            canvas.set_subtitle_style(style_dict)
        if self._dub_session is not None:
            active_cid = canvas.active_subtitle_cue_at(canvas._time_ms)[0] if hasattr(canvas, "active_subtitle_cue_at") else ""
            for c in self._dub_session.cues:
                if getattr(c, "style_locked", False):
                    continue
                if scope in ("all_s2", "all_s1") or (scope == "current" and getattr(c, "cue_id", "") == active_cid):
                    if is_orig and hasattr(c, "s1_style"):
                        c.s1_style = dict(style_dict)
                    elif not is_orig and hasattr(c, "s2_style"):
                        c.s2_style = dict(style_dict)
                    if hasattr(c, "style_overridden"):
                        c.style_overridden = True
            canvas.set_subtitle_cues(list(self._dub_session.cues))
        canvas.update()

    def _on_review_source_subtitle_edited(self, cue_id: str, new_src: str) -> None:
        cue = self._find_session_cue_by_id(cue_id)
        if cue is not None:
            cue.source_text = (new_src or "").strip()
            self.video_player.video_canvas.update()

    def _on_review_canvas_subtitle_text_edited(self, cue_id: str, new_text: str) -> None:
        cue = self._find_session_cue_by_id(cue_id)
        if cue is None:
            return
        s_ms = int(getattr(cue, "sub_start_ms", getattr(cue, "start_ms", 0)) or 0)
        e_ms = int(getattr(cue, "sub_end_ms", getattr(cue, "end_ms", s_ms + 500)) or (s_ms + 500))
        self._apply_s2_cue_edit(cue.cue_id, new_text, s_ms, e_ms, record_undo=True)

    def _on_review_canvas_subtitle_edited(self, cue_idx: int, new_text: str) -> None:
        if self._dub_session is None or not (0 <= cue_idx < len(self._dub_session.cues)):
            return
        cue = self._dub_session.cues[cue_idx]
        s_ms = int(getattr(cue, "sub_start_ms", getattr(cue, "start_ms", 0)) or 0)
        e_ms = int(getattr(cue, "sub_end_ms", getattr(cue, "end_ms", s_ms + 500)) or (s_ms + 500))
        self._apply_s2_cue_edit(cue.cue_id, new_text, s_ms, e_ms, record_undo=True)

    def _on_review_cue_double_clicked(self, cue_id: str, kind: str) -> None:
        if kind != "sub":
            return
        cue = self._find_session_cue_by_id(cue_id)
        if cue is None:
            return
        from PySide6.QtWidgets import QDialog, QPlainTextEdit

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Sửa Bản dịch (S2) — Câu #{getattr(cue, 'index', cue_id)}")
        dlg.setMinimumWidth(480)
        dl = QVBoxLayout(dlg)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(8)

        src_lbl = QLabel(f"<span style='color:#94A3B8; font-size:11px;'>Chữ gốc (S1 · giữ nguyên):</span><br><b>{getattr(cue, 'source_text', '') or '(Trống)'}</b>")
        src_lbl.setWordWrap(True)
        dl.addWidget(src_lbl)

        ed = QPlainTextEdit()
        ed.setPlainText(str(getattr(cue, "translated_text", "") or ""))
        ed.setMinimumHeight(96)
        ed.setPlaceholderText("Nhập bản dịch tiếng Việt (Ctrl+Enter để lưu, Esc để hủy)...")
        dl.addWidget(ed)

        time_row = QHBoxLayout()
        sp_in = QSpinBox()
        sp_in.setRange(0, 36_000_000)
        sp_in.setSuffix(" ms")
        sp_in.setValue(int(getattr(cue, "sub_start_ms", getattr(cue, "start_ms", 0)) or 0))
        sp_out = QSpinBox()
        sp_out.setRange(100, 36_000_000)
        sp_out.setSuffix(" ms")
        sp_out.setValue(int(getattr(cue, "sub_end_ms", getattr(cue, "end_ms", 1000)) or 1000))
        time_row.addWidget(QLabel("Vào:"))
        time_row.addWidget(sp_in)
        time_row.addWidget(QLabel("Ra:"))
        time_row.addWidget(sp_out)
        dl.addLayout(time_row)

        btns = QHBoxLayout()
        btns.addStretch()
        b_cancel = QPushButton("Hủy (Esc)")
        b_cancel.clicked.connect(dlg.reject)
        b_ok = QPushButton("Lưu thay đổi (Ctrl+Enter)")
        b_ok.setProperty("primary", True)
        b_ok.clicked.connect(dlg.accept)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        dl.addLayout(btns)

        sc_ok = QShortcut(QKeySequence("Ctrl+Return"), dlg)
        sc_ok.activated.connect(dlg.accept)
        sc_ok2 = QShortcut(QKeySequence("Ctrl+Enter"), dlg)
        sc_ok2.activated.connect(dlg.accept)

        ed.setFocus()
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._apply_s2_cue_edit(cue.cue_id, ed.toPlainText().strip(), sp_in.value(), sp_out.value(), record_undo=True)

    def _on_queue_selection_changed(self, _row: int) -> None:
        self._sync_top_status()
        vid = self._active_queue_video()
        if vid and vid.is_file():
            self.video_player.load_video(vid, auto_play=False)
            self._switch_stage_tab(1)

    def _preview_selected_scene_on_player(self) -> None:
        if self._script is None:
            return
        row = self.table.currentRow()
        if 0 <= row < len(self._script.scenes):
            sc = self._script.scenes[row]
            vid = self._active_queue_video()
            if vid and vid.is_file():
                self._switch_stage_tab(1)
                self.video_player.seek_ms(sc.start_ms)
                self.video_player.player.play()

    def _apply_timeline_trim_to_selected_scene(self) -> None:
        if self._script is None:
            return
        row = self.table.currentRow()
        if 0 <= row < len(self._script.scenes):
            in_ms, out_ms = self.video_player.trim_range_ms()
            if out_ms <= in_ms:
                QMessageBox.information(self, "Chưa đặt đoạn cắt", "Hãy kéo timeline và bấm [ Điểm đầu / Điểm cuối ] trên video trước.")
                return
            sc = self._script.scenes[row]
            sc.start_ms = in_ms
            sc.end_ms = out_ms
            self._suppress_edit = True
            self.table.item(row, 1).setText(f"{ms_to_srt_time(in_ms)} → {ms_to_srt_time(out_ms)}")
            self._suppress_edit = False

    def stop_playback(self) -> None:
        self.video_player.stop()

    def _toggle_all_fx(self, checked: bool) -> None:
        # Không động vào 3 nút mở Panel (Bộ lọc / Text / Che Sub) để tránh lệch trạng thái đóng/mở Panel
        for b in (self.btn_fx_sub, self.btn_fx_overlay):
            b.setChecked(checked)

    # ------------------------------------------------------------------
    # Quản lý trạng thái Panel duy nhất: None | "filter" | "text" | "coverSub"
    # ------------------------------------------------------------------

    @property
    def active_panel(self) -> str | None:
        return self._active_panel

    def _sync_panel_buttons(self) -> None:
        mapping = {
            "filter": self.btn_fx_filter,
            "subtitle": self.btn_fx_sub,
            "text": self.btn_fx_text,
            "watermark": self.btn_fx_watermark,
            "coverSub": self.btn_fx_chesub,
            "overlay": self.btn_fx_overlay,
        }
        for key, btn in mapping.items():
            btn.blockSignals(True)
            btn.setChecked(self._active_panel == key)
            btn.blockSignals(False)

    def _on_escape_pressed(self) -> None:
        # Nếu đang ở chế độ vẽ vùng che thủ công -> ESC chỉ hủy thao tác vẽ, KHÔNG đóng Panel!
        if self.video_player.video_canvas.is_mask_draw_mode():
            self.video_player.video_canvas.set_mask_draw_mode(False)
            self.sub_mask_panel.btn_draw.setChecked(False)
            return
        if self._active_panel is not None:
            self.set_active_panel(None)

    def toggle_panel(self, panel: str) -> None:
        """Nhấn nút đang mở -> đóng; nhấn nút khác -> chuyển trực tiếp sang panel đó."""
        if self._active_panel == panel:
            self.set_active_panel(None)
        else:
            self.set_active_panel(panel)

    def set_active_panel(self, panel: str | None) -> None:
        """Nguồn trạng thái duy nhất điều khiển đóng/mở đủ 6 Panel chỉnh sửa Review."""
        if panel not in (None, "filter", "subtitle", "text", "watermark", "coverSub", "overlay"):
            return
        prev = self._active_panel
        self._active_panel = panel
        self._sync_panel_buttons()
        self.video_player.video_canvas.set_mask_edit_active(panel == "coverSub")

        if panel is None:
            if self.right_tool_stack.isVisible():
                self.right_tool_stack.hide()
            return

        target_map = {
            "filter": self.color_filter_panel,
            "subtitle": self.subtitle_panel,
            "text": self.text_studio_panel,
            "watermark": self.watermark_panel,
            "coverSub": self.sub_mask_panel,
            "overlay": self.overlay_panel,
        }
        target_widget = target_map[panel]
        was_visible = self.right_tool_stack.isVisible()

        if self.right_tool_stack.currentWidget() is not target_widget:
            self.right_tool_stack.setCurrentWidget(target_widget)

        if panel == "text":
            has_subs = bool(self._dub_session and (self._dub_session.cues or self._dub_session.segments))
            if has_subs and hasattr(self.text_studio_panel, "set_target_mode"):
                canvas = self.video_player.video_canvas
                self.text_studio_panel.set_target_mode("subtitle")
                cid, txt = canvas.active_subtitle_cue_at(canvas._time_ms) if hasattr(canvas, "active_subtitle_cue_at") else ("", "")
                if not cid and self._dub_session.cues:
                    c0 = self._dub_session.cues[0]
                    cid = str(getattr(c0, "cue_id", "") or getattr(c0, "index", 1))
                    txt = str(getattr(c0, "translated_text", "") or getattr(c0, "source_text", "") or "").strip()
                self.text_studio_panel.sync_active_subtitle(cid, txt, style=getattr(canvas, "_subtitle_style", None))
            elif not self.text_studio_panel.layers():
                if hasattr(self.text_studio_panel, "set_target_mode"):
                    self.text_studio_panel.set_target_mode("layer")
                self.text_studio_panel.add_layer("Nhập văn bản tiếng Việt...", name="Tiêu đề chính")
        elif panel == "coverSub" and not self.sub_mask_panel.all_regions():
            self.sub_mask_panel.add_region()

        if self.stage_stack.currentIndex() != 1:
            self._switch_stage_tab(1)

        if not was_visible:
            self.right_tool_stack.show()
            self._open_right_panel_at_340()
        elif prev is None:
            self._open_right_panel_at_340()

    def _wire_text_studio(self) -> None:
        """Đồng bộ 2 chiều giữa TextStudioPanel, VideoPreviewCanvas và TracksTimelineWidget."""
        canvas = self.video_player.video_canvas
        tracks = self.video_player.tracks_widget
        panel = self.text_studio_panel

        def _sync_all() -> None:
            layers = panel.layers()
            sel_ly = panel.selected_layer()
            canvas.set_layers(layers, sel_ly.layer_id if sel_ly else "")
            tracks.load_text_layers(layers)

        panel.layers_changed.connect(_sync_all)
        if hasattr(panel, "subtitle_style_changed"):
            panel.subtitle_style_changed.connect(canvas.set_subtitle_style)
        if hasattr(panel, "subtitle_style_scoped"):
            panel.subtitle_style_scoped.connect(self._on_review_subtitle_style_scoped)
        if hasattr(panel, "subtitle_text_changed"):
            panel.subtitle_text_changed.connect(self._on_review_canvas_subtitle_text_edited)
        if hasattr(panel, "source_subtitle_text_changed"):
            panel.source_subtitle_text_changed.connect(self._on_review_source_subtitle_edited)
        panel.selection_changed.connect(canvas.set_selected_layer)
        panel.close_requested.connect(self._close_text_studio)
        panel.apply_clicked.connect(self._apply_text_studio)
        panel.eyedropper_requested.connect(lambda: canvas.set_eyedropper_mode(True))
        panel.safe_area_toggled.connect(canvas.set_safe_area_visible)
        panel.seek_requested.connect(self.video_player.seek_ms)
        panel.convert_subtitles_requested.connect(self._convert_project_subtitles_to_text)

        canvas.layer_selected.connect(panel.select_layer)
        canvas.layer_changed.connect(lambda _lid: (panel._sync_ui_from_selected(), tracks.load_text_layers(panel.layers())))
        canvas.layer_delete_requested.connect(panel.delete_layer)
        canvas.layer_duplicate_requested.connect(panel.duplicate_layer)
        canvas.undo_requested.connect(panel.undo)
        canvas.redo_requested.connect(panel.redo)
        canvas.color_picked.connect(panel.apply_eyedropper_color)

        tracks.canvas.clip_selected.connect(lambda _tid, cid: panel.select_layer(cid))
        tracks.canvas.clip_timing_changed.connect(self._on_timeline_text_clip_moved)

    def _on_timeline_text_clip_moved(self, clip_id: str, start_ms: int, end_ms: int) -> None:
        for ly in self.text_studio_panel.layers():
            if ly.layer_id == clip_id:
                ly.start_ms = start_ms
                ly.end_ms = end_ms
                self.video_player.video_canvas.update()
                if self.text_studio_panel.selected_layer() is ly:
                    self.text_studio_panel._sync_ui_from_selected()
                break

    def _close_text_studio(self) -> None:
        self.set_active_panel(None)

    def _wire_sub_mask_studio(self) -> None:
        """Đồng bộ 2 chiều giữa SubMaskPanel, VideoPreviewCanvas và Track CHE SUB trên Timeline."""
        canvas = self.video_player.video_canvas
        tracks = self.video_player.tracks_widget
        panel = self.sub_mask_panel

        def _sync_masks() -> None:
            regs = panel.regions()
            sel = panel.selected_region()
            canvas.set_mask_regions(regs, sel.region_id if sel else "")
            tracks.load_sub_mask_regions(regs)

        panel.regions_changed.connect(_sync_masks)
        panel.selection_changed.connect(canvas.set_selected_mask)
        panel.draw_mode_toggled.connect(canvas.set_mask_draw_mode)
        panel.close_requested.connect(self._close_sub_mask_panel)
        panel.apply_clicked.connect(self._apply_sub_mask_studio)
        panel.auto_detect_requested.connect(self._trigger_auto_detect_subtitles)
        panel.preview_3s_requested.connect(self._trigger_preview_3s_sub_mask)
        panel.apply_all_videos_requested.connect(self._apply_sub_masks_to_all_videos)
        panel.center_vietsub_requested.connect(self._center_vietsub_on_mask)

        canvas.mask_selected.connect(panel.select_region)
        canvas.mask_changed.connect(lambda _rid: (panel._sync_ui_from_selected(), tracks.load_sub_mask_regions(panel.regions())))
        canvas.mask_drawn.connect(lambda x, y, w, h: (panel.add_region(x, y, w, h), panel.btn_draw.setChecked(False)))
        canvas.mask_delete_requested.connect(panel.delete_region)
        canvas.mask_duplicate_requested.connect(panel.duplicate_region)
        canvas.mask_undo_requested.connect(panel.undo)
        canvas.mask_quick_action.connect(panel.handle_quick_action)
        canvas.frame_sampled.connect(panel.set_sample_frame)

    def _close_sub_mask_panel(self) -> None:
        self.set_active_panel(None)

    def _open_right_panel_at_340(self) -> None:
        total_w = max(760, self.stage_splitter.width())
        saved_pw = int(self.config.get("editor_right_panel_w", 0)) if self.config is not None else 0
        default_pw = 350 if self._active_panel == "coverSub" else 340
        panel_w = max(300, min(450, saved_pw)) if 300 <= saved_pw <= 450 else default_pw
        target_left = max(380, total_w - panel_w)
        cur = self.stage_splitter.sizes()
        if len(cur) == 2 and cur[1] >= 300 and abs(cur[1] - panel_w) <= 2:
            return
        self.stage_splitter.setSizes([target_left, panel_w])

    def _toggle_sub_mask_panel(self) -> None:
        self.toggle_panel("coverSub")

    def _apply_sub_mask_studio(self) -> None:
        cur = self.video_queue_panel.active_item()
        if cur:
            self._capture_item_config(cur.item_id, mark_saved=True)
        self.lbl_video_status.setText(f"Đã áp dụng {len(self.sub_mask_panel.regions())} vùng Che Sub")

    def _trigger_auto_detect_subtitles(self, scan_mode: str, roi_min: float, roi_max: float) -> None:
        vid = self._active_queue_video()
        if not vid or not vid.is_file():
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video trong Hàng đợi trước khi quét phụ đề AI.")
            return
        if not self.on_detect_subtitles:
            return

        def _on_detected(regions: list[SubMaskRegion], msg: str) -> None:
            if regions:
                self.sub_mask_panel.set_regions(regions)
            self.sub_mask_panel.lbl_ocr_status.setText(msg)

        self.on_detect_subtitles(vid, scan_mode, roi_min, roi_max, _on_detected)

    def _trigger_preview_3s_sub_mask(self) -> None:
        vid = self._active_queue_video()
        if not vid or not vid.is_file():
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video trước khi xem thử 3–5 giây.")
            return
        if self.on_preview_sub_mask:
            at_sec = max(0.0, self.video_player.current_position_ms() / 1000.0)
            self.on_preview_sub_mask(vid, self.sub_mask_panel.regions(), self.text_studio_panel.layers(), at_sec, self.build_render_options())

    def _apply_sub_masks_to_all_videos(self) -> None:
        regs_data = [r.to_dict() for r in self.sub_mask_panel.all_regions()]
        count = 0
        for it in self.video_queue_panel.items():
            it.config.sub_masks = [dict(d) for d in regs_data]
            it.config.fx_chesub = bool(regs_data)
            it.config_saved = True
            count += 1
        self.video_queue_panel.save_now()
        self.video_queue_panel._rebuild_cards()
        QMessageBox.information(self, "Áp dụng Che Sub hàng loạt", f"Đã áp dụng {len(regs_data)} vùng Che Sub cho toàn bộ {count} video trong Hàng đợi.")

    def _center_vietsub_on_mask(self, region: SubMaskRegion) -> None:
        cx = region.x + region.w * 0.5
        cy = region.y + region.h * 0.5
        layers = self.text_studio_panel.layers()
        if not layers:
            ly = self.text_studio_panel.add_layer(region.vietsub_text or "Phụ đề tiếng Việt căn giữa vùng che", name="Phụ đề Việt")
            layers = [ly]
        for ly in layers:
            ly.pos_x = round(cx, 4)
            ly.pos_y = round(cy, 4)
            ly.box_w = round(max(0.2, region.w * 0.96), 4)
        self.text_studio_panel.layers_changed.emit()

    def sub_mask_regions(self) -> list[SubMaskRegion]:
        return self.sub_mask_panel.regions()

    def color_grade_stack(self) -> ColorGradeStack:
        return self.color_filter_panel.stack()

    def _wire_color_filter_studio(self) -> None:
        """Đồng bộ 2 chiều giữa ColorFilterPanel, VideoPreviewCanvas, Track FX và Hàng đợi."""
        canvas = self.video_player.video_canvas
        tracks = self.video_player.tracks_widget
        panel = self.color_filter_panel

        def _sync_color() -> None:
            st = panel.stack()
            canvas.set_color_stack(st)
            tracks.load_fx_clips(st.effects)

        panel.stack_changed.connect(_sync_color)
        panel.close_requested.connect(self._close_color_filter_panel)
        panel.apply_clicked.connect(self._apply_color_filter)
        panel.preview_3s_requested.connect(self._trigger_preview_3s_sub_mask)
        panel.eyedropper_requested.connect(lambda: canvas.set_eyedropper_mode(True))
        canvas.frame_sampled.connect(panel.set_sample_frame)
        canvas.color_picked.connect(panel.select_hsl_from_hex)

    def _close_color_filter_panel(self) -> None:
        self.set_active_panel(None)

    def _toggle_color_filter_panel(self) -> None:
        self.toggle_panel("filter")

    def _apply_color_filter(self, scope: str) -> None:
        st_dict = self.color_filter_panel.stack().to_dict()
        if scope == "all_queue":
            count = 0
            for it in self.video_queue_panel.items():
                it.config.color_grade = dict(st_dict)
                it.config.fx_filter = True
                it.config_saved = True
                count += 1
            self.video_queue_panel.save_now()
            self.video_queue_panel._rebuild_cards()
            QMessageBox.information(self, "Áp dụng Bộ lọc hàng loạt", f"Đã áp dụng cấu hình Bộ lọc cho toàn bộ {count} video trong Hàng đợi.")
        else:
            cur = self.video_queue_panel.active_item()
            if cur:
                self._capture_item_config(cur.item_id, mark_saved=True)
            self.lbl_video_status.setText(f"Đã áp dụng Bộ lọc: {self.color_filter_panel.stack().preset_name or 'Tùy chỉnh'}")

    def _apply_text_studio(self) -> None:
        if self.on_save_text_layers:
            self.on_save_text_layers(self.text_studio_panel.layers())
        cur = self.video_queue_panel.active_item()
        if cur:
            self._capture_item_config(cur.item_id, mark_saved=True)
        self.lbl_video_status.setText(f"Đã lưu {len(self.text_studio_panel.layers())} lớp văn bản Text Studio")

    def _convert_project_subtitles_to_text(self) -> None:
        if not self.on_get_project_subtitles:
            return
        segs = self.on_get_project_subtitles()
        if not segs:
            QMessageBox.information(self, "Chưa có phụ đề", "Dự án hiện tại chưa có dòng phụ đề nào để chuyển đổi.")
            return
        new_layers = list(self.text_studio_panel.layers())
        base_z = len(new_layers)
        for idx, seg in enumerate(segs):
            txt = (getattr(seg, "translated_text", "") or getattr(seg, "source_text", "")).strip()
            if not txt:
                continue
            new_layers.append(
                TextLayer(
                    name=f"Phụ đề #{idx + 1}",
                    text=txt,
                    start_ms=int(getattr(seg, "start_ms", 0)),
                    end_ms=max(int(getattr(seg, "start_ms", 0)) + 400, int(getattr(seg, "end_ms", 2000))),
                    track_id="T1",
                    z_index=base_z + idx + 1,
                    pos_x=0.5,
                    pos_y=0.86,
                    font_size=46.0,
                )
            )
        self.text_studio_panel.set_layers(new_layers)

    def text_layers(self) -> list[TextLayer]:
        return self.text_studio_panel.layers()

    def set_text_layers(self, layers: list[TextLayer]) -> None:
        self.text_studio_panel.set_layers(layers)

    def _restore_layout_preferences(self) -> None:
        """Khôi phục kích thước các panel & tỷ lệ 80/20 đã lưu trong cấu hình ứng dụng."""
        video_ratio = 0.80
        left_w = 295
        track_hdr_w = 130
        if self.config is not None:
            try:
                video_ratio = float(self.config.get("editor_video_ratio", 0.80))
                left_w = int(self.config.get("editor_left_panel_w", 295))
                track_hdr_w = int(self.config.get("editor_track_header_w", 130))
            except Exception:
                pass
        self.video_player.set_video_ratio(video_ratio, emit_signal=False)
        self.video_player.tracks_widget.set_header_width(track_hdr_w)
        left_w = max(220, min(460, left_w))
        self.main_h_splitter.setSizes([left_w, 980])

    def _save_layout_preferences(self, *_args: Any) -> None:
        if self.config is None:
            return
        try:
            self.config.set("editor_video_ratio", round(self.video_player.video_ratio(), 4), save=False)
            ms = self.main_h_splitter.sizes()
            if len(ms) == 2 and ms[0] >= 200:
                self.config.set("editor_left_panel_w", int(ms[0]), save=False)
            ss = self.stage_splitter.sizes()
            if len(ss) == 2 and self.text_studio_panel.isVisible() and ss[1] >= 260:
                self.config.set("editor_right_panel_w", int(ss[1]), save=False)
            self.config.set("editor_track_header_w", int(self.video_player.tracks_widget.header_width()), save=True)
        except Exception:
            pass

    def _reset_left_panel_width(self) -> None:
        sizes = self.main_h_splitter.sizes()
        total = max(600, sum(sizes) if len(sizes) == 2 else 1255)
        self.main_h_splitter.setSizes([275, max(320, total - 275)])
        self._save_layout_preferences()

    def _reset_text_panel_width(self) -> None:
        if not self.text_studio_panel.isVisible():
            return
        sizes = self.stage_splitter.sizes()
        total = max(700, sum(sizes) if len(sizes) == 2 else 1000)
        pw = max(320, min(440, int(total * 0.34)))
        self.stage_splitter.setSizes([max(360, total - pw), pw])
        self._save_layout_preferences()

    def _on_stage_corner_resized(self, dx: int, _dy: int) -> None:
        """Kéo góc ↘ để chỉnh đồng thời chiều rộng panel (ngang) cùng với chiều cao Video/Timeline (dọc)."""
        if self.text_studio_panel.isVisible():
            sizes = self.stage_splitter.sizes()
            if len(sizes) == 2:
                total = sum(sizes)
                new_left = max(360, min(total - 290, sizes[0] + dx))
                self.stage_splitter.setSizes([new_left, max(290, total - new_left)])
        else:
            sizes = self.main_h_splitter.sizes()
            if len(sizes) == 2:
                total = sum(sizes)
                new_left = max(220, min(460, sizes[0] - dx))
                self.main_h_splitter.setSizes([new_left, max(360, total - new_left)])
        self._save_layout_preferences()

    def _edit_overlay_text(self) -> None:
        """Mở / ẩn bảng TEXT Compact UI tích hợp trực tiếp vào nút TEXT."""
        self.toggle_panel("text")

    def _edit_watermark_text(self) -> None:
        if not self.btn_fx_watermark.isChecked():
            self._watermark_text = ""
            return
        txt, ok = QInputDialog.getText(self, "Watermark kênh", "Nhập tên kênh / watermark:", text=self._watermark_text or "Demo98 VietSub")
        if ok and txt.strip():
            self._watermark_text = txt.strip()
        else:
            self.btn_fx_watermark.setChecked(False)

    def _on_apply_settings(self) -> None:
        self._update_cfg_summary()
        cur = self.video_queue_panel.active_item()
        if cur:
            self._capture_item_config(cur.item_id, mark_saved=True)
        QMessageBox.information(
            self,
            "Đã áp dụng cấu hình xuất",
            f"Tỷ lệ: {self.ratio_combo.currentText()} · {self.res_combo.currentText()} · {self.fps_combo.currentText()}\n"
            f"Tốc độ video: {self.lbl_vid_speed.text()} · Giọng Review: {self.lbl_voice_speed.text()}",
        )

    def _on_review_voice_vol_changed(self, v: int) -> None:
        if v > 0:
            self._voice_last_vol = v
        self.lbl_voice_speed.setText(f"{v}%")
        if self.sp_voice_pct.value() != v:
            self.sp_voice_pct.blockSignals(True)
            self.sp_voice_pct.setValue(v)
            self.sp_voice_pct.blockSignals(False)

    def _on_review_voice_mute_toggled(self, muted: bool) -> None:
        if muted:
            if self.voice_speed_slider.value() > 0:
                self._voice_last_vol = self.voice_speed_slider.value()
            self.voice_speed_slider.setValue(0)
            self.btn_voice_mute.setIcon(make_svg_icon("volume_x", "#EF4444", 15))
        else:
            restore = self._voice_last_vol if self._voice_last_vol > 0 else 120
            self.voice_speed_slider.setValue(restore)
            self.btn_voice_mute.setIcon(make_svg_icon("mic", "#D4D4DC", 15))

    def _on_orig_audio_vol_changed(self, v: int) -> None:
        if v > 0:
            self._orig_last_vol = v
        if self.sp_orig_pct.value() != v:
            self.sp_orig_pct.blockSignals(True)
            self.sp_orig_pct.setValue(v)
            self.sp_orig_pct.blockSignals(False)
        # Cập nhật ngay âm thanh gốc đang phát trên Preview mà không dừng video
        preview_master = self.video_player.vol_slider.value() / 100.0
        self.video_player.audio_output.setVolume(max(0.0, min(1.0, (v / 100.0) * preview_master)))

    def _on_orig_audio_mute_toggled(self, muted: bool) -> None:
        if muted:
            if self.orig_audio_slider.value() > 0:
                self._orig_last_vol = self.orig_audio_slider.value()
            self.orig_audio_slider.setValue(0)
            self.btn_orig_mute.setIcon(make_svg_icon("volume_x", "#EF4444", 15))
        else:
            restore = self._orig_last_vol if self._orig_last_vol > 0 else 20
            self.orig_audio_slider.setValue(restore)
            self.btn_orig_mute.setIcon(make_svg_icon("volume_2", "#D4D4DC", 15))

    def _open_ducking_popup(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Cấu hình Auto Ducking (Tự giảm âm thanh gốc)")
        dlg.resize(340, 200)
        fl = QFormLayout(dlg)
        sp_red = QSpinBox()
        sp_red.setRange(10, 95)
        sp_red.setValue(self._ducking_reduction_pct)
        sp_red.setSuffix("%")
        sp_att = QSpinBox()
        sp_att.setRange(20, 1000)
        sp_att.setValue(self._ducking_attack_ms)
        sp_att.setSuffix(" ms")
        sp_rel = QSpinBox()
        sp_rel.setRange(50, 2000)
        sp_rel.setValue(self._ducking_release_ms)
        sp_rel.setSuffix(" ms")
        fl.addRow("Mức giảm âm thanh gốc:", sp_red)
        fl.addRow("Thời gian Attack:", sp_att)
        fl.addRow("Thời gian Release:", sp_rel)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        fl.addRow(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._ducking_reduction_pct = int(sp_red.value())
            self._ducking_attack_ms = int(sp_att.value())
            self._ducking_release_ms = int(sp_rel.value())

    def build_render_options(self) -> ReviewRenderOptions:
        return ReviewRenderOptions(
            aspect_ratio=str(self.ratio_combo.currentData() or "original"),
            resolution=str(self.res_combo.currentData() or "1080p"),
            fps=int(self.fps_combo.currentData() or 0),
            video_speed=self.vid_speed_slider.value() / 100.0,
            voice_speed_pct=self.voice_speed_slider.value(),
            voice_muted=self.btn_voice_mute.isChecked(),
            orig_audio_pct=self.orig_audio_slider.value(),
            orig_audio_muted=self.btn_orig_mute.isChecked(),
            auto_ducking=self.chk_auto_ducking.isChecked(),
            ducking_reduction_pct=self._ducking_reduction_pct,
            ducking_attack_ms=self._ducking_attack_ms,
            ducking_release_ms=self._ducking_release_ms,
            flip_horizontal=self._flip_h,
            flip_vertical=self._flip_v,
            che_sub_enabled=bool(self.sub_mask_panel.regions()),
            filter_vivid=self.color_filter_panel.stack().enabled and self.color_filter_panel.stack().has_any_active_change(),
            burn_subtitle=self.btn_fx_sub.isChecked(),
            overlay_text=self._overlay_text,
            watermark_text=self._watermark_text,
            chunk_minutes=int(self.chunk_combo.currentData() or 10),
            bgm_path=self._bgm_path,
            bgm_volume=self.bgm_volume,
        )

    # --- Kéo thả video trực tiếp ---
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.video_queue_panel.add_video_paths(paths)

    # --- Cấu hình Review ---
    def _current_pro_config(self) -> ReviewProConfig:
        saved = self.config.get("review_pro_config") if self.config is not None else None
        cfg = ReviewProConfig.from_dict(saved) if isinstance(saved, dict) else ReviewProConfig()
        web_on = bool(self.config.get("web_session_mode_enabled", False)) if self.config is not None else False
        pid = self._cfg_provider_id or cfg.provider_id or "gemini"
        mid = self._cfg_model_id or cfg.model_id or "gemini-3.5-flash-lite"
        if pid == "gemini_web" and not web_on:
            pid = "gemini"
        if not mid or (pid == "gemini" and mid == "gemini-web-active"):
            mid = str(self.config.get("default_translate_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite") if self.config is not None else "gemini-3.5-flash-lite"
        cfg.provider_id = pid
        cfg.model_id = mid
        # Nâng cấp tự động nếu cấu hình cũ đang trỏ sang mock_tts
        if not cfg.voice.provider_id or cfg.voice.provider_id == "mock_tts":
            cfg.voice.provider_id = "local_v1"
            cfg.voice.voice_id = "ngochuyen1-ngoc_huyen"
            cfg.voice.voice_name = "Ngọc Huyền (Local V1)"
        cfg.style_id = self._cfg_style
        cfg.movie_title = self._cfg_movie_title
        cfg.director_notes = self._cfg_notes
        return cfg

    def _open_config_dialog(self) -> None:
        cfg = self._current_pro_config()
        dlg = ReviewConfigProDialog(
            registry=self.registry,
            config=cfg,
            session_manager=getattr(self.window(), "session_manager", None),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_cfg = dlg.result_config()
            self._cfg_provider_id = new_cfg.provider_id
            self._cfg_model_id = new_cfg.model_id
            self._cfg_style = new_cfg.style_id
            self._cfg_minutes = max(1, int(round(new_cfg.target_duration_seconds() / 60.0)))
            self._cfg_movie_title = new_cfg.movie_title
            self._cfg_notes = new_cfg.director_notes
            if self.config is not None:
                self.config.set("review_pro_config", new_cfg.to_dict(), save=True)
            # Đồng bộ tốc độ giọng, FPS, tỷ lệ khung hình & phân đoạn lên màn hình Review
            if hasattr(self, "voice_speed_slider"):
                self.voice_speed_slider.setValue(int(round(new_cfg.voice.speed * 100)))
            if hasattr(self, "fps_combo"):
                idx_f = self.fps_combo.findData(new_cfg.export_fps)
                if idx_f >= 0:
                    self.fps_combo.setCurrentIndex(idx_f)
            if hasattr(self, "aspect_combo"):
                idx_a = self.aspect_combo.findData(new_cfg.aspect_ratio)
                if idx_a >= 0:
                    self.aspect_combo.setCurrentIndex(idx_a)
            if dlg.apply_scope() == "all_queue" and hasattr(self, "video_queue_panel"):
                self.video_queue_panel.apply_config_to_all(self._capture_current_video_config())
            self._update_cfg_summary()

    def _update_cfg_summary(self) -> None:
        style_map = {**dict(REVIEW_STYLES), **{s.id: s.name for s in REVIEW_STYLE_LIBRARY}}
        style_name = style_map.get(self._cfg_style, self._cfg_style)
        self.lbl_cfg_summary.setText(
            f"AI: {self._cfg_provider_id} · {style_name} · ~{self._cfg_minutes}p"
        )

    def set_default_movie_title(self, name: str) -> None:
        if not self._cfg_movie_title:
            self._cfg_movie_title = name

    # --- Nhập SRT nhanh & Nhạc nền bổ sung ---
    def _pick_subtitle_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập tệp phụ đề / kịch bản",
            "",
            "Phụ đề & Kịch bản (*.srt *.ass *.txt)",
        )
        if path and self.on_import_subtitle:
            self.on_import_subtitle(Path(path))

    def _pick_bgm(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp nhạc nền bổ sung",
            "",
            "Âm thanh (*.mp3 *.wav *.m4a *.flac *.ogg)",
        )
        if path:
            self._bgm_path = Path(path)
            self.bgm_name_edit.setText(self._bgm_path.name)

    def _clear_bgm(self) -> None:
        self._bgm_path = None
        self.bgm_name_edit.clear()

    @property
    def bgm_path(self) -> Path | None:
        return self._bgm_path

    @property
    def bgm_volume(self) -> float:
        return self.bgm_slider.value() / 100.0

    # --- Hàng đợi video (đồng bộ 2 chiều độc lập từng video + xử lý hàng loạt) ---
    def _capture_item_config(self, item_id: str, mark_saved: bool = False) -> None:
        it = self.video_queue_panel.store.get(item_id)
        if not it:
            return
        it.config = VideoItemConfig(
            last_position_ms=self.video_player.current_position_ms(),
            video_speed=self.vid_speed_slider.value() / 100.0,
            voice_speed_pct=self.voice_speed_slider.value(),
            voice_muted=self.btn_voice_mute.isChecked(),
            orig_audio_pct=self.orig_audio_slider.value(),
            orig_audio_muted=self.btn_orig_mute.isChecked(),
            auto_ducking=self.chk_auto_ducking.isChecked(),
            ducking_reduction_pct=self._ducking_reduction_pct,
            ducking_attack_ms=self._ducking_attack_ms,
            ducking_release_ms=self._ducking_release_ms,
            bgm_path=str(self._bgm_path) if self._bgm_path else "",
            bgm_volume=self.bgm_volume,
            aspect_ratio=str(self.ratio_combo.currentData() or "original"),
            resolution=str(self.res_combo.currentData() or "1080p"),
            fps=int(self.fps_combo.currentData() or 60),
            chunk_minutes=int(self.chunk_combo.currentData() or 10),
            flip_h=self._flip_h,
            flip_v=self._flip_v,
            fx_filter=self.color_filter_panel.stack().enabled and self.color_filter_panel.stack().has_any_active_change(),
            fx_sub=self.btn_fx_sub.isChecked(),
            fx_chesub=bool(self.sub_mask_panel.regions()),
            fx_overlay=self.btn_fx_overlay.isChecked(),
            watermark_text=self._watermark_text,
            overlay_text=self._overlay_text,
            text_layers=[ly.to_dict() for ly in self.text_studio_panel.layers()],
            sub_masks=[r.to_dict() for r in self.sub_mask_panel.all_regions()],
            color_grade=self.color_filter_panel.stack().to_dict(),
            cfg_provider_id=self._cfg_provider_id,
            cfg_model_id=self._cfg_model_id,
            cfg_style=self._cfg_style,
            cfg_minutes=self._cfg_minutes,
            cfg_notes=self._cfg_notes,
        )
        if mark_saved:
            self.video_queue_panel.mark_item_config_saved(item_id, True)
        else:
            self.video_queue_panel.store.save()

    def _restore_item_config(self, item_id: str) -> None:
        it = self.video_queue_panel.store.get(item_id)
        if not it:
            return
        cfg = it.config
        self.vid_speed_slider.setValue(max(50, min(200, int(round(cfg.video_speed * 100)))))
        self.voice_speed_slider.setValue(max(0, min(200, int(cfg.voice_speed_pct))))
        self.btn_voice_mute.setChecked(bool(cfg.voice_muted))
        self.orig_audio_slider.setValue(max(0, min(200, int(cfg.orig_audio_pct))))
        self.btn_orig_mute.setChecked(bool(cfg.orig_audio_muted))
        self.chk_auto_ducking.setChecked(bool(cfg.auto_ducking))
        self._ducking_reduction_pct = int(cfg.ducking_reduction_pct)
        self._ducking_attack_ms = int(cfg.ducking_attack_ms)
        self._ducking_release_ms = int(cfg.ducking_release_ms)
        self._bgm_path = Path(cfg.bgm_path) if cfg.bgm_path and Path(cfg.bgm_path).is_file() else None
        self.bgm_name_edit.setText(self._bgm_path.name if self._bgm_path else "")
        self.bgm_slider.setValue(max(0, min(100, int(round(cfg.bgm_volume * 100)))))
        for cmb, val in ((self.ratio_combo, cfg.aspect_ratio), (self.res_combo, cfg.resolution), (self.fps_combo, cfg.fps), (self.chunk_combo, cfg.chunk_minutes)):
            idx = cmb.findData(val)
            if idx >= 0:
                cmb.setCurrentIndex(idx)
        self.btn_flip_h.setChecked(cfg.flip_h)
        self.btn_flip_v.setChecked(cfg.flip_v)
        self.btn_fx_sub.setChecked(cfg.fx_sub)
        self.btn_fx_overlay.setChecked(cfg.fx_overlay)
        self._sync_panel_buttons()
        self._watermark_text = cfg.watermark_text
        self._overlay_text = cfg.overlay_text
        self.btn_fx_watermark.setChecked(bool(cfg.watermark_text))
        self._cfg_provider_id = cfg.cfg_provider_id
        self._cfg_model_id = cfg.cfg_model_id
        self._cfg_style = cfg.cfg_style
        self._cfg_minutes = cfg.cfg_minutes
        self._cfg_notes = cfg.cfg_notes
        self._update_cfg_summary()

        layers = [TextLayer.from_dict(d) for d in cfg.text_layers] if cfg.text_layers else []
        self.text_studio_panel.set_layers(layers)
        masks = [SubMaskRegion.from_dict(d) for d in cfg.sub_masks] if cfg.sub_masks else []
        self.sub_mask_panel.set_regions(masks)
        c_stack = ColorGradeStack.from_dict(cfg.color_grade) if cfg.color_grade else ColorGradeStack()
        self.color_filter_panel.set_stack(c_stack)

    def _on_queue_item_switched(self, prev_id: str, new_id: str) -> None:
        if self._suppress_queue_switch:
            self._sync_top_status()
            return
        if prev_id:
            self._capture_item_config(prev_id, mark_saved=False)
        self._sync_top_status()
        if not new_id:
            self.video_player.stop()
            self._switch_stage_tab(0)
            return
        it = self.video_queue_panel.store.get(new_id)
        if not it:
            return
        self._restore_item_config(new_id)
        if it.path_obj.is_file():
            self.video_player.load_video(it.path_obj, auto_play=False)
            if it.config.last_position_ms > 0:
                self.video_player.seek_ms(it.config.last_position_ms)
            self._switch_stage_tab(1)

    def _sync_top_status(self) -> None:
        vid = self._active_queue_video()
        total = len(self.video_queue_panel.items())
        if vid:
            cnt_txt = f"{total} video" if total > 0 else "Phiên lồng tiếng"
            self.lbl_video_status.setText(f"{vid.name} · Sẵn sàng ({cnt_txt})")
        else:
            self.lbl_video_status.setText("Chưa chọn video · Sẵn sàng")

    def _add_videos_to_queue(self) -> None:
        self.video_queue_panel.open_add_videos_dialog()

    def _add_folder_to_queue(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video")
        if not folder:
            return
        files = sorted(
            [p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in _VIDEO_EXTS],
            key=lambda p: natural_sort_key(str(p)),
        )
        if files:
            self.video_queue_panel.add_video_paths(files)

    def _prompt_download_video_url(self) -> None:
        url, ok = QInputDialog.getText(
            self,
            "Tải video từ liên kết",
            "Dán link video lẻ hoặc kênh (yêu cầu yt-dlp trên PATH):",
        )
        if ok and url.strip():
            QMessageBox.information(
                self,
                "Tải video từ liên kết",
                f"Đã ghi nhận liên kết:\n{url.strip()}\n\n"
                "Mẹo: Bạn có thể tải tệp video bằng yt-dlp rồi kéo-thả trực tiếp vào khung Review Phim AI.",
            )

    def _clear_queue(self) -> None:
        self.video_queue_panel.confirm_and_clear()

    def _active_queue_video(self) -> Path | None:
        qvid = self.video_queue_panel.active_video_path()
        if qvid is not None and qvid.is_file():
            return qvid
        if self._dub_session is not None and self._dub_session.video_path and Path(self._dub_session.video_path).is_file():
            return Path(self._dub_session.video_path)
        pvid = getattr(self.video_player, "_video_path", None)
        if pvid is not None and Path(pvid).is_file():
            return Path(pvid)
        return None

    def save_queue_state(self) -> None:
        cur = self.video_queue_panel.active_item()
        if cur:
            self._capture_item_config(cur.item_id, mark_saved=cur.config_saved)
        self.video_queue_panel.save_now()

    # --- Xử lý hàng loạt theo thứ tự hàng đợi ---
    def _start_batch_queue(self, only_item_id: str | None = None) -> None:
        cur = self.video_queue_panel.active_item()
        if cur:
            self._capture_item_config(cur.item_id, mark_saved=cur.config_saved)
        items = [it for it in self.video_queue_panel.items() if (only_item_id is None or it.item_id == only_item_id)]
        if not items:
            QMessageBox.information(self, "Hàng đợi trống", "Vui lòng thêm ít nhất 1 video vào Hàng đợi trước khi chạy lô.")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu các video xuất hàng loạt")
        if not out_dir:
            return
        self._batch_out_dir = Path(out_dir)
        self._batch_pending: list[str] = [it.item_id for it in items]
        self._batch_paused = False
        self._batch_cancelled = False
        for iid in self._batch_pending:
            self.video_queue_panel.update_item_status(iid, "waiting", 0, "")
        self.video_queue_panel.set_batch_running(True)
        self._run_next_batch_item()

    def _on_batch_pause_toggled(self, paused: bool) -> None:
        self._batch_paused = paused
        if not paused and getattr(self, "_batch_pending", None):
            self._run_next_batch_item()

    def _on_batch_cancel(self) -> None:
        self._batch_cancelled = True
        for iid in getattr(self, "_batch_pending", []):
            self.video_queue_panel.update_item_status(iid, "paused", 0, "")
        self._batch_pending = []
        self.video_queue_panel.set_batch_running(False)

    def _run_next_batch_item(self) -> None:
        if getattr(self, "_batch_cancelled", False) or getattr(self, "_batch_paused", False):
            return
        pending = getattr(self, "_batch_pending", [])
        if not pending:
            self.video_queue_panel.set_batch_running(False)
            return
        iid = pending.pop(0)
        it = self.video_queue_panel.store.get(iid)
        if not it or not it.path_obj.is_file():
            self.video_queue_panel.update_item_status(iid, "error", 0, "Không tìm thấy tệp video")
            self._run_next_batch_item()
            return
        self.video_queue_panel.select_item(iid)
        self.video_queue_panel.update_item_status(iid, "processing", 10, "")
        out_mp4 = self._batch_out_dir / f"{it.path_obj.stem}_hvsub.mp4"
        layers = [TextLayer.from_dict(d) for d in it.config.text_layers] if it.config.text_layers else []
        opts = self.build_render_options()
        if self.on_export_text_video:
            try:
                self.on_export_text_video(it.path_obj, layers, out_mp4, opts)
                self.video_queue_panel.update_item_status(iid, "done", 100, "")
            except Exception as exc:
                self.video_queue_panel.update_item_status(iid, "error", 0, str(exc))
        else:
            self.video_queue_panel.update_item_status(iid, "done", 100, "")
        if pending and not self._batch_paused and not self._batch_cancelled:
            self._run_next_batch_item()
        elif not pending:
            self.video_queue_panel.set_batch_running(False)

    def _trigger_thumbnail(self) -> None:
        vid = self._active_queue_video()
        if not vid:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn hoặc kéo-thả video trước khi chụp Thumbnail.")
            return
        out_jpg, _ = QFileDialog.getSaveFileName(self, "Lưu ảnh Thumbnail", f"{vid.stem}_thumb.jpg", "Ảnh JPG (*.jpg)")
        if out_jpg and self.on_extract_thumbnail:
            at_sec = max(0.0, self.video_player.current_position_ms() / 1000.0)
            self.on_extract_thumbnail(vid, Path(out_jpg), at_sec)

    # --- Kịch bản ---
    def set_script(self, script: ReviewScript) -> None:
        self._script = script
        self._suppress_edit = True
        self.title_out.setText(script.title)
        self.hook_out.setText(script.hook)
        self.table.setRowCount(0)
        for sc in script.scenes:
            r = self.table.rowCount()
            self.table.insertRow(r)
            it_idx = QTableWidgetItem(str(sc.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_time = QTableWidgetItem(f"{ms_to_srt_time(sc.start_ms)} → {ms_to_srt_time(sc.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_beat = QTableWidgetItem(sc.beat_title)
            it_nar = QTableWidgetItem(sc.narration)
            self.table.setItem(r, 0, it_idx)
            self.table.setItem(r, 1, it_time)
            self.table.setItem(r, 2, it_beat)
            self.table.setItem(r, 3, it_nar)
        self._suppress_edit = False
        self.video_player.tracks_widget.load_subtitle_clips(
            [(sc.start_ms, sc.end_ms, sc.beat_title or sc.narration) for sc in script.scenes]
        )
        self._switch_stage_tab(2)

    def _sync_script_from_ui(self) -> ReviewScript | None:
        if self._script is None:
            return None
        self._script.title = self.title_out.text().strip()
        self._script.hook = self.hook_out.text().strip()
        return self._script

    def _on_scene_edited(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit or self._script is None:
            return
        row = item.row()
        if 0 <= row < len(self._script.scenes):
            sc: ReviewScene = self._script.scenes[row]
            if item.column() == 2:
                sc.beat_title = item.text().strip()
            elif item.column() == 3:
                sc.narration = item.text().strip()

    def _trigger_generate(self) -> None:
        self.on_generate_review(
            self._cfg_provider_id,
            self._cfg_model_id,
            self._cfg_style,
            self._cfg_minutes,
            self._cfg_movie_title,
            self._cfg_notes,
        )

    def _trigger_send_to_tts(self) -> None:
        script = self._sync_script_from_ui()
        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng bấm '✨ Bắt đầu Review' trước.")
            return
        self.on_send_to_tts(script)

    def _trigger_export_script(self) -> None:
        script = self._sync_script_from_ui()
        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng tạo kịch bản Review trước.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu kịch bản Review Phim",
            "review_phim.txt",
            "Kịch bản TXT (*.txt);;Phụ đề SRT (*.srt)",
        )
        if path:
            self.on_export_script(script, Path(path))

    def _trigger_render_video(self) -> None:
        vid = self._active_queue_video()
        if vid is None:
            self._add_videos_to_queue()
            vid = self._active_queue_video()
        if vid is None:
            return

        layers = self.text_studio_panel.layers()
        masks = self.sub_mask_panel.regions()
        c_stack = self.color_filter_panel.stack()
        has_color = c_stack.enabled and c_stack.has_any_active_change()
        script = self._sync_script_from_ui()

        # Nếu có lớp Text Studio, Che Sub hoặc Bộ lọc màu (kể cả chưa tạo kịch bản Review), xuất trực tiếp!
        if (layers or masks or has_color) and self.on_export_text_video and (not script or not script.scenes):
            out_path, _ = QFileDialog.getSaveFileName(
                self,
                "Xuất Video kèm Bộ lọc, Che Sub & Text Studio",
                f"{vid.stem}_graded.mp4",
                "Video MP4 (*.mp4)",
            )
            if out_path:
                self.on_export_text_video(vid, layers, Path(out_path), self.build_render_options())
            return

        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng tạo kịch bản Review, thêm Text Studio, Che Sub hoặc Bộ lọc trước khi xuất.")
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Video Review hoàn chỉnh",
            f"{vid.stem}_review.mp4",
            "Video MP4 (*.mp4)",
        )
        if out_path:
            if (layers or masks or has_color) and self.on_export_text_video:
                self.on_export_text_video(vid, layers, Path(out_path), self.build_render_options())
            else:
                self.on_render_video(vid, script, Path(out_path), self.build_render_options())
