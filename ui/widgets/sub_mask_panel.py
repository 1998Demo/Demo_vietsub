from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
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
from ui.widgets.text_studio.text_panel import ColorPickButton, SliderSpinBox


class SubMaskPanel(QWidget):
    """Bảng điều khiển CHE SUB PRO bên phải màn hình (Dark Mode đen đỏ #111113 / #FF1744)."""

    regions_changed = Signal()
    selection_changed = Signal(str)
    draw_mode_toggled = Signal(bool)
    auto_detect_requested = Signal(str, float, float)  # (scan_mode, roi_y_min, roi_y_max)
    preview_3s_requested = Signal()
    apply_all_videos_requested = Signal()
    center_vietsub_requested = Signal(object)  # SubMaskRegion
    apply_clicked = Signal()
    close_requested = Signal()

    def __init__(self, preset_storage: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SubMaskPanel")
        self.preset_lib = SubMaskPresetLibrary(storage_path=preset_storage)
        self._regions: list[SubMaskRegion] = []
        self._selected_id: str = ""
        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[list[dict[str, Any]]] = []
        self._suppress = False
        self._master_enabled = True

        self.setMinimumWidth(300)
        self.setStyleSheet(
            "QWidget#SubMaskPanel { background-color: #111113; border-left: 1px solid #2b2328; }"
            "QGroupBox { border: 1px solid #2a242c; border-radius: 8px; margin-top: 8px; padding-top: 10px; font-weight: 600; color: #f4f4f5; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #ff8a9e; }"
            "QPushButton { background-color: #1a1a22; border: 1px solid #2d2d38; border-radius: 6px; color: #e4e4e7; padding: 4px 8px; font-size: 11px; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; background-color: rgba(255, 23, 68, 0.16); }"
            "QPushButton:checked { background-color: rgba(255, 23, 68, 0.28); border-color: #FF1744; color: #ffffff; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(6)

        # ---- Header ----
        hdr = QHBoxLayout()
        ico = QLabel()
        ico.setPixmap(make_svg_icon("review", "#FF1744", 18).pixmap(18, 18))
        title = QLabel("<b>CHE SUB PRO (AI)</b>")
        title.setStyleSheet("font-size: 13px; color: #ffffff;")
        self.chk_master = QCheckBox("Bật")
        self.chk_master.setChecked(True)
        self.chk_master.setToolTip("Bật / Tắt toàn bộ hiệu ứng Che Sub")
        self.chk_master.toggled.connect(self._on_master_toggled)
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(26, 24)
        btn_close.clicked.connect(self.close_requested.emit)
        hdr.addWidget(ico)
        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(self.chk_master)
        hdr.addWidget(btn_close)
        root.addLayout(hdr)

        # ---- Thanh cuộn nội dung ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 4, 2)
        lay.setSpacing(8)

        # 1. Thao tác nhanh + Vẽ trực tiếp + Hoàn tác
        top_btns = QHBoxLayout()
        btn_add = QPushButton("+ Thêm vùng che")
        btn_add.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 7px; color: #ffffff; font-weight: 700; padding: 6px 10px; }"
            "QPushButton:hover { background-color: #ff3358; }"
        )
        btn_add.clicked.connect(lambda: self.add_region())
        self.btn_draw = QPushButton("✏ Vẽ trên Video")
        self.btn_draw.setCheckable(True)
        self.btn_draw.setToolTip("Dùng chuột kéo vẽ trực tiếp vùng che lên màn hình Video Preview")
        self.btn_draw.toggled.connect(self.draw_mode_toggled.emit)
        btn_undo = QPushButton("↶")
        btn_undo.setFixedWidth(30)
        btn_undo.setToolTip("Hoàn tác (Ctrl+Z)")
        btn_undo.clicked.connect(self.undo)
        top_btns.addWidget(btn_add, 1)
        top_btns.addWidget(self.btn_draw, 1)
        top_btns.addWidget(btn_undo)
        lay.addLayout(top_btns)

        # 2. Tự động phát hiện phụ đề AI (PP-OCRv4)
        grp_ocr = QGroupBox("Tự động phát hiện phụ đề (AI OCR)")
        ol = QVBoxLayout(grp_ocr)
        ol.setSpacing(5)
        ok_ocr, ocr_msg = get_ocr_model_status()
        self.lbl_ocr_status = QLabel(ocr_msg)
        self.lbl_ocr_status.setWordWrap(True)
        self.lbl_ocr_status.setStyleSheet(f"font-size: 10px; color: {'#4ade80' if ok_ocr else '#fbbf24'};")
        ol.addWidget(self.lbl_ocr_status)

        ocr_r1 = QHBoxLayout()
        self.scan_mode_combo = QComboBox()
        for code, lbl, _fps in SCAN_MODES:
            self.scan_mode_combo.addItem(lbl, code)
        self.scan_mode_combo.setCurrentIndex(1)
        self.btn_detect = QPushButton("🔍 Quét phụ đề AI")
        self.btn_detect.setEnabled(ok_ocr)
        self.btn_detect.clicked.connect(self._emit_auto_detect)
        ocr_r1.addWidget(self.scan_mode_combo, 1)
        ocr_r1.addWidget(self.btn_detect)
        ol.addLayout(ocr_r1)

        roi_row = QHBoxLayout()
        roi_row.addWidget(QLabel("Vùng quét Y:"))
        self.sp_roi_min = QSpinBox()
        self.sp_roi_min.setRange(0, 90)
        self.sp_roi_min.setValue(62)
        self.sp_roi_min.setSuffix("%")
        self.sp_roi_max = QSpinBox()
        self.sp_roi_max.setRange(10, 100)
        self.sp_roi_max.setValue(99)
        self.sp_roi_max.setSuffix("%")
        roi_row.addWidget(self.sp_roi_min)
        roi_row.addWidget(QLabel("→"))
        roi_row.addWidget(self.sp_roi_max)
        ol.addLayout(roi_row)

        self.chk_only_detected = QCheckBox("Chỉ che khi phát hiện có phụ đề (tự ẩn khi trống)")
        self.chk_only_detected.toggled.connect(lambda v: self._mutate(lambda r: setattr(r, "only_when_detected", v)))
        ol.addWidget(self.chk_only_detected)
        lay.addWidget(grp_ocr)

        # 3. Danh sách vùng che
        grp_list = QGroupBox("Danh sách vùng che")
        ll = QVBoxLayout(grp_list)
        ll.setSpacing(4)
        self.region_list = QListWidget()
        self.region_list.setMaximumHeight(105)
        self.region_list.currentRowChanged.connect(self._on_list_row_changed)
        ll.addWidget(self.region_list)

        lbtns = QHBoxLayout()
        for txt, slot in (
            ("Đổi tên", self._rename_selected),
            ("Nhân bản", lambda: self.duplicate_region()),
            ("Khóa", self._toggle_lock),
            ("Ẩn/Hiện", self._toggle_visible),
            ("Xóa", lambda: self.delete_region()),
        ):
            b = QPushButton(txt)
            b.clicked.connect(slot)
            lbtns.addWidget(b)
        ll.addLayout(lbtns)
        lay.addWidget(grp_list)

        # 4. Phương pháp che (13 chế độ + AI Inpainting + Vietsub)
        grp_mode = QGroupBox("Phương pháp che & AI Inpainting")
        mf = QFormLayout(grp_mode)
        mf.setSpacing(5)

        self.mode_combo = QComboBox()
        for code, lbl in MASK_MODES:
            self.mode_combo.addItem(lbl, code)
        self.mode_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "mode", str(self.mode_combo.currentData()))))
        mf.addRow("Chế độ:", self.mode_combo)

        self.shape_combo = QComboBox()
        for code, lbl in MASK_SHAPES:
            self.shape_combo.addItem(lbl, code)
        self.shape_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "shape", str(self.shape_combo.currentData()))))
        mf.addRow("Hình dạng:", self.shape_combo)

        self.ai_qual_combo = QComboBox()
        for code, lbl in AI_QUALITY_MODES:
            self.ai_qual_combo.addItem(lbl, code)
        self.ai_qual_combo.setCurrentIndex(1)
        self.ai_qual_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "ai_quality", str(self.ai_qual_combo.currentData()))))
        mf.addRow("Chất lượng AI:", self.ai_qual_combo)

        inp_stat = get_inpaint_model_status()
        stat_txt = f"MI-GAN: {'✓' if inp_stat['migan'][0] else '✗'} · LaMa: {'✓' if inp_stat['lama'][0] else '✗'}"
        lbl_ai_st = QLabel(stat_txt)
        lbl_ai_st.setStyleSheet(f"font-size: 10px; color: {'#4ade80' if (inp_stat['migan'][0] or inp_stat['lama'][0]) else '#fbbf24'};")
        mf.addRow("Model AI:", lbl_ai_st)

        png_row = QHBoxLayout()
        btn_png = QPushButton("Chọn ảnh PNG che...")
        btn_png.clicked.connect(self._pick_png)
        btn_png_clr = QPushButton("Xóa")
        btn_png_clr.clicked.connect(lambda: self._mutate(lambda r: setattr(r, "png_path", "")))
        png_row.addWidget(btn_png, 1)
        png_row.addWidget(btn_png_clr)
        mf.addRow("Ảnh PNG:", png_row)

        self.vietsub_edit = QLineEdit()
        self.vietsub_edit.setPlaceholderText("Nhập phụ đề Việt đồng thời (chế độ 13)...")
        self.vietsub_edit.textChanged.connect(lambda t: self._mutate(lambda r: setattr(r, "vietsub_text", t)))
        mf.addRow("Phụ đề Việt:", self.vietsub_edit)

        btn_center_sub = QPushButton("Căn phụ đề tiếng Việt vào giữa vùng che")
        btn_center_sub.clicked.connect(self._emit_center_vietsub)
        mf.addRow(btn_center_sub)
        lay.addWidget(grp_mode)

        # 5. Vị trí & Kích thước
        grp_pos = QGroupBox("Vị trí & Kích thước (Tỷ lệ video gốc)")
        pf = QFormLayout(grp_pos)
        pf.setSpacing(5)
        self.sl_x = SliderSpinBox(0, 100, 0.5, 1, "%")
        self.sl_y = SliderSpinBox(0, 100, 0.5, 1, "%")
        self.sl_w = SliderSpinBox(2, 100, 0.5, 1, "%")
        self.sl_h = SliderSpinBox(2, 100, 0.5, 1, "%")
        self.sl_rot = SliderSpinBox(0, 360, 1, 0, "°")
        self.sl_x.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "x", v / 100.0)))
        self.sl_y.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "y", v / 100.0)))
        self.sl_w.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "w", v / 100.0)))
        self.sl_h.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "h", v / 100.0)))
        self.sl_rot.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "rotation", v)))
        pf.addRow("Vị trí X:", self.sl_x)
        pf.addRow("Vị trí Y:", self.sl_y)
        pf.addRow("Chiều rộng:", self.sl_w)
        pf.addRow("Chiều cao:", self.sl_h)
        pf.addRow("Góc xoay:", self.sl_rot)
        lay.addWidget(grp_pos)

        # 6. Hiệu ứng, Độ mờ, Feather 4 cạnh & Màu sắc
        grp_fx = QGroupBox("Hiệu ứng, Độ mờ & Làm mềm mép")
        ef = QFormLayout(grp_fx)
        ef.setSpacing(5)
        self.sl_blur = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_op = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_rad = SliderSpinBox(0, 100, 1, 0, " px")
        self.sl_pad = SliderSpinBox(0, 100, 1, 0, " px")
        self.sl_mosaic = SliderSpinBox(2, 64, 1, 0, " px")
        self.sl_blur.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "blur_strength", v)))
        self.sl_op.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "opacity", v)))
        self.sl_rad.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "corner_radius", v)))
        self.sl_pad.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "padding", v)))
        self.sl_mosaic.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "mosaic_size", int(v))))
        ef.addRow("Cường độ mờ:", self.sl_blur)
        ef.addRow("Độ trong suốt:", self.sl_op)
        ef.addRow("Bo góc:", self.sl_rad)
        ef.addRow("Mở rộng Pad:", self.sl_pad)
        ef.addRow("Ô Mosaic:", self.sl_mosaic)

        # Feather 4 cạnh độc lập
        f_row = QHBoxLayout()
        self.sp_ft, self.sp_fb, self.sp_fl, self.sp_fr = QSpinBox(), QSpinBox(), QSpinBox(), QSpinBox()
        for sp, prop, lbl in ((self.sp_ft, "feather_top", "Trên"), (self.sp_fb, "feather_bottom", "Dưới"), (self.sp_fl, "feather_left", "Trái"), (self.sp_fr, "feather_right", "Phải")):
            sp.setRange(0, 100)
            sp.setPrefix(f"{lbl}:")
            sp.valueChanged.connect(lambda v, p=prop: self._mutate(lambda r: setattr(r, p, float(v))))
            f_row.addWidget(sp)
        ef.addRow("Feather 4 cạnh:", f_row)

        col_row = QHBoxLayout()
        self.btn_col1 = ColorPickButton("#0d0d12", "Màu nền 1")
        self.btn_col2 = ColorPickButton("#1f1429", "Màu nền 2 (Gradient)")
        self.btn_col1.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color1", c)))
        self.btn_col2.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color2", c)))
        col_row.addWidget(self.btn_col1)
        col_row.addWidget(self.btn_col2)
        ef.addRow("Màu nền:", col_row)

        self.sl_gang = SliderSpinBox(0, 360, 5, 0, "°")
        self.sl_bri = SliderSpinBox(-100, 100, 1, 0)
        self.sl_con = SliderSpinBox(-100, 100, 1, 0)
        self.sl_sat = SliderSpinBox(-100, 100, 1, 0)
        self.sl_gang.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "gradient_angle", v)))
        self.sl_bri.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "brightness", v)))
        self.sl_con.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "contrast", v)))
        self.sl_sat.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "saturation", v)))
        ef.addRow("Góc Gradient:", self.sl_gang)
        ef.addRow("Độ sáng:", self.sl_bri)
        ef.addRow("Tương phản:", self.sl_con)
        ef.addRow("Độ bão hòa:", self.sl_sat)
        lay.addWidget(grp_fx)

        # 7. Thời gian áp dụng & Keyframe
        grp_time = QGroupBox("Thời gian áp dụng & Keyframe (◆)")
        tf = QFormLayout(grp_time)
        self.chk_full_vid = QCheckBox("Áp dụng cho toàn bộ video")
        self.chk_full_vid.setChecked(True)
        self.chk_full_vid.toggled.connect(lambda v: self._mutate(lambda r: setattr(r, "apply_full_video", v)))
        tf.addRow(self.chk_full_vid)

        t_row = QHBoxLayout()
        self.sp_s_ms = QSpinBox()
        self.sp_s_ms.setRange(0, 36_000_000)
        self.sp_s_ms.setSuffix(" ms")
        self.sp_s_ms.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "start_ms", int(v))))
        self.sp_e_ms = QSpinBox()
        self.sp_e_ms.setRange(100, 36_000_000)
        self.sp_e_ms.setSuffix(" ms")
        self.sp_e_ms.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "end_ms", max(r.start_ms + 200, int(v)))))
        t_row.addWidget(self.sp_s_ms)
        t_row.addWidget(QLabel("→"))
        t_row.addWidget(self.sp_e_ms)
        tf.addRow("Đoạn áp dụng:", t_row)

        btn_kf = QPushButton("◆ Thêm Keyframe vị trí/kích thước/độ mờ tại Playhead")
        btn_kf.clicked.connect(self._add_keyframe_now)
        tf.addRow(btn_kf)
        lay.addWidget(grp_time)

        # 8. Mẫu vùng che có sẵn (12 Preset + Lưu/Đổi tên/Xóa/Xuất/Nhập JSON)
        grp_pre = QGroupBox("Mẫu vùng che (12 Preset có sẵn)")
        prl = QVBoxLayout(grp_pre)
        pr_row1 = QHBoxLayout()
        self.preset_combo = QComboBox()
        btn_apply_pre = QPushButton("Áp dụng mẫu")
        btn_apply_pre.clicked.connect(self._apply_selected_preset)
        pr_row1.addWidget(self.preset_combo, 1)
        pr_row1.addWidget(btn_apply_pre)
        prl.addLayout(pr_row1)

        pr_row2 = QHBoxLayout()
        for txt, fn in (
            ("Lưu mẫu", self._save_custom_preset),
            ("Đổi tên", self._rename_custom_preset),
            ("Xóa", self._delete_custom_preset),
            ("Xuất JSON", self._export_presets),
            ("Nhập JSON", self._import_presets),
        ):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            pr_row2.addWidget(b)
        prl.addLayout(pr_row2)
        lay.addWidget(grp_pre)
        self._reload_presets()

        # 9. Công cụ tiện ích (Xem thử 3-5s, Áp dụng tất cả video, Khôi phục mặc định)
        util_row = QHBoxLayout()
        btn_prev3 = QPushButton("▶ Xem thử 3–5s")
        btn_prev3.setToolTip("Xuất và phát thử nhanh 4 giây quanh vị trí Playhead trước khi xử lý toàn bộ")
        btn_prev3.clicked.connect(self.preview_3s_requested.emit)
        btn_all_v = QPushButton("Áp dụng tất cả video")
        btn_all_v.clicked.connect(self.apply_all_videos_requested.emit)
        btn_reset = QPushButton("Mặc định")
        btn_reset.clicked.connect(self._reset_selected_defaults)
        util_row.addWidget(btn_prev3)
        util_row.addWidget(btn_all_v)
        util_row.addWidget(btn_reset)
        lay.addLayout(util_row)

        lay.addStretch()
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        # ---- Footer cố định ----
        foot = QHBoxLayout()
        self.lbl_count = QLabel("0 vùng che")
        self.lbl_count.setStyleSheet("color: #a1a1aa; font-size: 11px;")
        btn_apply = QPushButton("✓ Áp dụng Che Sub")
        btn_apply.setMinimumHeight(32)
        btn_apply.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 8px; color: #ffffff; font-weight: 700; padding: 0 16px; }"
            "QPushButton:hover { background-color: #ff3358; }"
        )
        btn_apply.clicked.connect(self.apply_clicked.emit)
        foot.addWidget(self.lbl_count)
        foot.addStretch()
        foot.addWidget(btn_apply)
        root.addLayout(foot)

    # ==================================================================
    # Public API & State
    # ==================================================================

    def regions(self) -> list[SubMaskRegion]:
        return self._regions if self._master_enabled else []

    def all_regions(self) -> list[SubMaskRegion]:
        return self._regions

    def set_regions(self, regions: list[SubMaskRegion], select_id: str = "") -> None:
        self._regions = list(regions)
        self._selected_id = select_id or (self._regions[0].region_id if self._regions else "")
        self._refresh_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_region(self, region_id: str) -> None:
        self._selected_id = region_id
        self._suppress = True
        for i in range(self.region_list.count()):
            if self.region_list.item(i).data(Qt.ItemDataRole.UserRole) == region_id:
                self.region_list.setCurrentRow(i)
                break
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
        self._refresh_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def add_region(self, x: float = 0.08, y: float = 0.82, w: float = 0.84, h: float = 0.14, name: str | None = None) -> SubMaskRegion:
        self._push_undo()
        reg = SubMaskRegion(
            name=name or f"Vùng che Sub {len(self._regions) + 1}",
            x=x,
            y=y,
            w=w,
            h=h,
            start_ms=0,
            end_ms=max(5000, self._video_duration_ms),
        )
        self._regions.append(reg)
        self._selected_id = reg.region_id
        self._refresh_list()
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
        self._refresh_list()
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
        self._refresh_list()
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)
        self.regions_changed.emit()

    # ==================================================================
    # Internal Handlers
    # ==================================================================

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

    def _refresh_list(self) -> None:
        self._suppress = True
        self.region_list.clear()
        for r in self._regions:
            p = ("🔒 " if r.locked else "") + ("👁 " if r.visible else "🚫 ")
            item = QListWidgetItem(f"{p}{r.name}")
            item.setData(Qt.ItemDataRole.UserRole, r.region_id)
            self.region_list.addItem(item)
            if r.region_id == self._selected_id:
                self.region_list.setCurrentItem(item)
        self.lbl_count.setText(f"{len(self._regions)} vùng che")
        self._suppress = False

    def _sync_ui_from_selected(self) -> None:
        r = self.selected_region()
        self._suppress = True
        if r is None:
            self._suppress = False
            return
        self._set_combo(self.mode_combo, r.mode)
        self._set_combo(self.shape_combo, r.shape)
        self._set_combo(self.ai_qual_combo, r.ai_quality)
        self.vietsub_edit.setText(r.vietsub_text)
        self.chk_only_detected.setChecked(r.only_when_detected)
        self.sl_x.setValue(r.x * 100.0)
        self.sl_y.setValue(r.y * 100.0)
        self.sl_w.setValue(r.w * 100.0)
        self.sl_h.setValue(r.h * 100.0)
        self.sl_rot.setValue(r.rotation)
        self.sl_blur.setValue(r.blur_strength)
        self.sl_op.setValue(r.opacity)
        self.sl_rad.setValue(r.corner_radius)
        self.sl_pad.setValue(r.padding)
        self.sl_mosaic.setValue(r.mosaic_size)
        self.sp_ft.setValue(int(r.feather_top))
        self.sp_fb.setValue(int(r.feather_bottom))
        self.sp_fl.setValue(int(r.feather_left))
        self.sp_fr.setValue(int(r.feather_right))
        self.btn_col1.setColor(r.color1)
        self.btn_col2.setColor(r.color2)
        self.sl_gang.setValue(r.gradient_angle)
        self.sl_bri.setValue(r.brightness)
        self.sl_con.setValue(r.contrast)
        self.sl_sat.setValue(r.saturation)
        self.chk_full_vid.setChecked(r.apply_full_video)
        self.sp_s_ms.setValue(r.start_ms)
        self.sp_e_ms.setValue(r.end_ms)
        self._suppress = False

    def _set_combo(self, cmb: QComboBox, val: Any) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _on_list_row_changed(self, row: int) -> None:
        if self._suppress or row < 0 or row >= self.region_list.count():
            return
        self._selected_id = str(self.region_list.item(row).data(Qt.ItemDataRole.UserRole) or "")
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)

    def _rename_selected(self) -> None:
        r = self.selected_region()
        if not r:
            return
        name, ok = QInputDialog.getText(self, "Đổi tên vùng che", "Tên mới:", text=r.name)
        if ok and name.strip():
            r.name = name.strip()
            self._refresh_list()
            self.regions_changed.emit()

    def _toggle_lock(self) -> None:
        r = self.selected_region()
        if r:
            r.locked = not r.locked
            self._refresh_list()
            self.regions_changed.emit()

    def _toggle_visible(self) -> None:
        r = self.selected_region()
        if r:
            r.visible = not r.visible
            self._refresh_list()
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
            tag = "★ " if p.is_custom else ""
            self.preset_combo.addItem(f"{tag}{p.name}", p.preset_id)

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
        self._refresh_list()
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

    def _rename_custom_preset(self) -> None:
        pid = str(self.preset_combo.currentData() or "")
        name, ok = QInputDialog.getText(self, "Đổi tên mẫu tùy chỉnh", "Tên mới:")
        if ok and name.strip() and self.preset_lib.rename_custom(pid, name.strip()):
            self._reload_presets()

    def _delete_custom_preset(self) -> None:
        pid = str(self.preset_combo.currentData() or "")
        if self.preset_lib.delete_custom(pid):
            self._reload_presets()

    def _export_presets(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Preset Che Sub JSON", "hvsub_mask_presets.json", "JSON (*.json)")
        if path:
            self.preset_lib.export_json(Path(path))

    def _import_presets(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Preset Che Sub JSON", "", "JSON (*.json)")
        if path:
            self.preset_lib.import_json(Path(path))
            self._reload_presets()

    def _reset_selected_defaults(self) -> None:
        r = self.selected_region()
        if not r:
            return
        self._push_undo()
        d = SubMaskRegion(name=r.name)
        for attr in ("x", "y", "w", "h", "rotation", "shape", "mode", "blur_strength", "opacity", "feather_top", "feather_bottom", "feather_left", "feather_right", "corner_radius", "padding", "mosaic_size", "brightness", "contrast", "saturation"):
            setattr(r, attr, getattr(d, attr))
        self._sync_ui_from_selected()
        self.regions_changed.emit()
