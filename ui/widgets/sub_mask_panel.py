from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.sub_mask import (
    AI_QUALITY_MODES,
    MASK_MODES,
    MASK_SHAPES,
    SCAN_MODES,
    SubMaskKeyframe,
    SubMaskPresetLibrary,
    SubMaskRegion,
    get_inpaint_model_status,
    get_ocr_model_status,
)
from ui.icons import make_svg_icon
from ui.widgets.compact_ui import (
    COMPACT_PANEL_QSS,
    AccordionSection,
    CompactPanelFooter,
    CompactPanelHeader,
    CompactSliderRow,
    CompactToggleSwitch,
    make_compact_scroll,
)
from ui.widgets.text_studio.text_panel import ColorPickButton


class SubMaskPanel(QWidget):
    """Bảng CHE SUB Compact UI (340px mặc định, Accordion gọn nhẹ, ẩn thông số không liên quan theo chế độ)."""

    regions_changed = Signal()
    selection_changed = Signal(str)
    draw_mode_toggled = Signal(bool)
    auto_detect_requested = Signal(str, float, float)
    preview_3s_requested = Signal()
    apply_all_videos_requested = Signal()
    center_vietsub_requested = Signal(object)
    apply_clicked = Signal()
    close_requested = Signal()

    def __init__(self, preset_storage: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CompactPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(COMPACT_PANEL_QSS)
        self.setMinimumWidth(300)
        self.setMaximumWidth(450)

        self.preset_lib = SubMaskPresetLibrary(storage_path=preset_storage)
        self._regions: list[SubMaskRegion] = []
        self._selected_id: str = ""
        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[list[dict[str, Any]]] = []
        self._suppress = False
        self._master_enabled = True
        self._lock_ratio = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Header 36px + Toggle Switch Bật/Tắt ----
        header = CompactPanelHeader("Che Sub", "review")
        self.chk_master = CompactToggleSwitch(True, "Bật / Tắt toàn bộ Che Sub")
        self.chk_master.toggled.connect(self._on_master_toggled)
        header.insert_right_widget(self.chk_master)
        header.close_requested.connect(self.close_requested.emit)
        root.addWidget(header)

        # ---- Nội dung cuộn dọc mảnh ----
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)

        # Hàng trên cùng: [+ Thêm vùng] [🔍 Quét AI] [✏ Vẽ]
        top_r1 = QHBoxLayout()
        top_r1.setSpacing(5)
        btn_add = QPushButton("+ Thêm vùng")
        btn_add.setFixedHeight(28)
        btn_add.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 6px; color: #FFFFFF; font-weight: 700; }"
            "QPushButton:hover { background-color: #FF405F; }"
        )
        btn_add.clicked.connect(lambda: self.add_region())

        ok_ocr, ocr_msg = get_ocr_model_status()
        self.btn_detect = QPushButton("🔍 Quét AI")
        self.btn_detect.setFixedHeight(28)
        self.btn_detect.setEnabled(ok_ocr)
        self.btn_detect.setToolTip(ocr_msg)
        self.btn_detect.clicked.connect(self._emit_auto_detect)

        self.btn_draw = QPushButton("✏ Vẽ")
        self.btn_draw.setCheckable(True)
        self.btn_draw.setFixedHeight(28)
        self.btn_draw.setToolTip("Kéo vẽ trực tiếp vùng che trên Video Preview")
        self.btn_draw.toggled.connect(self.draw_mode_toggled.emit)

        top_r1.addWidget(btn_add, 1)
        top_r1.addWidget(self.btn_detect)
        top_r1.addWidget(self.btn_draw)
        lay.addLayout(top_r1)

        # Hàng chọn vùng che dạng Dropdown + icon Nhân bản / Ẩn / Khóa / Xóa
        top_r2 = QHBoxLayout()
        top_r2.setSpacing(4)
        self.region_combo = QComboBox()
        self.region_combo.setFixedHeight(28)
        self.region_combo.currentIndexChanged.connect(self._on_combo_changed)
        top_r2.addWidget(self.region_combo, 1)

        for icon_txt, tip, fn in (
            ("⧉", "Nhân bản vùng che (Ctrl+D)", lambda: self.duplicate_region()),
            ("👁", "Ẩn / Hiện vùng che", self._toggle_visible),
            ("🔒", "Khóa / Mở khóa vùng che", self._toggle_lock),
            ("🗑", "Xóa vùng che (Delete)", lambda: self.delete_region()),
        ):
            b = QPushButton(icon_txt)
            b.setFixedSize(26, 26)
            b.setToolTip(tip)
            b.setStyleSheet("QPushButton { padding: 0; min-height: 24px; }")
            b.clicked.connect(fn)
            top_r2.addWidget(b)
        lay.addLayout(top_r2)

        # ---- Nhóm 1: PHƯƠNG PHÁP CHE (chỉ hiện thông số liên quan!) ----
        sec_mode = AccordionSection("chesub_mode", "PHƯƠNG PHÁP CHE", default_open=True, accent_title=True)
        self.mode_combo = QComboBox()
        self.mode_combo.setFixedHeight(28)
        for code, lbl in MASK_MODES:
            self.mode_combo.addItem(lbl, code)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        sec_mode.content_layout.addWidget(self.mode_combo)

        # Dòng thông số động theo phương pháp đang chọn
        self.row_mosaic = CompactSliderRow("Ô Mosaic", 2, 64, 14, 1, 0, "px", tooltip="Kích thước ô vuông Mosaic/Pixelate")
        self.row_mosaic.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "mosaic_size", int(v))))
        sec_mode.content_layout.addWidget(self.row_mosaic)

        self.w_colors = QWidget()
        cl = QHBoxLayout(self.w_colors)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        self.btn_col1 = ColorPickButton("#0d0d12", "Màu nền 1")
        self.btn_col2 = ColorPickButton("#1f1429", "Màu nền 2 (Gradient)")
        self.btn_col1.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color1", c)))
        self.btn_col2.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color2", c)))
        cl.addWidget(QLabel("Màu:"))
        cl.addWidget(self.btn_col1, 1)
        cl.addWidget(self.btn_col2, 1)
        sec_mode.content_layout.addWidget(self.w_colors)

        self.w_png = QWidget()
        pl = QHBoxLayout(self.w_png)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(4)
        btn_png = QPushButton("Chọn ảnh PNG...")
        btn_png.clicked.connect(self._pick_png)
        btn_png_clr = QPushButton("Xóa")
        btn_png_clr.clicked.connect(lambda: self._mutate(lambda r: setattr(r, "png_path", "")))
        pl.addWidget(btn_png, 1)
        pl.addWidget(btn_png_clr)
        sec_mode.content_layout.addWidget(self.w_png)

        self.w_ai = QWidget()
        al = QHBoxLayout(self.w_ai)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(4)
        self.ai_qual_combo = QComboBox()
        for code, lbl in AI_QUALITY_MODES:
            self.ai_qual_combo.addItem(lbl, code)
        self.ai_qual_combo.setCurrentIndex(1)
        self.ai_qual_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "ai_quality", str(self.ai_qual_combo.currentData()))))
        inp_stat = get_inpaint_model_status()
        lbl_ai = QLabel(f"MI-GAN:{'✓' if inp_stat['migan'][0] else '✗'} LaMa:{'✓' if inp_stat['lama'][0] else '✗'}")
        lbl_ai.setStyleSheet("font-size: 10px; color: #4ade80;")
        al.addWidget(self.ai_qual_combo, 1)
        al.addWidget(lbl_ai)
        sec_mode.content_layout.addWidget(self.w_ai)

        self.w_vietsub = QWidget()
        vl = QVBoxLayout(self.w_vietsub)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(4)
        self.vietsub_edit = QLineEdit()
        self.vietsub_edit.setPlaceholderText("Nhập phụ đề Việt chèn giữa vùng che...")
        self.vietsub_edit.textChanged.connect(lambda t: self._mutate(lambda r: setattr(r, "vietsub_text", t)))
        btn_center = QPushButton("Căn phụ đề Việt vào giữa vùng che")
        btn_center.clicked.connect(self._emit_center_vietsub)
        vl.addWidget(self.vietsub_edit)
        vl.addWidget(btn_center)
        sec_mode.content_layout.addWidget(self.w_vietsub)

        lay.addWidget(sec_mode)

        # ---- Nhóm 2: VỊ TRÍ VÀ KÍCH THƯỚC (2 cột X/Y, W/H + Khóa tỷ lệ + Căn nhanh) ----
        sec_pos = AccordionSection("chesub_pos", "VỊ TRÍ & KÍCH THƯỚC", default_open=True)
        xy_row = QHBoxLayout()
        xy_row.setSpacing(6)
        self.sp_x = self._mini_spin("X:", 0, 100, "%", lambda v: self._mutate(lambda r: setattr(r, "x", v / 100.0)))
        self.sp_y = self._mini_spin("Y:", 0, 100, "%", lambda v: self._mutate(lambda r: setattr(r, "y", v / 100.0)))
        xy_row.addWidget(self.sp_x, 1)
        xy_row.addWidget(self.sp_y, 1)
        sec_pos.content_layout.addLayout(xy_row)

        wh_row = QHBoxLayout()
        wh_row.setSpacing(6)
        self.sp_w = self._mini_spin("W:", 2, 100, "%", self._on_w_changed)
        self.sp_h = self._mini_spin("H:", 2, 100, "%", self._on_h_changed)
        self.btn_lock_ratio = QPushButton("🔗")
        self.btn_lock_ratio.setCheckable(True)
        self.btn_lock_ratio.setFixedSize(26, 26)
        self.btn_lock_ratio.setToolTip("Khóa tỷ lệ kích thước W/H")
        self.btn_lock_ratio.toggled.connect(lambda v: setattr(self, "_lock_ratio", v))
        wh_row.addWidget(self.sp_w, 1)
        wh_row.addWidget(self.sp_h, 1)
        wh_row.addWidget(self.btn_lock_ratio)
        sec_pos.content_layout.addLayout(wh_row)

        align_row = QHBoxLayout()
        align_row.setSpacing(4)
        for txt, tip, fn in (
            ("⇤", "Căn trái", lambda: self._align_mask("left")),
            ("↔", "Căn giữa ngang", lambda: self._align_mask("hcenter")),
            ("⇥", "Căn phải", lambda: self._align_mask("right")),
            ("⤒", "Căn trên", lambda: self._align_mask("top")),
            ("⤓", "Căn dưới", lambda: self._align_mask("bottom")),
        ):
            b = QPushButton(txt)
            b.setFixedHeight(24)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            align_row.addWidget(b, 1)
        sec_pos.content_layout.addLayout(align_row)
        lay.addWidget(sec_pos)

        # ---- Nhóm 3: ĐIỀU CHỈNH (Slider dùng chung gọn 28px) ----
        sec_adj = AccordionSection("chesub_adj", "ĐIỀU CHỈNH", default_open=True)
        self.sl_blur = CompactSliderRow("Làm mờ", 0, 100, 65, 1, 0, "%")
        self.sl_op = CompactSliderRow("Trong suốt", 0, 100, 95, 1, 0, "%")
        self.sl_feather = CompactSliderRow("Mềm mép", 0, 100, 12, 1, 0, "px")
        self.sl_rad = CompactSliderRow("Bo góc", 0, 100, 10, 1, 0, "px")
        self.sl_pad = CompactSliderRow("Mở rộng", 0, 100, 4, 1, 0, "px")
        self.sl_blur.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "blur_strength", v)))
        self.sl_op.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "opacity", v)))
        self.sl_feather.valueChanged.connect(self._on_feather_all)
        self.sl_rad.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "corner_radius", v)))
        self.sl_pad.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "padding", v)))
        for row in (self.sl_blur, self.sl_op, self.sl_feather, self.sl_rad, self.sl_pad):
            sec_adj.content_layout.addWidget(row)
        lay.addWidget(sec_adj)

        # ---- Nhóm 4: THỜI GIAN (mặc định thu gọn) ----
        sec_time = AccordionSection("chesub_time", "THỜI GIAN", default_open=False)
        self.chk_full_vid = QCheckBox("Áp dụng toàn bộ video")
        self.chk_full_vid.setChecked(True)
        self.chk_full_vid.toggled.connect(lambda v: self._mutate(lambda r: setattr(r, "apply_full_video", v)))
        sec_time.content_layout.addWidget(self.chk_full_vid)

        t_row = QHBoxLayout()
        self.sp_s_ms = QSpinBox()
        self.sp_s_ms.setRange(0, 36_000_000)
        self.sp_s_ms.setSuffix("ms")
        self.sp_e_ms = QSpinBox()
        self.sp_e_ms.setRange(100, 36_000_000)
        self.sp_e_ms.setSuffix("ms")
        self.sp_s_ms.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "start_ms", int(v))))
        self.sp_e_ms.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "end_ms", max(r.start_ms + 200, int(v)))))
        t_row.addWidget(self.sp_s_ms, 1)
        t_row.addWidget(QLabel("→"))
        t_row.addWidget(self.sp_e_ms, 1)
        sec_time.content_layout.addLayout(t_row)
        lay.addWidget(sec_time)

        # ---- Nhóm 5: NÂNG CAO (OCR, Preset 12 mẫu, Hình dạng, Keyframe, Xem thử 3–5s, Hàng loạt — mặc định thu gọn) ----
        sec_adv = AccordionSection("chesub_adv", "NÂNG CAO", default_open=False)

        self.lbl_ocr_status = QLabel(ocr_msg)
        self.lbl_ocr_status.setWordWrap(True)
        self.lbl_ocr_status.setStyleSheet(f"font-size: 10px; color: {'#4ade80' if ok_ocr else '#fbbf24'};")
        sec_adv.content_layout.addWidget(self.lbl_ocr_status)

        ocr_row = QHBoxLayout()
        self.scan_mode_combo = QComboBox()
        for code, lbl, _fps in SCAN_MODES:
            self.scan_mode_combo.addItem(lbl, code)
        self.scan_mode_combo.setCurrentIndex(1)
        self.sp_roi_min = QSpinBox()
        self.sp_roi_min.setRange(0, 90)
        self.sp_roi_min.setValue(62)
        self.sp_roi_min.setSuffix("%")
        self.sp_roi_max = QSpinBox()
        self.sp_roi_max.setRange(10, 100)
        self.sp_roi_max.setValue(99)
        self.sp_roi_max.setSuffix("%")
        ocr_row.addWidget(self.scan_mode_combo, 1)
        ocr_row.addWidget(self.sp_roi_min)
        ocr_row.addWidget(self.sp_roi_max)
        sec_adv.content_layout.addLayout(ocr_row)

        self.chk_only_detected = QCheckBox("Chỉ che khi phát hiện có phụ đề")
        self.chk_only_detected.toggled.connect(lambda v: self._mutate(lambda r: setattr(r, "only_when_detected", v)))
        sec_adv.content_layout.addWidget(self.chk_only_detected)

        sh_row = QHBoxLayout()
        self.shape_combo = QComboBox()
        for code, lbl in MASK_SHAPES:
            self.shape_combo.addItem(lbl, code)
        self.shape_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "shape", str(self.shape_combo.currentData()))))
        btn_kf = QPushButton("◆ Keyframe")
        btn_kf.clicked.connect(self._add_keyframe_now)
        sh_row.addWidget(self.shape_combo, 1)
        sh_row.addWidget(btn_kf)
        sec_adv.content_layout.addLayout(sh_row)

        # 12 Preset có sẵn + Lưu/Xuất/Nhập
        pre_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        btn_ap_pre = QPushButton("Áp mẫu")
        btn_ap_pre.clicked.connect(self._apply_selected_preset)
        btn_sv_pre = QPushButton("Lưu")
        btn_sv_pre.clicked.connect(self._save_custom_preset)
        pre_row.addWidget(self.preset_combo, 1)
        pre_row.addWidget(btn_ap_pre)
        pre_row.addWidget(btn_sv_pre)
        sec_adv.content_layout.addLayout(pre_row)
        self._reload_presets()

        act_row = QHBoxLayout()
        btn_prev = QPushButton("▶ Xem thử 4s")
        btn_prev.clicked.connect(self.preview_3s_requested.emit)
        btn_all = QPushButton("Áp tất cả video")
        btn_all.clicked.connect(self.apply_all_videos_requested.emit)
        act_row.addWidget(btn_prev, 1)
        act_row.addWidget(btn_all, 1)
        sec_adv.content_layout.addLayout(act_row)

        lay.addWidget(sec_adv)
        lay.addStretch()
        root.addWidget(make_compact_scroll(inner), 1)

        # ---- Footer cố định 48px đồng bộ ----
        footer = CompactPanelFooter()
        footer.reset_clicked.connect(self._reset_selected_defaults)
        footer.apply_clicked.connect(self.apply_clicked.emit)
        root.addWidget(footer)

        self._update_contextual_fields("gaussian_blur")

    def _mini_spin(self, prefix: str, mn: float, mx: float, suf: str, slot) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(mn, mx)
        sp.setDecimals(1)
        sp.setSingleStep(0.5)
        sp.setPrefix(prefix)
        sp.setSuffix(suf)
        sp.setFixedHeight(26)
        sp.valueChanged.connect(slot)
        return sp

    # ==================================================================
    # Public API (tương thích 100% với ReviewView & test_sub_mask)
    # ==================================================================

    def regions(self) -> list[SubMaskRegion]:
        return self._regions if self._master_enabled else []

    def all_regions(self) -> list[SubMaskRegion]:
        return self._regions

    def set_regions(self, regions: list[SubMaskRegion], select_id: str = "") -> None:
        self._regions = list(regions)
        self._selected_id = select_id or (self._regions[0].region_id if self._regions else "")
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_region(self, region_id: str) -> None:
        self._selected_id = region_id
        self._suppress = True
        idx = self.region_combo.findData(region_id)
        if idx >= 0:
            self.region_combo.setCurrentIndex(idx)
        self._suppress = False
        self._sync_ui_from_selected()

    def selected_region(self) -> SubMaskRegion | None:
        for r in self._regions:
            if r.region_id == self._selected_id:
                return r
        return None

    def _push_undo(self) -> None:
        self._undo_stack.append([r.to_dict() for r in self._regions])
        if len(self._undo_stack) > 30:
            self._undo_stack.pop(0)

    def undo(self) -> None:
        if not self._undo_stack:
            return
        prev = self._undo_stack.pop()
        self._regions = [SubMaskRegion.from_dict(d) for d in prev]
        if self._regions and not any(r.region_id == self._selected_id for r in self._regions):
            self._selected_id = self._regions[0].region_id
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def add_region(self, x: float = 0.08, y: float = 0.82, w: float = 0.84, h: float = 0.14, name: str | None = None) -> SubMaskRegion:
        self._push_undo()
        reg = SubMaskRegion(
            name=name or f"Vùng che {len(self._regions) + 1}",
            x=x,
            y=y,
            w=w,
            h=h,
            start_ms=0,
            end_ms=max(5000, self._video_duration_ms),
        )
        self._regions.append(reg)
        self._selected_id = reg.region_id
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(reg.region_id)
        self.regions_changed.emit()
        return reg

    def duplicate_region(self, region_id: str | None = None) -> None:
        target = next((r for r in self._regions if r.region_id == (region_id or self._selected_id)), None)
        if not target:
            return
        self._push_undo()
        dup = target.clone()
        dup.y = max(0.0, dup.y - 0.06)
        self._regions.append(dup)
        self._selected_id = dup.region_id
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(dup.region_id)
        self.regions_changed.emit()

    def delete_region(self, region_id: str | None = None) -> None:
        rid = region_id or self._selected_id
        if not rid:
            return
        self._push_undo()
        self._regions = [r for r in self._regions if r.region_id != rid]
        self._selected_id = self._regions[0].region_id if self._regions else ""
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)
        self.regions_changed.emit()

    # ==================================================================
    # Contextual Visibility & Internal Slots
    # ==================================================================

    def _update_contextual_fields(self, mode: str) -> None:
        """Chỉ hiển thị các thông số thực sự liên quan đến phương pháp Che Sub đang chọn."""
        self.sl_blur.setVisible(mode in {"gaussian_blur", "box_blur", "dark_translucent", "glassmorphism", "mask_and_vietsub"})
        self.row_mosaic.setVisible(mode in {"mosaic", "pixelate"})
        self.w_colors.setVisible(mode in {"solid_color", "gradient_color", "dark_translucent", "mask_and_vietsub"})
        self.btn_col2.setVisible(mode == "gradient_color")
        self.w_png.setVisible(mode == "custom_png")
        self.w_ai.setVisible(mode in {"ai_inpaint", "video_inpaint"})
        self.w_vietsub.setVisible(mode == "mask_and_vietsub")

    def _on_mode_changed(self) -> None:
        mode = str(self.mode_combo.currentData() or "gaussian_blur")
        self._update_contextual_fields(mode)
        self._mutate(lambda r: setattr(r, "mode", mode))

    def _on_master_toggled(self, checked: bool) -> None:
        self._master_enabled = checked
        self.regions_changed.emit()

    def _mutate(self, fn: Any) -> None:
        if self._suppress:
            return
        r = self.selected_region()
        if not r or r.locked:
            return
        fn(r)
        self.regions_changed.emit()

    def _on_w_changed(self, v: float) -> None:
        if self._suppress:
            return
        r = self.selected_region()
        if not r or r.locked:
            return
        nw = v / 100.0
        if self._lock_ratio and r.w > 0.01:
            ratio = nw / r.w
            r.h = max(0.02, min(1.0 - r.y, round(r.h * ratio, 4)))
            self._suppress = True
            self.sp_h.setValue(r.h * 100.0)
            self._suppress = False
        r.w = nw
        self.regions_changed.emit()

    def _on_h_changed(self, v: float) -> None:
        if self._suppress:
            return
        r = self.selected_region()
        if not r or r.locked:
            return
        nh = v / 100.0
        if self._lock_ratio and r.h > 0.01:
            ratio = nh / r.h
            r.w = max(0.02, min(1.0 - r.x, round(r.w * ratio, 4)))
            self._suppress = True
            self.sp_w.setValue(r.w * 100.0)
            self._suppress = False
        r.h = nh
        self.regions_changed.emit()

    def _align_mask(self, where: str) -> None:
        r = self.selected_region()
        if not r or r.locked:
            return
        if where == "left":
            r.x = 0.0
        elif where == "hcenter":
            r.x = round(max(0.0, (1.0 - r.w) * 0.5), 4)
        elif where == "right":
            r.x = round(max(0.0, 1.0 - r.w), 4)
        elif where == "top":
            r.y = 0.02
        elif where == "bottom":
            r.y = round(max(0.0, 0.98 - r.h), 4)
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _on_feather_all(self, v: float) -> None:
        self._mutate(
            lambda r: (
                setattr(r, "feather", v),
                setattr(r, "feather_top", v),
                setattr(r, "feather_bottom", v),
                setattr(r, "feather_left", v),
                setattr(r, "feather_right", v),
            )
        )

    def _refresh_combo(self) -> None:
        self._suppress = True
        self.region_combo.clear()
        for r in self._regions:
            p = ("🔒 " if r.locked else "") + ("👁 " if r.visible else "🚫 ")
            self.region_combo.addItem(f"{p}{r.name}", r.region_id)
        idx = self.region_combo.findData(self._selected_id)
        if idx >= 0:
            self.region_combo.setCurrentIndex(idx)
        self._suppress = False

    def _sync_ui_from_selected(self) -> None:
        r = self.selected_region()
        self._suppress = True
        if r is None:
            self._suppress = False
            return
        mi = self.mode_combo.findData(r.mode)
        if mi >= 0:
            self.mode_combo.setCurrentIndex(mi)
        self._update_contextual_fields(r.mode)
        si = self.shape_combo.findData(r.shape)
        if si >= 0:
            self.shape_combo.setCurrentIndex(si)
        ai = self.ai_qual_combo.findData(r.ai_quality)
        if ai >= 0:
            self.ai_qual_combo.setCurrentIndex(ai)
        self.vietsub_edit.setText(r.vietsub_text)
        self.chk_only_detected.setChecked(r.only_when_detected)
        self.sp_x.setValue(r.x * 100.0)
        self.sp_y.setValue(r.y * 100.0)
        self.sp_w.setValue(r.w * 100.0)
        self.sp_h.setValue(r.h * 100.0)
        self.sl_blur.setValue(r.blur_strength)
        self.sl_op.setValue(r.opacity)
        self.sl_feather.setValue(r.feather_top)
        self.sl_rad.setValue(r.corner_radius)
        self.sl_pad.setValue(r.padding)
        self.row_mosaic.setValue(r.mosaic_size)
        self.btn_col1.setColor(r.color1)
        self.btn_col2.setColor(r.color2)
        self.chk_full_vid.setChecked(r.apply_full_video)
        self.sp_s_ms.setValue(r.start_ms)
        self.sp_e_ms.setValue(r.end_ms)
        self._suppress = False

    def _on_combo_changed(self, idx: int) -> None:
        if self._suppress or idx < 0:
            return
        self._selected_id = str(self.region_combo.itemData(idx) or "")
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)

    def _toggle_lock(self) -> None:
        r = self.selected_region()
        if r:
            r.locked = not r.locked
            self._refresh_combo()
            self.regions_changed.emit()

    def _toggle_visible(self) -> None:
        r = self.selected_region()
        if r:
            r.visible = not r.visible
            self._refresh_combo()
            self.regions_changed.emit()

    def _pick_png(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn hình ảnh PNG che phụ đề", "", "Ảnh PNG/WebP (*.png *.webp *.jpg)")
        if path:
            self._mutate(lambda r: setattr(r, "png_path", path))

    def _emit_auto_detect(self) -> None:
        code = str(self.scan_mode_combo.currentData() or "standard")
        y_min = min(self.sp_roi_min.value(), self.sp_roi_max.value() - 5) / 100.0
        y_max = max(self.sp_roi_max.value(), self.sp_roi_min.value() + 5) / 100.0
        self.auto_detect_requested.emit(code, y_min, y_max)

    def _emit_center_vietsub(self) -> None:
        r = self.selected_region()
        if r:
            self.center_vietsub_requested.emit(r)

    def _add_keyframe_now(self) -> None:
        r = self.selected_region()
        if not r:
            return
        self._push_undo()
        t = self._current_time_ms
        for prop, val in (("x", r.x), ("y", r.y), ("w", r.w), ("h", r.h), ("opacity", r.opacity)):
            kfs = [k for k in r.keyframes.get(prop, []) if abs(k.time_ms - t) > 40]
            kfs.append(SubMaskKeyframe(time_ms=t, value=val))
            kfs.sort(key=lambda k: k.time_ms)
            r.keyframes[prop] = kfs
        self.regions_changed.emit()

    def _reload_presets(self) -> None:
        self.preset_combo.clear()
        for p in self.preset_lib.all_presets():
            self.preset_combo.addItem(f"{'★ ' if p.is_custom else ''}{p.name}", p.preset_id)

    def _apply_selected_preset(self) -> None:
        pid = str(self.preset_combo.currentData() or "")
        preset = next((p for p in self.preset_lib.all_presets() if p.preset_id == pid), None)
        if not preset:
            return
        self._push_undo()
        r = self.selected_region()
        if r is None:
            reg = preset.region.clone(preset.name)
            reg.end_ms = max(5000, self._video_duration_ms)
            self._regions.append(reg)
            self._selected_id = reg.region_id
        else:
            src = preset.region
            for attr in ("x", "y", "w", "h", "mode", "shape", "blur_strength", "opacity", "corner_radius", "padding", "mosaic_size", "color1", "color2", "feather_top", "feather_bottom", "feather_left", "feather_right"):
                setattr(r, attr, getattr(src, attr))
        self._refresh_combo()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _save_custom_preset(self) -> None:
        r = self.selected_region()
        if not r:
            return
        name, ok = QInputDialog.getText(self, "Lưu mẫu vùng che", "Tên mẫu:", text=f"Mẫu {r.name}")
        if ok and name.strip():
            self.preset_lib.save_custom(name.strip(), r)
            self._reload_presets()

    def _reset_selected_defaults(self) -> None:
        r = self.selected_region()
        if not r:
            return
        self._push_undo()
        d = SubMaskRegion(name=r.name)
        for attr in ("x", "y", "w", "h", "rotation", "shape", "mode", "blur_strength", "opacity", "feather_top", "feather_bottom", "feather_left", "feather_right", "corner_radius", "padding", "mosaic_size"):
            setattr(r, attr, getattr(d, attr))
        self._sync_ui_from_selected()
        self.regions_changed.emit()
