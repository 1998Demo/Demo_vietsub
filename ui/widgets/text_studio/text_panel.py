from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon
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
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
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
from core.text_engine.models import (
    BackgroundSpec,
    GlowSpec,
    ShadowSpec,
    StrokeSpec,
    TextKeyframe,
    TextLayer,
)
from core.text_engine.presets import PresetLibrary, TextPreset
from core.text_engine.renderer import TextRenderer, default_subtitle_style_dict
from ui.widgets.compact_ui import (
    COMPACT_PANEL_QSS,
    CompactPanelFooter,
    CompactPanelHeader,
    CompactSliderRow,
    make_compact_scroll,
)

# 16+ hiệu ứng văn bản thực tế (đều render vector trực tiếp bởi TextRenderer trên cả Preview và Export)
ART_EFFECTS: list[tuple[str, str]] = [
    ("none", "01. Basic (Cơ bản)"),
    ("outline_only", "02. Outline (Viền rỗng)"),
    ("double_stroke", "03. Double Stroke (Viền kép)"),
    ("neon", "04. Neon phát sáng"),
    ("gold", "05. Metallic Vàng (Gold)"),
    ("silver", "06. Metallic Bạc (Silver)"),
    ("chrome", "07. Chrome phản kim"),
    ("3d_extrude", "08. 3D Extrusion (Chữ nổi 3D)"),
    ("glitch", "09. Glitch kỹ thuật số"),
    ("rgb_split", "10. RGB Split tách kênh"),
    ("retro", "11. Retro cổ điển"),
    ("cinematic", "12. Cinematic điện ảnh"),
    ("comic", "13. Comic truyện tranh"),
    ("highlight", "14. Highlight đánh dấu"),
    ("glass", "15. Glass kính mờ"),
    ("fire", "16. Lửa rực cháy"),
    ("ice", "17. Băng giá"),
    ("led", "18. LED ma trận"),
    ("light_sweep", "19. Ánh sáng quét ngang"),
    ("reflection", "20. Phản chiếu đáy"),
    ("liquid", "21. Liquid mềm mại"),
    ("arc", "22. Uốn cong vòng cung"),
    ("wave", "23. Uốn cong lượn sóng"),
    ("perspective", "24. Đổ bóng phối cảnh"),
]

EFFECT_QUICK_CARDS: list[tuple[str, str, dict[str, Any]]] = [
    ("basic", "Basic", {"art_effect": "none", "color_mode": "solid", "color1": "#FFFFFF", "glow": {"enabled": False}}),
    ("outline", "Outline", {"art_effect": "none", "strokes": [{"enabled": True, "color": "#000000", "width": 5.0}]}),
    ("shadow", "Shadow", {"art_effect": "none", "shadow": {"enabled": True, "color": "#000000", "distance": 6.0, "blur": 8.0, "opacity": 0.85}}),
    ("glow", "Glow", {"art_effect": "none", "glow": {"enabled": True, "color": "#FF1744", "radius": 14.0, "intensity": 0.85, "opacity": 0.9}}),
    ("neon", "Neon", {"art_effect": "neon", "color1": "#22D3EE", "glow": {"enabled": True, "color": "#22D3EE", "radius": 16.0, "intensity": 0.9, "opacity": 0.95}}),
    ("gradient", "Gradient", {"art_effect": "none", "color_mode": "linear", "color1": "#FFF7CC", "color2": "#FACC15", "color3": "#F97316", "gradient_angle": 90.0}),
    ("metallic", "Metallic", {"art_effect": "gold"}),
    ("glitch", "Glitch", {"art_effect": "glitch", "color1": "#FFFFFF"}),
    ("retro", "Retro", {"art_effect": "retro", "color1": "#FDE047"}),
    ("cinematic", "Cinematic", {"art_effect": "cinematic", "letter_spacing": 3.0}),
    ("karaoke", "Karaoke", {"art_effect": "none", "karaoke": {"enabled": True, "active_color": "#FDE047", "inactive_color": "#FFFFFF"}}),
    ("background", "Background", {"art_effect": "none", "background": {"enabled": True, "style": "pill", "color": "#111118", "opacity": 0.78, "radius": 12.0}}),
    ("glass", "Glass", {"art_effect": "glass", "background": {"enabled": True, "style": "glass", "color": "#1E293B", "opacity": 0.55, "radius": 14.0}}),
    ("3d", "3D Extrude", {"art_effect": "3d_extrude", "color1": "#FFFFFF"}),
    ("highlight", "Highlight", {"art_effect": "highlight", "background": {"enabled": True, "style": "highlight", "color": "#FACC15", "opacity": 0.95, "radius": 6.0}}),
    ("double_stroke", "Double Stroke", {"art_effect": "double_stroke", "color1": "#FFFFFF", "color2": "#FF1744", "strokes": [{"enabled": True, "color": "#000000", "width": 4.0}]}),
]

FONT_WEIGHTS: list[tuple[int, str]] = [
    (300, "300 · Nhẹ (Light)"),
    (400, "400 · Thường (Regular)"),
    (500, "500 · Trung bình (Medium)"),
    (600, "600 · Hơi đậm (SemiBold)"),
    (700, "700 · Đậm (Bold)"),
    (800, "800 · Rất đậm (ExtraBold)"),
    (900, "900 · Siêu đậm (Black)"),
]

EASING_MODES: list[tuple[str, str]] = [
    ("ease_out", "Mượt về cuối (Ease Out)"),
    ("ease_in", "Mượt lúc đầu (Ease In)"),
    ("ease_in_out", "Mượt hai đầu (Ease In-Out)"),
    ("linear", "Đều (Linear)"),
    ("bounce", "Nảy (Bounce)"),
]

SCOPE_OPTIONS: list[tuple[str, str]] = [
    ("current", "Câu / lớp đang chọn"),
    ("all_s2", "Toàn bộ phụ đề dịch (S2)"),
    ("all_s1", "Toàn bộ phụ đề gốc (S1)"),
    ("same_speaker", "Các câu cùng nhân vật"),
    ("selected", "Các câu đang chọn"),
    ("all_text", "Toàn bộ Text (T1)"),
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
    """Ô màu nhỏ gọn có thể nhấp chọn trực tiếp (hiển thị màu + mã HEX)."""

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
    """Inspector Văn bản & Phụ đề chuyên nghiệp 6 tab (Nội dung · Kiểu chữ · Hiệu ứng · Chuyển động · Biến đổi · Mẫu chữ).

    Hỗ trợ chỉnh sửa trực tiếp 1-chạm độc lập cho:
    - S2: Phụ đề dịch (từng câu riêng hoặc theo phạm vi)
    - S1: Phụ đề gốc (độc lập hoàn toàn với S2)
    - T1: Text chèn thêm (nhiều lớp độc lập)
    """

    layers_changed = Signal()
    selection_changed = Signal(str)
    apply_clicked = Signal()
    close_requested = Signal()
    eyedropper_requested = Signal()
    safe_area_toggled = Signal(bool)
    seek_requested = Signal(int)
    convert_subtitles_requested = Signal()
    subtitle_style_changed = Signal(dict)  # style dict (legacy & full TextLayer style)
    subtitle_style_scoped = Signal(str, str, dict)  # (scope, track_kind "S2"|"S1", style_dict)
    subtitle_text_changed = Signal(str, str)  # (cue_id, new_translated_text)
    source_subtitle_text_changed = Signal(str, str)  # (cue_id, new_source_text)
    cue_locks_changed = Signal(str, bool, bool, bool)  # (cue_id, content_locked, style_locked, timing_locked)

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
        self.setMinimumWidth(310)
        self.setMaximumWidth(460)

        self.font_manager = font_manager or FontLibraryManager()
        self.renderer = renderer or TextRenderer(self.font_manager)
        self.preset_library = preset_library or PresetLibrary()

        self._layers: list[TextLayer] = []
        self._selected_id: str = ""
        self._target_mode: str = "subtitle"  # "subtitle" (S2) | "source_subtitle" (S1) | "layer" (T1)
        self._active_sub_cue_id: str = ""
        self._active_speaker_id: str = ""
        self._sub_style_base: dict[str, Any] = {}
        self._s1_style_base: dict[str, Any] = {}

        self._sub_style_layer: TextLayer = TextLayer(
            layer_id="s2_active",
            name="Phụ đề dịch (S2)",
            text="",
            track_id="S2",
            layer_type="translated_subtitle",
        )
        self._sub_style_layer.apply_style_dict(default_subtitle_style_dict("S2"))

        self._s1_style_layer: TextLayer = TextLayer(
            layer_id="s1_active",
            name="Phụ đề gốc (S1)",
            text="",
            track_id="S1",
            layer_type="original_subtitle",
        )
        self._s1_style_layer.apply_style_dict(default_subtitle_style_dict("S1"))

        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._custom_presets: list[dict[str, Any]] = []
        self._suppress = False
        self._effect_thumbs_built = False

        self._build_ui()
        self.set_target_mode("subtitle")

    # ==================================================================
    # UI Construction (6 Professional Tabs + Target Switcher + Scope)
    # ==================================================================

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Header 36px + Undo / Redo ----
        header = CompactPanelHeader("Text & Phụ đề", "text_box")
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

        # ---- Thanh chọn đối tượng chỉnh sửa (S2 Phụ đề dịch | S1 Phụ đề gốc | T1 Text) ----
        top_bar = QWidget()
        tb_lay = QVBoxLayout(top_bar)
        tb_lay.setContentsMargins(10, 6, 10, 6)
        tb_lay.setSpacing(6)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        self.btn_target_sub = QPushButton("S2 · Phụ đề dịch")
        self.btn_target_orig = QPushButton("S1 · Chữ gốc")
        self.btn_target_layer = QPushButton("T1 · Text")
        for b, m in (
            (self.btn_target_sub, "subtitle"),
            (self.btn_target_orig, "source_subtitle"),
            (self.btn_target_layer, "layer"),
        ):
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setStyleSheet(
                "QPushButton { background: #18181D; border: 1px solid #2C2C35; border-radius: 6px; color: #A1A1AA; font-weight: 600; font-size: 11px; padding: 0 6px; }"
                "QPushButton:checked { background: rgba(255, 23, 68, 0.24); border-color: #FF1744; color: #FFFFFF; }"
            )
            b.clicked.connect(lambda _=False, mode=m: self.set_target_mode(mode))
            mode_row.addWidget(b, 1)
        tb_lay.addLayout(mode_row)

        # Hàng Scope (Phạm vi áp dụng) cho phụ đề & Text
        scope_row = QHBoxLayout()
        scope_row.setSpacing(4)
        lbl_sc = QLabel("Phạm vi:")
        lbl_sc.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        self.scope_combo = QComboBox()
        self.scope_combo.setFixedHeight(24)
        for code, lbl in SCOPE_OPTIONS:
            self.scope_combo.addItem(lbl, code)
        self.scope_combo.setCurrentIndex(1)  # Mặc định: Toàn bộ phụ đề dịch (S2) hoặc đổi theo ngữ cảnh
        self.btn_apply_scope = QPushButton("Áp phạm vi")
        self.btn_apply_scope.setFixedHeight(24)
        self.btn_apply_scope.setToolTip("Áp dụng kiểu chữ hiện tại cho phạm vi đang chọn (không đổi nội dung & timestamp)")
        self.btn_apply_scope.setStyleSheet(
            "QPushButton { background: #22222B; border: 1px solid #FF1744; border-radius: 5px; color: #FF8A9E; font-weight: 600; font-size: 10.5px; padding: 0 8px; }"
            "QPushButton:hover { background: #FF1744; color: #FFFFFF; }"
        )
        self.btn_apply_scope.clicked.connect(self._apply_current_style_to_scope)
        scope_row.addWidget(lbl_sc)
        scope_row.addWidget(self.scope_combo, 1)
        scope_row.addWidget(self.btn_apply_scope)
        tb_lay.addLayout(scope_row)

        # Thanh Layer T1 (hiện nhanh mọi lúc để tạo/chọn/nhân bản/xóa lớp Text)
        t1_row = QHBoxLayout()
        t1_row.setSpacing(4)
        btn_add = QPushButton("+ Thêm Text")
        btn_add.setFixedHeight(26)
        btn_add.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 6px; color: #FFFFFF; font-weight: 700; padding: 0 9px; font-size: 11px; }"
            "QPushButton:hover { background-color: #FF405F; }"
        )
        btn_add.clicked.connect(lambda: (self.set_target_mode("layer"), self.add_layer()))
        self.layer_combo = QComboBox()
        self.layer_combo.setFixedHeight(26)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_combo_changed)
        t1_row.addWidget(btn_add)
        t1_row.addWidget(self.layer_combo, 1)
        for ico_t, tip, fn in (
            ("⧉", "Nhân bản lớp Text (Ctrl+D)", lambda: self.duplicate_layer()),
            ("👁", "Ẩn / Hiện lớp đang chọn", self._toggle_visible),
            ("🗑", "Xóa lớp Text (Delete)", lambda: self.delete_layer()),
        ):
            b = QPushButton(ico_t)
            b.setFixedSize(24, 24)
            b.setToolTip(tip)
            b.setStyleSheet("QPushButton { padding: 0; min-height: 22px; }")
            b.clicked.connect(fn)
            t1_row.addWidget(b)
        tb_lay.addLayout(t1_row)
        root.addWidget(top_bar)

        # ---- 6 TAB CHUYÊN NGHIỆP ----
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border-top: 1px solid #262630; background: transparent; }"
            "QTabBar::tab { background: #14141A; color: #A1A1AA; border: none; padding: 6px 8px; font-size: 11px; font-weight: 600; }"
            "QTabBar::tab:selected { color: #FFFFFF; border-bottom: 2px solid #FF1744; background: #1B1B24; }"
            "QTabBar::tab:hover { color: #FFFFFF; }"
        )
        self.tabs.addTab(make_compact_scroll(self._build_tab_content()), "Nội dung")
        self.tabs.addTab(make_compact_scroll(self._build_tab_typography()), "Kiểu chữ")
        self.tabs.addTab(make_compact_scroll(self._build_tab_effects()), "Hiệu ứng")
        self.tabs.addTab(make_compact_scroll(self._build_tab_animation()), "Chuyển động")
        self.tabs.addTab(make_compact_scroll(self._build_tab_transform()), "Biến đổi")
        self.tabs.addTab(make_compact_scroll(self._build_tab_presets()), "Mẫu chữ")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # ---- Footer cố định ----
        footer = CompactPanelFooter()
        footer.reset_clicked.connect(self._reset_selected_defaults)
        footer.apply_clicked.connect(self.apply_clicked.emit)
        root.addWidget(footer)

    # ---- TAB 01: NỘI DUNG ----
    def _build_tab_content(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        self.lbl_active_cue_info = QLabel("Đang chỉnh: S2 · Phụ đề dịch")
        self.lbl_active_cue_info.setStyleSheet("color: #FF8A9E; font-size: 11px; font-weight: 700;")
        lay.addWidget(self.lbl_active_cue_info)

        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText("Sửa trực tiếp nội dung tiếng Việt / tiếng Trung...")
        self.text_edit.setMinimumHeight(82)
        self.text_edit.setMaximumHeight(130)
        self.text_edit.textChanged.connect(self._on_text_edited)
        lay.addWidget(self.text_edit)

        # Căn lề & Chữ hoa/thường
        bar = QHBoxLayout()
        bar.setSpacing(4)
        for ico_a, code_a, tip_a in (("⇤ Trái", "left", "Căn trái"), ("↔ Giữa", "center", "Căn giữa"), ("⇥ Phải", "right", "Căn phải")):
            ba = QPushButton(ico_a)
            ba.setFixedHeight(24)
            ba.setToolTip(tip_a)
            ba.clicked.connect(lambda _=False, c=code_a: self._mutate(lambda ly: setattr(ly, "align_h", c)))
            bar.addWidget(ba, 1)
        for ico_c, mode_c, tip_c in (("AA", "upper", "CHỮ HOA"), ("aa", "lower", "chữ thường"), ("Aa", "title", "Hoa Đầu Từ")):
            bc = QPushButton(ico_c)
            bc.setFixedSize(30, 24)
            bc.setToolTip(tip_c)
            bc.clicked.connect(lambda _=False, m=mode_c: self._transform_case(m))
            bar.addWidget(bc)
        lay.addLayout(bar)

        # Tìm và thay thế trực tiếp
        fr_box = QHBoxLayout()
        fr_box.setSpacing(4)
        self.inp_find = QLineEdit()
        self.inp_find.setPlaceholderText("Tìm...")
        self.inp_find.setFixedHeight(25)
        self.inp_replace = QLineEdit()
        self.inp_replace.setPlaceholderText("Thay bằng...")
        self.inp_replace.setFixedHeight(25)
        btn_rep = QPushButton("Thay")
        btn_rep.setFixedHeight(25)
        btn_rep.clicked.connect(self._replace_in_text)
        fr_box.addWidget(self.inp_find, 1)
        fr_box.addWidget(self.inp_replace, 1)
        fr_box.addWidget(btn_rep)
        lay.addLayout(fr_box)

        self.sl_letter_sp = CompactSliderRow("Giãn chữ", -20, 60, 0, 1, 0, "px")
        self.sl_line_h = CompactSliderRow("Giãn dòng", 0.6, 3.0, 1.2, 0.05, 2, "x")
        self.sl_letter_sp.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "letter_spacing", v)))
        self.sl_line_h.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "line_height", v)))
        lay.addWidget(self.sl_letter_sp)
        lay.addWidget(self.sl_line_h)

        self.chk_auto_wrap = QCheckBox("Tự động xuống dòng theo chiều rộng")
        self.chk_auto_wrap.setChecked(True)
        self.chk_auto_wrap.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "auto_wrap", v)))
        lay.addWidget(self.chk_auto_wrap)
        lay.addStretch()
        return w

    # ---- TAB 02: KIỂU CHỮ ----
    def _build_tab_typography(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        # Tìm kiếm phông + Nút nhập .ttf/.otf/.ttc
        fs_row = QHBoxLayout()
        fs_row.setSpacing(4)
        self.inp_font_search = QLineEdit()
        self.inp_font_search.setPlaceholderText("Tìm tên font (Arial, Roboto, Be Vietnam...)")
        self.inp_font_search.setFixedHeight(25)
        self.inp_font_search.textChanged.connect(self._filter_font_combo)
        btn_imp_font = QPushButton("+ Nhập Font")
        btn_imp_font.setFixedHeight(25)
        btn_imp_font.setToolTip("Nhập font từ máy (.ttf, .otf, .ttc)")
        btn_imp_font.clicked.connect(self._import_font_file)
        fs_row.addWidget(self.inp_font_search, 1)
        fs_row.addWidget(btn_imp_font)
        lay.addLayout(fs_row)

        # Dropdown Font (hiển thị đúng mẫu font thực tế)
        self.font_combo = QComboBox()
        self.font_combo.setFixedHeight(28)
        self._populate_font_combo()
        self.font_combo.currentIndexChanged.connect(self._on_font_selected)
        lay.addWidget(self.font_combo)

        # Cỡ chữ: Slider + Ô nhập số (1..1000 px) đồng bộ 2 chiều
        sz_row = QHBoxLayout()
        sz_row.setSpacing(6)
        lbl_sz = QLabel("Cỡ chữ:")
        lbl_sz.setFixedWidth(48)
        self.sl_font_size = QSlider(Qt.Orientation.Horizontal)
        self.sl_font_size.setRange(1, 240)
        self.sl_font_size.setValue(48)
        self.sp_font_size = QSpinBox()
        self.sp_font_size.setRange(1, 1000)
        self.sp_font_size.setValue(48)
        self.sp_font_size.setSuffix("px")
        self.sp_font_size.setFixedSize(72, 26)
        self.sl_font_size.valueChanged.connect(self._on_font_size_slider)
        self.sp_font_size.valueChanged.connect(self._on_font_size_spin)
        sz_row.addWidget(lbl_sz)
        sz_row.addWidget(self.sl_font_size, 1)
        sz_row.addWidget(self.sp_font_size)
        lay.addLayout(sz_row)

        # Độ đậm Font Weight + B / I / U / S
        fw_row = QHBoxLayout()
        fw_row.setSpacing(4)
        self.cmb_font_weight = QComboBox()
        self.cmb_font_weight.setFixedHeight(26)
        for w_val, w_lbl in FONT_WEIGHTS:
            self.cmb_font_weight.addItem(w_lbl, w_val)
        self.cmb_font_weight.setCurrentIndex(4)  # 700 Bold
        self.cmb_font_weight.currentIndexChanged.connect(self._on_font_weight_changed)
        fw_row.addWidget(self.cmb_font_weight, 1)

        self.btn_bold = self._mini_toggle("B", "In đậm", lambda v: self._mutate(lambda ly: setattr(ly, "bold", v)))
        self.btn_italic = self._mini_toggle("I", "In nghiêng", lambda v: self._mutate(lambda ly: setattr(ly, "italic", v)))
        self.btn_under = self._mini_toggle("U", "Gạch chân", lambda v: self._mutate(lambda ly: setattr(ly, "underline", v)))
        self.btn_strike = self._mini_toggle("S", "Gạch ngang", lambda v: self._mutate(lambda ly: setattr(ly, "strikethrough", v)))
        for b in (self.btn_bold, self.btn_italic, self.btn_under, self.btn_strike):
            fw_row.addWidget(b)
        lay.addLayout(fw_row)

        # Màu chữ + Hút màu
        col_row = QHBoxLayout()
        col_row.setSpacing(6)
        col_row.addWidget(QLabel("Màu chữ:"))
        self.btn_color1 = ColorPickButton("#FFFFFF", "Màu chữ chính")
        self.btn_color1.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly, "color1", c)))
        btn_eye = QPushButton("💉 Hút màu")
        btn_eye.setFixedHeight(24)
        btn_eye.clicked.connect(self.eyedropper_requested.emit)
        col_row.addWidget(self.btn_color1, 1)
        col_row.addWidget(btn_eye)
        lay.addLayout(col_row)

        # Độ mờ & Co giãn chữ
        self.sl_opacity = CompactSliderRow("Độ rõ (Opacity)", 0, 100, 100, 1, 0, "%")
        self.sl_scale = CompactSliderRow("Co giãn chữ", 20, 300, 100, 1, 0, "%")
        self.sl_opacity.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "opacity", v)))
        self.sl_scale.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly, "scale_x", v / 100.0), setattr(ly, "scale_y", v / 100.0))))
        lay.addWidget(self.sl_opacity)
        lay.addWidget(self.sl_scale)
        lay.addStretch()
        return w

    # ---- TAB 03: HIỆU ỨNG CHỮ (16+ HIỆU ỨNG THỰC TẾ) ----
    def _build_tab_effects(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        # Bộ sưu tập 16 thẻ hiệu ứng có thumbnail dựng thật bởi TextRenderer
        lbl_fx = QLabel("Chọn nhanh 16 hiệu ứng chữ (áp trực tiếp):")
        lbl_fx.setStyleSheet("color: #E4E4EC; font-weight: 700; font-size: 11px;")
        lay.addWidget(lbl_fx)

        self.effect_gallery = QListWidget()
        self.effect_gallery.setViewMode(QListWidget.ViewMode.IconMode)
        self.effect_gallery.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.effect_gallery.setMovement(QListWidget.Movement.Static)
        self.effect_gallery.setIconSize(QSize(78, 34))
        self.effect_gallery.setGridSize(QSize(88, 52))
        self.effect_gallery.setFixedHeight(118)
        self.effect_gallery.setStyleSheet(
            "QListWidget { background: #111118; border: 1px solid #262632; border-radius: 6px; padding: 3px; }"
            "QListWidget::item { color: #D4D4DC; font-size: 10px; border-radius: 5px; padding: 2px; }"
            "QListWidget::item:selected { background: rgba(255, 23, 68, 0.28); border: 1px solid #FF1744; color: #FFFFFF; }"
        )
        for code, title, _spec in EFFECT_QUICK_CARDS:
            it = QListWidgetItem(title)
            it.setData(Qt.ItemDataRole.UserRole, code)
            self.effect_gallery.addItem(it)
        self.effect_gallery.itemClicked.connect(self._on_effect_card_clicked)
        lay.addWidget(self.effect_gallery)

        # Hiệu ứng nghệ thuật chi tiết
        art_row = QHBoxLayout()
        art_row.addWidget(QLabel("Kiểu hiệu ứng:"))
        self.art_combo = QComboBox()
        for code, lbl in ART_EFFECTS:
            self.art_combo.addItem(lbl, code)
        self.art_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "art_effect", str(self.art_combo.currentData()))))
        art_row.addWidget(self.art_combo, 1)
        lay.addLayout(art_row)

        # A. OUTLINE (VIỀN CHỮ)
        out_hdr = QHBoxLayout()
        self.chk_outline = QCheckBox("Viền chữ (Outline)")
        self.chk_outline.setChecked(True)
        self.chk_outline.toggled.connect(lambda v: self._mutate_stroke(lambda s: setattr(s, "enabled", v)))
        self.btn_st_col1 = ColorPickButton("#000000", "Màu viền chữ")
        self.btn_st_col1.colorChanged.connect(lambda c: self._mutate_stroke(lambda s: setattr(s, "color", c)))
        out_hdr.addWidget(self.chk_outline, 1)
        out_hdr.addWidget(self.btn_st_col1)
        lay.addLayout(out_hdr)

        self.sl_st_width = CompactSliderRow("Độ dày viền", 0, 30, 3.5, 0.5, 1, "px")
        self.sl_st_width.valueChanged.connect(lambda v: self._mutate_stroke(lambda s: (setattr(s, "enabled", v > 0.05), setattr(s, "width", v))))
        lay.addWidget(self.sl_st_width)

        # B. SHADOW (BÓNG ĐỔ)
        sh_hdr = QHBoxLayout()
        self.chk_shadow = QCheckBox("Bóng đổ (Shadow)")
        self.chk_shadow.setChecked(True)
        self.chk_shadow.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "enabled", v)))
        self.btn_sh_col = ColorPickButton("#000000", "Màu bóng đổ")
        self.btn_sh_col.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly.shadow, "enabled", True), setattr(ly.shadow, "color", c))))
        sh_hdr.addWidget(self.chk_shadow, 1)
        sh_hdr.addWidget(self.btn_sh_col)
        lay.addLayout(sh_hdr)

        self.sl_sh_dist = CompactSliderRow("Khoảng cách bóng", 0, 40, 3, 1, 0, "px")
        self.sl_sh_blur = CompactSliderRow("Độ mờ bóng", 0, 30, 5, 1, 0, "px")
        self.sl_sh_op = CompactSliderRow("Độ đậm bóng", 0, 100, 72, 1, 0, "%")
        self.sl_sh_dist.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.shadow, "enabled", v > 0.1 or ly.shadow.blur > 0.1), setattr(ly.shadow, "distance", v))))
        self.sl_sh_blur.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.shadow, "enabled", True), setattr(ly.shadow, "blur", v))))
        self.sl_sh_op.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "opacity", v / 100.0)))
        lay.addWidget(self.sl_sh_dist)
        lay.addWidget(self.sl_sh_blur)
        lay.addWidget(self.sl_sh_op)

        # C. GLOW / NEON
        gl_hdr = QHBoxLayout()
        self.chk_glow = QCheckBox("Phát sáng (Glow / Neon)")
        self.chk_glow.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.glow, "enabled", v)))
        self.btn_glow_col = ColorPickButton("#FF1744", "Màu phát sáng")
        self.btn_glow_col.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly.glow, "enabled", True), setattr(ly.glow, "color", c))))
        gl_hdr.addWidget(self.chk_glow, 1)
        gl_hdr.addWidget(self.btn_glow_col)
        lay.addLayout(gl_hdr)

        self.sl_glow_rad = CompactSliderRow("Bán kính sáng", 0, 40, 12, 1, 0, "px")
        self.sl_glow_int = CompactSliderRow("Cường độ sáng", 0, 100, 70, 1, 0, "%")
        self.sl_glow_rad.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.glow, "enabled", v > 0.1), setattr(ly.glow, "radius", v))))
        self.sl_glow_int.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.glow, "intensity", v / 100.0)))
        lay.addWidget(self.sl_glow_rad)
        lay.addWidget(self.sl_glow_int)

        # D. GRADIENT
        gr_row = QHBoxLayout()
        gr_row.setSpacing(4)
        self.cmb_color_mode = QComboBox()
        for cm_code, cm_lbl in (("solid", "Màu đơn"), ("linear", "Gradient thẳng"), ("radial", "Gradient tròn"), ("rainbow", "Cầu vồng"), ("animated", "Gradient động")):
            self.cmb_color_mode.addItem(cm_lbl, cm_code)
        self.cmb_color_mode.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "color_mode", str(self.cmb_color_mode.currentData()))))
        self.btn_color2 = ColorPickButton("#F43F5E", "Màu chuyển 2")
        self.btn_color2.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly, "color2", c), setattr(ly, "color_mode", "linear" if ly.color_mode == "solid" else ly.color_mode))))
        gr_row.addWidget(self.cmb_color_mode, 1)
        gr_row.addWidget(self.btn_color2)
        lay.addLayout(gr_row)

        self.sl_grad_ang = CompactSliderRow("Góc chuyển màu", 0, 360, 90, 5, 0, "°")
        self.sl_grad_ang.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "gradient_angle", v)))
        lay.addWidget(self.sl_grad_ang)

        # E. BACKGROUND (NỀN CHỮ)
        bg_hdr = QHBoxLayout()
        self.chk_bg = QCheckBox("Nền sau chữ")
        self.chk_bg.setChecked(True)
        self.chk_bg.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "enabled", v)))
        self.btn_bg_col1 = ColorPickButton("#000000", "Màu nền sau chữ")
        self.btn_bg_col1.colorChanged.connect(lambda c: self._mutate(lambda ly: (setattr(ly.background, "enabled", True), setattr(ly.background, "color", c))))
        bg_hdr.addWidget(self.chk_bg, 1)
        bg_hdr.addWidget(self.btn_bg_col1)
        lay.addLayout(bg_hdr)

        self.sl_bg_op = CompactSliderRow("Độ mờ nền", 0, 100, 42, 1, 0, "%")
        self.sl_bg_rad = CompactSliderRow("Bo góc nền", 0, 50, 8, 1, 0, "px")
        self.sl_bg_pad = CompactSliderRow("Đệm nền", 0, 40, 10, 1, 0, "px")
        self.sl_bg_op.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.background, "enabled", v > 0.5), setattr(ly.background, "opacity", v / 100.0))))
        self.sl_bg_rad.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "radius", v)))
        self.sl_bg_pad.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.background, "pad_left", v), setattr(ly.background, "pad_right", v), setattr(ly.background, "pad_top", max(2.0, v * 0.6)), setattr(ly.background, "pad_bottom", max(2.0, v * 0.6)))))
        lay.addWidget(self.sl_bg_op)
        lay.addWidget(self.sl_bg_rad)
        lay.addWidget(self.sl_bg_pad)

        # F. KARAOKE
        kar_row = QHBoxLayout()
        self.chk_kar = QCheckBox("Karaoke (theo mốc)")
        self.chk_kar.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.karaoke, "enabled", v)))
        self.btn_kar_act = ColorPickButton("#FDE047", "Màu chữ đã đọc")
        self.btn_kar_act.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.karaoke, "active_color", c)))
        kar_row.addWidget(self.chk_kar, 1)
        kar_row.addWidget(self.btn_kar_act)
        lay.addLayout(kar_row)
        lay.addStretch()
        return w

    # ---- TAB 04: CHUYỂN ĐỘNG ----
    def _build_tab_animation(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        self.cmb_in = self._labeled_combo("Vào (In):", IN_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_in, "name", c)), lay)
        self.cmb_out = self._labeled_combo("Ra (Out):", OUT_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_out, "name", c)), lay)
        self.cmb_loop = self._labeled_combo("Lặp (Loop):", LOOP_ANIMATIONS, lambda c: self._mutate(lambda ly: setattr(ly.anim_loop, "name", c)), lay)
        self.cmb_easing = self._labeled_combo("Nhịp:", EASING_MODES, lambda c: self._mutate(lambda ly: (setattr(ly.anim_in, "easing", c), setattr(ly.anim_out, "easing", c))), lay)

        self.sl_anim_dur = CompactSliderRow("Thời lượng", 100, 3000, 450, 50, 0, "ms")
        self.sl_anim_delay = CompactSliderRow("Độ trễ", 0, 2000, 0, 50, 0, "ms")
        self.sl_anim_spd = CompactSliderRow("Tốc độ", 0.25, 4.0, 1.0, 0.05, 2, "x")
        self.sl_anim_int = CompactSliderRow("Cường độ", 0.1, 3.0, 1.0, 0.1, 1, "x")
        self.sl_anim_dur.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.anim_in, "duration_ms", int(v)), setattr(ly.anim_out, "duration_ms", int(v)))))
        self.sl_anim_delay.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.anim_in, "delay_ms", int(v))))
        self.sl_anim_spd.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.anim_in, "speed", v), setattr(ly.anim_loop, "speed", v))))
        self.sl_anim_int.valueChanged.connect(lambda v: self._mutate(lambda ly: (setattr(ly.anim_in, "intensity", v), setattr(ly.anim_loop, "intensity", v))))
        for r in (self.sl_anim_dur, self.sl_anim_delay, self.sl_anim_spd, self.sl_anim_int):
            lay.addWidget(r)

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
        lay.addLayout(mq_top)

        self.sl_mq_spd = CompactSliderRow("Tốc độ chạy", 10, 1500, 140, 10, 0, "px/s")
        self.sl_mq_spd.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "speed_px_s", v)))
        lay.addWidget(self.sl_mq_spd)
        lay.addStretch()
        return w

    # ---- TAB 05: BIẾN ĐỔI ----
    def _build_tab_transform(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        xy_row = QHBoxLayout()
        self.sp_px = self._mini_spin("X:", 0, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "pos_x", v / 100.0)))
        self.sp_py = self._mini_spin("Y:", 0, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "pos_y", v / 100.0)))
        xy_row.addWidget(self.sp_px, 1)
        xy_row.addWidget(self.sp_py, 1)
        lay.addLayout(xy_row)

        sxy_row = QHBoxLayout()
        self.sp_sx = self._mini_spin("Scale X:", 10, 400, "%", lambda v: self._mutate(lambda ly: setattr(ly, "scale_x", v / 100.0)))
        self.sp_sy = self._mini_spin("Scale Y:", 10, 400, "%", lambda v: self._mutate(lambda ly: setattr(ly, "scale_y", v / 100.0)))
        sxy_row.addWidget(self.sp_sx, 1)
        sxy_row.addWidget(self.sp_sy, 1)
        lay.addLayout(sxy_row)

        wh_row = QHBoxLayout()
        self.sp_bw = self._mini_spin("W:", 10, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "box_w", v / 100.0)))
        self.sp_bh = self._mini_spin("H:", 6, 100, "%", lambda v: self._mutate(lambda ly: setattr(ly, "box_h", v / 100.0)))
        wh_row.addWidget(self.sp_bw, 1)
        wh_row.addWidget(self.sp_bh, 1)
        lay.addLayout(wh_row)

        self.sl_rot = CompactSliderRow("Góc xoay", -180, 360, 0, 1, 0, "°")
        self.sl_rot.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "rotation", v)))
        lay.addWidget(self.sl_rot)

        flip_row = QHBoxLayout()
        self.chk_flip_h = QCheckBox("Lật ngang")
        self.chk_flip_v = QCheckBox("Lật dọc")
        self.chk_flip_h.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "flip_h", v)))
        self.chk_flip_v.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "flip_v", v)))
        flip_row.addWidget(self.chk_flip_h, 1)
        flip_row.addWidget(self.chk_flip_v, 1)
        lay.addLayout(flip_row)

        self.chk_safe_area = QCheckBox("Hiển thị vùng an toàn (Safe Area)")
        self.chk_safe_area.toggled.connect(self.safe_area_toggled.emit)
        lay.addWidget(self.chk_safe_area)

        btn_kf = QPushButton("◆ Thêm Keyframe tại mốc phát")
        btn_kf.clicked.connect(self._add_keyframe_now)
        lay.addWidget(btn_kf)

        # Trạng thái khóa chủ động do người dùng bật (mặc định mở khóa hoàn toàn!)
        lbl_lk = QLabel("Bảo vệ chống ghi đè khi AI chạy lại:")
        lbl_lk.setStyleSheet("color: #A1A1AA; font-size: 11px; margin-top: 4px;")
        lay.addWidget(lbl_lk)
        self.chk_content_lock = QCheckBox("Khóa nội dung câu này")
        self.chk_style_lock = QCheckBox("Khóa kiểu chữ câu này")
        self.chk_timing_lock = QCheckBox("Khóa mốc thời gian câu này")
        for cb in (self.chk_content_lock, self.chk_style_lock, self.chk_timing_lock):
            cb.toggled.connect(self._on_locks_toggled)
            lay.addWidget(cb)
        lay.addStretch()
        return w

    # ---- TAB 06: MẪU CHỮ (PRESETS) ----
    def _build_tab_presets(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        pre_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        self._refresh_preset_combo()
        btn_ap_p = QPushButton("Áp mẫu")
        btn_ap_p.clicked.connect(self._apply_preset_combo)
        pre_row.addWidget(self.preset_combo, 1)
        pre_row.addWidget(btn_ap_p)
        lay.addLayout(pre_row)

        # Quản lý Preset: Lưu mới / Nhân bản / Xóa / Nhập JSON / Xuất JSON
        pm1 = QHBoxLayout()
        btn_save_p = QPushButton("+ Lưu Preset")
        btn_save_p.clicked.connect(self._save_current_as_preset)
        btn_dup_p = QPushButton("Nhân bản")
        btn_dup_p.clicked.connect(self._duplicate_current_preset)
        btn_del_p = QPushButton("Xóa")
        btn_del_p.clicked.connect(self._delete_current_preset)
        pm1.addWidget(btn_save_p, 1)
        pm1.addWidget(btn_dup_p)
        pm1.addWidget(btn_del_p)
        lay.addLayout(pm1)

        pm2 = QHBoxLayout()
        btn_imp_json = QPushButton("Nhập JSON")
        btn_imp_json.clicked.connect(self._import_presets_json)
        btn_exp_json = QPushButton("Xuất JSON")
        btn_exp_json.clicked.connect(self._export_presets_json)
        pm2.addWidget(btn_imp_json, 1)
        pm2.addWidget(btn_exp_json, 1)
        lay.addLayout(pm2)

        # Áp nhanh sang toàn bộ S2 / S1 / T1 (giữ nguyên nội dung & timestamp)
        btn_all_s2 = QPushButton("Áp dụng cho toàn bộ Phụ đề dịch (S2)")
        btn_all_s2.setStyleSheet("QPushButton { border: 1px solid #FF1744; color: #FFFFFF; font-weight: 600; }")
        btn_all_s2.clicked.connect(lambda: self._emit_scoped_style("all_s2", "S2"))
        btn_all_s1 = QPushButton("Áp dụng cho toàn bộ Phụ đề gốc (S1)")
        btn_all_s1.clicked.connect(lambda: self._emit_scoped_style("all_s1", "S1"))
        lay.addWidget(btn_all_s2)
        lay.addWidget(btn_all_s1)

        # Tiện ích SRT / Review
        rev_r1 = QHBoxLayout()
        btn_imp_sub = QPushButton("Nhập SRT/TXT")
        btn_imp_sub.clicked.connect(self._import_subtitle_to_layers)
        btn_conv_sub = QPushButton("Phụ đề → Text")
        btn_conv_sub.clicked.connect(self.convert_subtitles_requested.emit)
        rev_r1.addWidget(btn_imp_sub, 1)
        rev_r1.addWidget(btn_conv_sub, 1)
        lay.addLayout(rev_r1)

        btn_full = QPushButton("Kéo dài lớp Text toàn video")
        btn_full.clicked.connect(self._extend_full_video)
        lay.addWidget(btn_full)
        lay.addStretch()
        return w

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 2 and not self._effect_thumbs_built:
            self._build_effect_thumbnails()

    def _build_effect_thumbnails(self) -> None:
        """Dựng thumbnail thật cho 16 thẻ hiệu ứng bằng chính TextRenderer (không dùng ảnh giả)."""
        self._effect_thumbs_built = True
        for i, (_code, title, spec) in enumerate(EFFECT_QUICK_CARDS):
            item = self.effect_gallery.item(i)
            if item is None:
                continue
            sample = TextLayer(
                name=title,
                text="Aa",
                start_ms=0,
                end_ms=5000,
                pos_x=0.5,
                pos_y=0.54,
                box_w=0.95,
                box_h=0.9,
                font_family="Arial",
                font_size=460.0,
                bold=True,
            )
            sample.apply_style_dict(spec, include_transform=False)
            sample.font_size = 460.0
            sample.pos_x = 0.5
            sample.pos_y = 0.54
            img = self.renderer.render_rgba_image([sample], 500, 78, 34)
            from PySide6.QtGui import QPixmap
            item.setIcon(QIcon(QPixmap.fromImage(img)))

    def _on_effect_card_clicked(self, item: QListWidgetItem) -> None:
        code = str(item.data(Qt.ItemDataRole.UserRole) or "")
        spec = next((sp for c, _t, sp in EFFECT_QUICK_CARDS if c == code), None)
        if spec is None:
            return
        self._push_undo()
        self._mutate(lambda ly: ly.apply_style_dict(spec, include_transform=False))
        self._sync_ui_from_selected()

    # ==================================================================
    # Helper Widgets
    # ==================================================================

    def _mini_toggle(self, txt: str, tip: str, slot) -> QPushButton:
        b = QPushButton(txt)
        b.setCheckable(True)
        b.setFixedSize(26, 26)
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
        lb.setFixedWidth(68)
        lb.setStyleSheet("color: #A1A1AA;")
        cmb = QComboBox()
        for code, text in items:
            cmb.addItem(text, code)
        cmb.currentIndexChanged.connect(lambda: on_change(str(cmb.currentData() or "none")))
        row.addWidget(lb)
        row.addWidget(cmb, 1)
        parent_lay.addLayout(row)
        return cmb

    def _populate_font_combo(self, query: str = "") -> None:
        cur = str(self.font_combo.currentData() or "")
        self.font_combo.blockSignals(True)
        self.font_combo.clear()
        fams = self.font_manager.filter_fonts(query=query)[:200]
        for idx, fam in enumerate(fams):
            self.font_combo.addItem(fam, fam)
            # Chỉ gắn mẫu QFont trực tiếp cho 40 font đầu/đang lọc để tránh chậm 5-10s lúc khởi động 2 TextStudioPanel
            if query or idx < 40:
                self.font_combo.setItemData(idx, QFont(fam, 10), Qt.ItemDataRole.FontRole)
        if cur:
            fi = self.font_combo.findData(cur)
            if fi >= 0:
                self.font_combo.setCurrentIndex(fi)
        self.font_combo.blockSignals(False)

    def _filter_font_combo(self, text: str) -> None:
        self._populate_font_combo(query=text)

    # ==================================================================
    # Public API (100% Tương thích ngược + API mới)
    # ==================================================================

    def layers(self) -> list[TextLayer]:
        return list(self._layers)

    def set_layers(self, layers: list[TextLayer]) -> None:
        self._layers = list(layers)
        self._selected_id = self._layers[0].layer_id if self._layers else ""
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_layer(self, layer_id: str) -> None:
        if layer_id and any(ly.layer_id == layer_id for ly in self._layers):
            self._selected_id = layer_id
            if self._target_mode != "layer":
                self.set_target_mode("layer")
            else:
                self._refresh_layer_combo()
                self._sync_ui_from_selected()

    def target_mode(self) -> str:
        return self._target_mode

    def set_target_mode(self, mode: str) -> None:
        if mode in ("subtitle", "source_subtitle", "layer"):
            m = mode
        else:
            m = "subtitle"
        self._target_mode = m
        for b, key in (
            (self.btn_target_sub, "subtitle"),
            (self.btn_target_orig, "source_subtitle"),
            (self.btn_target_layer, "layer"),
        ):
            b.blockSignals(True)
            b.setChecked(m == key)
            b.blockSignals(False)
        self.layer_combo.setEnabled(m == "layer")
        if m == "subtitle":
            self.lbl_active_cue_info.setText(f"Đang chỉnh: S2 · Phụ đề dịch {f'({self._active_sub_cue_id})' if self._active_sub_cue_id else ''}")
            self.text_edit.setPlaceholderText("Sửa trực tiếp Phụ đề dịch (S2) tại vị trí phát...")
            idx = self.scope_combo.findData("all_s2")
            if idx >= 0 and self.scope_combo.currentData() in ("all_s1", "all_text"):
                self.scope_combo.setCurrentIndex(idx)
        elif m == "source_subtitle":
            self.lbl_active_cue_info.setText(f"Đang chỉnh: S1 · Phụ đề gốc {f'({self._active_sub_cue_id})' if self._active_sub_cue_id else ''}")
            self.text_edit.setPlaceholderText("Sửa trực tiếp Phụ đề gốc (S1)...")
            idx = self.scope_combo.findData("all_s1")
            if idx >= 0 and self.scope_combo.currentData() in ("all_s2", "all_text"):
                self.scope_combo.setCurrentIndex(idx)
        else:
            sel = self.selected_layer()
            self.lbl_active_cue_info.setText(f"Đang chỉnh: T1 · Text ({sel.name if sel else 'Chưa có lớp'})")
            self.text_edit.setPlaceholderText("Nhập văn bản tiếng Việt đầy đủ dấu...")
        self._sync_ui_from_selected()

    def sync_active_subtitle(
        self,
        cue_id: str,
        text: str,
        style: dict[str, Any] | None = None,
        *,
        track_kind: str = "S2",
        speaker_id: str = "",
        locks: tuple[bool, bool, bool] | None = None,
    ) -> None:
        """Đồng bộ câu phụ đề (S2 hoặc S1) & kiểu chữ thực tế vào Inspector (không chạy thừa khi đang phát)."""
        is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG", "ORIGINAL_SUBTITLE")
        cue_changed = (cue_id or "") != self._active_sub_cue_id
        self._active_sub_cue_id = cue_id or ""
        if speaker_id:
            self._active_speaker_id = speaker_id
        ly = self._s1_style_layer if is_orig else self._sub_style_layer

        if style:
            if is_orig:
                self._s1_style_base = copy.deepcopy(style)
            else:
                self._sub_style_base = copy.deepcopy(style)
            ly.style_locked = False
            ly.apply_style_dict(style)

        if locks is not None:
            ly.content_locked, ly.style_locked, ly.timing_locked = locks

        new_txt = text or ""
        text_changed = ly.text != new_txt
        want_mode = "source_subtitle" if is_orig else "subtitle"
        if cue_changed or (text_changed and not self.text_edit.hasFocus()):
            ly.text = new_txt
            if self._target_mode == want_mode:
                self._sync_ui_from_selected()
        elif style and self._target_mode == want_mode:
            self._sync_ui_from_selected()

    def export_subtitle_style(self, track_kind: str = "S2") -> dict[str, Any]:
        """Xuất đầy đủ kiểu trình bày (tương thích cả TextRenderer mới và legacy dict)."""
        is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG", "ORIGINAL_SUBTITLE") or (
            track_kind == "AUTO" and self._target_mode == "source_subtitle"
        )
        ly = self._s1_style_layer if is_orig else self._sub_style_layer
        base = self._s1_style_base if is_orig else self._sub_style_base
        st = copy.deepcopy(base)
        st.update(ly.extract_style_dict())
        bg_op_pct = max(0, min(100, int(round((ly.background.opacity if ly.background.enabled else 0.0) * 100.0))))
        bm_pct = round(max(2.0, min(85.0, (1.0 - float(ly.pos_y) - 0.04) * 100.0)), 1)
        st.update({
            "enabled": True,
            "font_family": ly.font_family or "Be Vietnam Pro",
            "font_size": max(1, int(round(ly.font_size))),
            "font_weight": int(ly.font_weight),
            "bold": bool(ly.bold),
            "italic": bool(ly.italic),
            "underline": bool(ly.underline),
            "strikethrough": bool(ly.strikethrough),
            "align": str(ly.align_h or "center"),
            "text_color": str(ly.color1 or "#FFFFFF"),
            "outline_color": str(ly.strokes[0].color if ly.strokes else "#000000"),
            "outline_width": max(0, min(30, int(round(ly.strokes[0].width if (ly.strokes and ly.strokes[0].enabled) else 0)))),
            "shadow_color": str(ly.shadow.color or "#000000"),
            "bg_color": str(ly.background.color or "#000000"),
            "bg_opacity_pct": bg_op_pct,
            "corner_radius": max(0, min(50, int(round(ly.background.radius)))),
            "opacity_pct": max(0, min(100, int(round(ly.opacity)))),
            "letter_spacing": round(float(ly.letter_spacing), 1),
            "bottom_margin_pct": bm_pct,
        })
        return st

    def _active_editable_layer(self) -> TextLayer | None:
        if self._target_mode == "subtitle":
            return self._sub_style_layer
        if self._target_mode == "source_subtitle":
            return self._s1_style_layer
        return self.selected_layer()

    def selected_layer(self) -> TextLayer | None:
        for ly in self._layers:
            if ly.layer_id == self._selected_id:
                return ly
        return None

    # ==================================================================
    # Undo / Redo (Hoạt động cho cả T1 Text lẫn S1/S2 Subtitle Style!)
    # ==================================================================

    def _capture_snapshot(self) -> dict[str, Any]:
        return {
            "layers": [ly.to_dict() for ly in self._layers],
            "selected_id": self._selected_id,
            "s2": self._sub_style_layer.to_dict(),
            "s1": self._s1_style_layer.to_dict(),
        }

    def _restore_snapshot(self, snap: dict[str, Any]) -> None:
        self._layers = [TextLayer.from_dict(d) for d in snap.get("layers", [])]
        self._selected_id = str(snap.get("selected_id") or (self._layers[0].layer_id if self._layers else ""))
        if isinstance(snap.get("s2"), dict):
            self._sub_style_layer = TextLayer.from_dict(snap["s2"])
        if isinstance(snap.get("s1"), dict):
            self._s1_style_layer = TextLayer.from_dict(snap["s1"])
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.layers_changed.emit()
        self.subtitle_style_changed.emit(self.export_subtitle_style("S2"))
        self.subtitle_style_scoped.emit(self._current_scope_for_mode("S2"), "S2", self.export_subtitle_style("S2"))
        self.subtitle_style_scoped.emit(self._current_scope_for_mode("S1"), "S1", self.export_subtitle_style("S1"))

    def _push_undo(self) -> None:
        self._undo_stack.append(self._capture_snapshot())
        if len(self._undo_stack) > 60:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._capture_snapshot())
        snap = self._undo_stack.pop()
        self._restore_snapshot(snap)

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._capture_snapshot())
        snap = self._redo_stack.pop()
        self._restore_snapshot(snap)

    # ==================================================================
    # Layer CRUD (T1)
    # ==================================================================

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
        layer = TextLayer(name=name or f"Văn bản {idx}", text=text, start_ms=s_ms, end_ms=e_ms, track_id="T1", z_index=idx)
        if preset_id:
            p = next((x for x in self.preset_library.all_presets() if x.preset_id == preset_id), None)
            if p:
                p.apply_to(layer)
        self._layers.append(layer)
        self._selected_id = layer.layer_id
        self._refresh_layer_combo()
        self._sync_ui_from_selected()
        self.selection_changed.emit(layer.layer_id)
        self.layers_changed.emit()
        return layer

    def duplicate_layer(self, layer_id: str | None = None) -> None:
        lid = layer_id or self._selected_id
        target = next((ly for ly in self._layers if ly.layer_id == lid), None)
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
    # Unified Mutation & Scope Propagation
    # ==================================================================

    def _current_scope_for_mode(self, track_kind: str) -> str:
        sc = str(self.scope_combo.currentData() or "current")
        if track_kind == "S1" and sc == "all_s2":
            return "all_s1"
        if track_kind == "S2" and sc == "all_s1":
            return "all_s2"
        return sc

    def _mutate(self, fn: Any, *, record_undo: bool = True) -> None:
        if self._suppress:
            return
        if self._target_mode in ("subtitle", "source_subtitle"):
            is_orig = self._target_mode == "source_subtitle"
            tk = "S1" if is_orig else "S2"
            ly = self._s1_style_layer if is_orig else self._sub_style_layer
            if ly.style_locked:
                return
            if record_undo:
                self._push_undo()
            fn(ly)
            ly.revision += 1
            st = self.export_subtitle_style(tk)
            if not is_orig:
                self.subtitle_style_changed.emit(st)
            self.subtitle_style_scoped.emit(self._current_scope_for_mode(tk), tk, st)
            return

        ly = self.selected_layer()
        if not ly or ly.locked or ly.style_locked:
            return
        if record_undo:
            self._push_undo()
        fn(ly)
        ly.revision += 1
        ly.style_overridden = True
        self.layers_changed.emit()

    def _mutate_stroke(self, fn: Any) -> None:
        def _do(ly: TextLayer) -> None:
            if not ly.strokes:
                ly.strokes.append(StrokeSpec())
            fn(ly.strokes[0])

        self._mutate(_do)

    def _apply_current_style_to_scope(self) -> None:
        sc = str(self.scope_combo.currentData() or "current")
        if sc == "all_text":
            src = self._active_editable_layer()
            if src is None:
                return
            style = src.extract_style_dict()
            self._push_undo()
            for ly in self._layers:
                if not ly.locked and not ly.style_locked:
                    ly.apply_style_dict(style, include_transform=False)
            self.layers_changed.emit()
            return
        tk = "S1" if (sc == "all_s1" or self._target_mode == "source_subtitle") else "S2"
        self._emit_scoped_style(sc, tk)

    def _emit_scoped_style(self, scope: str, track_kind: str) -> None:
        st = self.export_subtitle_style(track_kind)
        if track_kind == "S2" and scope == "all_s2":
            self.subtitle_style_changed.emit(st)
        self.subtitle_style_scoped.emit(scope, track_kind, st)

    # ==================================================================
    # UI Synchronization
    # ==================================================================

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
        try:
            if ly is None:
                self.text_edit.setPlainText("")
                return
            if self.text_edit.toPlainText() != ly.text:
                self.text_edit.setPlainText(ly.text)
            fi = self.font_combo.findData(ly.font_family)
            if fi < 0 and ly.font_family:
                self.font_combo.insertItem(0, ly.font_family, ly.font_family)
                fi = 0
            if fi >= 0:
                self.font_combo.setCurrentIndex(fi)
            sz = max(1, min(1000, int(round(ly.font_size))))
            self.sp_font_size.setValue(sz)
            self.sl_font_size.setValue(max(1, min(240, sz)))
            wi = self.cmb_font_weight.findData(int(ly.font_weight))
            if wi >= 0:
                self.cmb_font_weight.setCurrentIndex(wi)
            self.btn_bold.setChecked(ly.bold)
            self.btn_italic.setChecked(ly.italic)
            self.btn_under.setChecked(ly.underline)
            self.btn_strike.setChecked(ly.strikethrough)
            self.sl_letter_sp.setValue(ly.letter_spacing)
            self.sl_line_h.setValue(ly.line_height)
            self.chk_auto_wrap.setChecked(ly.auto_wrap)

            self.btn_color1.setColor(ly.color1)
            self.btn_color2.setColor(ly.color2)
            cmi = self.cmb_color_mode.findData(ly.color_mode)
            if cmi >= 0:
                self.cmb_color_mode.setCurrentIndex(cmi)
            self.sl_grad_ang.setValue(ly.gradient_angle)

            st0 = ly.strokes[0] if ly.strokes else StrokeSpec(enabled=False, width=0.0)
            self.chk_outline.setChecked(st0.enabled)
            self.btn_st_col1.setColor(st0.color)
            self.sl_st_width.setValue(st0.width if st0.enabled else 0.0)

            self.chk_shadow.setChecked(ly.shadow.enabled)
            self.btn_sh_col.setColor(ly.shadow.color)
            self.sl_sh_dist.setValue(ly.shadow.distance if ly.shadow.enabled else 0.0)
            self.sl_sh_blur.setValue(ly.shadow.blur)
            self.sl_sh_op.setValue(ly.shadow.opacity * 100.0)

            self.chk_glow.setChecked(ly.glow.enabled)
            self.btn_glow_col.setColor(ly.glow.color)
            self.sl_glow_rad.setValue(ly.glow.radius)
            self.sl_glow_int.setValue(ly.glow.intensity * 100.0)

            self.chk_bg.setChecked(ly.background.enabled)
            self.btn_bg_col1.setColor(ly.background.color)
            self.sl_bg_rad.setValue(ly.background.radius)
            self.sl_bg_op.setValue(ly.background.opacity * 100.0 if ly.background.enabled else 0.0)
            self.sl_bg_pad.setValue(ly.background.pad_left)

            self.sl_opacity.setValue(ly.opacity)
            self.sl_scale.setValue(ly.scale_x * 100.0)
            ai = self.art_combo.findData(ly.art_effect)
            if ai >= 0:
                self.art_combo.setCurrentIndex(ai)

            for cmb, val in (
                (self.cmb_in, ly.anim_in.name),
                (self.cmb_loop, ly.anim_loop.name),
                (self.cmb_out, ly.anim_out.name),
                (self.cmb_easing, ly.anim_in.easing),
                (self.mq_mode_combo, ly.marquee.mode),
            ):
                k = cmb.findData(val)
                if k >= 0:
                    cmb.setCurrentIndex(k)
            self.sl_anim_dur.setValue(ly.anim_in.duration_ms)
            self.sl_anim_delay.setValue(ly.anim_in.delay_ms)
            self.sl_anim_spd.setValue(ly.anim_in.speed)
            self.sl_anim_int.setValue(ly.anim_in.intensity)
            self.chk_mq_en.setChecked(ly.marquee.enabled)
            self.sl_mq_spd.setValue(ly.marquee.speed_px_s)

            self.sp_px.setValue(ly.pos_x * 100.0)
            self.sp_py.setValue(ly.pos_y * 100.0)
            self.sp_sx.setValue(ly.scale_x * 100.0)
            self.sp_sy.setValue(ly.scale_y * 100.0)
            self.sp_bw.setValue(ly.box_w * 100.0)
            self.sp_bh.setValue(ly.box_h * 100.0)
            self.sl_rot.setValue(ly.rotation)
            self.chk_flip_h.setChecked(ly.flip_h)
            self.chk_flip_v.setChecked(ly.flip_v)
            self.chk_kar.setChecked(ly.karaoke.enabled)
            self.btn_kar_act.setColor(ly.karaoke.active_color)

            self.chk_content_lock.setChecked(ly.content_locked)
            self.chk_style_lock.setChecked(ly.style_locked)
            self.chk_timing_lock.setChecked(ly.timing_locked)
        finally:
            self._suppress = False

    # ==================================================================
    # Slot Handlers
    # ==================================================================

    def _on_layer_combo_changed(self, idx: int) -> None:
        if self._suppress or idx < 0:
            return
        self._selected_id = str(self.layer_combo.itemData(idx) or "")
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)

    def _on_font_size_slider(self, val: int) -> None:
        if self._suppress:
            return
        self._suppress = True
        self.sp_font_size.setValue(val)
        self._suppress = False
        self._mutate(lambda ly: setattr(ly, "font_size", float(val)))

    def _on_font_size_spin(self, val: int) -> None:
        if self._suppress:
            return
        self._suppress = True
        self.sl_font_size.setValue(max(1, min(240, val)))
        self._suppress = False
        self._mutate(lambda ly: setattr(ly, "font_size", float(val)))

    def _on_font_weight_changed(self) -> None:
        w = int(self.cmb_font_weight.currentData() or 700)
        self._mutate(lambda ly: (setattr(ly, "font_weight", w), setattr(ly, "bold", w >= 600)))

    def _on_text_edited(self) -> None:
        txt = self.text_edit.toPlainText()
        if self._suppress:
            return
        if self._target_mode == "subtitle":
            if self._sub_style_layer.content_locked:
                return
            self._sub_style_layer.text = txt
            if self._active_sub_cue_id:
                self.subtitle_text_changed.emit(self._active_sub_cue_id, txt)
            return
        if self._target_mode == "source_subtitle":
            if self._s1_style_layer.content_locked:
                return
            self._s1_style_layer.text = txt
            if self._active_sub_cue_id:
                self.source_subtitle_text_changed.emit(self._active_sub_cue_id, txt)
            return
        self._mutate(lambda ly: (setattr(ly, "text", txt), setattr(ly, "manually_edited", True)))

    def _on_font_selected(self) -> None:
        fam = str(self.font_combo.currentData() or "")
        if fam:
            self.font_manager.mark_used(fam)
            self._mutate(lambda ly: setattr(ly, "font_family", fam))

    def _on_locks_toggled(self) -> None:
        if self._suppress:
            return
        cl = self.chk_content_lock.isChecked()
        sl = self.chk_style_lock.isChecked()
        tl = self.chk_timing_lock.isChecked()
        ly = self._active_editable_layer()
        if ly is not None:
            ly.content_locked = cl
            ly.style_locked = sl
            ly.timing_locked = tl
        if self._target_mode in ("subtitle", "source_subtitle") and self._active_sub_cue_id:
            self.cue_locks_changed.emit(self._active_sub_cue_id, cl, sl, tl)

    def _toggle_visible(self) -> None:
        ly = self.selected_layer()
        if ly:
            ly.visible = not ly.visible
            self._refresh_layer_combo()
            self.layers_changed.emit()

    def _transform_case(self, mode: str) -> None:
        t = self.text_edit.toPlainText()
        self.text_edit.setPlainText(t.upper() if mode == "upper" else (t.lower() if mode == "lower" else t.title()))

    def _replace_in_text(self) -> None:
        needle = self.inp_find.text()
        if not needle:
            return
        repl = self.inp_replace.text()
        cur = self.text_edit.toPlainText()
        if needle in cur:
            self.text_edit.setPlainText(cur.replace(needle, repl))

    # ==================================================================
    # Presets Management (Built-in + Custom + JSON Import/Export)
    # ==================================================================

    def _refresh_preset_combo(self) -> None:
        self.preset_combo.clear()
        for p in self.preset_library.all_presets():
            self.preset_combo.addItem(f"[{p.category}] {p.name}", ("builtin", p.preset_id))
        for cp in self._custom_presets:
            self.preset_combo.addItem(f"[Tùy chỉnh] {cp['name']}", ("custom", cp["id"]))

    def _apply_preset_combo(self) -> None:
        data = self.preset_combo.currentData()
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, pid = data
        style_dict: dict[str, Any] | None = None
        if kind == "builtin":
            preset = next((p for p in self.preset_library.all_presets() if p.preset_id == pid), None)
            if not preset:
                return
            tmp = TextLayer()
            preset.apply_to(tmp)
            style_dict = tmp.extract_style_dict()
        else:
            cp = next((c for c in self._custom_presets if c["id"] == pid), None)
            if cp:
                style_dict = copy.deepcopy(cp["style"])

        if not style_dict:
            return
        if self._target_mode == "layer" and not self._layers:
            self.add_layer()
        self._push_undo()
        self._mutate(lambda ly: ly.apply_style_dict(style_dict, include_transform=False), record_undo=False)
        self._sync_ui_from_selected()

    def _save_current_as_preset(self) -> None:
        ly = self._active_editable_layer()
        if ly is None:
            return
        name, ok = QInputDialog.getText(self, "Lưu Mẫu chữ (Preset)", "Tên mẫu chữ mới:", text=f"Mẫu {len(self._custom_presets) + 1}")
        if not ok or not name.strip():
            return
        cp = {"id": f"custom_{len(self._custom_presets) + 1}_{name.strip()}", "name": name.strip(), "style": ly.extract_style_dict()}
        self._custom_presets.append(cp)
        self._refresh_preset_combo()
        self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)

    def _duplicate_current_preset(self) -> None:
        data = self.preset_combo.currentData()
        if not isinstance(data, tuple):
            return
        kind, pid = data
        if kind == "custom":
            cp = next((c for c in self._custom_presets if c["id"] == pid), None)
            if cp:
                dup = {"id": f"{cp['id']}_copy", "name": f"{cp['name']} (bản sao)", "style": copy.deepcopy(cp["style"])}
                self._custom_presets.append(dup)
                self._refresh_preset_combo()
                self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)

    def _delete_current_preset(self) -> None:
        data = self.preset_combo.currentData()
        if isinstance(data, tuple) and data[0] == "custom":
            self._custom_presets = [c for c in self._custom_presets if c["id"] != data[1]]
            self._refresh_preset_combo()

    def _export_presets_json(self) -> None:
        ly = self._active_editable_layer()
        payload = {
            "version": 1,
            "current_style": ly.extract_style_dict() if ly else {},
            "custom_presets": self._custom_presets,
        }
        path, _ = QFileDialog.getSaveFileName(self, "Xuất mẫu chữ JSON", "dm_text_presets.json", "JSON (*.json)")
        if path:
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _import_presets_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập mẫu chữ JSON", "", "JSON (*.json)")
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            items = raw.get("custom_presets") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for it in items or []:
                if isinstance(it, dict) and "name" in it and "style" in it:
                    self._custom_presets.append({"id": it.get("id") or f"imp_{len(self._custom_presets)+1}", "name": str(it["name"]), "style": dict(it["style"])})
            self._refresh_preset_combo()
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập Preset", str(exc))

    # ==================================================================
    # Keyframe / Import / Font / Reset
    # ==================================================================

    def _add_keyframe_now(self) -> None:
        ly = self._active_editable_layer()
        if not ly:
            return
        self._push_undo()
        t = self._current_time_ms
        for prop, val in (("pos_x", ly.pos_x), ("pos_y", ly.pos_y), ("rotation", ly.rotation), ("opacity", ly.opacity)):
            kfs = [k for k in ly.keyframes.get(prop, []) if abs(k.time_ms - t) > 40]
            kfs.append(TextKeyframe(time_ms=t, value=val))
            kfs.sort(key=lambda k: k.time_ms)
            ly.keyframes[prop] = kfs
        self._mutate(lambda _x: None, record_undo=False)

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
                    self._layers.append(
                        TextLayer(
                            name=f"Sub #{seg.index}",
                            text=txt,
                            start_ms=seg.start_ms,
                            end_ms=seg.end_ms,
                            font_size=44.0,
                            pos_y=0.86,
                            track_id="T1",
                            z_index=base_z + idx + 1,
                        )
                    )
            if self._layers:
                self._selected_id = self._layers[-1].layer_id
            self.set_target_mode("layer")
            self._refresh_layer_combo()
            self._sync_ui_from_selected()
            self.layers_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập phụ đề", str(exc))

    def _import_font_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Font chữ", "", "Font (*.ttf *.otf *.ttc *.woff *.woff2)")
        if not path:
            return
        fams = self.font_manager.import_font_file(Path(path))
        if fams:
            self._populate_font_combo(self.inp_font_search.text())
            fi = self.font_combo.findData(fams[0])
            if fi >= 0:
                self.font_combo.setCurrentIndex(fi)
        else:
            QMessageBox.warning(self, "Font không hợp lệ", "Không thể nạp tệp font này. Vui lòng chọn tệp .ttf / .otf / .ttc hợp lệ.")

    def _extend_full_video(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        self._push_undo()
        ly.start_ms = 0
        ly.end_ms = max(5000, self._video_duration_ms)
        self.layers_changed.emit()

    def _reset_selected_defaults(self) -> None:
        if self._target_mode == "subtitle":
            self._push_undo()
            self._sub_style_layer.style_locked = False
            self._sub_style_layer.apply_style_dict(default_subtitle_style_dict("S2"))
            self._sync_ui_from_selected()
            st = self.export_subtitle_style("S2")
            self.subtitle_style_changed.emit(st)
            self.subtitle_style_scoped.emit(self._current_scope_for_mode("S2"), "S2", st)
            return
        if self._target_mode == "source_subtitle":
            self._push_undo()
            self._s1_style_layer.style_locked = False
            self._s1_style_layer.apply_style_dict(default_subtitle_style_dict("S1"))
            self._sync_ui_from_selected()
            st = self.export_subtitle_style("S1")
            self.subtitle_style_scoped.emit(self._current_scope_for_mode("S1"), "S1", st)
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
