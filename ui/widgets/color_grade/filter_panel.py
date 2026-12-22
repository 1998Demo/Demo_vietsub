from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.color_grade import (
    BLEND_MODES,
    CURVE_PRESETS,
    HSL_BANDS,
    MOTION_FX_CATALOG,
    PRESET_CATEGORIES,
    BasicAdjustments,
    ColorGradeEngine,
    ColorGradeStack,
    ColorKeyframe,
    ColorPresetLibrary,
    LUTLibraryManager,
    MotionFXItem,
    compute_video_scopes,
    export_cube_lut,
    get_ai_enhance_model_status,
)
from core.text_engine.animation import EASINGS
from ui.icons import make_svg_icon
from ui.widgets.color_grade.curves_wheels_widgets import (
    ColorWheelWidget,
    CurveEditorWidget,
    RedResetSlider,
    VideoScopesWidget,
)
from ui.widgets.text_studio.text_panel import ColorPickButton


class ColorFilterPanel(QWidget):
    """Bảng điều khiển BỘ LỌC & CHỈNH MÀU CHUYÊN NGHIỆP 7 tab (Dark Mode đen đỏ #111113 / #FF1744)."""

    stack_changed = Signal()
    apply_clicked = Signal(str)  # scope: "clip" | "full" | "all_queue"
    preview_3s_requested = Signal()
    eyedropper_requested = Signal()
    close_requested = Signal()

    def __init__(
        self,
        engine: ColorGradeEngine | None = None,
        preset_storage: Path | None = None,
        lut_storage: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ColorFilterPanel")
        self.preset_lib = ColorPresetLibrary(storage_path=preset_storage)
        self.engine = engine or ColorGradeEngine(self.preset_lib)
        self.engine.preset_lib = self.preset_lib
        self.lut_lib = LUTLibraryManager(storage_path=lut_storage)

        self._stack = ColorGradeStack()
        self._sample_frame = QImage()
        self._current_time_ms = 0
        self._video_duration_ms = 30_000
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._copied_fx: list[dict[str, Any]] = []
        self._suppress = False
        self._thumb_cache: dict[str, QPixmap] = {}

        self.setMinimumWidth(340)
        self.setStyleSheet(
            "QWidget#ColorFilterPanel { background-color: #111113; border-left: 1px solid #2b2328; }"
            "QTabWidget::pane { border: 1px solid #262630; border-radius: 6px; background: #141419; }"
            "QTabBar::tab { background: #1a1a22; color: #a1a1aa; padding: 5px 7px; margin-right: 2px; border-top-left-radius: 6px; border-top-right-radius: 6px; font-size: 11px; }"
            "QTabBar::tab:selected { background: #FF1744; color: #ffffff; font-weight: 700; }"
            "QGroupBox { border: 1px solid #282834; border-radius: 8px; margin-top: 8px; padding-top: 10px; font-weight: 600; color: #f4f4f5; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #ff8a9e; }"
            "QPushButton { background-color: #1b1b23; border: 1px solid #2f2f3c; border-radius: 6px; color: #e4e4e7; padding: 4px 8px; font-size: 11px; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; background-color: rgba(255, 23, 68, 0.16); }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(6)

        # ---- Header ----
        hdr = QHBoxLayout()
        ico = QLabel()
        ico.setPixmap(make_svg_icon("sliders", "#FF1744", 18).pixmap(18, 18))
        title = QLabel("<b>BỘ LỌC & CHỈNH MÀU PRO</b>")
        title.setStyleSheet("font-size: 13px; color: #ffffff;")
        self.chk_master = QCheckBox("Bật")
        self.chk_master.setChecked(True)
        self.chk_master.toggled.connect(lambda v: self._mut(lambda s: setattr(s, "enabled", v)))
        btn_undo = QPushButton("↶")
        btn_undo.setFixedSize(26, 24)
        btn_undo.setToolTip("Hoàn tác")
        btn_undo.clicked.connect(self.undo)
        btn_redo = QPushButton("↷")
        btn_redo.setFixedSize(26, 24)
        btn_redo.setToolTip("Làm lại")
        btn_redo.clicked.connect(self.redo)
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(26, 24)
        btn_close.clicked.connect(self.close_requested.emit)
        hdr.addWidget(ico)
        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(self.chk_master)
        hdr.addWidget(btn_undo)
        hdr.addWidget(btn_redo)
        hdr.addWidget(btn_close)
        root.addLayout(hdr)

        # ---- 7 Tab chuyên nghiệp ----
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.addTab(self._wrap_scroll(self._build_tab_presets()), "Bộ lọc")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_basic()), "Điều chỉnh")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_color()), "Màu sắc")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_beauty()), "Làm đẹp")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_fx()), "Hiệu ứng")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_advanced()), "Nâng cao")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_ai()), "AI nâng cấp")
        root.addWidget(self.tabs, 1)

        # ---- Footer cố định: Phạm vi áp dụng + [ Đặt lại ] [ Lưu mẫu ] [ Áp dụng ] ----
        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("Phạm vi:"))
        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Áp dụng toàn bộ video", "full")
        self.scope_combo.addItem("Áp dụng đoạn đang chọn", "clip")
        self.scope_combo.addItem("Áp dụng tất cả video trong hàng đợi", "all_queue")
        scope_row.addWidget(self.scope_combo, 1)
        root.addLayout(scope_row)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        btn_reset = QPushButton("Đặt lại")
        btn_reset.clicked.connect(self.reset_all)
        btn_save_pre = QPushButton("Lưu mẫu")
        btn_save_pre.clicked.connect(self._save_custom_preset)
        btn_apply = QPushButton("✓ Áp dụng")
        btn_apply.setMinimumHeight(32)
        btn_apply.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 8px; color: #ffffff; font-weight: 700; padding: 0 16px; }"
            "QPushButton:hover { background-color: #ff3358; }"
        )
        btn_apply.clicked.connect(lambda: self.apply_clicked.emit(str(self.scope_combo.currentData() or "full")))
        foot.addWidget(btn_reset)
        foot.addWidget(btn_save_pre)
        foot.addStretch()
        foot.addWidget(btn_apply)
        root.addLayout(foot)

        self._reload_preset_grid()

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    # ==================================================================
    # Public API
    # ==================================================================

    def stack(self) -> ColorGradeStack:
        return self._stack

    def set_stack(self, stack: ColorGradeStack) -> None:
        self._stack = stack.clone()
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def set_sample_frame(self, frame: QImage) -> None:
        """Cập nhật khung hình mẫu từ video đang mở để tạo Thumbnail 84 Preset & Biểu đồ Scopes."""
        if frame.isNull():
            return
        self._sample_frame = frame.scaled(160, 96)
        self._thumb_cache.clear()
        self._reload_preset_grid()
        if self.chk_scopes.isChecked():
            scopes = compute_video_scopes(frame)
            self.scopes_widget.set_scopes(scopes)
            if "r_hist" in scopes:
                self.curve_editor.set_histogram(scopes["r_hist"] + scopes["g_hist"] + scopes["b_hist"])

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_hsl_from_hex(self, hex_color: str) -> None:
        from PySide6.QtGui import QColor

        c = QColor(hex_color)
        h = c.hue()
        if h < 0:
            return
        best = min(HSL_BANDS, key=lambda b: abs(((h - b[2] + 180.0) % 360.0) - 180.0))
        idx = self.hsl_band_combo.findData(best[0])
        if idx >= 0:
            self.hsl_band_combo.setCurrentIndex(idx)

    def _push_undo(self) -> None:
        self._undo_stack.append(self._stack.to_dict())
        if len(self._undo_stack) > 35:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._stack.to_dict())
        self._stack = ColorGradeStack.from_dict(self._undo_stack.pop())
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._stack.to_dict())
        self._stack = ColorGradeStack.from_dict(self._redo_stack.pop())
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def reset_all(self) -> None:
        self._push_undo()
        self._stack = ColorGradeStack()
        self._sync_ui_from_stack()
        self.stack_changed.emit()

    def _mut(self, fn: Any, push_undo: bool = False) -> None:
        if self._suppress:
            return
        if push_undo:
            self._push_undo()
        fn(self._stack)
        self.stack_changed.emit()

    # ==================================================================
    # TAB 1: BỘ LỌC (84 Presets 3-col Grid + Before/After + Proxy)
    # ==================================================================

    def _build_tab_presets(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        # So sánh Trước / Sau & Proxy Preview
        cmp_row = QHBoxLayout()
        self.ba_combo = QComboBox()
        for code, lbl in (
            ("off", "So sánh: Tắt"),
            ("hold", "Nhấn giữ xem gốc"),
            ("split_h", "Chia đôi ngang"),
            ("split_v", "Chia đôi dọc"),
            ("side_by_side", "Hai khung cạnh nhau"),
        ):
            self.ba_combo.addItem(lbl, code)
        self.ba_combo.currentIndexChanged.connect(lambda: self._mut(lambda s: setattr(s, "before_after_mode", str(self.ba_combo.currentData()))))

        self.proxy_combo = QComboBox()
        for res in ("360p", "540p", "720p", "1080p"):
            self.proxy_combo.addItem(f"Proxy {res}", res)
        self.proxy_combo.setCurrentIndex(2)
        self.proxy_combo.currentIndexChanged.connect(lambda: self._mut(lambda s: setattr(s, "proxy_res", str(self.proxy_combo.currentData()))))
        cmp_row.addWidget(self.ba_combo, 1)
        cmp_row.addWidget(self.proxy_combo)
        lay.addLayout(cmp_row)

        # Tìm kiếm & Danh mục 84 Preset
        top = QHBoxLayout()
        self.preset_search = QLineEdit()
        self.preset_search.setPlaceholderText("Tìm bộ lọc (Cinematic, Douyin, K-Drama...)")
        self.preset_search.textChanged.connect(self._reload_preset_grid)
        self.preset_cat_combo = QComboBox()
        self.preset_cat_combo.addItem("Tất cả (84 mẫu)", "Tất cả")
        self.preset_cat_combo.addItem("★ Yêu thích", "__fav__")
        self.preset_cat_combo.addItem("🕒 Gần đây", "__recent__")
        for cat in PRESET_CATEGORIES:
            self.preset_cat_combo.addItem(cat, cat)
        self.preset_cat_combo.currentIndexChanged.connect(self._reload_preset_grid)
        top.addWidget(self.preset_search, 1)
        top.addWidget(self.preset_cat_combo)
        lay.addLayout(top)

        # Cường độ bộ lọc 0–100% (0% = ảnh gốc)
        int_row = QHBoxLayout()
        int_row.addWidget(QLabel("Cường độ:"))
        self.sl_preset_int = RedResetSlider(0, 100, 100, 1, 0, "%", "0% trả về hình ảnh gốc")
        self.sl_preset_int.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s, "preset_intensity", v)))
        int_row.addWidget(self.sl_preset_int, 1)
        lay.addLayout(int_row)

        # Lưới 3 cột Thumbnail
        self.preset_grid = QListWidget()
        self.preset_grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.preset_grid.setIconSize(QSize(96, 56))
        self.preset_grid.setGridSize(QSize(106, 78))
        self.preset_grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.preset_grid.setWrapping(True)
        self.preset_grid.setSpacing(3)
        self.preset_grid.setMinimumHeight(310)
        self.preset_grid.itemClicked.connect(self._on_preset_clicked)
        lay.addWidget(self.preset_grid, 1)

        fav_row = QHBoxLayout()
        btn_fav = QPushButton("★ Đánh dấu yêu thích")
        btn_fav.clicked.connect(self._toggle_preset_fav)
        btn_none = QPushButton("Bỏ bộ lọc mẫu")
        btn_none.clicked.connect(lambda: self._mut(lambda s: (setattr(s, "preset_id", ""), setattr(s, "preset_name", "")), push_undo=True))
        fav_row.addWidget(btn_fav)
        fav_row.addWidget(btn_none)
        lay.addLayout(fav_row)
        return w

    def _reload_preset_grid(self) -> None:
        cat = str(self.preset_cat_combo.currentData() or "Tất cả")
        q = self.preset_search.text().strip()
        presets = self.preset_lib.filter_presets(cat, q)
        self.preset_grid.clear()
        for p in presets:
            if p.preset_id not in self._thumb_cache:
                img = self.engine.render_preset_thumbnail(self._sample_frame, p, 96, 56)
                self._thumb_cache[p.preset_id] = QPixmap.fromImage(img)
            star = "★ " if p.favorite else ""
            item = QListWidgetItem(QIcon(self._thumb_cache[p.preset_id]), f"{star}{p.name}")
            item.setData(Qt.ItemDataRole.UserRole, p.preset_id)
            item.setToolTip(f"{p.name} ({p.category})")
            self.preset_grid.addItem(item)

    def _on_preset_clicked(self, item: QListWidgetItem) -> None:
        pid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        preset = self.preset_lib.get(pid)
        if not preset:
            return
        self.preset_lib.mark_recent(pid)
        self._mut(lambda s: (setattr(s, "preset_id", pid), setattr(s, "preset_name", preset.name)), push_undo=True)

    def _toggle_preset_fav(self) -> None:
        item = self.preset_grid.currentItem()
        if item:
            self.preset_lib.toggle_favorite(str(item.data(Qt.ItemDataRole.UserRole) or ""))
            self._reload_preset_grid()

    def _save_custom_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Lưu mẫu màu", "Tên mẫu màu mới:", text="Mẫu màu của tôi")
        if ok and name.strip():
            self.preset_lib.save_custom_from_stack(name.strip(), "Đề xuất", self._stack)
            self._reload_preset_grid()

    # ==================================================================
    # TAB 2: ĐIỀU CHỈNH (19 thanh trượt cơ bản đầy đủ)
    # ==================================================================

    def _build_tab_basic(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.chk_basic_en = QCheckBox("Bật nhóm Điều chỉnh cơ bản")
        self.chk_basic_en.setChecked(True)
        self.chk_basic_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.basic, "enabled", v)))
        lay.addWidget(self.chk_basic_en)

        form = QFormLayout()
        form.setSpacing(5)
        self._basic_sliders: dict[str, RedResetSlider] = {}
        specs = [
            ("brightness", "Độ sáng:", -100, 100, 0, 1, 0, "", "Tăng giảm độ sáng tổng thể"),
            ("contrast", "Tương phản:", -100, 100, 0, 1, 0, "", "Độ chênh lệch giữa vùng sáng và tối"),
            ("exposure", "Phơi sáng:", -5.0, 5.0, 0.0, 0.05, 2, " EV", "Phơi sáng theo đơn vị EV"),
            ("saturation", "Bão hòa:", -100, 100, 0, 1, 0, "", "Độ đậm nhạt của toàn bộ màu sắc"),
            ("vibrance", "Độ rực màu:", -100, 100, 0, 1, 0, "", "Tăng màu nhạt, bảo vệ màu da"),
            ("temperature", "Nhiệt độ màu:", -100, 100, 0, 1, 0, "", "Lạnh xanh (-) ↔ Ấm vàng (+)"),
            ("tint", "Sắc thái Tint:", -100, 100, 0, 1, 0, "", "Xanh lá (-) ↔ Hồng tím (+)"),
            ("highlights", "Vùng sáng:", -100, 100, 0, 1, 0, "", "Điều chỉnh vùng sáng chói"),
            ("shadows", "Vùng tối:", -100, 100, 0, 1, 0, "", "Kéo sáng hoặc làm sâu vùng tối"),
            ("whites", "Điểm trắng:", -100, 100, 0, 1, 0, "", "Giới hạn vùng trắng sáng nhất"),
            ("blacks", "Điểm đen:", -100, 100, 0, 1, 0, "", "Giới hạn vùng đen sâu nhất"),
            ("gamma", "Gamma:", 0.1, 3.0, 1.0, 0.05, 2, "", "Độ sáng vùng trung gian (mặc định 1.0)"),
            ("clarity", "Độ rõ nét:", -100, 100, 0, 1, 0, "", "Tương phản cục bộ chi tiết trung gian"),
            ("sharpen", "Độ sắc nét:", 0, 100, 0, 1, 0, "", "Tăng độ sắc cạnh chi tiết"),
            ("dehaze", "Khử sương:", 0, 100, 0, 1, 0, "", "Loại bỏ lớp mờ đục / sương mù"),
            ("fade", "Độ mờ màu:", 0, 100, 0, 1, 0, "", "Nâng nền đen tạo chất phim cổ điển"),
            ("vignette", "Tối góc:", -100, 100, 0, 1, 0, "", "Làm tối (-) hoặc sáng (+) 4 góc khung"),
            ("grain", "Hạt phim:", 0, 100, 0, 1, 0, "", "Thêm hạt phim điện ảnh (ổn định theo seed)"),
            ("denoise", "Giảm nhiễu:", 0, 100, 0, 1, 0, "", "Làm mịn nhiễu hạt vùng tối"),
        ]
        for key, lbl, mn, mx, df, st, dec, suf, tip in specs:
            sl = RedResetSlider(mn, mx, df, st, dec, suf, tip)
            sl.valueChanged.connect(lambda v, k=key: self._mut(lambda s: setattr(s.basic, k, v)))
            self._basic_sliders[key] = sl
            form.addRow(lbl, sl)
        lay.addLayout(form)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 3: MÀU SẮC (HSL 8 màu + Curves + 4 Color Wheels + Scopes + LUT)
    # ==================================================================

    def _build_tab_color(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # A. HSL 8 nhóm màu
        grp_hsl = QGroupBox("HSL chuyên sâu (8 nhóm màu)")
        hf = QFormLayout(grp_hsl)
        hsl_top = QHBoxLayout()
        self.chk_hsl_en = QCheckBox("Bật HSL")
        self.chk_hsl_en.setChecked(True)
        self.chk_hsl_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.hsl, "enabled", v)))
        self.hsl_band_combo = QComboBox()
        for k, lbl, _ in HSL_BANDS:
            self.hsl_band_combo.addItem(lbl, k)
        self.hsl_band_combo.currentIndexChanged.connect(self._load_hsl_band_ui)
        btn_eye = QPushButton("💉 Hút màu")
        btn_eye.clicked.connect(self.eyedropper_requested.emit)
        hsl_top.addWidget(self.chk_hsl_en)
        hsl_top.addWidget(self.hsl_band_combo, 1)
        hsl_top.addWidget(btn_eye)
        hf.addRow(hsl_top)

        self.sl_hsl_h = RedResetSlider(-180, 180, 0, 1, 0, "°")
        self.sl_hsl_s = RedResetSlider(-100, 100, 0, 1, 0, "%")
        self.sl_hsl_l = RedResetSlider(-100, 100, 0, 1, 0, "%")
        self.sl_hsl_r = RedResetSlider(5, 90, 30, 1, 0, "°")
        self.sl_hsl_f = RedResetSlider(0, 45, 15, 1, 0, "°")
        self.sl_hsl_h.valueChanged.connect(lambda v: self._mut_hsl("hue", v))
        self.sl_hsl_s.valueChanged.connect(lambda v: self._mut_hsl("saturation", v))
        self.sl_hsl_l.valueChanged.connect(lambda v: self._mut_hsl("luminance", v))
        self.sl_hsl_r.valueChanged.connect(lambda v: self._mut_hsl("range_deg", v))
        self.sl_hsl_f.valueChanged.connect(lambda v: self._mut_hsl("feather", v))
        hf.addRow("Hue (Sắc):", self.sl_hsl_h)
        hf.addRow("Saturation:", self.sl_hsl_s)
        hf.addRow("Luminance:", self.sl_hsl_l)
        hf.addRow("Phạm vi:", self.sl_hsl_r)
        hf.addRow("Feather:", self.sl_hsl_f)

        hsl_opts = QHBoxLayout()
        self.chk_skin_prot = QCheckBox("Bảo vệ màu da")
        self.chk_skin_prot.setChecked(True)
        self.chk_skin_prot.toggled.connect(lambda v: self._mut(lambda s: setattr(s.hsl, "protect_skin", v)))
        self.chk_isolate = QCheckBox("Chỉ giữ màu này (còn lại B&W)")
        self.chk_isolate.toggled.connect(self._on_isolate_toggled)
        hsl_opts.addWidget(self.chk_skin_prot)
        hsl_opts.addWidget(self.chk_isolate)
        hf.addRow(hsl_opts)
        lay.addWidget(grp_hsl)

        # B. Color Curves (5 kênh + 6 mẫu)
        grp_cv = QGroupBox("Đường cong màu (Color Curves)")
        cvl = QVBoxLayout(grp_cv)
        cv_top = QHBoxLayout()
        self.chk_cv_en = QCheckBox("Bật")
        self.chk_cv_en.setChecked(True)
        self.chk_cv_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.curves, "enabled", v)))
        self.cv_chan_combo = QComboBox()
        for k, lbl in (("rgb", "RGB"), ("r", "Red"), ("g", "Green"), ("b", "Blue"), ("luma", "Luma")):
            self.cv_chan_combo.addItem(lbl, k)
        self.cv_chan_combo.currentIndexChanged.connect(self._load_curve_ui)
        self.cv_pre_combo = QComboBox()
        for pname in CURVE_PRESETS:
            self.cv_pre_combo.addItem(pname, pname)
        self.cv_pre_combo.currentIndexChanged.connect(self._apply_curve_preset)
        cv_top.addWidget(self.chk_cv_en)
        cv_top.addWidget(self.cv_chan_combo)
        cv_top.addWidget(self.cv_pre_combo, 1)
        cvl.addLayout(cv_top)

        self.curve_editor = CurveEditorWidget()
        self.curve_editor.curveChanged.connect(self._on_curve_edited)
        cvl.addWidget(self.curve_editor)
        lay.addWidget(grp_cv)

        # C. 4 Bánh xe màu (Lift, Gamma, Gain, Offset)
        grp_wh = QGroupBox("Bánh xe màu (Color Wheels)")
        whl = QVBoxLayout(grp_wh)
        self.chk_wh_en = QCheckBox("Bật Color Wheels")
        self.chk_wh_en.setChecked(True)
        self.chk_wh_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.wheels, "enabled", v)))
        whl.addWidget(self.chk_wh_en)

        wgrid = QGridLayout()
        self.w_lift = ColorWheelWidget("Lift (Tối)")
        self.w_gamma = ColorWheelWidget("Gamma (Giữa)")
        self.w_gain = ColorWheelWidget("Gain (Sáng)")
        self.w_offset = ColorWheelWidget("Offset (Tổng)")
        self.w_lift.wheelChanged.connect(lambda r, g, b, l: self._mut_wheel("lift", r, g, b, l))
        self.w_gamma.wheelChanged.connect(lambda r, g, b, l: self._mut_wheel("gamma", r, g, b, l))
        self.w_gain.wheelChanged.connect(lambda r, g, b, l: self._mut_wheel("gain", r, g, b, l))
        self.w_offset.wheelChanged.connect(lambda r, g, b, l: self._mut_wheel("offset", r, g, b, l))
        wgrid.addWidget(self.w_lift, 0, 0)
        wgrid.addWidget(self.w_gamma, 0, 1)
        wgrid.addWidget(self.w_gain, 1, 0)
        wgrid.addWidget(self.w_offset, 1, 1)
        whl.addLayout(wgrid)
        lay.addWidget(grp_wh)

        # D. Biểu đồ giám sát màu (Histogram / Waveform / Vectorscope / RGB Parade)
        grp_sc = QGroupBox("Giám sát màu sắc (Scopes)")
        scl = QVBoxLayout(grp_sc)
        sc_top = QHBoxLayout()
        self.chk_scopes = QCheckBox("Bật biểu đồ")
        self.chk_scopes.setChecked(False)
        self.scope_mode_combo = QComboBox()
        for k, lbl in (("histogram", "RGB Histogram"), ("waveform", "Waveform Monitor"), ("vectorscope", "Vectorscope"), ("parade", "RGB Parade")):
            self.scope_mode_combo.addItem(lbl, k)
        self.scope_mode_combo.currentIndexChanged.connect(lambda: self.scopes_widget.set_mode(str(self.scope_mode_combo.currentData())))
        sc_top.addWidget(self.chk_scopes)
        sc_top.addWidget(self.scope_mode_combo, 1)
        scl.addLayout(sc_top)
        self.scopes_widget = VideoScopesWidget()
        self.scopes_widget.hide()
        self.chk_scopes.toggled.connect(self._toggle_scopes)
        scl.addWidget(self.scopes_widget)
        lay.addWidget(grp_sc)

        # E. 3D LUT (.cube / .3dl)
        grp_lut = QGroupBox("3D LUT chuyên nghiệp (.cube / .3dl)")
        lf = QFormLayout(grp_lut)
        lut_r1 = QHBoxLayout()
        self.chk_lut_en = QCheckBox("Bật LUT")
        self.chk_lut_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.lut, "enabled", v)))
        btn_imp_lut = QPushButton("+ Nhập .cube/.3dl")
        btn_imp_lut.clicked.connect(self._import_lut)
        btn_exp_lut = QPushButton("Xuất .cube")
        btn_exp_lut.clicked.connect(self._export_current_cube)
        lut_r1.addWidget(self.chk_lut_en)
        lut_r1.addWidget(btn_imp_lut)
        lut_r1.addWidget(btn_exp_lut)
        lf.addRow(lut_r1)

        self.lut_combo = QComboBox()
        self.lut_combo.currentIndexChanged.connect(self._on_lut_selected)
        lf.addRow("Thư viện LUT:", self.lut_combo)

        self.sl_lut_int = RedResetSlider(0, 100, 100, 1, 0, "%")
        self.sl_lut_int.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.lut, "intensity", v)))
        lf.addRow("Cường độ LUT:", self.sl_lut_int)
        lay.addWidget(grp_lut)
        self._reload_lut_combo()

        lay.addStretch()
        return w

    # ==================================================================
    # TAB 4: LÀM ĐẸP (11 thanh trượt chỉ tác động vùng khuôn mặt/da)
    # ==================================================================

    def _build_tab_beauty(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.chk_beauty_en = QCheckBox("Bật Làm đẹp khuôn mặt (tự bảo vệ bối cảnh)")
        self.chk_beauty_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.beauty, "enabled", v)))
        lay.addWidget(self.chk_beauty_en)

        form = QFormLayout()
        self._beauty_sliders: dict[str, RedResetSlider] = {}
        for key, lbl, df in (
            ("smooth", "Làm mịn da:", 35),
            ("brighten", "Làm sáng da:", 15),
            ("even_tone", "Làm đều màu da:", 20),
            ("blemish", "Giảm khuyết điểm:", 20),
            ("dark_circles", "Giảm quầng thâm:", 15),
            ("eye_bright", "Làm sáng mắt:", 15),
            ("teeth_white", "Làm trắng răng:", 10),
            ("lip_tint", "Điều chỉnh màu môi:", 10),
            ("face_detail", "Tăng chi tiết mặt:", 20),
            ("de_shine", "Giảm bóng dầu:", 15),
            ("preserve_texture", "Bảo vệ kết cấu da:", 65),
        ):
            sl = RedResetSlider(0, 100, df, 1, 0, "%")
            sl.valueChanged.connect(lambda v, k=key: self._mut(lambda s: setattr(s.beauty, k, v)))
            self._beauty_sliders[key] = sl
            form.addRow(lbl, sl)
        lay.addLayout(form)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 5: HIỆU ỨNG (40 Motion FX + Effect Stack + 9 Blend Modes)
    # ==================================================================

    def _build_tab_fx(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        add_row = QHBoxLayout()
        self.fx_pick_combo = QComboBox()
        for eid, grp, lbl in MOTION_FX_CATALOG:
            self.fx_pick_combo.addItem(f"[{grp}] {lbl}", (eid, lbl))
        btn_add_fx = QPushButton("+ Thêm FX")
        btn_add_fx.clicked.connect(self._add_fx_item)
        add_row.addWidget(self.fx_pick_combo, 1)
        add_row.addWidget(btn_add_fx)
        lay.addLayout(add_row)

        grp_st = QGroupBox("Chuỗi hiệu ứng (Effect Stack)")
        sl = QVBoxLayout(grp_st)
        self.fx_list = QListWidget()
        self.fx_list.setMaximumHeight(115)
        self.fx_list.currentRowChanged.connect(self._load_selected_fx_ui)
        sl.addWidget(self.fx_list)

        fbar = QHBoxLayout()
        for txt, fn in (
            ("Bật/Tắt", self._toggle_fx_item),
            ("▲", lambda: self._move_fx(-1)),
            ("▼", lambda: self._move_fx(1)),
            ("Nhân bản", self._dup_fx_item),
            ("Xóa", self._del_fx_item),
        ):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            fbar.addWidget(b)
        sl.addLayout(fbar)
        lay.addWidget(grp_st)

        grp_p = QGroupBox("Thông số hiệu ứng đang chọn")
        pf = QFormLayout(grp_p)
        self.fx_blend_combo = QComboBox()
        for bc, bl in BLEND_MODES:
            self.fx_blend_combo.addItem(bl, bc)
        self.fx_blend_combo.currentIndexChanged.connect(lambda: self._mut_fx("blend_mode", str(self.fx_blend_combo.currentData())))
        pf.addRow("Blend Mode:", self.fx_blend_combo)

        self.sl_fx_int = RedResetSlider(0, 100, 50, 1, 0, "%")
        self.sl_fx_spd = RedResetSlider(0.1, 5.0, 1.0, 0.1, 1, "x")
        self.sl_fx_sz = RedResetSlider(1, 100, 50, 1, 0, "%")
        self.sl_fx_op = RedResetSlider(0, 100, 100, 1, 0, "%")
        self.sl_fx_int.valueChanged.connect(lambda v: self._mut_fx("intensity", v))
        self.sl_fx_spd.valueChanged.connect(lambda v: self._mut_fx("speed", v))
        self.sl_fx_sz.valueChanged.connect(lambda v: self._mut_fx("size", v))
        self.sl_fx_op.valueChanged.connect(lambda v: self._mut_fx("opacity", v))
        pf.addRow("Cường độ:", self.sl_fx_int)
        pf.addRow("Tốc độ:", self.sl_fx_spd)
        pf.addRow("Kích thước:", self.sl_fx_sz)
        pf.addRow("Độ mờ:", self.sl_fx_op)

        self.btn_fx_col = ColorPickButton("#ff1744", "Màu hiệu ứng")
        self.btn_fx_col.colorChanged.connect(lambda c: self._mut_fx("color", c))
        pf.addRow("Màu sắc:", self.btn_fx_col)

        t_row = QHBoxLayout()
        self.sp_fx_s = QSpinBox()
        self.sp_fx_s.setRange(0, 36_000_000)
        self.sp_fx_s.setSuffix(" ms")
        self.sp_fx_e = QSpinBox()
        self.sp_fx_e.setRange(100, 36_000_000)
        self.sp_fx_e.setSuffix(" ms")
        self.sp_fx_s.valueChanged.connect(lambda v: self._mut_fx("start_ms", int(v)))
        self.sp_fx_e.valueChanged.connect(lambda v: self._mut_fx("end_ms", int(v)))
        t_row.addWidget(self.sp_fx_s)
        t_row.addWidget(QLabel("→"))
        t_row.addWidget(self.sp_fx_e)
        pf.addRow("Thời gian:", t_row)
        lay.addWidget(grp_p)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 6: NÂNG CAO (Regional Mask + Keyframes ◆)
    # ==================================================================

    def _build_tab_advanced(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        grp_m = QGroupBox("Bộ lọc theo vùng (Regional Mask)")
        mf = QFormLayout(grp_m)
        m_top = QHBoxLayout()
        self.chk_mask_en = QCheckBox("Bật Mask")
        self.chk_mask_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.mask, "enabled", v)))
        self.chk_mask_inv = QCheckBox("Đảo ngược Mask")
        self.chk_mask_inv.toggled.connect(lambda v: self._mut(lambda s: setattr(s.mask, "invert", v)))
        m_top.addWidget(self.chk_mask_en)
        m_top.addWidget(self.chk_mask_inv)
        mf.addRow(m_top)

        self.mask_shape_combo = QComboBox()
        for sc, slbl in (("rect", "Hình chữ nhật"), ("circle", "Hình tròn"), ("ellipse", "Hình Ellipse"), ("polygon", "Đa giác"), ("gradient", "Mask Gradient"), ("freehand", "Vẽ tự do")):
            self.mask_shape_combo.addItem(slbl, sc)
        self.mask_shape_combo.currentIndexChanged.connect(lambda: self._mut(lambda s: setattr(s.mask, "shape", str(self.mask_shape_combo.currentData()))))
        mf.addRow("Hình dạng:", self.mask_shape_combo)

        self.sl_mx = RedResetSlider(0, 100, 20, 1, 0, "%")
        self.sl_my = RedResetSlider(0, 100, 15, 1, 0, "%")
        self.sl_mw = RedResetSlider(5, 100, 60, 1, 0, "%")
        self.sl_mh = RedResetSlider(5, 100, 70, 1, 0, "%")
        self.sl_mfe = RedResetSlider(0, 100, 20, 1, 0, " px")
        self.sl_mx.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.mask, "x", v / 100.0)))
        self.sl_my.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.mask, "y", v / 100.0)))
        self.sl_mw.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.mask, "w", v / 100.0)))
        self.sl_mh.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.mask, "h", v / 100.0)))
        self.sl_mfe.valueChanged.connect(lambda v: self._mut(lambda s: setattr(s.mask, "feather", v)))
        mf.addRow("X:", self.sl_mx)
        mf.addRow("Y:", self.sl_my)
        mf.addRow("Rộng:", self.sl_mw)
        mf.addRow("Cao:", self.sl_mh)
        mf.addRow("Feather:", self.sl_mfe)
        lay.addWidget(grp_m)

        grp_kf = QGroupBox("Keyframe Bộ lọc (◆)")
        kl = QVBoxLayout(grp_kf)
        kr1 = QHBoxLayout()
        self.kf_prop_combo = QComboBox()
        for k, lbl in (("brightness", "Độ sáng"), ("contrast", "Tương phản"), ("saturation", "Bão hòa"), ("temperature", "Nhiệt độ màu"), ("preset_intensity", "Cường độ bộ lọc"), ("sharpen", "Độ sắc nét")):
            self.kf_prop_combo.addItem(lbl, k)
        self.kf_ease_combo = QComboBox()
        for ec, el in EASINGS:
            self.kf_ease_combo.addItem(el, ec)
        btn_kf_add = QPushButton("◆ Thêm KF")
        btn_kf_add.clicked.connect(self._add_color_kf)
        kr1.addWidget(self.kf_prop_combo, 1)
        kr1.addWidget(btn_kf_add)
        kl.addLayout(kr1)
        kl.addWidget(self.kf_ease_combo)
        lay.addWidget(grp_kf)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 7: AI NÂNG CẤP CHẤT LƯỢNG VIDEO
    # ==================================================================

    def _build_tab_ai(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        self.chk_ai_en = QCheckBox("Bật AI nâng cấp chất lượng video")
        self.chk_ai_en.toggled.connect(lambda v: self._mut(lambda s: setattr(s.ai_enhance, "enabled", v)))
        lay.addWidget(self.chk_ai_en)

        grp_auto = QGroupBox("Tự động cân chỉnh & Nâng cấp (Offline)")
        af = QFormLayout(grp_auto)
        for key, lbl in (("auto_color", "AI Auto Color (Cân màu)"), ("auto_exposure", "AI Auto Exposure (Cân sáng)"), ("auto_wb", "AI White Balance (Cân trắng)")):
            cb = QCheckBox(lbl)
            cb.toggled.connect(lambda v, k=key: self._mut(lambda s: setattr(s.ai_enhance, k, v)))
            af.addRow(cb)
        for key, lbl in (("low_light", "Cải thiện thiếu sáng:"), ("ai_denoise", "AI Denoise:"), ("ai_deblur", "AI Deblur:"), ("ai_sharpen", "AI Sharpen:"), ("bg_blur", "AI Mờ hậu cảnh:")):
            sl = RedResetSlider(0, 100, 0, 1, 0, "%")
            sl.valueChanged.connect(lambda v, k=key: self._mut(lambda s: setattr(s.ai_enhance, k, v)))
            af.addRow(lbl, sl)
        lay.addWidget(grp_auto)

        grp_hw = QGroupBox("Phần cứng, Chất lượng & Trạng thái Model AI")
        hf = QFormLayout(grp_hw)
        self.ai_hw_combo = QComboBox()
        for k, lbl in (("auto", "Tự động chọn"), ("cuda", "GPU NVIDIA CUDA"), ("directml", "DirectML"), ("cpu", "Xử lý CPU")):
            self.ai_hw_combo.addItem(lbl, k)
        self.ai_hw_combo.currentIndexChanged.connect(lambda: self._mut(lambda s: setattr(s.ai_enhance, "hardware", str(self.ai_hw_combo.currentData()))))
        hf.addRow("Phần cứng:", self.ai_hw_combo)

        self.ai_qual_combo = QComboBox()
        for k, lbl in (("fast", "Nhanh"), ("balanced", "Cân bằng"), ("high", "Chất lượng cao")):
            self.ai_qual_combo.addItem(lbl, k)
        self.ai_qual_combo.setCurrentIndex(1)
        self.ai_qual_combo.currentIndexChanged.connect(lambda: self._mut(lambda s: setattr(s.ai_enhance, "quality", str(self.ai_qual_combo.currentData()))))
        hf.addRow("Chất lượng:", self.ai_qual_combo)

        # Báo trạng thái trung thực từng model (không tự tải model nặng khi chưa hỏi)
        statuses = get_ai_enhance_model_status()
        for _k, (st, msg) in statuses.items():
            lb = QLabel(f"• {msg}")
            lb.setWordWrap(True)
            lb.setStyleSheet(f"font-size: 10px; color: {'#4ade80' if st == 'ready' else '#fbbf24'};")
            hf.addRow(lb)

        btn_prev3 = QPushButton("▶ Xem thử kết quả 3–5 giây")
        btn_prev3.clicked.connect(self.preview_3s_requested.emit)
        hf.addRow(btn_prev3)
        lay.addWidget(grp_hw)
        lay.addStretch()
        return w

    # ==================================================================
    # Sub-handlers & UI Sync
    # ==================================================================

    def _load_hsl_band_ui(self) -> None:
        key = str(self.hsl_band_combo.currentData() or "red")
        b = self._stack.hsl.bands.get(key)
        if not b:
            return
        self._suppress = True
        self.sl_hsl_h.setValue(b.hue)
        self.sl_hsl_s.setValue(b.saturation)
        self.sl_hsl_l.setValue(b.luminance)
        self.sl_hsl_r.setValue(b.range_deg)
        self.sl_hsl_f.setValue(b.feather)
        self.chk_isolate.setChecked(self._stack.hsl.isolate_band == key)
        self._suppress = False

    def _mut_hsl(self, attr: str, val: float) -> None:
        key = str(self.hsl_band_combo.currentData() or "red")
        self._mut(lambda s: setattr(s.hsl.bands[key], attr, val))

    def _on_isolate_toggled(self, checked: bool) -> None:
        key = str(self.hsl_band_combo.currentData() or "red")
        self._mut(lambda s: setattr(s.hsl, "isolate_band", key if checked else ""))

    def _load_curve_ui(self) -> None:
        ch = str(self.cv_chan_combo.currentData() or "rgb")
        col_map = {"rgb": "#ffffff", "r": "#ff4d6d", "g": "#4ade80", "b": "#38bdf8", "luma": "#fde047"}
        self.curve_editor.set_curve(getattr(self._stack.curves, ch), col_map.get(ch, "#ffffff"))

    def _on_curve_edited(self, pts: list) -> None:
        ch = str(self.cv_chan_combo.currentData() or "rgb")
        self._mut(lambda s: setattr(s.curves, ch, pts))

    def _apply_curve_preset(self) -> None:
        pname = str(self.cv_pre_combo.currentData() or "Mặc định")
        pts = [list(p) for p in CURVE_PRESETS.get(pname, [[0.0, 0.0], [1.0, 1.0]])]
        ch = str(self.cv_chan_combo.currentData() or "rgb")
        setattr(self._stack.curves, ch, pts)
        self._load_curve_ui()
        self.stack_changed.emit()

    def _mut_wheel(self, name: str, r: float, g: float, b: float, luma: float) -> None:
        def _do(s: ColorGradeStack) -> None:
            wh = getattr(s.wheels, name)
            wh.r, wh.g, wh.b, wh.luma = r, g, b, luma

        self._mut(_do)

    def _toggle_scopes(self, checked: bool) -> None:
        self.scopes_widget.setVisible(checked)
        if checked and not self._sample_frame.isNull():
            self.scopes_widget.set_scopes(compute_video_scopes(self._sample_frame))

    def _reload_lut_combo(self) -> None:
        self.lut_combo.blockSignals(True)
        self.lut_combo.clear()
        self.lut_combo.addItem("(Chưa chọn LUT)", "")
        for e in self.lut_lib.entries:
            star = "★ " if e.get("favorite") else ""
            self.lut_combo.addItem(f"{star}{e['name']}", e["path"])
        self.lut_combo.blockSignals(False)

    def _import_lut(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập tệp 3D LUT", "", "3D LUT (*.cube *.3dl)")
        if not path:
            return
        try:
            entry = self.lut_lib.add_lut(Path(path))
            self._reload_lut_combo()
            idx = self.lut_combo.findData(entry["path"])
            if idx >= 0:
                self.lut_combo.setCurrentIndex(idx)
            self.chk_lut_en.setChecked(True)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi đọc LUT", str(exc))

    def _on_lut_selected(self) -> None:
        p = str(self.lut_combo.currentData() or "")
        self._mut(lambda s: (setattr(s.lut, "lut_path", p), setattr(s.lut, "lut_name", self.lut_combo.currentText())))

    def _export_current_cube(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất 3D LUT (.cube)", "hvsub_grade.cube", "Cube LUT (*.cube)")
        if not path:
            return
        st = self._stack.clone()
        export_cube_lut(lambda pts: self.engine.apply_to_rgb_float(pts, st, 0), Path(path))
        QMessageBox.information(self, "Đã xuất 3D LUT", f"Đã lưu LUT tại:\n{path}")

    # ---- Effect Stack handlers ----
    def _refresh_fx_list(self) -> None:
        self.fx_list.blockSignals(True)
        cur = self.fx_list.currentRow()
        self.fx_list.clear()
        for fx in self._stack.effects:
            tag = "● " if fx.enabled else "○ "
            self.fx_list.addItem(f"{tag}{fx.name} ({int(fx.intensity)}%)")
        if 0 <= cur < self.fx_list.count():
            self.fx_list.setCurrentRow(cur)
        elif self.fx_list.count() > 0:
            self.fx_list.setCurrentRow(self.fx_list.count() - 1)
        self.fx_list.blockSignals(False)

    def _selected_fx(self) -> MotionFXItem | None:
        row = self.fx_list.currentRow()
        if 0 <= row < len(self._stack.effects):
            return self._stack.effects[row]
        return None

    def _add_fx_item(self) -> None:
        eid, lbl = self.fx_pick_combo.currentData()
        self._push_undo()
        self._stack.effects.append(MotionFXItem(effect_id=eid, name=lbl, start_ms=0, end_ms=max(5000, self._video_duration_ms)))
        self._refresh_fx_list()
        self._load_selected_fx_ui()
        self.stack_changed.emit()

    def _toggle_fx_item(self) -> None:
        fx = self._selected_fx()
        if fx:
            fx.enabled = not fx.enabled
            self._refresh_fx_list()
            self.stack_changed.emit()

    def _move_fx(self, delta: int) -> None:
        row = self.fx_list.currentRow()
        nxt = row + delta
        if 0 <= row < len(self._stack.effects) and 0 <= nxt < len(self._stack.effects):
            self._stack.effects[row], self._stack.effects[nxt] = self._stack.effects[nxt], self._stack.effects[row]
            self._refresh_fx_list()
            self.fx_list.setCurrentRow(nxt)
            self.stack_changed.emit()

    def _dup_fx_item(self) -> None:
        fx = self._selected_fx()
        if fx:
            import copy as _c

            dup = _c.deepcopy(fx)
            dup.name = f"{fx.name} (2)"
            self._stack.effects.append(dup)
            self._refresh_fx_list()
            self.stack_changed.emit()

    def _del_fx_item(self) -> None:
        row = self.fx_list.currentRow()
        if 0 <= row < len(self._stack.effects):
            self._push_undo()
            self._stack.effects.pop(row)
            self._refresh_fx_list()
            self.stack_changed.emit()

    def _load_selected_fx_ui(self) -> None:
        fx = self._selected_fx()
        if not fx:
            return
        self._suppress = True
        idx = self.fx_blend_combo.findData(fx.blend_mode)
        if idx >= 0:
            self.fx_blend_combo.setCurrentIndex(idx)
        self.sl_fx_int.setValue(fx.intensity)
        self.sl_fx_spd.setValue(fx.speed)
        self.sl_fx_sz.setValue(fx.size)
        self.sl_fx_op.setValue(fx.opacity)
        self.btn_fx_col.setColor(fx.color)
        self.sp_fx_s.setValue(fx.start_ms)
        self.sp_fx_e.setValue(fx.end_ms)
        self._suppress = False

    def _mut_fx(self, attr: str, val: Any) -> None:
        if self._suppress:
            return
        fx = self._selected_fx()
        if fx:
            setattr(fx, attr, val)
            self.stack_changed.emit()

    def _add_color_kf(self) -> None:
        prop = str(self.kf_prop_combo.currentData() or "brightness")
        ease = str(self.kf_ease_combo.currentData() or "ease_in_out")
        val = self._stack.preset_intensity if prop == "preset_intensity" else float(getattr(self._stack.basic, prop, 0.0))
        self._push_undo()
        kfs = [k for k in self._stack.keyframes.get(prop, []) if abs(k.time_ms - self._current_time_ms) > 40]
        kfs.append(ColorKeyframe(time_ms=self._current_time_ms, value=val, easing=ease))
        kfs.sort(key=lambda k: k.time_ms)
        self._stack.keyframes[prop] = kfs
        self.stack_changed.emit()

    def _sync_ui_from_stack(self) -> None:
        self._suppress = True
        s = self._stack
        self.chk_master.setChecked(s.enabled)
        self.sl_preset_int.setValue(s.preset_intensity)
        self.chk_basic_en.setChecked(s.basic.enabled)
        for k, sl in self._basic_sliders.items():
            sl.setValue(float(getattr(s.basic, k, 0.0)))
        self.chk_hsl_en.setChecked(s.hsl.enabled)
        self.chk_skin_prot.setChecked(s.hsl.protect_skin)
        self.chk_cv_en.setChecked(s.curves.enabled)
        self.chk_wh_en.setChecked(s.wheels.enabled)
        self.w_lift.set_values(s.wheels.lift.r, s.wheels.lift.g, s.wheels.lift.b, s.wheels.lift.luma)
        self.w_gamma.set_values(s.wheels.gamma.r, s.wheels.gamma.g, s.wheels.gamma.b, s.wheels.gamma.luma)
        self.w_gain.set_values(s.wheels.gain.r, s.wheels.gain.g, s.wheels.gain.b, s.wheels.gain.luma)
        self.w_offset.set_values(s.wheels.offset.r, s.wheels.offset.g, s.wheels.offset.b, s.wheels.offset.luma)
        self.chk_lut_en.setChecked(s.lut.enabled)
        self.sl_lut_int.setValue(s.lut.intensity)
        self.chk_beauty_en.setChecked(s.beauty.enabled)
        for k, sl in self._beauty_sliders.items():
            sl.setValue(float(getattr(s.beauty, k, 0.0)))
        self.chk_mask_en.setChecked(s.mask.enabled)
        self.chk_mask_inv.setChecked(s.mask.invert)
        self.chk_ai_en.setChecked(s.ai_enhance.enabled)
        self._suppress = False
        self._load_hsl_band_ui()
        self._load_curve_ui()
        self._refresh_fx_list()
