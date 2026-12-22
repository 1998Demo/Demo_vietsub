from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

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
from core.models import CharacterVoiceConfig, Segment
from core.subtitle_io import ms_to_srt_time
from providers.registry import ProviderRegistry
from ui.icons import make_3d_icon, make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.compact_ui import CompactSliderRow, make_compact_scroll
from ui.widgets.resizable_panels import ProSplitter
from ui.widgets.video_player import VideoTimelinePlayer


class TTSView(QWidget):
    """Module LỒNG TIẾNG AI (AI Dubbing Studio) đồng bộ hoàn toàn với Theme Đen Đỏ & Đen Cam."""

    import_srt_requested = Signal(object)  # Path
    sync_from_translate_requested = Signal()
    dub_selected_requested = Signal(list, object)  # (row_indices, DubAudioParams)
    dub_all_requested = Signal(object)  # DubAudioParams
    dub_failed_requested = Signal(object)  # DubAudioParams
    separate_vocals_requested = Signal(object)  # Path(video)
    export_dub_requested = Signal(object, object, object, object)  # (video_path, DubMixConfig, DubExportOptions, Path)
    voice_map_updated = Signal(dict)  # dict[str, CharacterVoiceConfig]
    segment_text_edited = Signal(int, str)  # (row, new_text)
    clone_voice_save_requested = Signal(str, object, float, float, bool, bool)  # (name, src, s, e, denoise, consent)

    def __init__(
        self,
        on_open_voice_by_id: Callable[[], None],
        on_preview_row: Callable[[int], None],
        on_synthesize_all: Callable[[], None],
        on_speaker_edited: Callable[[int, str], None],
        registry: ProviderRegistry | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_open_voice_by_id = on_open_voice_by_id
        self.on_preview_row = on_preview_row
        self.on_synthesize_all = on_synthesize_all
        self.on_speaker_edited = on_speaker_edited
        self.registry = registry
        self.voice_lib = VoiceLibraryManager(registry) if registry is not None else None

        self._segments: list[Segment] = []
        self._voice_map: dict[str, CharacterVoiceConfig] = {}
        self._all_voices: list[DubVoiceProfile] = []
        self._video_path: Path | None = None
        self._last_merged_path: Path | None = None
        self._suppress_edit = False
        self._dub_params = DubAudioParams()
        self._mix_cfg = DubMixConfig()
        self._casting_mode = "multi"  # single | multi

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # ===== A. THANH CÔNG CỤ PHÍA TRÊN =====
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        lbl_title = QLabel("<b style='font-size:16px;'>Lồng tiếng AI</b>")
        top_bar.addWidget(lbl_title)
        top_bar.addSpacing(6)

        def _tbtn(text: str, icon: str, tip: str, slot, primary: bool = False) -> QPushButton:
            b = QPushButton(f" {text}")
            b.setIcon(make_svg_icon(icon, "#151515" if (primary and not get_theme_manager().tokens().text_on_accent == "#FFFFFF") else "#E4E4E7", 15))
            b.setToolTip(tip)
            if primary:
                b.setProperty("primary", True)
            b.clicked.connect(slot)
            return b

        self.btn_imp_video = _tbtn("Nhập video", "review", "Nạp video gốc để xem Preview, tách nhạc nền và xuất video lồng tiếng", self._pick_video)
        self.btn_imp_srt = _tbtn("Nhập SRT", "import", "Nhập phụ đề SRT, ASS, VTT, TXT", self._pick_srt)
        self.btn_sync_tr = _tbtn("Lấy bản dịch", "translate", "Đồng bộ trực tiếp toàn bộ bản dịch từ module Dịch thuật", self.sync_from_translate_requested.emit)
        self.btn_cast_ai = _tbtn("Phân vai AI", "voice_clone", "Tự động phân vai nhân vật NV1, NV2, NV3... & gán giọng phù hợp", self._auto_cast_characters)
        self.btn_voice_cfg = _tbtn("Tạo giọng", "tts", "Tạo giọng cho các dòng đang chọn (hoặc mở cấu hình giọng theo ID)", self._trigger_dub_selected)
        self.btn_synth_all = _tbtn("Lồng tiếng toàn bộ", "dubbing", "Tạo giọng hàng loạt thông minh & ghép file lồng tiếng", self._trigger_dub_all, primary=True)
        self.btn_export = _tbtn("Xuất video", "export", "Xuất Video MP4/MKV, WAV/MP3/AAC, từng câu hoặc SRT", self._open_export_dialog)

        self.btn_toggle_right = QPushButton("⚙ Cấu hình")
        self.btn_toggle_right.setCheckable(True)
        self.btn_toggle_right.setChecked(True)
        self.btn_toggle_right.setToolTip("Thu gọn / Mở rộng bảng cấu hình giọng đọc bên phải")
        self.btn_toggle_right.toggled.connect(lambda on: self.right_panel.setVisible(on))

        for b in (
            self.btn_imp_video,
            self.btn_imp_srt,
            self.btn_sync_tr,
            self.btn_cast_ai,
            self.btn_voice_cfg,
            self.btn_synth_all,
            self.btn_export,
        ):
            top_bar.addWidget(b)
        top_bar.addStretch()
        top_bar.addWidget(self.btn_toggle_right)
        root.addLayout(top_bar)

        # Dòng thông tin trạng thái & xuất file
        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        self.lbl_export_info = QLabel("Chưa xuất file lồng tiếng · Sẵn sàng đồng bộ từ Dịch thuật.")
        self.lbl_export_info.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        info_row.addWidget(self.lbl_export_info, 1)

        btn_retry_err = QPushButton("↻ Tạo lại dòng lỗi")
        btn_retry_err.setFixedHeight(26)
        btn_retry_err.clicked.connect(lambda: self.dub_failed_requested.emit(self.current_audio_params()))
        self.btn_open_export = QPushButton(" Mở thư mục xuất")
        self.btn_open_export.setIcon(make_svg_icon("folder", "#D4D4D8", 14))
        self.btn_open_export.setFixedHeight(26)
        self.btn_open_export.clicked.connect(self._open_export_folder)
        info_row.addWidget(btn_retry_err)
        info_row.addWidget(self.btn_open_export)
        root.addLayout(info_row)

        # ===== B. KHU VỰC TRUNG TÂM CÓ THỂ KÉO CHỈNH KÍCH THƯỚC (Video+Timeline | Bảng lời thoại | Bảng cấu hình giọng) =====
        self.main_splitter = ProSplitter(Qt.Orientation.Horizontal)

        # Cột trái: Video Preview + Timeline nhiều track (V1/A1/A2/A3/S1)
        left_wrap = QWidget()
        lw = QVBoxLayout(left_wrap)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.setSpacing(4)
        self.video_player = VideoTimelinePlayer()
        lw.addWidget(self.video_player, 1)
        self.main_splitter.addWidget(left_wrap)

        # Cột giữa: Bảng lời thoại 11 cột chuyên nghiệp
        center_wrap = QWidget()
        cw = QVBoxLayout(center_wrap)
        cw.setContentsMargins(0, 0, 0, 0)
        cw.setSpacing(4)

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            ["☑", "STT", "Thời gian", "Nhân vật", "Nội dung lời thoại", "Giọng đọc", "Tốc độ", "Thời lượng", "Trạng thái", "Nghe", "Tạo lại"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 30)
        self.table.setColumnWidth(1, 38)
        self.table.setColumnWidth(2, 130)
        self.table.setColumnWidth(3, 72)
        self.table.setColumnWidth(4, 240)
        self.table.setColumnWidth(5, 130)
        self.table.setColumnWidth(6, 54)
        self.table.setColumnWidth(7, 70)
        self.table.setColumnWidth(8, 95)
        self.table.setColumnWidth(9, 44)
        self.table.setColumnWidth(10, 52)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.currentCellChanged.connect(self._on_table_row_selected)
        cw.addWidget(self.table, 1)
        self.main_splitter.addWidget(center_wrap)

        # ===== C. BẢNG CẤU HÌNH GIỌNG ĐỌC COMPACT UI BÊN PHẢI (4 TAB: Giọng & Phân vai | Thông số | Clone | Phối âm) =====
        self.right_panel = QFrame()
        self.right_panel.setObjectName("CompactPanelRoot")
        self.right_panel.setMinimumWidth(310)
        self.right_panel.setMaximumWidth(450)
        rp_lay = QVBoxLayout(self.right_panel)
        rp_lay.setContentsMargins(6, 4, 6, 4)
        rp_lay.setSpacing(6)

        self.right_tabs = QTabWidget()
        self.right_tabs.addTab(self._build_voices_and_casting_tab(), "Giọng & Vai")
        self.right_tabs.addTab(self._build_params_tab(), "Thông số")
        self.right_tabs.addTab(self._build_clone_tab(), "Clone")
        self.right_tabs.addTab(self._build_mixer_tab(), "Phối âm")
        rp_lay.addWidget(self.right_tabs, 1)

        self.main_splitter.addWidget(self.right_panel)
        self.main_splitter.setStretchFactor(0, 4)
        self.main_splitter.setStretchFactor(1, 5)
        self.main_splitter.setStretchFactor(2, 3)
        self.main_splitter.setSizes([420, 580, 340])
        root.addWidget(self.main_splitter, 1)

        self._refresh_voice_library()

    # ------------------------------------------------------------------
    # Tab 1: Kho giọng đọc (Offline/Online + 14 danh mục + Tìm kiếm) & Phân vai
    # ------------------------------------------------------------------
    def _build_voices_and_casting_tab(self) -> QWidget:
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(7)

        # Chế độ phân vai: 1 giọng vs Nhiều nhân vật
        mode_row = QHBoxLayout()
        self.cmb_cast_mode = QComboBox()
        self.cmb_cast_mode.addItem("Lồng tiếng nhiều nhân vật", "multi")
        self.cmb_cast_mode.addItem("Lồng tiếng một giọng (Thuyết minh / Review)", "single")
        self.cmb_cast_mode.currentIndexChanged.connect(lambda: setattr(self, "_casting_mode", str(self.cmb_cast_mode.currentData())))
        btn_cfg_id = QPushButton("Cấu hình ID...")
        btn_cfg_id.clicked.connect(self.on_open_voice_by_id)
        mode_row.addWidget(self.cmb_cast_mode, 1)
        mode_row.addWidget(btn_cfg_id)
        lay.addLayout(mode_row)

        # Preset phân vai giữa các tập phim
        pre_row = QHBoxLayout()
        self.cmb_cast_preset = QComboBox()
        self.cmb_cast_preset.setPlaceholderText("Preset phân vai...")
        btn_load_pre = QPushButton("Áp dụng")
        btn_load_pre.clicked.connect(self._apply_casting_preset)
        btn_save_pre = QPushButton("Lưu Preset")
        btn_save_pre.clicked.connect(self._save_casting_preset)
        pre_row.addWidget(self.cmb_cast_preset, 1)
        pre_row.addWidget(btn_load_pre)
        pre_row.addWidget(btn_save_pre)
        lay.addLayout(pre_row)

        # Bộ lọc nhóm Offline / Online & Danh mục giọng
        filt_r1 = QHBoxLayout()
        self.cmb_engine_group = QComboBox()
        self.cmb_engine_group.addItems(["Tất cả nguồn", "Giọng đọc Offline", "Giọng đọc Online"])
        self.cmb_engine_group.currentIndexChanged.connect(self._filter_voice_list)
        self.cmb_voice_cat = QComboBox()
        self.cmb_voice_cat.addItems(VOICE_CATEGORIES)
        self.cmb_voice_cat.currentIndexChanged.connect(self._filter_voice_list)
        filt_r1.addWidget(self.cmb_engine_group, 1)
        filt_r1.addWidget(self.cmb_voice_cat, 1)
        lay.addLayout(filt_r1)

        self.edt_voice_search = QLineEdit()
        self.edt_voice_search.setPlaceholderText("Tìm kiếm tên giọng, vùng miền, engine...")
        self.edt_voice_search.textChanged.connect(self._filter_voice_list)
        lay.addWidget(self.edt_voice_search)

        self.voice_list = QListWidget()
        self.voice_list.setMinimumHeight(230)
        lay.addWidget(self.voice_list, 1)

        act_row = QHBoxLayout()
        btn_assign = QPushButton("✓ Gán cho nhân vật đang chọn")
        btn_assign.setProperty("primary", True)
        btn_assign.clicked.connect(self._assign_selected_voice)
        btn_fav = QPushButton("★ Yêu thích")
        btn_fav.clicked.connect(self._toggle_selected_voice_fav)
        act_row.addWidget(btn_assign, 1)
        act_row.addWidget(btn_fav)
        lay.addLayout(act_row)

        # Trạng thái thực tế các Engine + Diarization
        ok_dia, dia_msg = get_diarization_model_status()
        self.lbl_engine_stat = QLabel(f"Phân vai AI: {dia_msg}")
        self.lbl_engine_stat.setWordWrap(True)
        self.lbl_engine_stat.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(self.lbl_engine_stat)
        return make_compact_scroll(inner)

    # ------------------------------------------------------------------
    # Tab 2: Thông số giọng đọc & Smart Audio Sync (3 chế độ)
    # ------------------------------------------------------------------
    def _build_params_tab(self) -> QWidget:
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(7)

        # 3 chế độ Smart Audio Sync
        lay.addWidget(QLabel("<b>Đồng bộ thời gian (Smart Audio Sync):</b>"))
        self.cmb_sync_mode = QComboBox()
        for code, lbl in SYNC_MODES:
            self.cmb_sync_mode.addItem(lbl, code)
        self.cmb_sync_mode.setCurrentIndex(1)  # Tự động khớp lời
        lay.addWidget(self.cmb_sync_mode)

        # Cảm xúc
        em_row = QHBoxLayout()
        em_row.addWidget(QLabel("Cảm xúc:"))
        self.cmb_emotion = QComboBox()
        for code, lbl in DUB_EMOTIONS:
            self.cmb_emotion.addItem(lbl, code)
        em_row.addWidget(self.cmb_emotion, 1)
        lay.addLayout(em_row)

        self.sl_speed = CompactSliderRow("Tốc độ", 0.5, 2.0, 1.0, 0.05, 2, "x")
        self.sl_vol = CompactSliderRow("Âm lượng", 0, 200, 110, 5, 0, "%")
        self.sl_pitch = CompactSliderRow("Cao độ", -12, 12, 0, 0.5, 1, "st", show_plus=True)
        self.sl_pause_s = CompactSliderRow("Nghỉ câu", 0, 1500, 200, 20, 0, "ms")
        self.sl_pause_c = CompactSliderRow("Nghỉ phẩy", 0, 800, 120, 20, 0, "ms")
        self.sl_pause_p = CompactSliderRow("Nghỉ chấm", 0, 1000, 260, 20, 0, "ms")
        self.sl_fade_in = CompactSliderRow("Fade In", 0, 500, 20, 10, 0, "ms")
        self.sl_fade_out = CompactSliderRow("Fade Out", 0, 500, 30, 10, 0, "ms")

        for sl in (self.sl_speed, self.sl_vol, self.sl_pitch, self.sl_pause_s, self.sl_pause_c, self.sl_pause_p, self.sl_fade_in, self.sl_fade_out):
            lay.addWidget(sl)

        btn_reset_p = QPushButton("↺ Đặt lại thông số giọng")
        btn_reset_p.clicked.connect(self._reset_audio_params)
        lay.addWidget(btn_reset_p)
        lay.addStretch()
        return make_compact_scroll(inner)

    # ------------------------------------------------------------------
    # Tab 3: Clone Giọng Nói (WAV/MP3/M4A, cắt đoạn, khử nhiễu, xác nhận chủ giọng)
    # ------------------------------------------------------------------
    def _build_clone_tab(self) -> QWidget:
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        lay.addWidget(QLabel("<b>Tạo giọng cá nhân (Clone Voice)</b>"))
        self.edt_clone_name = QLineEdit()
        self.edt_clone_name.setPlaceholderText("Đặt tên giọng cá nhân (vd: Giọng Nam Reviewer)...")
        lay.addWidget(self.edt_clone_name)

        self._clone_src_path: Path | None = None
        src_row = QHBoxLayout()
        self.lbl_clone_file = QLabel("Chưa chọn mẫu WAV/MP3/M4A")
        self.lbl_clone_file.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        btn_pick_clone = QPushButton("Chọn mẫu giọng...")
        btn_pick_clone.clicked.connect(self._pick_clone_sample)
        src_row.addWidget(self.lbl_clone_file, 1)
        src_row.addWidget(btn_pick_clone)
        lay.addLayout(src_row)

        trim_row = QHBoxLayout()
        self.sp_clone_start = QSpinBox()
        self.sp_clone_start.setRange(0, 600)
        self.sp_clone_start.setPrefix("Từ: ")
        self.sp_clone_start.setSuffix("s")
        self.sp_clone_end = QSpinBox()
        self.sp_clone_end.setRange(0, 600)
        self.sp_clone_end.setPrefix("Đến: ")
        self.sp_clone_end.setSuffix("s")
        trim_row.addWidget(self.sp_clone_start, 1)
        trim_row.addWidget(self.sp_clone_end, 1)
        lay.addLayout(trim_row)

        self.chk_clone_denoise = QCheckBox("Khử nhiễu & chuẩn hóa mẫu giọng (FFmpeg)")
        self.chk_clone_denoise.setChecked(True)
        lay.addWidget(self.chk_clone_denoise)

        self.chk_clone_consent = QCheckBox("Tôi xác nhận đã được chủ giọng nói cho phép sử dụng mẫu giọng này")
        lay.addWidget(self.chk_clone_consent)

        btn_save_clone = QPushButton("✓ Lưu vào Kho Giọng Đọc")
        btn_save_clone.setProperty("primary", True)
        btn_save_clone.clicked.connect(self._save_clone_voice)
        lay.addWidget(btn_save_clone)

        lay.addWidget(QLabel("<b>Giọng cá nhân đã lưu:</b>"))
        self.custom_voice_list = QListWidget()
        self.custom_voice_list.setFixedHeight(110)
        lay.addWidget(self.custom_voice_list)

        btn_del_clone = QPushButton("🗑 Xóa giọng cá nhân đã chọn")
        btn_del_clone.setProperty("danger", True)
        btn_del_clone.clicked.connect(self._delete_custom_voice)
        lay.addWidget(btn_del_clone)
        lay.addStretch()
        return make_compact_scroll(inner)

    # ------------------------------------------------------------------
    # Tab 4: Tách giọng gốc (Demucs/MDX) & Phối âm 5 thanh trượt + Ducking
    # ------------------------------------------------------------------
    def _build_mixer_tab(self) -> QWidget:
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        lay.addWidget(QLabel("<b>Chế độ xử lý âm thanh gốc:</b>"))
        self.cmb_mix_mode = QComboBox()
        for code, lbl in MIX_MODES:
            self.cmb_mix_mode.addItem(lbl, code)
        self.cmb_mix_mode.currentIndexChanged.connect(self._update_mix_controls)
        lay.addWidget(self.cmb_mix_mode)

        sep_stat = get_audio_sep_model_status()
        lbl_sep = QLabel(f"Model tách âm: {sep_stat['htdemucs'][1]} · {sep_stat['mdxnet'][1]}")
        lbl_sep.setWordWrap(True)
        lbl_sep.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(lbl_sep)

        self.btn_run_sep = QPushButton("🎛 Tách giọng gốc & Giữ nhạc nền")
        self.btn_run_sep.clicked.connect(self._trigger_separate_vocals)
        lay.addWidget(self.btn_run_sep)

        self.lbl_sep_result = QLabel("Chưa tách track âm thanh gốc.")
        self.lbl_sep_result.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(self.lbl_sep_result)

        self.sl_mix_ai = CompactSliderRow("Giọng AI", 0, 200, 120, 5, 0, "%")
        self.sl_mix_orig = CompactSliderRow("Giọng gốc", 0, 100, 25, 5, 0, "%")
        self.sl_mix_bgm = CompactSliderRow("Nhạc nền", 0, 150, 85, 5, 0, "%")
        self.sl_mix_sfx = CompactSliderRow("Hiệu ứng", 0, 150, 100, 5, 0, "%")
        self.sl_mix_duck = CompactSliderRow("Ducking", 0, 100, 65, 5, 0, "%")

        for sl in (self.sl_mix_ai, self.sl_mix_orig, self.sl_mix_bgm, self.sl_mix_sfx, self.sl_mix_duck):
            lay.addWidget(sl)

        self._update_mix_controls()
        lay.addStretch()
        return make_compact_scroll(inner)

    # ------------------------------------------------------------------
    # API công khai & Đồng bộ dữ liệu từ Dịch thuật
    # ------------------------------------------------------------------
    def current_audio_params(self) -> DubAudioParams:
        return DubAudioParams(
            speed=float(self.sl_speed.value()),
            volume_pct=int(round(self.sl_vol.value())),
            pitch_semitones=float(self.sl_pitch.value()),
            pause_sentence_ms=int(round(self.sl_pause_s.value())),
            pause_comma_ms=int(round(self.sl_pause_c.value())),
            pause_period_ms=int(round(self.sl_pause_p.value())),
            fade_in_ms=int(round(self.sl_fade_in.value())),
            fade_out_ms=int(round(self.sl_fade_out.value())),
            emotion=str(self.cmb_emotion.currentData() or "natural"),
            sync_mode=str(self.cmb_sync_mode.currentData() or "auto_fit"),
        )

    def current_mix_config(self) -> DubMixConfig:
        self._mix_cfg.mode = str(self.cmb_mix_mode.currentData() or "duck_orig")
        self._mix_cfg.ai_voice_pct = int(round(self.sl_mix_ai.value()))
        self._mix_cfg.orig_voice_pct = int(round(self.sl_mix_orig.value()))
        self._mix_cfg.bgm_pct = int(round(self.sl_mix_bgm.value()))
        self._mix_cfg.sfx_pct = int(round(self.sl_mix_sfx.value()))
        self._mix_cfg.ducking_pct = int(round(self.sl_mix_duck.value()))
        return self._mix_cfg

    def set_separated_tracks(self, vocals_path: Path, bgm_path: Path, note: str) -> None:
        self._mix_cfg.separated_vocals_path = str(vocals_path)
        self._mix_cfg.separated_bgm_path = str(bgm_path)
        self.lbl_sep_result.setText(f"✔ {note}")
        self.lbl_sep_result.setStyleSheet("color: #4ade80; font-size: 11px;")
        self._update_mix_controls()

    def set_data(self, segments: list[Segment], voice_map: dict[str, CharacterVoiceConfig]) -> None:
        self._segments = segments
        self._voice_map = voice_map
        self._suppress_edit = True
        self.table.setRowCount(0)

        for row_idx, seg in enumerate(segments):
            r = self.table.rowCount()
            self.table.insertRow(r)
            vcfg = voice_map.get(seg.speaker_id)
            voice_label = f"{vcfg.provider_id} / {vcfg.voice_id}" if vcfg else "Mặc định"
            text = seg.translated_text or seg.source_text

            # 0. Checkbox
            it_chk = QTableWidgetItem()
            it_chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            it_chk.setCheckState(Qt.CheckState.Checked)

            # 1. STT
            it_idx = QTableWidgetItem(str(seg.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)

            # 2. Thời gian
            it_time = QTableWidgetItem(f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)

            # 3. Nhân vật (có thể sửa trực tiếp)
            it_spk = QTableWidgetItem(seg.speaker_id)

            # 4. Nội dung lời thoại (có thể sửa trực tiếp)
            it_text = QTableWidgetItem(text)

            # 5. Giọng đọc
            it_voice = QTableWidgetItem(voice_label)
            it_voice.setFlags(it_voice.flags() & ~Qt.ItemFlag.ItemIsEditable)

            # 6. Tốc độ
            spd_str = f"{seg.tts_speed_applied:.2f}x" if seg.tts_duration_ms else f"{self.sl_speed.value():.2f}x"
            it_spd = QTableWidgetItem(spd_str)
            it_spd.setFlags(it_spd.flags() & ~Qt.ItemFlag.ItemIsEditable)

            # 7. Thời lượng
            dur_str = f"{seg.tts_duration_ms}ms" if seg.tts_duration_ms else f"{seg.target_duration_ms}ms"
            it_dur = QTableWidgetItem(dur_str)
            it_dur.setFlags(it_dur.flags() & ~Qt.ItemFlag.ItemIsEditable)

            # 8. Trạng thái
            if seg.duration_warning.startswith("LỖI"):
                st_txt = f"🔴 {seg.duration_warning}"
            elif seg.duration_warning:
                st_txt = f"🟠 {seg.duration_warning}"
            elif seg.tts_audio_path and Path(seg.tts_audio_path).is_file():
                st_txt = "🟢 Đã tạo"
            else:
                st_txt = "⚪ Chờ tạo"
            it_stat = QTableWidgetItem(st_txt)
            it_stat.setFlags(it_stat.flags() & ~Qt.ItemFlag.ItemIsEditable)

            self.table.setItem(r, 0, it_chk)
            self.table.setItem(r, 1, it_idx)
            self.table.setItem(r, 2, it_time)
            self.table.setItem(r, 3, it_spk)
            self.table.setItem(r, 4, it_text)
            self.table.setItem(r, 5, it_voice)
            self.table.setItem(r, 6, it_spd)
            self.table.setItem(r, 7, it_dur)
            self.table.setItem(r, 8, it_stat)

            # 9. Nút nghe thử
            btn_play = QPushButton("▶")
            btn_play.setFixedSize(32, 22)
            btn_play.setToolTip("Nghe thử dòng thoại này")
            btn_play.clicked.connect(lambda _=False, i=row_idx: self.on_preview_row(i))
            self.table.setCellWidget(r, 9, btn_play)

            # 10. Nút tạo lại
            btn_regen = QPushButton("↻")
            btn_regen.setFixedSize(36, 22)
            btn_regen.setToolTip("Tạo lại giọng dòng thoại này")
            btn_regen.clicked.connect(lambda _=False, i=row_idx: self.dub_selected_requested.emit([i], self.current_audio_params()))
            self.table.setCellWidget(r, 10, btn_regen)

        self._suppress_edit = False

    def set_merged_output(self, path: Path | None) -> None:
        self._last_merged_path = path
        if path and path.exists():
            self.lbl_export_info.setText(f"✔ Đã xuất file ghép lồng tiếng: <b>{path.name}</b> ({path.parent})")
        else:
            self.lbl_export_info.setText("Chưa xuất file lồng tiếng.")

    # ------------------------------------------------------------------
    # Internal Handlers
    # ------------------------------------------------------------------
    def _pick_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập video lồng tiếng", "", "Video (*.mp4 *.mkv *.mov *.avi *.webm)")
        if path:
            self._video_path = Path(path)
            self.video_player.load_video(self._video_path, auto_play=False)
            self.lbl_export_info.setText(f"Đã nạp video: <b>{self._video_path.name}</b>")

    def _pick_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập tệp phụ đề", "", "Phụ đề (*.srt *.ass *.vtt *.txt)")
        if path:
            self.import_srt_requested.emit(Path(path))

    def _open_export_folder(self) -> None:
        if self._last_merged_path and self._last_merged_path.parent.exists():
            if hasattr(os, "startfile"):
                os.startfile(str(self._last_merged_path.parent))  # type: ignore[attr-defined]

    def _on_table_row_selected(self, row: int, _col: int, _pr: int, _pc: int) -> None:
        if 0 <= row < len(self._segments) and self._video_path is not None:
            self.video_player.seek_ms(self._segments[row].start_ms)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit:
            return
        row = item.row()
        if not (0 <= row < len(self._segments)):
            return
        if item.column() == 3:
            self.on_speaker_edited(row, item.text().strip() or "NV1")
        elif item.column() == 4:
            self._segments[row].translated_text = item.text()
            self.segment_text_edited.emit(row, item.text())

    def _checked_or_selected_rows(self) -> list[int]:
        sel = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if sel:
            return sel
        checked = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.checkState() == Qt.CheckState.Checked:
                checked.append(r)
        return checked

    def _trigger_dub_selected(self) -> None:
        rows = self._checked_or_selected_rows()
        if not rows:
            self.on_open_voice_by_id()
            return
        self.dub_selected_requested.emit(rows, self.current_audio_params())

    def _trigger_dub_all(self) -> None:
        self.dub_all_requested.emit(self.current_audio_params())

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
        grp = self.cmb_engine_group.currentIndex()  # 0=all, 1=offline, 2=online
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
            star = "★ " if v.is_favorite else ""
            tag = "Offline" if v.is_offline else "Online"
            it = QListWidgetItem(f"{star}{v.name} · {v.gender} · {v.region} [{tag} · {v.engine_label}]")
            it.setData(Qt.ItemDataRole.UserRole, v)
            self.voice_list.addItem(it)

    def _assign_selected_voice(self) -> None:
        it = self.voice_list.currentItem()
        if it is None:
            return
        vp: DubVoiceProfile = it.data(Qt.ItemDataRole.UserRole)
        target_speakers: list[str] = []
        if self._casting_mode == "single":
            target_speakers = sorted({s.speaker_id for s in self._segments}) or ["NV1"]
        else:
            row = self.table.currentRow()
            spk = self._segments[row].speaker_id if (0 <= row < len(self._segments)) else "NV1"
            target_speakers = [spk]

        for spk in target_speakers:
            extra = {"clone_reference_path": vp.sample_path} if vp.is_custom and vp.sample_path else {}
            self._voice_map[spk] = CharacterVoiceConfig(
                speaker_id=spk,
                display_name=spk,
                provider_id=vp.provider_id,
                voice_id=vp.voice_id,
                speed=float(self.sl_speed.value()),
                pitch=float(self.sl_pitch.value()),
                extra_options=extra,
            )
        self.voice_map_updated.emit(dict(self._voice_map))
        self.set_data(self._segments, self._voice_map)

    def _toggle_selected_voice_fav(self) -> None:
        if self.voice_lib is None:
            return
        it = self.voice_list.currentItem()
        if it is None:
            return
        vp: DubVoiceProfile = it.data(Qt.ItemDataRole.UserRole)
        self.voice_lib.toggle_favorite(vp.unique_key)
        self._refresh_voice_library()

    def _auto_cast_characters(self) -> None:
        """Tự động phân vai và đề xuất giọng khác nhau cho từng mã nhân vật NV1, NV2, NV3..."""
        speakers = sorted({s.speaker_id for s in self._segments})
        if not speakers or not self._all_voices:
            QMessageBox.information(self, "Phân vai AI", "Chưa có dữ liệu nhân vật hoặc kho giọng khả dụng.")
            return
        for idx, spk in enumerate(speakers):
            vp = self._all_voices[idx % len(self._all_voices)]
            self._voice_map[spk] = CharacterVoiceConfig(
                speaker_id=spk,
                display_name=spk,
                provider_id=vp.provider_id,
                voice_id=vp.voice_id,
                speed=1.0,
                pitch=0.0,
            )
        self.voice_map_updated.emit(dict(self._voice_map))
        self.set_data(self._segments, self._voice_map)
        self.lbl_export_info.setText(f"✔ Đã tự động phân giọng cho {len(speakers)} nhân vật.")

    def _refresh_casting_presets(self) -> None:
        if self.voice_lib is None:
            return
        self.cmb_cast_preset.clear()
        for p in self.voice_lib.list_casting_presets():
            self.cmb_cast_preset.addItem(p.name, p)

    def _save_casting_preset(self) -> None:
        if self.voice_lib is None:
            return
        name, ok = QInputDialog.getText(self, "Lưu Preset phân vai", "Tên Preset (dùng lại cho các tập sau):")
        if not ok or not name.strip():
            return
        data = {
            spk: {"provider_id": c.provider_id, "voice_id": c.voice_id, "speed": c.speed, "pitch": c.pitch}
            for spk, c in self._voice_map.items()
        }
        self.voice_lib.save_casting_preset(CastingPreset(name=name.strip(), mode=self._casting_mode, speaker_voices=data))
        self._refresh_casting_presets()

    def _apply_casting_preset(self) -> None:
        preset = self.cmb_cast_preset.currentData()
        if not isinstance(preset, CastingPreset):
            return
        for spk, d in preset.speaker_voices.items():
            self._voice_map[spk] = CharacterVoiceConfig(
                speaker_id=spk,
                display_name=spk,
                provider_id=str(d.get("provider_id", "edge_tts")),
                voice_id=str(d.get("voice_id", "")),
                speed=float(d.get("speed", 1.0)),
                pitch=float(d.get("pitch", 0.0)),
            )
        self.voice_map_updated.emit(dict(self._voice_map))
        self.set_data(self._segments, self._voice_map)

    def _reset_audio_params(self) -> None:
        for sl, val in ((self.sl_speed, 1.0), (self.sl_vol, 110), (self.sl_pitch, 0.0), (self.sl_pause_s, 200), (self.sl_pause_c, 120), (self.sl_pause_p, 260), (self.sl_fade_in, 20), (self.sl_fade_out, 30)):
            sl.setValue(val, emit_signal=False)
        self.cmb_emotion.setCurrentIndex(0)
        self.cmb_sync_mode.setCurrentIndex(1)

    def _pick_clone_sample(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn mẫu giọng Clone", "", "Âm thanh (*.wav *.mp3 *.m4a *.flac)")
        if path:
            self._clone_src_path = Path(path)
            self.lbl_clone_file.setText(self._clone_src_path.name)

    def _save_clone_voice(self) -> None:
        if self._clone_src_path is None:
            QMessageBox.information(self, "Thiếu mẫu giọng", "Vui lòng chọn tệp âm thanh WAV/MP3/M4A trước.")
            return
        if not self.chk_clone_consent.isChecked():
            QMessageBox.warning(self, "Yêu cầu xác nhận", "Bạn phải xác nhận đã được chủ giọng nói cho phép trước khi lưu mẫu Clone.")
            return
        self.clone_voice_save_requested.emit(
            self.edt_clone_name.text().strip() or self._clone_src_path.stem,
            self._clone_src_path,
            float(self.sp_clone_start.value()),
            float(self.sp_clone_end.value()),
            self.chk_clone_denoise.isChecked(),
            True,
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
        if self.voice_lib is None:
            return
        it = self.custom_voice_list.currentItem()
        if it is None:
            return
        vid = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if vid and self.voice_lib.delete_custom_voice(vid):
            self._refresh_voice_library()

    def _update_mix_controls(self) -> None:
        mode = str(self.cmb_mix_mode.currentData() or "duck_orig")
        has_sep = bool(self._mix_cfg.separated_bgm_path and Path(self._mix_cfg.separated_bgm_path).is_file())
        self.btn_run_sep.setEnabled(mode == "ai_separate")
        self.sl_mix_orig.setEnabled(mode in {"keep_orig", "duck_orig"} or has_sep)
        self.sl_mix_bgm.setEnabled(has_sep or bool(self._mix_cfg.bgm_file))
        self.sl_mix_sfx.setEnabled(bool(self._mix_cfg.sfx_file))
        self.sl_mix_duck.setEnabled(mode in {"duck_orig", "ai_separate"})

    def _trigger_separate_vocals(self) -> None:
        if self._video_path is None or not self._video_path.is_file():
            QMessageBox.information(self, "Chưa nhập video", "Vui lòng bấm 'Nhập video' trước khi tách giọng gốc.")
            return
        self.separate_vocals_requested.emit(self._video_path)

    def _open_export_dialog(self) -> None:
        items = [lbl for _, lbl in EXPORT_FORMATS]
        chosen, ok = QInputDialog.getItem(self, "Xuất Video / Âm thanh lồng tiếng", "Chọn định dạng xuất:", items, 0, False)
        if not ok or not chosen:
            return
        fmt_code = next((c for c, l in EXPORT_FORMATS if l == chosen), "mp4")
        ext_map = {"mp4": "MP4 (*.mp4)", "mp4_with_sub": "MP4 (*.mp4)", "mkv_multi": "MKV (*.mkv)", "wav": "WAV (*.wav)", "mp3": "MP3 (*.mp3)", "aac": "AAC (*.aac)", "srt": "SRT (*.srt)"}
        if fmt_code == "lines_folder":
            folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất từng câu thoại")
            if not folder:
                return
            out_p = Path(folder)
        else:
            path, _ = QFileDialog.getSaveFileName(self, f"Lưu {chosen}", f"dubbed_output.{fmt_code.split('_')[0]}", ext_map.get(fmt_code, "*.*"))
            if not path:
                return
            out_p = Path(path)
        opts = DubExportOptions(export_format=fmt_code, resolution="source", keep_fps=True, normalize_audio=True)
        self.export_dub_requested.emit(self._video_path, self.current_mix_config(), opts, out_p)
