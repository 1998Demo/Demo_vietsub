from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.subtitle_io import load_subtitle
from core.text_engine.animation import (
    IN_ANIMATIONS,
    LOOP_ANIMATIONS,
    MARQUEE_MODES,
    OUT_ANIMATIONS,
)
from core.text_engine.font_manager import FontLibraryManager
from core.text_engine.models import BackgroundSpec, ShadowSpec, StrokeSpec, TextKeyframe, TextLayer
from core.text_engine.presets import PresetLibrary
from core.text_engine.renderer import TextRenderer
from ui.widgets.compact_ui import (
    COMPACT_PANEL_QSS,
    AccordionSection,
    CompactPanelFooter,
    CompactPanelHeader,
    CompactSliderRow,
    make_compact_scroll,
)

ART_EFFECTS: list[tuple[str, str]] = [
    ("none", "Không hiệu ứng"),
    ("3d_extrude", "Chữ nổi 3D (Extrude)"),
    ("gold", "Kim loại Vàng (Gold)"),
    ("silver", "Kim loại Bạc (Silver)"),
    ("chrome", "Kim loại Chrome"),
    ("neon", "Neon phát sáng"),
    ("led", "Chữ LED ma trận"),
    ("fire", "Chữ Lửa rực cháy"),
    ("ice", "Chữ Băng giá"),
    ("light_sweep", "Ánh sáng quét ngang"),
    ("reflection", "Chữ phản chiếu"),
    ("glitch", "Chữ Glitch"),
    ("rgb_split", "Tách màu RGB Split"),
    ("retro", "Chữ Retro cổ điển"),
    ("comic", "Chữ Comic truyện tranh"),
    ("liquid", "Chữ Liquid mềm mại"),
    ("outline_only", "Chữ trong suốt dạng viền"),
    ("arc", "Uốn cong vòng cung"),
    ("circle", "Uốn cong hình tròn"),
    ("wave", "Uốn cong hình sóng"),
    ("perspective", "Đổ bóng phối cảnh"),
]


class SliderSpinBox(QWidget):
    """Giữ lớp tương thích ngược cho các module khác nếu cần."""

    valueChanged = Signal(float)

    def __init__(self, minimum: float, maximum: float, step: float = 1.0, decimals: int = 0, suffix: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._inner = CompactSliderRow("", minimum, maximum, minimum, step, decimals, suffix)
        self._inner.lbl.hide()
        self._inner.valueChanged.connect(self.valueChanged.emit)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._inner)

    def value(self) -> float:
        return self._inner.value()

    def setValue(self, val: float) -> None:
        self._inner.setValue(val)


class ColorPickButton(QPushButton):
    """Ô màu nhỏ gọn có thể nhấp chọn (hiển thị trực tiếp màu + mã HEX)."""

    colorChanged = Signal(str)

    def __init__(self, initial: str = "#ffffff", tooltip: str = "Chọn màu", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = initial
        self.setToolTip(tooltip)
        self.setFixedHeight(24)
        self.setMinimumWidth(56)
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> str:
        return self._color

    def setColor(self, hex_str: str) -> None:
        self._color = hex_str or "#ffffff"
        self._refresh()

    def _refresh(self) -> None:
        c = QColor(self._color)
        fg = "#101012" if c.lightness() > 140 else "#F5F5F5"
        self.setText(self._color.upper())
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._color}; color: {fg}; border: 1px solid #303034; "
            "border-radius: 5px; font-family: Consolas; font-size: 10px; font-weight: 700; min-height: 22px; padding: 0 4px; }"
        )

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Chọn màu sắc")
        if c.isValid():
            self.setColor(c.name())
            self.colorChanged.emit(self._color)


class TextStudioPanel(QWidget):
    """Bảng TEXT Compact UI (340px mặc định, Accordion gọn 5 nhóm, giữ đủ 100% tính năng Text Studio)."""

    layers_changed = Signal()
    selection_changed = Signal(str)
    apply_clicked = Signal()
    close_requested = Signal()
    eyedropper_requested = Signal()
    safe_area_toggled = Signal(bool)
    seek_requested = Signal(int)
    convert_subtitles_requested = Signal()
    subtitle_style_changed = Signal(dict)
    subtitle_text_changed = Signal(str, str)

    def __init__(
        self,
        renderer: TextRenderer | None = None,
        font_manager: FontLibraryManager | None = None,
        preset_library: PresetLibrary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CompactPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(COMPACT_PANEL_QSS)
        self.setMinimumWidth(300)
        self.setMaximumWidth(450)

        self.font_manager = font_manager or FontLibraryManager()
        self.renderer = renderer or TextRenderer(self.font_manager)
        self.preset_library = preset_library or PresetLibrary()

        self._layers: list[TextLayer] = []
        self._selected_id: str = ""
        self._target_mode: str = "subtitle"  # "subtitle" (Phụ đề dịch) | "layer" (Text chèn thêm)
        self._active_sub_cue_id: str = ""
        self._sub_style_base: dict[str, Any] = {}
        self._sub_style_layer: TextLayer = TextLayer(
            name="Phụ đề dịch",
            text="",
            font_family="Be Vietnam Pro",
            font_size=24.0,
            bold=True,
            color1="#FFFFFF",
            strokes=[StrokeSpec(enabled=True, width=2.0, color="#000000")],
            shadow=ShadowSpec(enabled=True, color="#000000", blur=6.0),
            background=BackgroundSpec(enabled=True, color="#000000", radius=6.0, opacity=0.45),
        )
        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[list[dict[str, Any]]] = []
        self._redo_stack: list[list[dict[str, Any]]] = []
        self._suppress = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Header 36px + Undo / Redo ----
        header = CompactPanelHeader("Text", "text_box")
        btn_undo = QPushButton("↶")
        btn_undo.setFixedSize(24, 24)
        btn_undo.setToolTip("Hoàn tác (Ctrl+Z)")
        btn_undo.setStyleSheet("QPushButton { background: transparent; border: none; color: #A1A1AA; padding: 0; min-height: 20px; } QPushButton:hover { color: #F5F5F5; background: #29292D; }")
        btn_undo.clicked.connect(self.undo)
        btn_redo = QPushButton("↷")
        btn_redo.setFixedSize(24, 24)
        btn_redo.setToolTip("Làm lại (Ctrl+Y)")
        btn_redo.setStyleSheet("QPushButton { background: transparent; border: none; color: #A1A1AA; padding: 0; min-height: 20px; } QPushButton:hover { color: #F5F5F5; background: #29292D; }")
        btn_redo.clicked.connect(self.redo)
        header.insert_right_widget(btn_undo)
        header.insert_right_widget(btn_redo)
        header.close_requested.connect(self.close_requested.emit)
        root.addWidget(header)

        # ---- Nội dung cuộn dọc mảnh ----
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)

        # Bộ chọn nhanh đối tượng chỉnh sửa: [Phụ đề dịch] | [Text chèn thêm]
        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        self.btn_target_sub = QPushButton("Phụ đề dịch")
        self.btn_target_layer = QPushButton("Text chèn thêm")
        for b, m in ((self.btn_target_sub, "subtitle"), (self.btn_target_layer, "layer")):
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setStyleSheet(
                "QPushButton { background: #18181D; border: 1px solid #2C2C35; border-radius: 6px; color: #A1A1AA; font-weight: 600; font-size: 11px; }"
                "QPushButton:checked { background: rgba(255, 23, 68, 0.22); border-color: #FF1744; color: #FFFFFF; }"
            )
            b.clicked.connect(lambda _=False, mode=m: self.set_target_mode(mode))
            mode_row.addWidget(b, 1)
        self.btn_target_sub.setChecked(True)
        lay.addLayout(mode_row)

        # Phần trên cùng: [+ Thêm Text] + Dropdown Layer + Nhân bản / Ẩn / Khóa / Xóa
        top_r1 = QHBoxLayout()
        top_r1.setSpacing(4)
        btn_add = QPushButton("+ Thêm Text")
        btn_add.setFixedHeight(28)
        btn_add.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 6px; color: #FFFFFF; font-weight: 700; padding: 0 10px; }"
            "QPushButton:hover { background-color: #FF405F; }"
        )
        btn_add.clicked.connect(lambda: (self.set_target_mode("layer"), self.add_layer()))

        self.layer_combo = QComboBox()
        self.layer_combo.setFixedHeight(28)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_combo_changed)

        top_r1.addWidget(btn_add)
        top_r1.addWidget(self.layer_combo, 1)
        for ico_t, tip, fn in (
            ("⧉", "Nhân bản lớp Text (Ctrl+D)", lambda: self.duplicate_layer()),
            ("👁", "Ẩn / Hiện lớp Text", self._toggle_visible),
            ("🗑", "Xóa lớp Text (Delete)", lambda: self.delete_layer()),
        ):
            b = QPushButton(ico_t)
            b.setFixedSize(26, 26)
            b.setToolTip(tip)
            b.setStyleSheet("QPushButton { padding: 0; min-height: 24px; }")
            b.clicked.connect(fn)
            top_r1.addWidget(b)
        lay.addLayout(top_r1)

        # Ô nhập văn bản cao 64px, tự mở rộng khi nhiều dòng (tối đa 108px)
        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText("Nhập văn bản tiếng Việt đầy đủ dấu...")
        self.text_edit.setFixedHeight(64)
        self.text_edit.textChanged.connect(self._on_text_edited)
        lay.addWidget(self.text_edit)

        # ---- Nhóm 1: PHÔNG CHỮ (mặc định mở) ----
        sec_font = AccordionSection("text_font", "PHÔNG CHỮ", default_open=True, accent_title=True)

        # Hàng 1: Font chữ + Cỡ chữ cùng hàng
        fr1 = QHBoxLayout()
        fr1.setSpacing(5)
        self.font_combo = QComboBox()
        self.font_combo.setFixedHeight(26)
        self.font_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font_combo.setMinimumContentsLength(10)
        self._populate_font_combo()
        self.font_combo.currentIndexChanged.connect(self._on_font_selected)

        self.sp_font_size = QSpinBox()
        self.sp_font_size.setRange(1, 1000)
        self.sp_font_size.setValue(56)
        self.sp_font_size.setSuffix("px")
        self.sp_font_size.setFixedSize(68, 26)
        self.sp_font_size.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "font_size", float(v))))
        fr1.addWidget(self.font_combo, 1)
        fr1.addWidget(self.sp_font_size)
        sec_font.content_layout.addLayout(fr1)

        # Hàng 2: B / I / U / S + Căn lề + Chữ hoa/thường gọn 1 hàng
        fr2 = QHBoxLayout()
        fr2.setSpacing(3)
        self.btn_bold = self._mini_toggle("B", "In đậm", lambda v: self._mutate(lambda ly: setattr(ly, "bold", v)))
        self.btn_italic = self._mini_toggle("I", "In nghiêng", lambda v: self._mutate(lambda ly: setattr(ly, "italic", v)))
        self.btn_under = self._mini_toggle("U", "Gạch chân", lambda v: self._mutate(lambda ly: setattr(ly, "underline", v)))
        self.btn_strike = self._mini_toggle("S", "Gạch ngang", lambda v: self._mutate(lambda ly: setattr(ly, "strikethrough", v)))
        for b in (self.btn_bold, self.btn_italic, self.btn_under, self.btn_strike):
            fr2.addWidget(b)
        fr2.addSpacing(4)
        for ico_a, code_a, tip_a in (("⇤", "left", "Căn trái"), ("↔", "center", "Căn giữa"), ("⇥", "right", "Căn phải")):
            ba = QPushButton(ico_a)
            ba.setFixedSize(24, 24)
            ba.setToolTip(tip_a)
            ba.setStyleSheet("QPushButton { padding: 0; min-height: 22px; }")
            ba.clicked.connect(lambda _=False, c=code_a: self._mutate(lambda ly: setattr(ly, "align_h", c)))
            fr2.addWidget(ba)
        fr2.addSpacing(4)
        for ico_c, mode_c, tip_c in (("AA", "upper", "CHỮ HOA"), ("aa", "lower", "chữ thường"), ("Aa", "title", "Hoa Đầu Từ")):
            bc = QPushButton(ico_c)
            bc.setFixedSize(26, 24)
            bc.setToolTip(tip_c)
            bc.setStyleSheet("QPushButton { padding: 0; min-height: 22px; font-size: 10px; }")
            bc.clicked.connect(lambda _=False, m=mode_c: self._transform_case(m))
            fr2.addWidget(bc)
        fr2.addStretch()
        sec_font.content_layout.addLayout(fr2)

        # Hàng 3: Giãn chữ & Giãn dòng
        self.sl_letter_sp = CompactSliderRow("Giãn chữ", -20, 60, 0, 1, 0, "px")
        self.sl_line_h = CompactSliderRow("Giãn dòng", 0.6, 3.0, 1.2, 0.05, 2, "x")
        self.sl_letter_sp.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "letter_spacing", v)))
        self.sl_line_h.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "line_height", v)))
        sec_font.content_layout.addWidget(self.sl_letter_sp)
        sec_font.content_layout.addWidget(self.sl_line_h)
        lay.addWidget(sec_font)

        # ---- Nhóm 2: MÀU SẮC (2 cột: Chữ+Viền / Nền+Bóng) ----
        sec_col = AccordionSection("text_color", "MÀU SẮC", default_open=True)
        cr1 = QHBoxLayout()
        cr1.setSpacing(6)
        self.btn_color1 = ColorPickButton("#ffffff", "Màu chữ")
        self.btn_st_col1 = ColorPickButton("#000000", "Màu viền chữ")
        self.btn_color1.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly, "color1", c)))
        self.btn_st_col1.colorChanged.connect(lambda c: self._mutate_stroke(lambda s: setattr(s, "color", c)))
        cr1.addWidget(QLabel("Chữ:"))
        cr1.addWidget(self.btn_color1, 1)
        cr1.addWidget(QLabel("Viền:"))
        cr1.addWidget(self.btn_st_col1, 1)
        sec_col.content_layout.addLayout(cr1)

        cr2 = QHBoxLayout()
        cr2.setSpacing(6)
        self.btn_bg_col1 = ColorPickButton("#11101a", "Màu nền sau chữ")
        self.btn_sh_col = ColorPickButton("#000000", "Màu bóng đổ")
        self.btn_bg_col1.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly.background, "enabled", True), setattr(ly.background, "color", c))))
        self.btn_sh_col.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly.shadow, "enabled", True), setattr(ly.shadow, "color", c))))
        btn_eye = QPushButton("💉")
        btn_eye.setFixedSize(26, 24)
        btn_eye.setToolTip("Hút màu trực tiếp từ Video Preview")
        btn_eye.setStyleSheet("QPushButton { padding: 0; min-height: 22px; }")
        btn_eye.clicked.connect(self.eyedropper_requested.emit)
        cr2.addWidget(QLabel("Nền:"))
        cr2.addWidget(self.btn_bg_col1, 1)
        cr2.addWidget(QLabel("Bóng:"))
        cr2.addWidget(self.btn_sh_col, 1)
        cr2.addWidget(btn_eye)
        sec_col.content_layout.addLayout(cr2)
        lay.addWidget(sec_col)

        # ---- Nhóm 3: KIỂU DÁNG (6 Slider dùng chung + Hiệu ứng nghệ thuật) ----
        sec_style = AccordionSection("text_style", "KIỂU DÁNG", default_open=True)
        self.sl_st_width = CompactSliderRow("Độ dày viền", 0, 30, 4, 0.5, 1, "px")
        self.sl_sh_dist = CompactSliderRow("Bóng đổ", 0, 40, 6, 1, 0, "px")
        self.sl_opacity = CompactSliderRow("Trong suốt", 0, 100, 100, 1, 0, "%")
        self.sl_bg_rad = CompactSliderRow("Bo góc nền", 0, 50, 10, 1, 0, "px")
        self.sl_bg_op = CompactSliderRow("Độ mờ nền", 0, 100, 0, 1, 0, "%")
        self.sl_scale = CompactSliderRow("Co giãn chữ", 20, 300, 100, 1, 0, "%")

        self.sl_st_width.valueChanged.connect(lambda v: self._mutate_stroke(lambda s: (setattr(s, "enabled", v > 0.1), setattr(s, "width", v))))
        self.sl_sh_dist.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.shadow, "enabled", v > 0.1), setattr(ly.shadow, "distance", v))))
        self.sl_opacity.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "opacity", v)))
        self.sl_bg_rad.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "radius", v)))
        self.sl_bg_op.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.background, "enabled", v > 1.0), setattr(ly.background, "opacity", v / 100.0))))
        self.sl_scale.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly, "scale_x", v / 100.0), setattr(ly, "scale_y", v / 100.0))))
        for row in (self.sl_st_width, self.sl_sh_dist, self.sl_opacity, self.sl_bg_rad, self.sl_bg_op, self.sl_scale):
            sec_style.content_layout.addWidget(row)

        art_row = QHBoxLayout()
        art_row.addWidget(QLabel("Hiệu ứng:"))
        self.art_combo = QComboBox()
        for code, lbl in ART_EFFECTS:
            self.art_combo.addItem(lbl, code)
        self.art_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "art_effect", str(self.art_combo.currentData()))))
        art_row.addWidget(self.art_combo, 1)
        sec_style.content_layout.addLayout(art_row)
        lay.addWidget(sec_style)

        # ---- Nhóm 4: CHUYỂN ĐỘNG & MẪU CHỮ (mặc định thu gọn) ----
        sec_anim = AccordionSection("text_anim", "CHUYỂN ĐỘNG & MẪU CHỮ", default_open=False)

        pre_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        for p in self.preset_library.all_presets():
            self.preset_combo.addItem(f"[{p.category}] {p.name}", p.preset_id)
        btn_ap_p = QPushButton("Áp mẫu")
        btn_ap_p.clicked.connect(self._apply_preset_combo)
        pre_row.addWidget(self.preset_combo, 1)
        pre_row.addWidget(btn_ap_p)
        sec_anim.content_layout.addLayout(pre_row)

        self.cmb_in = self._labeled_combo("Xuất hiện:", IN_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_in, "name", c)), sec_anim.content_layout)
        self.cmb_loop = self._labeled_combo("Liên tục:", LOOP_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_loop, "name", c)), sec_anim.content_layout)
        self.cmb_out = self._labeled_combo("Biến mất:", OUT_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_out, "name", c)), sec_anim.content_layout)

        self.sl_anim_dur = CompactSliderRow("Thời lượng", 100, 3000, 450, 50, 0, "ms")
        self.sl_anim_dur.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.anim_in, "duration_ms", int(v)), setattr(ly.anim_out, "duration_ms", int(v)))))
        sec_anim.content_layout.addWidget(self.sl_anim_dur)

        # Chữ chạy (Marquee)
        mq_top = QHBoxLayout()
        self.chk_mq_en = QCheckBox("Chữ chạy")
        self.chk_mq_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "enabled", v)))
        self.mq_mode_combo = QComboBox()
        for code, lbl in MARQUEE_MODES:
            self.mq_mode_combo.addItem(lbl, code)
        self.mq_mode_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly.marquee, "mode", str(self.mq_mode_combo.currentData()))))
        mq_top.addWidget(self.chk_mq_en)
        mq_top.addWidget(self.mq_mode_combo, 1)
        sec_anim.content_layout.addLayout(mq_top)

        self.sl_mq_spd = CompactSliderRow("Tốc độ chạy", 10, 1500, 140, 10, 0, "px/s")
        self.sl_mq_spd.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "speed_px_s", v)))
        sec_anim.content_layout.addWidget(self.sl_mq_spd)
        lay.addWidget(sec_anim)

        # ---- Nhóm 5: NÂNG CAO (X/Y, W/H, Xoay, Keyframe, Karaoke, Review Phim — mặc định thu gọn) ----
        sec_adv = AccordionSection("text_adv", "NÂNG CAO", default_open=False)
        xy_row = QHBoxLayout()
        self.sp_px = self._mini_spin("X:", 0, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "pos_x", v / 100.0)))
        self.sp_py = self._mini_spin("Y:", 0, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "pos_y", v / 100.0)))
        xy_row.addWidget(self.sp_px, 1)
        xy_row.addWidget(self.sp_py, 1)
        sec_adv.content_layout.addLayout(xy_row)

        wh_row = QHBoxLayout()
        self.sp_bw = self._mini_spin("W:", 10, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "box_w", v / 100.0)))
        self.sp_bh = self._mini_spin("H:", 6, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "box_h", v / 100.0)))
        wh_row.addWidget(self.sp_bw, 1)
        wh_row.addWidget(self.sp_bh, 1)
        sec_adv.content_layout.addLayout(wh_row)

        self.sl_rot = CompactSliderRow("Góc xoay", 0, 360, 0, 1, 0, "°")
        self.sl_rot.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "rotation", v)))
        sec_adv.content_layout.addWidget(self.sl_rot)

        kar_row = QHBoxLayout()
        self.chk_kar = QCheckBox("Karaoke từng từ")
        self.chk_kar.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.karaoke, "enabled", v)))
        btn_kf = QPushButton("◆ Keyframe")
        btn_kf.clicked.connect(self._add_keyframe_now)
        kar_row.addWidget(self.chk_kar, 1)
        kar_row.addWidget(btn_kf)
        sec_adv.content_layout.addLayout(kar_row)

        rev_r1 = QHBoxLayout()
        btn_imp_sub = QPushButton("Nhập SRT/TXT")
        btn_imp_sub.clicked.connect(self._import_subtitle_to_layers)
        btn_conv_sub = QPushButton("Phụ đề → Text")
        btn_conv_sub.clicked.connect(self.convert_subtitles_requested.emit)
        rev_r1.addWidget(btn_imp_sub, 1)
        rev_r1.addWidget(btn_conv_sub, 1)
        sec_adv.content_layout.addLayout(rev_r1)

        rev_r2 = QHBoxLayout()
        btn_imp_font = QPushButton("+ Nhập font")
        btn_imp_font.clicked.connect(self._import_font_file)
        btn_full = QPushButton("Kéo dài toàn video")
        btn_full.clicked.connect(self._extend_full_video)
        rev_r2.addWidget(btn_imp_font, 1)
        rev_r2.addWidget(btn_full, 1)
        sec_adv.content_layout.addLayout(rev_r2)

        self.chk_safe_area = QCheckBox("Hiển thị vùng an toàn (Safe Area)")
        self.chk_safe_area.toggled.connect(self.safe_area_toggled.emit)
        sec_adv.content_layout.addWidget(self.chk_safe_area)

        lay.addWidget(sec_adv)
        lay.addStretch()
        root.addWidget(make_compact_scroll(inner), 1)

        # ---- Footer cố định 48px đồng bộ ----
        footer = CompactPanelFooter()
        footer.reset_clicked.connect(self._reset_selected_defaults)
        footer.apply_clicked.connect(self.apply_clicked.emit)
        root.addWidget(footer)

    def _mini_toggle(self, txt: str, tip: str, slot) -> QPushButton:
        b = QPushButton(txt)
        b.setCheckable(True)
        b.setFixedSize(24, 24)
        b.setToolTip(tip)
        b.setStyleSheet("QPushButton { padding: 0; min-height: 22px; font-weight: 700; }")
        b.toggled.connect(slot)
        return b

    def _mini_spin(self, prefix: str, mn: float, mx: float, suf: str, slot) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(mn, mx)
        sp.setDecimals(1)
        sp.setSingleStep(1.0)
        sp.setPrefix(prefix)
        sp.setSuffix(suf)
        sp.setFixedHeight(26)
        sp.valueChanged.connect(slot)
        return sp

    def _labeled_combo(self, lbl: str, items: list[tuple[str, str]], on_change, parent_lay: QVBoxLayout) -> QComboBox:
        row = QHBoxLayout()
        row.setSpacing(6)
        lb = QLabel(lbl)
        lb.setFixedWidth(64)
        lb.setStyleSheet("color: #A1A1AA;")
        cmb = QComboBox()
        for code, text in items:
            cmb.addItem(text, code)
        cmb.currentIndexChanged.connect(lambda: on_change(str(cmb.currentData() or "none")))
        row.addWidget(lb)
        row.addWidget(cmb, 1)
        parent_lay.addLayout(row)
        return cmb

    def _populate_font_combo(self) -> None:
        self.font_combo.blockSignals(True)
        self.font_combo.clear()
        for fam in self.font_manager.list_all_families()[:120]:
            self.font_combo.addItem(fam, fam)
        self.font_combo.blockSignals(False)

    # ==================================================================
    # Public API (100% tương thích với ReviewView, Preview & Tests)
    # ==================================================================

    def layers(self) -> list[TextLayer]:
        return self._layers

    def set_layers(self, layers: list[TextLayer], select_id: str = "") -> None:
        self._layers = list(layers)
        if select_id:
            self._selected_id = select_id
        elif self._layers and not any(ly.layer_id == self._selected_id for ly in self._layers):
            self._selected_id = self._layers[0].layer_id
        elif not self._layers:
            self._selected_id = ""
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_layer(self, layer_id: str) -> None:
        self._selected_id = layer_id
        self._suppress = True
        idx = self.layer_combo.findData(layer_id)
        if idx >= 0:
            self.layer_combo.setCurrentIndex(idx)
        self._suppress = False
        self._sync_ui_from_selected()

    def target_mode(self) -> str:
        return self._target_mode

    def set_target_mode(self, mode: str) -> None:
        m = "subtitle" if mode == "subtitle" else "layer"
        self._target_mode = m
        self.btn_target_sub.blockSignals(True)
        self.btn_target_layer.blockSignals(True)
        self.btn_target_sub.setChecked(m == "subtitle")
        self.btn_target_layer.setChecked(m == "layer")
        self.btn_target_sub.blockSignals(False)
        self.btn_target_layer.blockSignals(False)
        self.layer_combo.setEnabled(m == "layer")
        self.text_edit.setPlaceholderText(
            "Sửa trực tiếp lời phụ đề dịch tại vị trí phát..." if m == "subtitle" else "Nhập văn bản tiếng Việt đầy đủ dấu..."
        )
        self._sync_ui_from_selected()

    def sync_active_subtitle(self, cue_id: str, text: str, style: dict[str, Any] | None = None) -> None:
        """Đồng bộ câu phụ đề dịch & kiểu chữ hiện hành vào bảng Text (không làm gián đoạn khi đang gõ)."""
        cue_changed = cue_id != self._active_sub_cue_id
        self._active_sub_cue_id = cue_id or ""
        ly = self._sub_style_layer
        if style:
            self._sub_style_base = dict(style)
            ly.font_family = str(style.get("font_family") or ly.font_family or "Be Vietnam Pro")
            ly.font_size = float(max(10, int(style.get("font_size", ly.font_size or 24))))
            ly.bold = bool(style.get("bold", True))
            ly.italic = bool(style.get("italic", False))
            ly.underline = bool(style.get("underline", False))
            ly.align_h = str(style.get("align", "center") or "center")
            ly.color1 = str(style.get("text_color") or "#FFFFFF")
            ly.background.color = str(style.get("bg_color") or "#000000")
            bg_op_pct = max(0, min(100, int(style.get("bg_opacity_pct", 45))))
            ly.background.enabled = bg_op_pct > 0
            ly.background.opacity = bg_op_pct / 100.0
            ly.background.radius = float(style.get("corner_radius", 6))
            ly.opacity = float(style.get("opacity_pct", 100))
            ly.letter_spacing = float(style.get("letter_spacing", 0.0))
            ly.shadow.enabled = bool(style.get("shadow", True))
            ly.shadow.blur = 6.0 if ly.shadow.enabled else 0.0
            if style.get("shadow_color"):
                ly.shadow.color = str(style["shadow_color"])
            if not ly.strokes:
                ly.strokes.append(StrokeSpec())
            ly.strokes[0].width = float(style.get("outline_width", 2))
            ly.strokes[0].enabled = ly.strokes[0].width > 0.0
            ly.strokes[0].color = str(style.get("outline_color") or "#000000")
        new_txt = text or ""
        text_changed = (ly.text != new_txt)
        if cue_changed or (text_changed and not self.text_edit.hasFocus()):
            ly.text = new_txt
            if self._target_mode == "subtitle":
                self._sync_ui_from_selected()
        elif style and self._target_mode == "subtitle":
            self._sync_ui_from_selected()

    def export_subtitle_style(self) -> dict[str, Any]:
        ly = self._sub_style_layer
        st = dict(self._sub_style_base)
        bg_op_pct = max(0, min(100, int(round((ly.background.opacity if ly.background.enabled else 0.0) * 100.0))))
        st.update({
            "enabled": True,
            "font_family": ly.font_family or "Be Vietnam Pro",
            "font_size": max(10, int(round(ly.font_size))),
            "bold": bool(ly.bold),
            "italic": bool(ly.italic),
            "underline": bool(ly.underline),
            "align": str(ly.align_h or "center"),
            "text_color": str(ly.color1 or "#FFFFFF"),
            "outline_color": str(ly.strokes[0].color if ly.strokes else "#000000"),
            "outline_width": max(0, min(8, int(round(ly.strokes[0].width if (ly.strokes and ly.strokes[0].enabled) else 0)))),
            "shadow": bool(ly.shadow.enabled and float(ly.shadow.blur) > 0.2),
            "shadow_color": str(ly.shadow.color or "#000000"),
            "bg_color": str(ly.background.color or "#000000"),
            "bg_opacity_pct": bg_op_pct,
            "corner_radius": max(0, min(40, int(round(ly.background.radius)))),
            "opacity_pct": max(5, min(100, int(round(ly.opacity)))),
            "letter_spacing": round(float(ly.letter_spacing), 1),
        })
        return st

    def _active_editable_layer(self) -> TextLayer | None:
        if self._target_mode == "subtitle":
            return self._sub_style_layer
        return self.selected_layer()

    def selected_layer(self) -> TextLayer | None:
        for ly in self._layers:
            if ly.layer_id == self._selected_id:
                return ly
        return None

    def _push_undo(self) -> None:
        self._undo_stack.append([ly.to_dict() for ly in self._layers])
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append([ly.to_dict() for ly in self._layers])
        self._layers = [TextLayer.from_dict(d) for d in self._undo_stack.pop()]
        if self._layers and not any(ly.layer_id == self._selected_id for ly in self._layers):
            self._selected_id = self._layers[0].layer_id
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append([ly.to_dict() for ly in self._layers])
        self._layers = [TextLayer.from_dict(d) for d in self._redo_stack.pop()]
        if self._layers and not any(ly.layer_id == self._selected_id for ly in self._layers):
            self._selected_id = self._layers[0].layer_id
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def add_layer(
        self,
        text: str = "Nhập văn bản tiếng Việt...",
        name: str | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
        preset_id: str = "",
    ) -> TextLayer:
        self._push_undo()
        s_ms = self._current_time_ms if start_ms is None else max(0, int(start_ms))
        e_ms = min(max(s_ms + 5000, s_ms + 1000), max(self._video_duration_ms, s_ms + 5000)) if end_ms is None else max(s_ms + 300, int(end_ms))
        idx = len(self._layers) + 1
        layer = TextLayer(name=name or f"Văn bản {idx}", text=text, start_ms=s_ms, end_ms=e_ms, track_id=f"T{((idx - 1) % 3) + 1}", z_index=idx)
        if preset_id:
            for p in self.preset_library.all_presets():
                if p.preset_id == preset_id:
                    p.apply_to(layer)
                    break
        self._layers.append(layer)
        self._selected_id = layer.layer_id
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(layer.layer_id)
        self.layers_changed.emit()
        return layer

    def duplicate_layer(self, layer_id: str | None = None) -> None:
        target = next((ly for ly in self._layers if ly.layer_id == (layer_id or self._selected_id)), None)
        if not target:
            return
        self._push_undo()
        dup = target.clone()
        dup.pos_y = min(0.95, dup.pos_y + 0.05)
        dup.z_index = len(self._layers) + 1
        self._layers.append(dup)
        self._selected_id = dup.layer_id
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(dup.layer_id)
        self.layers_changed.emit()

    def delete_layer(self, layer_id: str | None = None) -> None:
        lid = layer_id or self._selected_id
        if not lid:
            return
        self._push_undo()
        self._layers = [ly for ly in self._layers if ly.layer_id != lid]
        self._selected_id = self._layers[0].layer_id if self._layers else ""
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)
        self.layers_changed.emit()

    def apply_eyedropper_color(self, hex_color: str) -> None:
        self.btn_color1.setColor(hex_color)
        self._mutate(lambda ly: setattr(ly, "color1", hex_color))

    # ==================================================================
    # Internal Handlers
    # ==================================================================

    def _mutate(self, fn: Any) -> None:
        if self._suppress:
            return
        if self._target_mode == "subtitle":
            fn(self._sub_style_layer)
            self.subtitle_style_changed.emit(self.export_subtitle_style())
            return
        ly = self.selected_layer()
        if not ly or ly.locked:
            return
        fn(ly)
        self.layers_changed.emit()

    def _mutate_stroke(self, fn: Any) -> None:
        def _do(ly: TextLayer) -> None:
            if not ly.strokes:
                ly.strokes.append(StrokeSpec())
            fn(ly.strokes[0])

        self._mutate(_do)

    def _refresh_layer_combo(self) -> None:
        self._suppress = True
        self.layer_combo.clear()
        for ly in self._layers:
            p = ("👁 " if ly.visible else "🚫 ") + ly.name
            self.layer_combo.addItem(p, ly.layer_id)
        idx = self.layer_combo.findData(self._selected_id)
        if idx >= 0:
            self.layer_combo.setCurrentIndex(idx)
        self._suppress = False

    def _sync_ui_from_selected(self) -> None:
        ly = self._active_editable_layer()
        self._suppress = True
        if ly is None:
            self.text_edit.setPlainText("")
            self._suppress = False
            return
        if self.text_edit.toPlainText() != ly.text:
            self.text_edit.setPlainText(ly.text)
        fi = self.font_combo.findData(ly.font_family)
        if fi >= 0:
            self.font_combo.setCurrentIndex(fi)
        self.sp_font_size.setValue(int(round(ly.font_size)))
        self.btn_bold.setChecked(ly.bold)
        self.btn_italic.setChecked(ly.italic)
        self.btn_under.setChecked(ly.underline)
        self.btn_strike.setChecked(ly.strikethrough)
        self.sl_letter_sp.setValue(ly.letter_spacing)
        self.sl_line_h.setValue(ly.line_height)
        self.btn_color1.setColor(ly.color1)
        if ly.strokes:
            self.btn_st_col1.setColor(ly.strokes[0].color)
            self.sl_st_width.setValue(ly.strokes[0].width if ly.strokes[0].enabled else 0.0)
        self.btn_bg_col1.setColor(ly.background.color)
        self.btn_sh_col.setColor(ly.shadow.color)
        self.sl_sh_dist.setValue(ly.shadow.distance if ly.shadow.enabled else 0.0)
        self.sl_opacity.setValue(ly.opacity)
        self.sl_bg_rad.setValue(ly.background.radius)
        self.sl_bg_op.setValue(ly.background.opacity * 100.0 if ly.background.enabled else 0.0)
        self.sl_scale.setValue(ly.scale_x * 100.0)
        for cmb, val in (
            (self.art_combo, ly.art_effect),
            (self.cmb_in, ly.anim_in.name),
            (self.cmb_loop, ly.anim_loop.name),
            (self.cmb_out, ly.anim_out.name),
            (self.mq_mode_combo, ly.marquee.mode),
        ):
            idx = cmb.findData(val)
            if idx >= 0:
                cmb.setCurrentIndex(idx)
        self.sl_anim_dur.setValue(ly.anim_in.duration_ms)
        self.chk_mq_en.setChecked(ly.marquee.enabled)
        self.sl_mq_spd.setValue(ly.marquee.speed_px_s)
        self.sp_px.setValue(ly.pos_x * 100.0)
        self.sp_py.setValue(ly.pos_y * 100.0)
        self.sp_bw.setValue(ly.box_w * 100.0)
        self.sp_bh.setValue(ly.box_h * 100.0)
        self.sl_rot.setValue(ly.rotation)
        self.chk_kar.setChecked(ly.karaoke.enabled)
        self._suppress = False

    def _on_layer_combo_changed(self, idx: int) -> None:
        if self._suppress or idx < 0:
            return
        self._selected_id = str(self.layer_combo.itemData(idx) or "")
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)

    def _on_text_edited(self) -> None:
        txt = self.text_edit.toPlainText()
        # Chỉ cập nhật chiều cao khi số dòng thực sự thay đổi để tránh relayout và giật con trỏ khi gõ
        lines = max(2, txt.count("\n") + 1)
        target_h = min(108, max(64, 24 + lines * 18))
        if self.text_edit.height() != target_h:
            self.text_edit.setFixedHeight(target_h)
        if not self._suppress:
            if self._target_mode == "subtitle":
                self._sub_style_layer.text = txt
                if self._active_sub_cue_id:
                    self.subtitle_text_changed.emit(self._active_sub_cue_id, txt)
                return
            self._mutate(lambda ly: setattr(ly, "text", txt))

    def _on_font_selected(self) -> None:
        fam = str(self.font_combo.currentData() or "")
        if fam:
            self.font_manager.mark_used(fam)
            self._mutate(lambda ly: setattr(ly, "font_family", fam))

    def _toggle_visible(self) -> None:
        ly = self.selected_layer()
        if ly:
            ly.visible = not ly.visible
            self._refresh_layer_combo()
            self.layers_changed.emit()

    def _transform_case(self, mode: str) -> None:
        t = self.text_edit.toPlainText()
        self.text_edit.setPlainText(t.upper() if mode == "upper" else (t.lower() if mode == "lower" else t.title()))

    def _apply_preset_combo(self) -> None:
        pid = str(self.preset_combo.currentData() or "")
        preset = next((p for p in self.preset_library.all_presets() if p.preset_id == pid), None)
        if not preset:
            return
        if self._target_mode == "subtitle":
            preset.apply_to(self._sub_style_layer)
            self._sync_ui_from_selected()
            self.subtitle_style_changed.emit(self.export_subtitle_style())
            return
        if not self._layers:
            self.add_layer(preset_id=pid)
            return
        self._push_undo()
        ly = self.selected_layer()
        if ly:
            preset.apply_to(ly)
            self._sync_ui_from_selected()
            self.layers_changed.emit()

    def _add_keyframe_now(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        self._push_undo()
        t = self._current_time_ms
        for prop, val in (("pos_x", ly.pos_x), ("pos_y", ly.pos_y), ("rotation", ly.rotation), ("opacity", ly.opacity)):
            kfs = [k for k in ly.keyframes.get(prop, []) if abs(k.time_ms - t) > 40]
            kfs.append(TextKeyframe(time_ms=t, value=val))
            kfs.sort(key=lambda k: k.time_ms)
            ly.keyframes[prop] = kfs
        self.layers_changed.emit()

    def _import_subtitle_to_layers(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập phụ đề thành Text Layer", "", "Phụ đề (*.srt *.ass *.vtt *.txt)")
        if not path:
            return
        try:
            doc = load_subtitle(Path(path))
            if not doc.segments:
                return
            self._push_undo()
            base_z = len(self._layers)
            for idx, seg in enumerate(doc.segments):
                txt = seg.translated_text.strip() or seg.source_text.strip()
                if txt:
                    self._layers.append(TextLayer(name=f"Sub #{idx + 1}", text=txt, start_ms=seg.start_ms, end_ms=max(seg.start_ms + 400, seg.end_ms), z_index=base_z + idx + 1, pos_y=0.86, font_size=46.0))
            if self._layers:
                self._selected_id = self._layers[-1].layer_id
            self._refresh_layer_combo()
            self._sync_ui_from_selected()
            self.layers_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập phụ đề", str(exc))

    def _import_font_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập file Font chữ", "", "Font (*.ttf *.otf *.woff *.woff2)")
        if path:
            fams = self.font_manager.import_font_file(Path(path))
            if fams:
                self._populate_font_combo()

    def _extend_full_video(self) -> None:
        self._mutate(lambda ly: (setattr(ly, "start_ms", 0), setattr(ly, "end_ms", self._video_duration_ms)))

    def _reset_selected_defaults(self) -> None:
        if self._target_mode == "subtitle":
            self._sub_style_layer = TextLayer(
                name="Phụ đề dịch",
                text=self._sub_style_layer.text,
                font_family="Be Vietnam Pro",
                font_size=24.0,
                bold=True,
                color1="#FFFFFF",
                strokes=[StrokeSpec(enabled=True, width=2.0, color="#000000")],
                shadow=ShadowSpec(enabled=True, color="#000000", blur=6.0),
                background=BackgroundSpec(enabled=True, color="#000000", radius=6.0, opacity=0.45),
            )
            self._sync_ui_from_selected()
            self.subtitle_style_changed.emit(self.export_subtitle_style())
            return
        ly = self.selected_layer()
        if not ly:
            return
        self._push_undo()
        d = TextLayer(name=ly.name, text=ly.text, start_ms=ly.start_ms, end_ms=ly.end_ms)
        d.layer_id = ly.layer_id
        idx = self._layers.index(ly)
        self._layers[idx] = d
        self._sync_ui_from_selected()
        self.layers_changed.emit()
