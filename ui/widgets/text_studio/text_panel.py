from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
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
    QSlider,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.subtitle_io import load_subtitle
from core.text_engine.animation import (
    EASINGS,
    IN_ANIMATIONS,
    LOOP_ANIMATIONS,
    MARQUEE_MODES,
    OUT_ANIMATIONS,
)
from core.text_engine.font_manager import FONT_CATEGORIES, FontLibraryManager
from core.text_engine.models import (
    AnimationSpec,
    StrokeSpec,
    TextKeyframe,
    TextLayer,
)
from core.text_engine.presets import PRESET_CATEGORIES, PresetLibrary, TextPreset
from core.text_engine.renderer import TextRenderer
from ui.icons import make_svg_icon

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
    ("arc", "Uốn cong hình vòng cung"),
    ("circle", "Uốn cong hình tròn"),
    ("wave", "Uốn cong hình sóng"),
    ("perspective", "Đổ bóng phối cảnh"),
]

KEYFRAME_PROPS: list[tuple[str, str]] = [
    ("pos_x", "Vị trí X"),
    ("pos_y", "Vị trí Y"),
    ("scale_x", "Tỷ lệ ngang"),
    ("scale_y", "Tỷ lệ dọc"),
    ("rotation", "Góc xoay"),
    ("opacity", "Độ trong suốt"),
    ("stroke_scale", "Độ dày viền"),
    ("blur", "Độ mờ"),
    ("letter_spacing", "Khoảng cách chữ"),
    ("effect_intensity", "Cường độ hiệu ứng"),
]


class SliderSpinBox(QWidget):
    """Cặp thanh trượt + ô nhập số đồng bộ 2 chiều cho mọi thông số Text Studio."""

    valueChanged = Signal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        step: float = 1.0,
        decimals: int = 0,
        suffix: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._scale = int(round(10 ** decimals))
        self._block = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(minimum * self._scale)), int(round(maximum * self._scale)))
        self.slider.setSingleStep(max(1, int(round(step * self._scale))))

        self.spin = QDoubleSpinBox()
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(decimals)
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(78)

        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)

    def _from_slider(self, iv: int) -> None:
        if self._block:
            return
        self._block = True
        val = iv / self._scale
        self.spin.setValue(val)
        self._block = False
        self.valueChanged.emit(val)

    def _from_spin(self, fv: float) -> None:
        if self._block:
            return
        self._block = True
        self.slider.setValue(int(round(fv * self._scale)))
        self._block = False
        self.valueChanged.emit(fv)

    def value(self) -> float:
        return float(self.spin.value())

    def setValue(self, val: float) -> None:
        self._block = True
        self.spin.setValue(val)
        self.slider.setValue(int(round(val * self._scale)))
        self._block = False


class ColorPickButton(QPushButton):
    """Nút chọn màu hiển thị trực tiếp mã HEX & ô màu."""

    colorChanged = Signal(str)

    def __init__(self, initial: str = "#ffffff", tooltip: str = "Chọn màu", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = initial
        self.setToolTip(tooltip)
        self.setFixedHeight(26)
        self.setMinimumWidth(82)
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> str:
        return self._color

    def setColor(self, hex_str: str) -> None:
        self._color = hex_str or "#ffffff"
        self._refresh()

    def _refresh(self) -> None:
        c = QColor(self._color)
        fg = "#0b0912" if c.lightness() > 140 else "#ffffff"
        self.setText(self._color.upper())
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._color}; color: {fg}; border: 1px solid #4c3d75; "
            f"border-radius: 5px; font-family: Consolas, monospace; font-size: 11px; font-weight: 600; }}"
        )

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Chọn màu sắc (HEX / RGB / HSL)")
        if c.isValid():
            self.setColor(c.name())
            self.colorChanged.emit(self._color)


class TextStudioPanel(QWidget):
    """Bảng điều khiển Text Studio chuyên nghiệp 7 tab (phong cách CapCut Pro / Premiere Pro)."""

    layers_changed = Signal()  # phát mỗi khi danh sách / thuộc tính layer thay đổi (live preview)
    selection_changed = Signal(str)  # layer_id đang chọn
    apply_clicked = Signal()  # nút Áp dụng cố định ở cuối bảng
    close_requested = Signal()
    eyedropper_requested = Signal()
    safe_area_toggled = Signal(bool)
    seek_requested = Signal(int)  # time_ms (nhảy tới keyframe)
    convert_subtitles_requested = Signal()  # chuyển phụ đề hiện tại của dự án thành Text Layers

    def __init__(
        self,
        renderer: TextRenderer | None = None,
        font_manager: FontLibraryManager | None = None,
        preset_library: PresetLibrary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.font_manager = font_manager or FontLibraryManager()
        self.renderer = renderer or TextRenderer(self.font_manager)
        self.preset_library = preset_library or PresetLibrary()

        self._layers: list[TextLayer] = []
        self._selected_id: str = ""
        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[list[dict[str, Any]]] = []
        self._redo_stack: list[list[dict[str, Any]]] = []
        self._suppress = False
        self._collapsed = False
        self._favorite_colors: list[str] = ["#ffffff", "#fde047", "#f43f5e", "#a855f7", "#22d3ee", "#22c55e", "#f97316", "#000000"]
        self._hover_prev_font: str | None = None

        self.setMinimumWidth(290)
        self.setStyleSheet(
            "QWidget#TextStudioPanel { background-color: #130f1e; border-left: 1px solid #352a54; }"
            "QTabWidget::pane { border: 1px solid #2c2345; border-radius: 6px; background: #161124; }"
            "QTabBar::tab { background: #1d172e; color: #b9aed6; padding: 5px 8px; margin-right: 2px; "
            "border-top-left-radius: 6px; border-top-right-radius: 6px; font-size: 11px; }"
            "QTabBar::tab:selected { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7c3aed,stop:1 #ec4899); color: #ffffff; font-weight: 700; }"
            "QGroupBox { border: 1px solid #2f2648; border-radius: 8px; margin-top: 8px; padding-top: 10px; font-weight: 600; color: #d8c8ff; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }"
        )
        self.setObjectName("TextStudioPanel")

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(6)

        # ---- Header: Tiêu đề + Thu gọn + Ẩn ----
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        ico = QLabel()
        ico.setPixmap(make_svg_icon("text_box", "#c084fc", 18).pixmap(18, 18))
        title = QLabel("<b>Text Studio Pro</b>")
        title.setStyleSheet("font-size: 13px; color: #f3e8ff;")
        self.btn_collapse = QPushButton("Thu gọn")
        self.btn_collapse.setToolTip("Thu gọn / mở rộng nội dung bảng Text Studio")
        self.btn_collapse.setFixedHeight(24)
        self.btn_collapse.clicked.connect(self._toggle_collapse)
        btn_hide = QPushButton("✕")
        btn_hide.setToolTip("Ẩn bảng chỉnh sửa văn bản")
        btn_hide.setFixedSize(26, 24)
        btn_hide.clicked.connect(self.close_requested.emit)
        hdr.addWidget(ico)
        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(self.btn_collapse)
        hdr.addWidget(btn_hide)
        root.addLayout(hdr)

        # ---- 7 Tab chuyên nghiệp ----
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.addTab(self._wrap_scroll(self._build_tab_text()), "Văn bản")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_typography()), "Kiểu chữ")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_presets()), "Mẫu chữ")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_effects()), "Hiệu ứng")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_animation()), "Chuyển động")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_marquee()), "Chữ chạy")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_advanced()), "Nâng cao")
        root.addWidget(self.tabs, 1)

        # ---- Footer cố định: Nút Áp dụng ----
        self.footer = QFrame()
        foot_lay = QHBoxLayout(self.footer)
        foot_lay.setContentsMargins(0, 4, 0, 0)
        foot_lay.setSpacing(6)
        self.lbl_status = QLabel("0 lớp văn bản")
        self.lbl_status.setStyleSheet("color: #9e93bd; font-size: 11px;")
        self.btn_apply = QPushButton(" ✓ Áp dụng")
        self.btn_apply.setToolTip("Lưu và áp dụng toàn bộ lớp văn bản vào dự án & xuất video")
        self.btn_apply.setMinimumHeight(34)
        self.btn_apply.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7c3aed,stop:1 #ec4899); "
            "color: #ffffff; border: none; border-radius: 8px; font-weight: 700; padding: 0 18px; }"
            "QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #8b5cf6,stop:1 #f43f5e); }"
        )
        self.btn_apply.clicked.connect(self.apply_clicked.emit)
        foot_lay.addWidget(self.lbl_status)
        foot_lay.addStretch()
        foot_lay.addWidget(self.btn_apply)
        root.addWidget(self.footer)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.tabs.setVisible(not self._collapsed)
        self.footer.setVisible(not self._collapsed)
        self.btn_collapse.setText("Mở rộng" if self._collapsed else "Thu gọn")
        self.setMaximumWidth(150 if self._collapsed else 16777215)

    # ==================================================================
    # Public Data & State Management (Undo/Redo, Multi-layer)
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
        self._refresh_layer_list()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def set_playback_context(self, time_ms: int, duration_ms: int) -> None:
        self._current_time_ms = max(0, int(time_ms))
        if duration_ms > 0:
            self._video_duration_ms = int(duration_ms)

    def select_layer(self, layer_id: str) -> None:
        self._selected_id = layer_id
        self._suppress = True
        for i in range(self.layer_list.count()):
            item = self.layer_list.item(i)
            item.setSelected(item.data(Qt.ItemDataRole.UserRole) == layer_id)
        self._suppress = False
        self._sync_ui_from_selected()

    def selected_layer(self) -> TextLayer | None:
        for ly in self._layers:
            if ly.layer_id == self._selected_id:
                return ly
        return None

    def selected_layers(self) -> list[TextLayer]:
        ids = {self.layer_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.layer_list.count()) if self.layer_list.item(i).isSelected()}
        if not ids and self._selected_id:
            ids = {self._selected_id}
        return [ly for ly in self._layers if ly.layer_id in ids]

    def _snapshot(self) -> list[dict[str, Any]]:
        return [ly.to_dict() for ly in self._layers]

    def _push_undo(self) -> None:
        self._undo_stack.append(self._snapshot())
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        prev = self._undo_stack.pop()
        self._layers = [TextLayer.from_dict(d) for d in prev]
        if self._layers and not any(ly.layer_id == self._selected_id for ly in self._layers):
            self._selected_id = self._layers[0].layer_id
        self._refresh_layer_list()
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        nxt = self._redo_stack.pop()
        self._layers = [TextLayer.from_dict(d) for d in nxt]
        if self._layers and not any(ly.layer_id == self._selected_id for ly in self._layers):
            self._selected_id = self._layers[0].layer_id
        self._refresh_layer_list()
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
        layer = TextLayer(
            name=name or f"Văn bản {idx}",
            text=text,
            start_ms=s_ms,
            end_ms=e_ms,
            track_id=f"T{((idx - 1) % 3) + 1}",
            z_index=idx,
        )
        if preset_id:
            for p in self.preset_library.all_presets():
                if p.preset_id == preset_id:
                    p.apply_to(layer)
                    break
        self._layers.append(layer)
        self._selected_id = layer.layer_id
        self._refresh_layer_list()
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
        self._refresh_layer_list()
        self._sync_ui_from_selected()
        self.selection_changed.emit(dup.layer_id)
        self.layers_changed.emit()

    def delete_layer(self, layer_id: str | None = None) -> None:
        ids = {layer_id} if layer_id else {ly.layer_id for ly in self.selected_layers()}
        if not ids:
            return
        self._push_undo()
        self._layers = [ly for ly in self._layers if ly.layer_id not in ids]
        self._selected_id = self._layers[0].layer_id if self._layers else ""
        self._refresh_layer_list()
        self._sync_ui_from_selected()
        self.selection_changed.emit(self._selected_id)
        self.layers_changed.emit()

    def apply_eyedropper_color(self, hex_color: str) -> None:
        self.btn_color1.setColor(hex_color)
        self._mutate(lambda ly: setattr(ly, "color1", hex_color))

    def _mutate(self, fn: Any, push_undo: bool = False) -> None:
        if self._suppress:
            return
        targets = self.selected_layers()
        if not targets:
            return
        if push_undo:
            self._push_undo()
        for ly in targets:
            if not ly.locked:
                fn(ly)
        self.layers_changed.emit()

    # ==================================================================
    # TAB 1: VĂN BẢN (Layer Manager + Editor + Review Phim Tools)
    # ==================================================================

    def _build_tab_text(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # Nút + Thêm văn bản nổi bật
        top_row = QHBoxLayout()
        btn_add = QPushButton("+ Thêm văn bản")
        btn_add.setToolTip("Thêm một lớp văn bản mới tại vị trí đầu phát hiện tại")
        btn_add.setMinimumHeight(30)
        btn_add.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7c3aed,stop:1 #a855f7); "
            "color: #ffffff; border: none; border-radius: 7px; font-weight: 700; }"
        )
        btn_add.clicked.connect(lambda: self.add_layer())
        btn_undo = QPushButton("↶")
        btn_undo.setToolTip("Hoàn tác (Ctrl+Z)")
        btn_undo.setFixedWidth(32)
        btn_undo.clicked.connect(self.undo)
        btn_redo = QPushButton("↷")
        btn_redo.setToolTip("Làm lại (Ctrl+Y)")
        btn_redo.setFixedWidth(32)
        btn_redo.clicked.connect(self.redo)
        top_row.addWidget(btn_add, 1)
        top_row.addWidget(btn_undo)
        top_row.addWidget(btn_redo)
        lay.addLayout(top_row)

        # Danh sách Layer văn bản (kéo thả đổi thứ tự + chọn nhiều layer)
        grp_layers = QGroupBox("Danh sách lớp văn bản")
        gl = QVBoxLayout(grp_layers)
        gl.setSpacing(4)
        self.layer_list = QListWidget()
        self.layer_list.setMaximumHeight(135)
        self.layer_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.layer_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.layer_list.itemSelectionChanged.connect(self._on_layer_selection_changed)
        self.layer_list.model().rowsMoved.connect(self._on_layers_reordered)
        gl.addWidget(self.layer_list)

        lbar1 = QHBoxLayout()
        lbar1.setSpacing(4)
        for text_lbl, tip, slot in (
            ("Đổi tên", "Đổi tên lớp đang chọn", self._rename_selected_layer),
            ("Nhân bản", "Nhân bản lớp đang chọn (Ctrl+D)", lambda: self.duplicate_layer()),
            ("Khóa", "Khóa / Mở khóa lớp đang chọn", self._toggle_lock_selected),
            ("Ẩn/Hiện", "Ẩn / Hiện lớp đang chọn", self._toggle_visible_selected),
            ("Xóa", "Xóa lớp đang chọn (Delete)", lambda: self.delete_layer()),
        ):
            b = QPushButton(text_lbl)
            b.setToolTip(tip)
            b.setFixedHeight(24)
            b.clicked.connect(slot)
            lbar1.addWidget(b)
        gl.addLayout(lbar1)

        lbar2 = QHBoxLayout()
        lbar2.setSpacing(4)
        for text_lbl, tip, slot in (
            ("▲ Lên", "Đưa lớp lên trên", lambda: self._move_layer_z(1)),
            ("▼ Xuống", "Đưa lớp xuống dưới", lambda: self._move_layer_z(-1)),
            ("Nhóm", "Nhóm các lớp đang chọn", self._group_selected),
            ("Tách nhóm", "Tách nhóm lớp đang chọn", self._ungroup_selected),
        ):
            b = QPushButton(text_lbl)
            b.setToolTip(tip)
            b.setFixedHeight(23)
            b.clicked.connect(slot)
            lbar2.addWidget(b)
        gl.addLayout(lbar2)
        lay.addWidget(grp_layers)

        # Trình soạn thảo văn bản Unicode tiếng Việt
        grp_ed = QGroupBox("Soạn thảo nội dung (Unicode tiếng Việt)")
        el = QVBoxLayout(grp_ed)
        el.setSpacing(5)
        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText("Nhập nội dung tiếng Việt đầy đủ dấu, nhiều dòng hoặc emoji...")
        self.text_edit.setMaximumHeight(90)
        self.text_edit.textChanged.connect(self._on_text_edited)
        el.addWidget(self.text_edit)

        case_row = QHBoxLayout()
        for lbl, mode in (("CHỮ HOA", "upper"), ("chữ thường", "lower"), ("Hoa Đầu Từ", "title")):
            b = QPushButton(lbl)
            b.setFixedHeight(23)
            b.clicked.connect(lambda _=False, m=mode: self._transform_case(m))
            case_row.addWidget(b)
        el.addLayout(case_row)

        # Tìm kiếm & Thay thế
        fr_row = QHBoxLayout()
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Tìm...")
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Thay bằng...")
        btn_rep = QPushButton("Thay")
        btn_rep.setToolTip("Tìm và thay thế trong lớp văn bản đang chọn")
        btn_rep.clicked.connect(self._find_replace)
        fr_row.addWidget(self.find_edit)
        fr_row.addWidget(self.replace_edit)
        fr_row.addWidget(btn_rep)
        el.addLayout(fr_row)

        wrap_row = QHBoxLayout()
        self.chk_auto_wrap = QCheckBox("Tự động xuống dòng")
        self.chk_auto_wrap.setChecked(True)
        self.chk_auto_wrap.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "auto_wrap", v)))
        self.chk_auto_fit = QCheckBox("Tự động vừa khung")
        self.chk_auto_fit.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "auto_fit", v)))
        wrap_row.addWidget(self.chk_auto_wrap)
        wrap_row.addWidget(self.chk_auto_fit)
        el.addLayout(wrap_row)
        lay.addWidget(grp_ed)

        # Công cụ nhanh cho Review Phim
        grp_rev = QGroupBox("Công cụ nhanh Review Phim")
        rl = QGridLayout(grp_rev)
        rl.setSpacing(4)
        btn_imp_sub = QPushButton("Nhập SRT/ASS/TXT")
        btn_imp_sub.setToolTip("Nhập file phụ đề SRT, ASS, VTT hoặc TXT thành các lớp văn bản trên Timeline")
        btn_imp_sub.clicked.connect(self._import_subtitle_to_layers)
        btn_conv_sub = QPushButton("Phụ đề → Text")
        btn_conv_sub.setToolTip("Chuyển toàn bộ phụ đề hiện tại của dự án thành lớp Text Studio")
        btn_conv_sub.clicked.connect(self.convert_subtitles_requested.emit)
        btn_ep_title = QPushButton("+ Tiêu đề tập")
        btn_ep_title.clicked.connect(lambda: self.add_layer("TẬP 01: BÍ MẬT ĐỘNG TRỜI", name="Tiêu đề tập", preset_id="rv_1"))
        btn_wm = QPushButton("+ Watermark kênh")
        btn_wm.clicked.connect(self._add_watermark_layer)
        btn_cta = QPushButton("+ Kêu gọi Like/Sub")
        btn_cta.clicked.connect(self._add_cta_layer)
        btn_full = QPushButton("Kéo dài toàn video")
        btn_full.setToolTip("Kéo dài thời lượng lớp đang chọn bằng toàn bộ video")
        btn_full.clicked.connect(self._extend_selected_full_video)

        rl.addWidget(btn_imp_sub, 0, 0)
        rl.addWidget(btn_conv_sub, 0, 1)
        rl.addWidget(btn_ep_title, 1, 0)
        rl.addWidget(btn_wm, 1, 1)
        rl.addWidget(btn_cta, 2, 0)
        rl.addWidget(btn_full, 2, 1)
        lay.addWidget(grp_rev)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 2: KIỂU CHỮ (Font Library + Full Typography + Transform)
    # ==================================================================

    def _build_tab_typography(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # Thư viện Font chữ
        grp_font = QGroupBox("Thư viện Font chữ")
        fl = QVBoxLayout(grp_font)
        fl.setSpacing(5)

        f_top = QHBoxLayout()
        self.font_search = QLineEdit()
        self.font_search.setPlaceholderText("Tìm font (UTM, SVN, Be Vietnam, Montserrat...)")
        self.font_search.textChanged.connect(self._reload_font_list)
        btn_imp_font = QPushButton("+ Nhập font")
        btn_imp_font.setToolTip("Nhập file font TTF, OTF, WOFF hoặc WOFF2")
        btn_imp_font.clicked.connect(self._import_font_file)
        f_top.addWidget(self.font_search, 1)
        f_top.addWidget(btn_imp_font)
        fl.addLayout(f_top)

        f_filt = QHBoxLayout()
        self.font_cat_combo = QComboBox()
        self.font_cat_combo.addItem("Tất cả phân loại", "all")
        self.font_cat_combo.addItem("★ Font yêu thích", "__fav__")
        self.font_cat_combo.addItem("🕒 Dùng gần đây", "__recent__")
        for code, label in FONT_CATEGORIES:
            if code != "all":
                self.font_cat_combo.addItem(label, code)
        self.font_cat_combo.currentIndexChanged.connect(self._reload_font_list)
        self.chk_vi_only = QCheckBox("Hỗ trợ tiếng Việt")
        self.chk_vi_only.setChecked(False)
        self.chk_vi_only.toggled.connect(self._reload_font_list)
        self.btn_fav_font = QPushButton("★")
        self.btn_fav_font.setToolTip("Đánh dấu / Bỏ font yêu thích")
        self.btn_fav_font.setFixedWidth(28)
        self.btn_fav_font.clicked.connect(self._toggle_fav_font)
        f_filt.addWidget(self.font_cat_combo, 1)
        f_filt.addWidget(self.chk_vi_only)
        f_filt.addWidget(self.btn_fav_font)
        fl.addLayout(f_filt)

        self.font_list = QListWidget()
        self.font_list.setMaximumHeight(130)
        self.font_list.setMouseTracking(True)
        self.font_list.itemClicked.connect(self._on_font_clicked)
        self.font_list.itemEntered.connect(self._on_font_hovered)
        fl.addWidget(self.font_list)

        self.lbl_font_warn = QLabel("")
        self.lbl_font_warn.setStyleSheet("color: #fbbf24; font-size: 10px;")
        self.lbl_font_warn.setWordWrap(True)
        fl.addWidget(self.lbl_font_warn)
        lay.addWidget(grp_font)
        self._reload_font_list()

        # Định dạng chữ
        grp_fmt = QGroupBox("Định dạng & Căn chỉnh")
        form = QFormLayout(grp_fmt)
        form.setSpacing(5)

        self.sl_font_size = SliderSpinBox(1, 1000, 1, 0, " px")
        self.sl_font_size.setValue(56)
        self.sl_font_size.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "font_size", v)))
        form.addRow("Cỡ chữ:", self.sl_font_size)

        style_row = QHBoxLayout()
        self.btn_bold = QPushButton("B")
        self.btn_italic = QPushButton("I")
        self.btn_under = QPushButton("U")
        self.btn_strike = QPushButton("S")
        for b, prop in ((self.btn_bold, "bold"), (self.btn_italic, "italic"), (self.btn_under, "underline"), (self.btn_strike, "strikethrough")):
            b.setCheckable(True)
            b.setFixedSize(32, 26)
            b.toggled.connect(lambda v, p=prop: self._mutate(lambda ly: setattr(ly, p, v)))
            style_row.addWidget(b)
        self.weight_combo = QComboBox()
        for wv, wlbl in ((300, "Mảnh 300"), (400, "Thường 400"), (500, "Vừa 500"), (600, "Bán đậm 600"), (700, "Đậm 700"), (800, "Rất đậm 800"), (900, "Cực đậm 900")):
            self.weight_combo.addItem(wlbl, wv)
        self.weight_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "font_weight", int(self.weight_combo.currentData() or 700))))
        style_row.addWidget(self.weight_combo, 1)
        form.addRow("Kiểu nét:", style_row)

        align_row = QHBoxLayout()
        self.align_h_combo = QComboBox()
        for code, lbl in (("left", "Trái"), ("center", "Giữa"), ("right", "Phải"), ("justify", "Đều")):
            self.align_h_combo.addItem(lbl, code)
        self.align_h_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "align_h", str(self.align_h_combo.currentData()))))
        self.align_v_combo = QComboBox()
        for code, lbl in (("top", "Trên"), ("middle", "Giữa"), ("bottom", "Dưới")):
            self.align_v_combo.addItem(lbl, code)
        self.align_v_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "align_v", str(self.align_v_combo.currentData()))))
        align_row.addWidget(self.align_h_combo)
        align_row.addWidget(self.align_v_combo)
        form.addRow("Căn lề:", align_row)

        self.sl_letter_sp = SliderSpinBox(-20, 80, 0.5, 1, " px")
        self.sl_letter_sp.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "letter_spacing", v)))
        form.addRow("K/c ký tự:", self.sl_letter_sp)

        self.sl_line_h = SliderSpinBox(0.6, 3.0, 0.05, 2, "x")
        self.sl_line_h.setValue(1.2)
        self.sl_line_h.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "line_height", v)))
        form.addRow("K/c dòng:", self.sl_line_h)

        self.sl_word_sp = SliderSpinBox(-20, 80, 1.0, 0, " px")
        self.sl_word_sp.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "word_spacing", v)))
        form.addRow("K/c từ:", self.sl_word_sp)
        lay.addWidget(grp_fmt)

        # Biến đổi hình học (Transform)
        grp_tr = QGroupBox("Vị trí & Biến đổi (Transform)")
        tform = QFormLayout(grp_tr)
        tform.setSpacing(5)

        self.sl_pos_x = SliderSpinBox(0, 100, 0.5, 1, "%")
        self.sl_pos_x.setValue(50)
        self.sl_pos_x.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "pos_x", v / 100.0)))
        tform.addRow("Tọa độ X:", self.sl_pos_x)

        self.sl_pos_y = SliderSpinBox(0, 100, 0.5, 1, "%")
        self.sl_pos_y.setValue(80)
        self.sl_pos_y.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "pos_y", v / 100.0)))
        tform.addRow("Tọa độ Y:", self.sl_pos_y)

        self.sl_scale_x = SliderSpinBox(10, 400, 1, 0, "%")
        self.sl_scale_x.setValue(100)
        self.sl_scale_x.valueChanged.connect(self._on_scale_x_changed)
        tform.addRow("Co giãn X:", self.sl_scale_x)

        self.sl_scale_y = SliderSpinBox(10, 400, 1, 0, "%")
        self.sl_scale_y.setValue(100)
        self.sl_scale_y.valueChanged.connect(self._on_scale_y_changed)
        tform.addRow("Co giãn Y:", self.sl_scale_y)

        self.sl_rotation = SliderSpinBox(0, 360, 1, 0, "°")
        self.sl_rotation.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "rotation", v)))
        tform.addRow("Xoay 360°:", self.sl_rotation)

        self.sl_skew_x = SliderSpinBox(-45, 45, 1, 0, "°")
        self.sl_skew_x.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "skew_x", v)))
        tform.addRow("Nghiêng X:", self.sl_skew_x)

        self.sl_skew_y = SliderSpinBox(-45, 45, 1, 0, "°")
        self.sl_skew_y.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "skew_y", v)))
        tform.addRow("Nghiêng Y:", self.sl_skew_y)

        self.sl_opacity = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_opacity.setValue(100)
        self.sl_opacity.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "opacity", v)))
        tform.addRow("Trong suốt:", self.sl_opacity)

        self.sl_anchor_x = SliderSpinBox(0, 100, 5, 0, "%")
        self.sl_anchor_x.setValue(50)
        self.sl_anchor_x.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "anchor_x", v / 100.0)))
        tform.addRow("Điểm neo X:", self.sl_anchor_x)

        self.sl_anchor_y = SliderSpinBox(0, 100, 5, 0, "%")
        self.sl_anchor_y.setValue(50)
        self.sl_anchor_y.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "anchor_y", v / 100.0)))
        tform.addRow("Điểm neo Y:", self.sl_anchor_y)

        flip_row = QHBoxLayout()
        self.chk_flip_h = QCheckBox("Lật ngang")
        self.chk_flip_h.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "flip_h", v)))
        self.chk_flip_v = QCheckBox("Lật dọc")
        self.chk_flip_v.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "flip_v", v)))
        self.chk_lock_ratio = QCheckBox("Khóa tỷ lệ")
        self.chk_lock_ratio.setChecked(True)
        self.chk_lock_ratio.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly, "lock_ratio", v)))
        flip_row.addWidget(self.chk_flip_h)
        flip_row.addWidget(self.chk_flip_v)
        flip_row.addWidget(self.chk_lock_ratio)
        tform.addRow(flip_row)

        btn_reset = QPushButton("Khôi phục thông số mặc định")
        btn_reset.clicked.connect(self._reset_transform_defaults)
        tform.addRow(btn_reset)

        lay.addWidget(grp_tr)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 3: MẪU CHỮ (60+ Working Presets Thumbnail Grid)
    # ==================================================================

    def _build_tab_presets(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        top = QHBoxLayout()
        self.preset_cat_combo = QComboBox()
        self.preset_cat_combo.addItem("Tất cả (60+ mẫu)", "Tất cả")
        self.preset_cat_combo.addItem("★ Mẫu yêu thích", "__fav__")
        for cat in PRESET_CATEGORIES:
            self.preset_cat_combo.addItem(cat, cat)
        self.preset_cat_combo.currentIndexChanged.connect(self._reload_preset_grid)
        top.addWidget(self.preset_cat_combo, 1)
        lay.addLayout(top)

        act_row = QHBoxLayout()
        btn_save_p = QPushButton("Lưu mẫu mới")
        btn_save_p.setToolTip("Lưu kiểu chữ của lớp đang chọn thành mẫu tùy chỉnh")
        btn_save_p.clicked.connect(self._save_custom_preset)
        btn_exp_p = QPushButton("Xuất JSON")
        btn_exp_p.clicked.connect(self._export_presets_json)
        btn_imp_p = QPushButton("Nhập JSON")
        btn_imp_p.clicked.connect(self._import_presets_json)
        act_row.addWidget(btn_save_p)
        act_row.addWidget(btn_exp_p)
        act_row.addWidget(btn_imp_p)
        lay.addLayout(act_row)

        self.preset_list = QListWidget()
        self.preset_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.preset_list.setIconSize(QSize(136, 58))
        self.preset_list.setGridSize(QSize(148, 82))
        self.preset_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.preset_list.setWrapping(True)
        self.preset_list.setSpacing(4)
        self.preset_list.setMinimumHeight(340)
        self.preset_list.itemClicked.connect(self._apply_preset_item)
        lay.addWidget(self.preset_list, 1)

        fav_row = QHBoxLayout()
        btn_fav_p = QPushButton("★ Đánh dấu mẫu yêu thích")
        btn_fav_p.clicked.connect(self._toggle_fav_preset)
        fav_row.addWidget(btn_fav_p)
        lay.addLayout(fav_row)

        self._reload_preset_grid()
        return w

    # ==================================================================
    # TAB 4: HIỆU ỨNG (Màu, Viền đa lớp, Bóng, Nền, 21 Hiệu ứng nghệ thuật)
    # ==================================================================

    def _build_tab_effects(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # A. Màu chữ
        grp_col = QGroupBox("Màu chữ & Gradient")
        cf = QFormLayout(grp_col)
        self.color_mode_combo = QComboBox()
        for code, lbl in (
            ("solid", "Màu đơn (Solid)"),
            ("linear", "Gradient tuyến tính (Linear)"),
            ("radial", "Gradient tỏa tròn (Radial)"),
            ("animated", "Gradient chuyển động"),
            ("rainbow", "Màu cầu vồng (Rainbow)"),
        ):
            self.color_mode_combo.addItem(lbl, code)
        self.color_mode_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "color_mode", str(self.color_mode_combo.currentData()))))
        cf.addRow("Chế độ màu:", self.color_mode_combo)

        crow = QHBoxLayout()
        self.btn_color1 = ColorPickButton("#ffffff", "Màu chính")
        self.btn_color2 = ColorPickButton("#f43f5e", "Màu Gradient 2")
        self.btn_color3 = ColorPickButton("#8b5cf6", "Màu Gradient 3")
        self.btn_color1.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly, "color1", c)))
        self.btn_color2.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly, "color2", c)))
        self.btn_color3.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly, "color3", c)))
        crow.addWidget(self.btn_color1)
        crow.addWidget(self.btn_color2)
        crow.addWidget(self.btn_color3)
        cf.addRow("Bảng màu:", crow)

        self.sl_grad_angle = SliderSpinBox(0, 360, 5, 0, "°")
        self.sl_grad_angle.setValue(90)
        self.sl_grad_angle.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "gradient_angle", v)))
        cf.addRow("Góc Gradient:", self.sl_grad_angle)

        eye_row = QHBoxLayout()
        btn_eye = QPushButton("💉 Hút màu từ video")
        btn_eye.setToolTip("Nhấp vào bất kỳ điểm nào trên video Preview để lấy màu thật")
        btn_eye.clicked.connect(self.eyedropper_requested.emit)
        eye_row.addWidget(btn_eye)
        for sw in self._favorite_colors[:6]:
            sb = QPushButton()
            sb.setFixedSize(20, 20)
            sb.setStyleSheet(f"background:{sw}; border:1px solid #555; border-radius:4px;")
            sb.setToolTip(f"Màu nhanh {sw}")
            sb.clicked.connect(lambda _=False, col=sw: self._quick_pick_color(col))
            eye_row.addWidget(sb)
        cf.addRow("Nhanh:", eye_row)
        lay.addWidget(grp_col)

        # B. Viền chữ (Đa lớp)
        grp_st = QGroupBox("Viền chữ (Stroke đa lớp)")
        sf = QFormLayout(grp_st)
        st_bar = QHBoxLayout()
        self.stroke_idx_combo = QComboBox()
        self.stroke_idx_combo.currentIndexChanged.connect(self._load_stroke_controls)
        btn_add_st = QPushButton("+ Viền")
        btn_add_st.clicked.connect(self._add_stroke_layer)
        btn_del_st = QPushButton("- Xóa")
        btn_del_st.clicked.connect(self._remove_stroke_layer)
        btn_tt_st = QPushButton("Viền TikTok")
        btn_tt_st.setToolTip("Áp dụng nhanh viền trắng + viền đen kiểu TikTok")
        btn_tt_st.clicked.connect(self._apply_tiktok_stroke)
        st_bar.addWidget(self.stroke_idx_combo, 1)
        st_bar.addWidget(btn_add_st)
        st_bar.addWidget(btn_del_st)
        st_bar.addWidget(btn_tt_st)
        sf.addRow("Lớp viền:", st_bar)

        self.chk_st_en = QCheckBox("Bật lớp viền này")
        self.chk_st_en.toggled.connect(lambda v: self._mutate_stroke(lambda s: setattr(s, "enabled", v)))
        self.chk_st_glow = QCheckBox("Viền phát sáng")
        self.chk_st_glow.toggled.connect(lambda v: self._mutate_stroke(lambda s: setattr(s, "glow", v)))
        self.chk_st_grad = QCheckBox("Viền Gradient")
        self.chk_st_grad.toggled.connect(lambda v: self._mutate_stroke(lambda s: setattr(s, "gradient", v)))
        st_chk_row = QHBoxLayout()
        st_chk_row.addWidget(self.chk_st_en)
        st_chk_row.addWidget(self.chk_st_glow)
        st_chk_row.addWidget(self.chk_st_grad)
        sf.addRow(st_chk_row)

        self.st_pos_combo = QComboBox()
        for code, lbl in (("outer", "Viền ngoài"), ("center", "Viền giữa"), ("inner", "Viền trong")):
            self.st_pos_combo.addItem(lbl, code)
        self.st_pos_combo.currentIndexChanged.connect(lambda: self._mutate_stroke(lambda s: setattr(s, "position", str(self.st_pos_combo.currentData()))))
        sf.addRow("Vị trí viền:", self.st_pos_combo)

        self.sl_st_width = SliderSpinBox(0, 40, 0.5, 1, " px")
        self.sl_st_width.valueChanged.connect(lambda v: self._mutate_stroke(lambda s: setattr(s, "width", v)))
        sf.addRow("Độ dày:", self.sl_st_width)

        st_col_row = QHBoxLayout()
        self.btn_st_col1 = ColorPickButton("#000000", "Màu viền 1")
        self.btn_st_col2 = ColorPickButton("#ffffff", "Màu viền 2 (Gradient)")
        self.btn_st_col1.colorChanged.connect(lambda c: self._mutate_stroke(lambda s: setattr(s, "color", c)))
        self.btn_st_col2.colorChanged.connect(lambda c: self._mutate_stroke(lambda s: setattr(s, "color2", c)))
        st_col_row.addWidget(self.btn_st_col1)
        st_col_row.addWidget(self.btn_st_col2)
        sf.addRow("Màu viền:", st_col_row)
        lay.addWidget(grp_st)

        # C. Bóng chữ (Shadow)
        grp_sh = QGroupBox("Bóng chữ (Shadow)")
        shf = QFormLayout(grp_sh)
        sh_top = QHBoxLayout()
        self.chk_sh_en = QCheckBox("Bật bóng chữ")
        self.chk_sh_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "enabled", v)))
        self.sh_style_combo = QComboBox()
        for code, lbl in (("soft", "Bóng mềm"), ("hard", "Bóng cứng"), ("long", "Bóng dài"), ("multi", "Bóng đa lớp")):
            self.sh_style_combo.addItem(lbl, code)
        self.sh_style_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly.shadow, "style", str(self.sh_style_combo.currentData()))))
        self.btn_sh_col = ColorPickButton("#000000", "Màu bóng")
        self.btn_sh_col.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.shadow, "color", c)))
        sh_top.addWidget(self.chk_sh_en)
        sh_top.addWidget(self.sh_style_combo, 1)
        sh_top.addWidget(self.btn_sh_col)
        shf.addRow(sh_top)

        self.sl_sh_angle = SliderSpinBox(0, 360, 5, 0, "°")
        self.sl_sh_angle.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "angle_deg", v)))
        shf.addRow("Góc đổ:", self.sl_sh_angle)

        self.sl_sh_dist = SliderSpinBox(0, 60, 1, 0, " px")
        self.sl_sh_dist.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "distance", v)))
        shf.addRow("Khoảng cách:", self.sl_sh_dist)

        self.sl_sh_blur = SliderSpinBox(0, 40, 1, 0, " px")
        self.sl_sh_blur.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "blur", v)))
        shf.addRow("Độ nhòe:", self.sl_sh_blur)

        self.sl_sh_op = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_sh_op.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.shadow, "opacity", v / 100.0)))
        shf.addRow("Độ mờ:", self.sl_sh_op)
        lay.addWidget(grp_sh)

        # D. Nền sau chữ (Background)
        grp_bg = QGroupBox("Nền sau chữ (Background)")
        bgf = QFormLayout(grp_bg)
        bg_top = QHBoxLayout()
        self.chk_bg_en = QCheckBox("Bật nền")
        self.chk_bg_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "enabled", v)))
        self.bg_style_combo = QComboBox()
        for code, lbl in (
            ("block", "Khối toàn đoạn"),
            ("line", "Theo từng dòng"),
            ("pill", "Dạng viên thuốc (Pill)"),
            ("glass", "Kính mờ (Glassmorphism)"),
            ("highlight", "Highlight đánh dấu"),
        ):
            self.bg_style_combo.addItem(lbl, code)
        self.bg_style_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly.background, "style", str(self.bg_style_combo.currentData()))))
        self.chk_bg_grad = QCheckBox("Gradient")
        self.chk_bg_grad.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "gradient", v)))
        bg_top.addWidget(self.chk_bg_en)
        bg_top.addWidget(self.bg_style_combo, 1)
        bg_top.addWidget(self.chk_bg_grad)
        bgf.addRow(bg_top)

        bg_col_row = QHBoxLayout()
        self.btn_bg_col1 = ColorPickButton("#11101a", "Màu nền 1")
        self.btn_bg_col2 = ColorPickButton("#4c1d95", "Màu nền 2")
        self.btn_bg_col1.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.background, "color", c)))
        self.btn_bg_col2.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.background, "color2", c)))
        bg_col_row.addWidget(self.btn_bg_col1)
        bg_col_row.addWidget(self.btn_bg_col2)
        bgf.addRow("Màu nền:", bg_col_row)

        self.sl_bg_rad = SliderSpinBox(0, 60, 1, 0, " px")
        self.sl_bg_rad.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "radius", v)))
        bgf.addRow("Bo góc:", self.sl_bg_rad)

        self.sl_bg_op = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_bg_op.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.background, "opacity", v / 100.0)))
        bgf.addRow("Độ mờ nền:", self.sl_bg_op)

        pad_grid = QHBoxLayout()
        self.sp_pad_t = QSpinBox()
        self.sp_pad_r = QSpinBox()
        self.sp_pad_b = QSpinBox()
        self.sp_pad_l = QSpinBox()
        for sp, prop, lbl in ((self.sp_pad_t, "pad_top", "Trên"), (self.sp_pad_r, "pad_right", "Phải"), (self.sp_pad_b, "pad_bottom", "Dưới"), (self.sp_pad_l, "pad_left", "Trái")):
            sp.setRange(0, 120)
            sp.setPrefix(f"{lbl}:")
            sp.valueChanged.connect(lambda v, p=prop: self._mutate(lambda ly: setattr(ly.background, p, float(v))))
            pad_grid.addWidget(sp)
        bgf.addRow("Padding 4 cạnh:", pad_grid)
        lay.addWidget(grp_bg)

        # E. Hiệu ứng nghệ thuật
        grp_art = QGroupBox("Hiệu ứng nghệ thuật & Chất liệu")
        af = QFormLayout(grp_art)
        self.art_combo = QComboBox()
        for code, lbl in ART_EFFECTS:
            self.art_combo.addItem(lbl, code)
        self.art_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly, "art_effect", str(self.art_combo.currentData()))))
        af.addRow("Hiệu ứng:", self.art_combo)

        self.sl_eff_int = SliderSpinBox(0.1, 3.0, 0.1, 1, "x")
        self.sl_eff_int.setValue(1.0)
        self.sl_eff_int.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "effect_intensity", v)))
        af.addRow("Cường độ:", self.sl_eff_int)

        tex_row = QHBoxLayout()
        btn_tex = QPushButton("Chọn ảnh chất liệu chữ...")
        btn_tex.clicked.connect(self._pick_texture_image)
        btn_tex_clr = QPushButton("Xóa ảnh")
        btn_tex_clr.clicked.connect(lambda: self._mutate(lambda ly: setattr(ly, "texture_image_path", "")))
        tex_row.addWidget(btn_tex, 1)
        tex_row.addWidget(btn_tex_clr)
        af.addRow("Chất liệu ảnh:", tex_row)
        lay.addWidget(grp_art)

        lay.addStretch()
        return w

    # ==================================================================
    # TAB 5: CHUYỂN ĐỘNG (IN + LOOP + OUT độc lập)
    # ==================================================================

    def _build_tab_animation(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        sub_tabs = QTabWidget()
        self._anim_widgets: dict[str, dict[str, Any]] = {}

        for key, title, items in (
            ("anim_in", "Xuất hiện - IN", IN_ANIMATIONS),
            ("anim_loop", "Liên tục - LOOP", LOOP_ANIMATIONS),
            ("anim_out", "Biến mất - OUT", OUT_ANIMATIONS),
        ):
            tab_w = QWidget()
            f = QFormLayout(tab_w)
            f.setSpacing(6)

            cmb = QComboBox()
            for code, lbl in items:
                cmb.addItem(lbl, code)
            cmb.currentIndexChanged.connect(lambda _=0, k=key, c=cmb: self._mutate(lambda ly: setattr(getattr(ly, k), "name", str(c.currentData()))))
            f.addRow("Hiệu ứng:", cmb)

            sl_dur = SliderSpinBox(100, 5000, 50, 0, " ms")
            sl_dur.setValue(500)
            sl_dur.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "duration_ms", int(v))))
            f.addRow("Thời lượng:", sl_dur)

            sl_spd = SliderSpinBox(0.2, 5.0, 0.1, 1, "x")
            sl_spd.setValue(1.0)
            sl_spd.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "speed", v)))
            f.addRow("Tốc độ:", sl_spd)

            sl_del = SliderSpinBox(0, 5000, 50, 0, " ms")
            sl_del.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "delay_ms", int(v))))
            f.addRow("Độ trễ:", sl_del)

            sl_int = SliderSpinBox(0.1, 3.0, 0.1, 1, "x")
            sl_int.setValue(1.0)
            sl_int.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "intensity", v)))
            f.addRow("Cường độ:", sl_int)

            cmb_dir = QComboBox()
            for dc, dl in (("left", "Trái"), ("right", "Phải"), ("up", "Trên"), ("down", "Dưới")):
                cmb_dir.addItem(dl, dc)
            cmb_dir.currentIndexChanged.connect(lambda _=0, k=key, c=cmb_dir: self._mutate(lambda ly: setattr(getattr(ly, k), "direction", str(c.currentData()))))
            f.addRow("Hướng:", cmb_dir)

            sp_loops = QSpinBox()
            sp_loops.setRange(0, 999)
            sp_loops.setSpecialValueText("Vô hạn")
            sp_loops.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "loops", int(v))))
            f.addRow("Số lần lặp:", sp_loops)

            sl_stag = SliderSpinBox(0, 300, 5, 0, " ms")
            sl_stag.setValue(35)
            sl_stag.valueChanged.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "char_stagger_ms", int(v))))
            f.addRow("K/c ký tự:", sl_stag)

            chk_rev = QCheckBox("Đảo ngược chiều hiệu ứng")
            chk_rev.toggled.connect(lambda v, k=key: self._mutate(lambda ly: setattr(getattr(ly, k), "reverse", v)))
            f.addRow(chk_rev)

            cmb_ease = QComboBox()
            for ec, el in EASINGS:
                cmb_ease.addItem(el, ec)
            cmb_ease.currentIndexChanged.connect(lambda _=0, k=key, c=cmb_ease: self._mutate(lambda ly: setattr(getattr(ly, k), "easing", str(c.currentData()))))
            f.addRow("Đường cong:", cmb_ease)

            self._anim_widgets[key] = {
                "name": cmb,
                "duration_ms": sl_dur,
                "speed": sl_spd,
                "delay_ms": sl_del,
                "intensity": sl_int,
                "direction": cmb_dir,
                "loops": sp_loops,
                "char_stagger_ms": sl_stag,
                "reverse": chk_rev,
                "easing": cmb_ease,
            }
            sub_tabs.addTab(tab_w, title)

        lay.addWidget(sub_tabs)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 6: CHỮ CHẠY (SCROLLING TEXT / MARQUEE)
    # ==================================================================

    def _build_tab_marquee(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        form.setSpacing(6)

        self.chk_mq_en = QCheckBox("Bật chế độ Chữ chạy (Marquee / Bảng LED)")
        self.chk_mq_en.setStyleSheet("font-weight: 700; color: #e9d5ff;")
        self.chk_mq_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "enabled", v)))
        form.addRow(self.chk_mq_en)

        self.mq_mode_combo = QComboBox()
        for code, lbl in MARQUEE_MODES:
            self.mq_mode_combo.addItem(lbl, code)
        self.mq_mode_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly.marquee, "mode", str(self.mq_mode_combo.currentData()))))
        form.addRow("Kiểu chạy:", self.mq_mode_combo)

        self.sl_mq_speed = SliderSpinBox(1, 2000, 10, 0, " px/s")
        self.sl_mq_speed.setValue(140)
        self.sl_mq_speed.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "speed_px_s", v)))
        form.addRow("Tốc độ:", self.sl_mq_speed)

        self.chk_mq_auto = QCheckBox("Tự động tính tốc độ vừa khít thời lượng clip")
        self.chk_mq_auto.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "auto_speed", v)))
        form.addRow(self.chk_mq_auto)

        self.mq_pos_combo = QComboBox()
        for code, lbl in (("bottom", "Mép dưới video"), ("top", "Mép trên video"), ("center", "Chính giữa video"), ("custom", "Vị trí tùy chỉnh")):
            self.mq_pos_combo.addItem(lbl, code)
        self.mq_pos_combo.currentIndexChanged.connect(lambda: self._mutate(lambda ly: setattr(ly.marquee, "preset_pos", str(self.mq_pos_combo.currentData()))))
        form.addRow("Vị trí sẵn:", self.mq_pos_combo)

        self.sl_mq_y = SliderSpinBox(0, 95, 1, 0, "%")
        self.sl_mq_y.setValue(86)
        self.sl_mq_y.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "region_y", v / 100.0)))
        form.addRow("Tọa độ Y vùng:", self.sl_mq_y)

        self.sl_mq_h = SliderSpinBox(5, 100, 1, 0, "%")
        self.sl_mq_h.setValue(11)
        self.sl_mq_h.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "region_h", v / 100.0)))
        form.addRow("Chiều cao vùng:", self.sl_mq_h)

        self.sl_mq_gap = SliderSpinBox(20, 800, 10, 0, " px")
        self.sl_mq_gap.setValue(120)
        self.sl_mq_gap.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "gap_px", v)))
        form.addRow("K/c giữa 2 lượt:", self.sl_mq_gap)

        mq_opts = QHBoxLayout()
        self.chk_mq_pause_c = QCheckBox("Tạm dừng giữa màn hình")
        self.chk_mq_pause_c.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "pause_at_center", v)))
        self.chk_mq_clip = QCheckBox("Ẩn chữ ngoài vùng (Mask)")
        self.chk_mq_clip.setChecked(True)
        self.chk_mq_clip.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "mask_clip", v)))
        mq_opts.addWidget(self.chk_mq_pause_c)
        mq_opts.addWidget(self.chk_mq_clip)
        form.addRow(mq_opts)

        # Thanh nền riêng & tiêu đề cố định bên trái (Breaking News)
        grp_bar = QGroupBox("Thanh nền & Tiêu đề cố định bên trái")
        bf = QFormLayout(grp_bar)
        self.chk_mq_bar = QCheckBox("Bật thanh nền riêng cho chữ chạy")
        self.chk_mq_bar.setChecked(True)
        self.chk_mq_bar.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "bar_enabled", v)))
        bf.addRow(self.chk_mq_bar)

        bar_col_row = QHBoxLayout()
        self.btn_mq_bar_col = ColorPickButton("#161124", "Màu thanh nền")
        self.btn_mq_bar_col.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.marquee, "bar_color", c)))
        self.btn_mq_title_bg = ColorPickButton("#dc2626", "Màu nhãn tiêu đề")
        self.btn_mq_title_bg.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.marquee, "bar_title_bg", c)))
        bar_col_row.addWidget(self.btn_mq_bar_col)
        bar_col_row.addWidget(self.btn_mq_title_bg)
        bf.addRow("Màu thanh / Nhãn:", bar_col_row)

        self.sl_mq_bar_op = SliderSpinBox(0, 100, 1, 0, "%")
        self.sl_mq_bar_op.setValue(85)
        self.sl_mq_bar_op.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.marquee, "bar_opacity", v / 100.0)))
        bf.addRow("Độ mờ thanh:", self.sl_mq_bar_op)

        self.mq_title_edit = QLineEdit("TIN NÓNG")
        self.mq_title_edit.setPlaceholderText("VD: TIN NÓNG, REVIEW PHIM...")
        self.mq_title_edit.textChanged.connect(lambda t: self._mutate(lambda ly: setattr(ly.marquee, "bar_title", t)))
        bf.addRow("Tiêu đề cố định:", self.mq_title_edit)

        lay.addLayout(form)
        lay.addWidget(grp_bar)
        lay.addStretch()
        return w

    # ==================================================================
    # TAB 7: NÂNG CAO (Keyframes ◆ + Karaoke + Song ngữ + Safe Area)
    # ==================================================================

    def _build_tab_advanced(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # Keyframes
        grp_kf = QGroupBox("Keyframe chuyển động nâng cao (◆)")
        kl = QVBoxLayout(grp_kf)
        kf_top = QHBoxLayout()
        self.kf_prop_combo = QComboBox()
        for code, lbl in KEYFRAME_PROPS:
            self.kf_prop_combo.addItem(lbl, code)
        self.kf_prop_combo.currentIndexChanged.connect(self._reload_keyframe_list)
        btn_kf_add = QPushButton("◆ Thêm KF")
        btn_kf_add.setToolTip("Thêm / Cập nhật Keyframe tại vị trí Playhead hiện tại")
        btn_kf_add.clicked.connect(self._add_keyframe_now)
        btn_kf_del = QPushButton("Xóa KF")
        btn_kf_del.clicked.connect(self._delete_selected_keyframe)
        kf_top.addWidget(self.kf_prop_combo, 1)
        kf_top.addWidget(btn_kf_add)
        kf_top.addWidget(btn_kf_del)
        kl.addLayout(kf_top)

        kf_nav = QHBoxLayout()
        btn_kf_prev = QPushButton("◀ KF trước")
        btn_kf_prev.clicked.connect(lambda: self._jump_keyframe(-1))
        btn_kf_next = QPushButton("KF sau ▶")
        btn_kf_next.clicked.connect(lambda: self._jump_keyframe(1))
        self.kf_ease_combo = QComboBox()
        for ec, el in EASINGS:
            self.kf_ease_combo.addItem(el, ec)
        kf_nav.addWidget(btn_kf_prev)
        kf_nav.addWidget(btn_kf_next)
        kf_nav.addWidget(self.kf_ease_combo, 1)
        kl.addLayout(kf_nav)

        self.kf_list = QListWidget()
        self.kf_list.setMaximumHeight(95)
        kl.addWidget(self.kf_list)
        lay.addWidget(grp_kf)

        # Karaoke & Phụ đề song ngữ
        grp_kar = QGroupBox("Karaoke từng từ & Phụ đề song ngữ")
        karf = QFormLayout(grp_kar)
        self.chk_kar_en = QCheckBox("Bật chữ Karaoke đổi màu từng từ")
        self.chk_kar_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.karaoke, "enabled", v)))
        karf.addRow(self.chk_kar_en)

        kar_cols = QHBoxLayout()
        self.btn_kar_act = ColorPickButton("#fde047", "Màu từ đang đọc")
        self.btn_kar_inact = ColorPickButton("#ffffff", "Màu từ chờ đọc")
        self.btn_kar_act.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.karaoke, "active_color", c)))
        self.btn_kar_inact.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.karaoke, "inactive_color", c)))
        kar_cols.addWidget(self.btn_kar_act)
        kar_cols.addWidget(self.btn_kar_inact)
        karf.addRow("Màu đọc / Chờ:", kar_cols)

        self.sl_kar_scale = SliderSpinBox(1.0, 1.8, 0.02, 2, "x")
        self.sl_kar_scale.setValue(1.12)
        self.sl_kar_scale.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly.karaoke, "highlight_scale", v)))
        karf.addRow("Phóng to từ:", self.sl_kar_scale)

        self.chk_bi_en = QCheckBox("Bật phụ đề song ngữ (dòng 2)")
        self.chk_bi_en.toggled.connect(lambda v: self._mutate(lambda ly: setattr(ly.karaoke, "bilingual_enabled", v)))
        karf.addRow(self.chk_bi_en)

        self.bi_text_edit = QLineEdit()
        self.bi_text_edit.setPlaceholderText("Nhập nội dung ngôn ngữ thứ 2...")
        self.bi_text_edit.textChanged.connect(lambda t: self._mutate(lambda ly: setattr(ly.karaoke, "secondary_text", t)))
        karf.addRow("Nội dung dòng 2:", self.bi_text_edit)

        self.btn_bi_col = ColorPickButton("#cbd5e1", "Màu chữ dòng 2")
        self.btn_bi_col.colorChanged.connect(lambda c: self._mutate(lambda ly: setattr(ly.karaoke, "secondary_color", c)))
        karf.addRow("Màu dòng 2:", self.btn_bi_col)
        lay.addWidget(grp_kar)

        # Thời gian hiển thị & Vùng an toàn
        grp_misc = QGroupBox("Thời gian clip & Hỗ trợ căn chỉnh")
        mf = QFormLayout(grp_misc)
        t_row = QHBoxLayout()
        self.sp_start_ms = QSpinBox()
        self.sp_start_ms.setRange(0, 36_000_000)
        self.sp_start_ms.setSuffix(" ms")
        self.sp_start_ms.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "start_ms", int(v))))
        self.sp_end_ms = QSpinBox()
        self.sp_end_ms.setRange(100, 36_000_000)
        self.sp_end_ms.setSuffix(" ms")
        self.sp_end_ms.valueChanged.connect(lambda v: self._mutate(lambda ly: setattr(ly, "end_ms", max(ly.start_ms + 200, int(v)))))
        t_row.addWidget(self.sp_start_ms)
        t_row.addWidget(QLabel("→"))
        t_row.addWidget(self.sp_end_ms)
        mf.addRow("Thời gian:", t_row)

        self.chk_safe_area = QCheckBox("Hiển thị vùng an toàn (Safe Area) trên Preview")
        self.chk_safe_area.toggled.connect(self.safe_area_toggled.emit)
        mf.addRow(self.chk_safe_area)
        lay.addWidget(grp_misc)

        lay.addStretch()
        return w

    # ==================================================================
    # Sync UI <-> Selected Layer
    # ==================================================================

    def _refresh_layer_list(self) -> None:
        self._suppress = True
        self.layer_list.clear()
        for ly in self._layers:
            prefix = ("🔒 " if ly.locked else "") + ("👁 " if ly.visible else "🚫 ")
            grp_tag = f"[{ly.group_id}] " if ly.group_id else ""
            snippet = ly.text.replace("\n", " ")[:24]
            item = QListWidgetItem(f"{prefix}{grp_tag}{ly.name} — {snippet}")
            item.setData(Qt.ItemDataRole.UserRole, ly.layer_id)
            self.layer_list.addItem(item)
            if ly.layer_id == self._selected_id:
                item.setSelected(True)
        self.lbl_status.setText(f"{len(self._layers)} lớp văn bản")
        self._suppress = False

    def _sync_ui_from_selected(self) -> None:
        ly = self.selected_layer()
        self._suppress = True
        if ly is None:
            self.text_edit.setPlainText("")
            self._suppress = False
            return

        # Tab 1
        if self.text_edit.toPlainText() != ly.text:
            self.text_edit.setPlainText(ly.text)
        self.chk_auto_wrap.setChecked(ly.auto_wrap)
        self.chk_auto_fit.setChecked(ly.auto_fit)

        # Tab 2
        self.sl_font_size.setValue(ly.font_size)
        self.btn_bold.setChecked(ly.bold)
        self.btn_italic.setChecked(ly.italic)
        self.btn_under.setChecked(ly.underline)
        self.btn_strike.setChecked(ly.strikethrough)
        self._set_combo_data(self.weight_combo, ly.font_weight)
        self._set_combo_data(self.align_h_combo, ly.align_h)
        self._set_combo_data(self.align_v_combo, ly.align_v)
        self.sl_letter_sp.setValue(ly.letter_spacing)
        self.sl_line_h.setValue(ly.line_height)
        self.sl_word_sp.setValue(ly.word_spacing)
        self.sl_pos_x.setValue(ly.pos_x * 100.0)
        self.sl_pos_y.setValue(ly.pos_y * 100.0)
        self.sl_scale_x.setValue(ly.scale_x * 100.0)
        self.sl_scale_y.setValue(ly.scale_y * 100.0)
        self.sl_rotation.setValue(ly.rotation)
        self.sl_skew_x.setValue(ly.skew_x)
        self.sl_skew_y.setValue(ly.skew_y)
        self.sl_opacity.setValue(ly.opacity)
        self.sl_anchor_x.setValue(ly.anchor_x * 100.0)
        self.sl_anchor_y.setValue(ly.anchor_y * 100.0)
        self.chk_flip_h.setChecked(ly.flip_h)
        self.chk_flip_v.setChecked(ly.flip_v)
        self.chk_lock_ratio.setChecked(ly.lock_ratio)
        self._check_vietnamese_font_warning(ly.font_family)

        # Tab 4
        self._set_combo_data(self.color_mode_combo, ly.color_mode)
        self.btn_color1.setColor(ly.color1)
        self.btn_color2.setColor(ly.color2)
        self.btn_color3.setColor(ly.color3)
        self.sl_grad_angle.setValue(ly.gradient_angle)

        self.stroke_idx_combo.clear()
        for idx, _st in enumerate(ly.strokes):
            self.stroke_idx_combo.addItem(f"Viền #{idx + 1}", idx)
        self._load_stroke_controls()

        self.chk_sh_en.setChecked(ly.shadow.enabled)
        self._set_combo_data(self.sh_style_combo, ly.shadow.style)
        self.btn_sh_col.setColor(ly.shadow.color)
        self.sl_sh_angle.setValue(ly.shadow.angle_deg)
        self.sl_sh_dist.setValue(ly.shadow.distance)
        self.sl_sh_blur.setValue(ly.shadow.blur)
        self.sl_sh_op.setValue(ly.shadow.opacity * 100.0)

        self.chk_bg_en.setChecked(ly.background.enabled)
        self._set_combo_data(self.bg_style_combo, ly.background.style)
        self.chk_bg_grad.setChecked(ly.background.gradient)
        self.btn_bg_col1.setColor(ly.background.color)
        self.btn_bg_col2.setColor(ly.background.color2)
        self.sl_bg_rad.setValue(ly.background.radius)
        self.sl_bg_op.setValue(ly.background.opacity * 100.0)
        self.sp_pad_t.setValue(int(ly.background.pad_top))
        self.sp_pad_r.setValue(int(ly.background.pad_right))
        self.sp_pad_b.setValue(int(ly.background.pad_bottom))
        self.sp_pad_l.setValue(int(ly.background.pad_left))

        self._set_combo_data(self.art_combo, ly.art_effect)
        self.sl_eff_int.setValue(ly.effect_intensity)

        # Tab 5
        for key in ("anim_in", "anim_loop", "anim_out"):
            spec: AnimationSpec = getattr(ly, key)
            wmap = self._anim_widgets[key]
            self._set_combo_data(wmap["name"], spec.name)
            wmap["duration_ms"].setValue(spec.duration_ms)
            wmap["speed"].setValue(spec.speed)
            wmap["delay_ms"].setValue(spec.delay_ms)
            wmap["intensity"].setValue(spec.intensity)
            self._set_combo_data(wmap["direction"], spec.direction)
            wmap["loops"].setValue(spec.loops)
            wmap["char_stagger_ms"].setValue(spec.char_stagger_ms)
            wmap["reverse"].setChecked(spec.reverse)
            self._set_combo_data(wmap["easing"], spec.easing)

        # Tab 6
        self.chk_mq_en.setChecked(ly.marquee.enabled)
        self._set_combo_data(self.mq_mode_combo, ly.marquee.mode)
        self.sl_mq_speed.setValue(ly.marquee.speed_px_s)
        self.chk_mq_auto.setChecked(ly.marquee.auto_speed)
        self._set_combo_data(self.mq_pos_combo, ly.marquee.preset_pos)
        self.sl_mq_y.setValue(ly.marquee.region_y * 100.0)
        self.sl_mq_h.setValue(ly.marquee.region_h * 100.0)
        self.sl_mq_gap.setValue(ly.marquee.gap_px)
        self.chk_mq_pause_c.setChecked(ly.marquee.pause_at_center)
        self.chk_mq_clip.setChecked(ly.marquee.mask_clip)
        self.chk_mq_bar.setChecked(ly.marquee.bar_enabled)
        self.btn_mq_bar_col.setColor(ly.marquee.bar_color)
        self.btn_mq_title_bg.setColor(ly.marquee.bar_title_bg)
        self.sl_mq_bar_op.setValue(ly.marquee.bar_opacity * 100.0)
        self.mq_title_edit.setText(ly.marquee.bar_title)

        # Tab 7
        self.chk_kar_en.setChecked(ly.karaoke.enabled)
        self.btn_kar_act.setColor(ly.karaoke.active_color)
        self.btn_kar_inact.setColor(ly.karaoke.inactive_color)
        self.sl_kar_scale.setValue(ly.karaoke.highlight_scale)
        self.chk_bi_en.setChecked(ly.karaoke.bilingual_enabled)
        self.bi_text_edit.setText(ly.karaoke.secondary_text)
        self.btn_bi_col.setColor(ly.karaoke.secondary_color)
        self.sp_start_ms.setValue(ly.start_ms)
        self.sp_end_ms.setValue(ly.end_ms)
        self._reload_keyframe_list()

        self._suppress = False

    def _set_combo_data(self, combo: QComboBox, value: Any) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    # ==================================================================
    # Slot Handlers
    # ==================================================================

    def _on_layer_selection_changed(self) -> None:
        if self._suppress:
            return
        sel_items = self.layer_list.selectedItems()
        if sel_items:
            self._selected_id = str(sel_items[0].data(Qt.ItemDataRole.UserRole) or "")
            self._sync_ui_from_selected()
            self.selection_changed.emit(self._selected_id)

    def _on_layers_reordered(self, *_args: Any) -> None:
        id_map = {ly.layer_id: ly for ly in self._layers}
        new_order: list[TextLayer] = []
        for i in range(self.layer_list.count()):
            lid = str(self.layer_list.item(i).data(Qt.ItemDataRole.UserRole) or "")
            if lid in id_map:
                ly = id_map[lid]
                ly.z_index = i + 1
                new_order.append(ly)
        if len(new_order) == len(self._layers):
            self._layers = new_order
            self.layers_changed.emit()

    def _rename_selected_layer(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        name, ok = QInputDialog.getText(self, "Đổi tên lớp", "Tên mới:", text=ly.name)
        if ok and name.strip():
            self._push_undo()
            ly.name = name.strip()
            self._refresh_layer_list()

    def _toggle_lock_selected(self) -> None:
        for ly in self.selected_layers():
            ly.locked = not ly.locked
        self._refresh_layer_list()
        self.layers_changed.emit()

    def _toggle_visible_selected(self) -> None:
        for ly in self.selected_layers():
            ly.visible = not ly.visible
        self._refresh_layer_list()
        self.layers_changed.emit()

    def _move_layer_z(self, delta: int) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        idx = self._layers.index(ly)
        nidx = max(0, min(len(self._layers) - 1, idx + delta))
        if nidx == idx:
            return
        self._push_undo()
        self._layers.insert(nidx, self._layers.pop(idx))
        for i, item in enumerate(self._layers):
            item.z_index = i + 1
        self._refresh_layer_list()
        self.layers_changed.emit()

    def _group_selected(self) -> None:
        targets = self.selected_layers()
        if len(targets) < 2:
            QMessageBox.information(self, "Nhóm văn bản", "Giữ Ctrl/Shift để chọn từ 2 lớp trở lên rồi bấm Nhóm.")
            return
        gid, ok = QInputDialog.getText(self, "Nhóm văn bản", "Tên nhóm:", text="Nhóm 1")
        if ok and gid.strip():
            for ly in targets:
                ly.group_id = gid.strip()
            self._refresh_layer_list()

    def _ungroup_selected(self) -> None:
        for ly in self.selected_layers():
            ly.group_id = ""
        self._refresh_layer_list()

    def _on_text_edited(self) -> None:
        if self._suppress:
            return
        txt = self.text_edit.toPlainText()
        self._mutate(lambda ly: setattr(ly, "text", txt))
        self._refresh_layer_list()

    def _transform_case(self, mode: str) -> None:
        txt = self.text_edit.toPlainText()
        if mode == "upper":
            txt = txt.upper()
        elif mode == "lower":
            txt = txt.lower()
        else:
            txt = txt.title()
        self.text_edit.setPlainText(txt)

    def _find_replace(self) -> None:
        needle = self.find_edit.text()
        if not needle:
            return
        rep = self.replace_edit.text()
        self.text_edit.setPlainText(self.text_edit.toPlainText().replace(needle, rep))

    def _import_subtitle_to_layers(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập phụ đề thành lớp văn bản",
            "",
            "Phụ đề / Kịch bản (*.srt *.ass *.vtt *.txt);;Tất cả (*.*)",
        )
        if not path:
            return
        try:
            doc = load_subtitle(Path(path))
            segs = doc.segments
            if not segs:
                return
            self._push_undo()
            base_z = len(self._layers)
            for idx, seg in enumerate(segs):
                txt = seg.translated_text.strip() or seg.source_text.strip()
                if not txt:
                    continue
                self._layers.append(
                    TextLayer(
                        name=f"Sub #{idx + 1}",
                        text=txt,
                        start_ms=seg.start_ms,
                        end_ms=max(seg.start_ms + 400, seg.end_ms),
                        track_id="T1",
                        z_index=base_z + idx + 1,
                        pos_x=0.5,
                        pos_y=0.86,
                        font_size=46.0,
                    )
                )
            if self._layers:
                self._selected_id = self._layers[-1].layer_id
            self._refresh_layer_list()
            self._sync_ui_from_selected()
            self.layers_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập phụ đề", str(exc))

    def _add_watermark_layer(self) -> None:
        name, ok = QInputDialog.getText(self, "Watermark tên kênh", "Nhập tên kênh / thương hiệu:", text="@HVSubReview")
        if ok and name.strip():
            ly = self.add_layer(name.strip(), name="Watermark kênh", start_ms=0, end_ms=self._video_duration_ms, preset_id="wm_1")
            ly.pos_x = 0.84
            ly.pos_y = 0.08
            self._sync_ui_from_selected()
            self.layers_changed.emit()

    def _add_cta_layer(self) -> None:
        ly = self.add_layer("👍 LIKE • SHARE • ĐĂNG KÝ KÊNH!", name="Kêu gọi Like/Sub", preset_id="wm_3")
        ly.pos_x = 0.5
        ly.pos_y = 0.14
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def _extend_selected_full_video(self) -> None:
        self._mutate(lambda ly: (setattr(ly, "start_ms", 0), setattr(ly, "end_ms", self._video_duration_ms)), push_undo=True)
        self._sync_ui_from_selected()

    # ---- Font handlers ----

    def _reload_font_list(self) -> None:
        cat = str(self.font_cat_combo.currentData() or "all")
        query = self.font_search.text().strip()
        vi_only = self.chk_vi_only.isChecked()
        if cat == "__fav__":
            fams = self.font_manager.filter_fonts(query=query, category="all", only_vietnamese=vi_only, only_favorites=True)
        elif cat == "__recent__":
            rec = list(self.font_manager.recent)
            all_f = set(self.font_manager.filter_fonts(query=query, category="all", only_vietnamese=vi_only))
            fams = [f for f in rec if f in all_f]
        else:
            fams = self.font_manager.filter_fonts(query=query, category=cat, only_vietnamese=vi_only)

        self.font_list.clear()
        fav_set = set(self.font_manager.favorites)
        for fam in fams[:160]:
            star = "★ " if fam in fav_set else ""
            vi_tag = " [VN]" if self.font_manager.supports_vietnamese(fam) else " [!]"
            item = QListWidgetItem(f"{star}{fam}{vi_tag}")
            item.setData(Qt.ItemDataRole.UserRole, fam)
            item.setFont(QFont(fam, 11))
            self.font_list.addItem(item)

    def _on_font_clicked(self, item: QListWidgetItem) -> None:
        fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not fam:
            return
        self.font_manager.mark_recent(fam)
        self._mutate(lambda ly: setattr(ly, "font_family", fam), push_undo=True)
        self._check_vietnamese_font_warning(fam)

    def _on_font_hovered(self, item: QListWidgetItem) -> None:
        fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
        ly = self.selected_layer()
        if fam and ly and not ly.locked:
            ly.font_family = fam
            self.layers_changed.emit()

    def _check_vietnamese_font_warning(self, family: str) -> None:
        if not self.font_manager.check_vietnamese_support(family):
            self.lbl_font_warn.setText(f"⚠ Font '{family}' có thể thiếu một số dấu tiếng Việt — sẽ tự động bù bằng font thay thế an toàn.")
        else:
            self.lbl_font_warn.setText("")

    def _toggle_fav_font(self) -> None:
        item = self.font_list.currentItem()
        if not item:
            return
        fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if fam:
            self.font_manager.toggle_favorite(fam)
            self._reload_font_list()

    def _import_font_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập file Font chữ",
            "",
            "Font (*.ttf *.otf *.woff *.woff2);;Tất cả (*.*)",
        )
        if not path:
            return
        fams = self.font_manager.import_font_file(Path(path))
        if fams:
            self._reload_font_list()
            QMessageBox.information(self, "Nhập font thành công", f"Đã nạp font: {', '.join(fams)}")
        else:
            QMessageBox.warning(self, "Không thể nhập font", "Không thể đọc tệp font này.")

    def _on_scale_x_changed(self, v: float) -> None:
        if self._suppress:
            return
        if self.chk_lock_ratio.isChecked():
            self._suppress = True
            self.sl_scale_y.setValue(v)
            self._suppress = False
            self._mutate(lambda ly: (setattr(ly, "scale_x", v / 100.0), setattr(ly, "scale_y", v / 100.0)))
        else:
            self._mutate(lambda ly: setattr(ly, "scale_x", v / 100.0))

    def _on_scale_y_changed(self, v: float) -> None:
        if self._suppress:
            return
        if self.chk_lock_ratio.isChecked():
            self._suppress = True
            self.sl_scale_x.setValue(v)
            self._suppress = False
            self._mutate(lambda ly: (setattr(ly, "scale_x", v / 100.0), setattr(ly, "scale_y", v / 100.0)))
        else:
            self._mutate(lambda ly: setattr(ly, "scale_y", v / 100.0))

    def _reset_transform_defaults(self) -> None:
        def _reset(ly: TextLayer) -> None:
            ly.pos_x, ly.pos_y = 0.5, 0.80
            ly.scale_x, ly.scale_y = 1.0, 1.0
            ly.rotation, ly.skew_x, ly.skew_y = 0.0, 0.0, 0.0
            ly.flip_h, ly.flip_v = False, False
            ly.opacity = 100.0
            ly.anchor_x, ly.anchor_y = 0.5, 0.5

        self._mutate(_reset, push_undo=True)
        self._sync_ui_from_selected()

    # ---- Preset handlers ----

    def _reload_preset_grid(self) -> None:
        cat = str(self.preset_cat_combo.currentData() or "Tất cả")
        presets = self.preset_library.filter_by_category(cat)
        self.preset_list.clear()
        for p in presets:
            pix = self.renderer.render_preset_thumbnail(p, 136, 58)
            star = "★ " if p.preset_id in self.preset_library.favorites else ""
            item = QListWidgetItem(QIcon(pix), f"{star}{p.name}")
            item.setData(Qt.ItemDataRole.UserRole, p.preset_id)
            item.setToolTip(f"{p.name} ({p.category}) — Nhấp để áp dụng cho các lớp đang chọn")
            self.preset_list.addItem(item)

    def _apply_preset_item(self, item: QListWidgetItem) -> None:
        pid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        preset = next((p for p in self.preset_library.all_presets() if p.preset_id == pid), None)
        if not preset:
            return
        if not self._layers:
            self.add_layer(preset_id=pid)
            return
        self._mutate(lambda ly: preset.apply_to(ly), push_undo=True)
        self._sync_ui_from_selected()

    def _toggle_fav_preset(self) -> None:
        item = self.preset_list.currentItem()
        if not item:
            return
        pid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if pid:
            self.preset_library.toggle_favorite(pid)
            self._reload_preset_grid()

    def _save_custom_preset(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        name, ok = QInputDialog.getText(self, "Lưu mẫu chữ tùy chỉnh", "Tên mẫu:", text=f"Mẫu {ly.name}")
        if ok and name.strip():
            self.preset_library.save_custom_from_layer(name.strip(), "Thịnh hành", ly)
            self._reload_preset_grid()

    def _export_presets_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Preset JSON", "hvsub_text_presets.json", "JSON (*.json)")
        if path:
            self.preset_library.export_json(Path(path))
            QMessageBox.information(self, "Xuất Preset", f"Đã xuất Preset ra:\n{path}")

    def _import_presets_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Preset JSON", "", "JSON (*.json)")
        if path:
            count = self.preset_library.import_json(Path(path))
            self._reload_preset_grid()
            QMessageBox.information(self, "Nhập Preset", f"Đã nhập {count} mẫu chữ tùy chỉnh.")

    # ---- Stroke & Color handlers ----

    def _quick_pick_color(self, hex_col: str) -> None:
        self.btn_color1.setColor(hex_col)
        self._mutate(lambda ly: setattr(ly, "color1", hex_col))

    def _current_stroke(self) -> StrokeSpec | None:
        ly = self.selected_layer()
        if not ly or not ly.strokes:
            return None
        idx = max(0, min(len(ly.strokes) - 1, self.stroke_idx_combo.currentIndex()))
        return ly.strokes[idx]

    def _load_stroke_controls(self) -> None:
        st = self._current_stroke()
        prev = self._suppress
        self._suppress = True
        if st:
            self.chk_st_en.setChecked(st.enabled)
            self.chk_st_glow.setChecked(st.glow)
            self.chk_st_grad.setChecked(st.gradient)
            self._set_combo_data(self.st_pos_combo, st.position)
            self.sl_st_width.setValue(st.width)
            self.btn_st_col1.setColor(st.color)
            self.btn_st_col2.setColor(st.color2)
        self._suppress = prev

    def _mutate_stroke(self, fn: Any) -> None:
        if self._suppress:
            return
        idx = max(0, self.stroke_idx_combo.currentIndex())

        def _apply(ly: TextLayer) -> None:
            if not ly.strokes:
                ly.strokes.append(StrokeSpec())
            s = ly.strokes[min(idx, len(ly.strokes) - 1)]
            fn(s)

        self._mutate(_apply)

    def _add_stroke_layer(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        self._push_undo()
        ly.strokes.append(StrokeSpec(enabled=True, color="#ffffff", width=8.0, position="outer"))
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def _remove_stroke_layer(self) -> None:
        ly = self.selected_layer()
        if not ly or len(ly.strokes) <= 1:
            return
        idx = max(0, min(len(ly.strokes) - 1, self.stroke_idx_combo.currentIndex()))
        self._push_undo()
        ly.strokes.pop(idx)
        self._sync_ui_from_selected()
        self.layers_changed.emit()

    def _apply_tiktok_stroke(self) -> None:
        def _tt(ly: TextLayer) -> None:
            ly.color_mode = "solid"
            ly.color1 = "#111111"
            ly.strokes = [
                StrokeSpec(enabled=True, color="#ffffff", width=6.0, position="outer"),
                StrokeSpec(enabled=True, color="#000000", width=9.5, position="outer"),
            ]

        self._mutate(_tt, push_undo=True)
        self._sync_ui_from_selected()

    def _pick_texture_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh làm chất liệu chữ", "", "Hình ảnh (*.png *.jpg *.jpeg *.webp)")
        if path:
            self._mutate(lambda ly: setattr(ly, "texture_image_path", path))

    # ---- Keyframe handlers ----

    def _reload_keyframe_list(self) -> None:
        self.kf_list.clear()
        ly = self.selected_layer()
        if not ly:
            return
        prop = str(self.kf_prop_combo.currentData() or "pos_x")
        for kf in sorted(ly.keyframes.get(prop, []), key=lambda k: k.time_ms):
            item = QListWidgetItem(f"◆ {kf.time_ms / 1000.0:.2f}s  →  {kf.value:.3f} ({kf.easing})")
            item.setData(Qt.ItemDataRole.UserRole, kf.time_ms)
            self.kf_list.addItem(item)

    def _current_prop_value(self, ly: TextLayer, prop: str) -> float:
        if prop == "stroke_scale":
            return 1.0
        if prop == "blur":
            return 0.0
        return float(getattr(ly, prop, 0.0))

    def _add_keyframe_now(self) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        prop = str(self.kf_prop_combo.currentData() or "pos_x")
        ease = str(self.kf_ease_combo.currentData() or "ease_in_out")
        val = self._current_prop_value(ly, prop)
        self._push_undo()
        kfs = [k for k in ly.keyframes.get(prop, []) if abs(k.time_ms - self._current_time_ms) > 40]
        kfs.append(TextKeyframe(time_ms=self._current_time_ms, value=val, easing=ease))
        kfs.sort(key=lambda k: k.time_ms)
        ly.keyframes[prop] = kfs
        self._reload_keyframe_list()
        self.layers_changed.emit()

    def _delete_selected_keyframe(self) -> None:
        ly = self.selected_layer()
        item = self.kf_list.currentItem()
        if not ly or not item:
            return
        t_ms = int(item.data(Qt.ItemDataRole.UserRole))
        prop = str(self.kf_prop_combo.currentData() or "pos_x")
        self._push_undo()
        ly.keyframes[prop] = [k for k in ly.keyframes.get(prop, []) if k.time_ms != t_ms]
        self._reload_keyframe_list()
        self.layers_changed.emit()

    def _jump_keyframe(self, direction: int) -> None:
        ly = self.selected_layer()
        if not ly:
            return
        prop = str(self.kf_prop_combo.currentData() or "pos_x")
        times = sorted({k.time_ms for k in ly.keyframes.get(prop, [])})
        if not times:
            return
        if direction < 0:
            prevs = [t for t in times if t < self._current_time_ms - 10]
            if prevs:
                self.seek_requested.emit(prevs[-1])
        else:
            nxts = [t for t in times if t > self._current_time_ms + 10]
            if nxts:
                self.seek_requested.emit(nxts[0])
