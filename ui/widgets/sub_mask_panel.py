from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.sub_mask import (
    AI_QUALITY_MODES,
    MASK_MODES,
    MASK_SHAPES,
    SCAN_MODES,
    SubMaskEngine,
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

# 6 kiểu che trực quan hiển thị dạng lưới 3×2 Thumbnail
THUMB_MODES: list[tuple[str, str, str]] = [
    ("gaussian_blur", "Gaussian Blur", "Làm mờ mềm"),
    ("mosaic", "Mosaic", "Che ô vuông"),
    ("pixelate", "Pixelate", "Che điểm ảnh"),
    ("solid_color", "Solid Color", "Che màu đơn"),
    ("glassmorphism", "Glass Blur", "Kính mờ"),
    ("clone_neighbor", "Clone nền", "Background Clone · Sao chép nền lân cận"),
]

# 6 mẫu che nhanh (Quick Presets)
QUICK_PRESETS: list[tuple[str, str, dict[str, Any]]] = [
    ("vert_9_16", "Phim dọc", dict(x=0.05, y=0.74, w=0.90, h=0.14, mode="gaussian_blur", blur_strength=70.0, feather=14.0)),
    ("horiz_16_9", "Phim ngang", dict(x=0.075, y=0.80, w=0.85, h=0.12, mode="gaussian_blur", blur_strength=65.0, feather=12.0)),
    ("two_lines", "Hai dòng", dict(x=0.05, y=0.76, w=0.90, h=0.18, mode="gaussian_blur", blur_strength=72.0, feather=14.0)),
    ("bot_10", "Dưới 10%", dict(x=0.06, y=0.88, w=0.88, h=0.10, mode="gaussian_blur", blur_strength=65.0, feather=10.0)),
    ("bot_15", "Dưới 15%", dict(x=0.05, y=0.83, w=0.90, h=0.15, mode="gaussian_blur", blur_strength=68.0, feather=12.0)),
    ("bot_20", "Dưới 20%", dict(x=0.04, y=0.78, w=0.92, h=0.20, mode="gaussian_blur", blur_strength=72.0, feather=14.0)),
]

CHESUB_MODERN_QSS = (
    COMPACT_PANEL_QSS
    + """
QWidget#CompactPanelRoot {
    background-color: #171719;
    border-left: 1px solid #343438;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #242428;
    border: 1px solid #343438;
    border-radius: 8px;
}
QListWidget#MaskLayerList {
    background-color: #101012;
    border: 1px solid #343438;
    border-radius: 8px;
    padding: 3px;
    outline: none;
}
QListWidget#MaskLayerList::item {
    border-radius: 6px;
    margin: 1px 0;
}
QListWidget#MaskLayerList::item:selected {
    background-color: rgba(255, 23, 68, 0.12);
    border-left: 3px solid #FF1744;
}
"""
)


def _make_default_sample_frame() -> QImage:
    """Ảnh mẫu có phụ đề giả lập dùng khi chưa nạp video để lưới 3×2 hiển thị hiệu ứng thực tế."""
    img = QImage(160, 96, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(0, 0, 160, 96, QColor("#1e2538"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#3b4f78"))
    p.drawEllipse(16, 10, 48, 48)
    p.setBrush(QColor("#b85d43"))
    p.drawEllipse(88, 14, 54, 42)
    p.setBrush(QColor("#23293a"))
    p.drawRect(0, 56, 160, 40)
    p.setPen(QColor("#ffffff"))
    p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
    p.drawText(QRectF(4, 58, 152, 32), Qt.AlignmentFlag.AlignCenter, "Phụ đề mẫu · 字幕")
    p.end()
    return img


class _ModeThumbCard(QFrame):
    """Thẻ Thumbnail hiệu ứng Che Sub thật (viền đỏ + dấu tích ✓ khi đang chọn)."""

    clicked = Signal(str)

    def __init__(self, mode_code: str, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode_code = mode_code
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{title} — {subtitle}")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(66)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        self.lbl_img = QLabel()
        self.lbl_img.setFixedHeight(36)
        self.lbl_img.setMinimumWidth(0)
        self.lbl_img.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lbl_img.setScaledContents(True)
        self.lbl_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_img.setStyleSheet("border-radius: 5px; background: #101012;")
        lay.addWidget(self.lbl_img)

        self.lbl_title = QLabel(title)
        self.lbl_title.setMinimumWidth(0)
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_title.setStyleSheet("font-size: 9.5px; font-weight: 600; color: #F5F5F5;")
        lay.addWidget(self.lbl_title)

        # Dấu tích nhỏ góc trên phải khi được chọn
        self.badge_chk = QLabel("✓", self)
        self.badge_chk.setFixedSize(16, 16)
        self.badge_chk.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_chk.setStyleSheet(
            "background-color: #FF1744; color: #FFFFFF; border-radius: 8px; font-size: 10px; font-weight: 800;"
        )
        self.badge_chk.hide()
        self.set_selected(False)

    def set_preview_pixmap(self, pm: QPixmap) -> None:
        self.lbl_img.setPixmap(pm.scaled(84, 40, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        if self._selected:
            self.setStyleSheet(
                "QFrame { background-color: rgba(255, 23, 68, 0.14); border: 1.5px solid #FF1744; border-radius: 8px; }"
            )
            self.badge_chk.show()
            self.badge_chk.move(max(4, self.width() - 20), 4)
            self.badge_chk.raise_()
        else:
            self.setStyleSheet(
                "QFrame { background-color: #202024; border: 1px solid #343438; border-radius: 8px; }"
                "QFrame:hover { border-color: #FF405F; background-color: #29292D; }"
            )
            self.badge_chk.hide()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self._selected:
            self.badge_chk.move(max(4, self.width() - 20), 4)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.mode_code)
        super().mousePressEvent(event)


class SubMaskPanel(QWidget):
    """Bảng CHE SUB phong cách CapCut Desktop & Premiere Pro (350px mặc định, lưới 3×2 Thumbnail thật, Layer list, Quick Presets)."""

    regions_changed = Signal()
    selection_changed = Signal(str)
    draw_mode_toggled = Signal(bool)
    auto_detect_requested = Signal(str, float, float)
    auto_erase_requested = Signal(str, str, float, float)  # (scan_mode, ai_model, roi_min, roi_max)
    download_ai_models_requested = Signal()
    preview_3s_requested = Signal()
    apply_all_videos_requested = Signal()
    center_vietsub_requested = Signal(object)
    apply_clicked = Signal()
    close_requested = Signal()

    def __init__(self, preset_storage: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CompactPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(CHESUB_MODERN_QSS)
        self.setMinimumWidth(272)
        self.setMaximumWidth(360)

        self.preset_lib = SubMaskPresetLibrary(storage_path=preset_storage)
        self._thumb_engine = SubMaskEngine()
        self._sample_frame: QImage = _make_default_sample_frame()
        self._regions: list[SubMaskRegion] = []
        self._selected_id: str = ""
        self._current_time_ms: int = 0
        self._video_duration_ms: int = 30_000
        self._undo_stack: list[list[dict[str, Any]]] = []
        self._suppress = False
        self._master_enabled = True
        self._lock_ratio = False
        self._last_quick_preset: str = ""
        self._thumb_cards: dict[str, _ModeThumbCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 1. Thanh điều khiển phía trên: Icon + CHE SUB + Toggle + Reset + Close ----
        header = CompactPanelHeader("CHE SUB", "review")
        self.chk_master = CompactToggleSwitch(True, "Bật / Tắt toàn bộ hiệu ứng che phụ đề")
        self.chk_master.toggled.connect(self._on_master_toggled)
        btn_hdr_reset = QPushButton()
        btn_hdr_reset.setIcon(make_svg_icon("refresh", "#A1A1AA", 13))
        btn_hdr_reset.setIconSize(QSize(13, 13))
        btn_hdr_reset.setFixedSize(24, 24)
        btn_hdr_reset.setToolTip("Đặt lại vùng che về mặc định")
        btn_hdr_reset.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 5px; padding: 0; min-height: 20px; }"
            "QPushButton:hover { background: #29292D; }"
        )
        btn_hdr_reset.clicked.connect(self._reset_defaults)
        header.insert_right_widget(self.chk_master)
        header.insert_right_widget(btn_hdr_reset)
        header.close_requested.connect(self.close_requested.emit)
        root.addWidget(header)

        # ---- Nội dung cuộn mảnh ----
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(8)

        # ---- Khối TỰ ĐỘNG XÓA SUB AI (2 LỚP: RapidOCR DBNet + MI-GAN / LaMa / VSR STTN CUDA) ----
        auto_box = QFrame()
        auto_box.setStyleSheet(
            "QFrame { background-color: rgba(255, 23, 68, 0.08); border: 1px solid rgba(255, 23, 68, 0.42); border-radius: 10px; }"
        )
        ab_lay = QVBoxLayout(auto_box)
        ab_lay.setContentsMargins(8, 7, 8, 7)
        ab_lay.setSpacing(6)

        lbl_ab = QLabel("<b>✨ Tự động xóa Sub gốc (AI)</b>")
        lbl_ab.setWordWrap(True)
        lbl_ab.setStyleSheet("color: #FFFFFF; font-size: 11.5px; border: none; background: transparent;")
        ab_lay.addWidget(lbl_ab)

        self.cmb_auto_ai_model = QComboBox()
        self.cmb_auto_ai_model.setFixedHeight(26)
        self.cmb_auto_ai_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_auto_ai_model.setMinimumContentsLength(10)
        self.cmb_auto_ai_model.addItem("VSR STTN CUDA · Liên khung mượt", "sttn_cuda")
        self.cmb_auto_ai_model.addItem("LaMa FP32 AI · Xóa kỹ rất mịn", "lama")
        self.cmb_auto_ai_model.addItem("MI-GAN ONNX · Xóa nền nhẹ", "migan")
        self.cmb_auto_ai_model.addItem("Blur mờ · Siêu nhanh", "fast_blur")
        self.cmb_auto_ai_model.addItem("Lấp nền lân cận · Nhanh", "fast_clone")
        ab_lay.addWidget(self.cmb_auto_ai_model)

        ab_btns = QHBoxLayout()
        ab_btns.setSpacing(5)
        self.btn_auto_erase = QPushButton("✨ Tự động xóa Sub")
        self.btn_auto_erase.setMinimumWidth(0)
        self.btn_auto_erase.setFixedHeight(30)
        self.btn_auto_erase.setToolTip(
            "Tự dò vùng phụ đề cứng theo từng câu bằng RapidOCR PP-OCRv4 DBNet và xóa nền tự động bằng model đã chọn"
        )
        self.btn_auto_erase.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 8px; color: #FFFFFF; font-weight: 700; font-size: 12px; }"
            "QPushButton:hover { background-color: #FF405F; }"
        )
        self.btn_auto_erase.clicked.connect(self._emit_auto_erase)

        self.btn_dl_ai_models = QPushButton("⬇ Tải AI")
        self.btn_dl_ai_models.setFixedHeight(32)
        self.btn_dl_ai_models.setToolTip("Tải tự động các model xóa sub AI còn thiếu (RapidOCR, MI-GAN, LaMa, VSR STTN CUDA)")
        self.btn_dl_ai_models.clicked.connect(self.download_ai_models_requested.emit)
        ab_btns.addWidget(self.btn_auto_erase, 1)
        ab_btns.addWidget(self.btn_dl_ai_models)
        ab_lay.addLayout(ab_btns)

        self.lbl_ai_models_badge = QLabel("")
        self.lbl_ai_models_badge.setWordWrap(True)
        self.lbl_ai_models_badge.setStyleSheet("font-size: 10px; color: #A1A1AA; border: none; background: transparent;")
        ab_lay.addWidget(self.lbl_ai_models_badge)
        lay.addWidget(auto_box)

        # Hai nút chức năng thủ công: [ + Thêm vùng ] [ ✏ Vẽ tay ]
        top_r1 = QHBoxLayout()
        top_r1.setSpacing(5)
        btn_add = QPushButton("+ Thêm vùng")
        btn_add.setMinimumWidth(0)
        btn_add.setFixedHeight(28)
        btn_add.setToolTip("Tạo ngay vùng Gaussian Blur 85%×12% phía dưới video")
        btn_add.clicked.connect(lambda: self.add_region())

        self.btn_draw = QPushButton("✏ Vẽ tay")
        self.btn_draw.setMinimumWidth(0)
        self.btn_draw.setCheckable(True)
        self.btn_draw.setFixedHeight(28)
        self.btn_draw.setToolTip("Dùng chuột kéo vẽ trực tiếp vùng che trên video (nhấn ESC để hủy)")
        self.btn_draw.toggled.connect(self.draw_mode_toggled.emit)

        top_r1.addWidget(btn_add, 1)
        top_r1.addWidget(self.btn_draw, 1)
        lay.addLayout(top_r1)

        # ---- 2. Danh sách Layer vùng che (kéo thả đổi thứ tự, nhấp đúp đổi tên, icon ẩn/khóa/nhân bản/xóa) ----
        self.layer_list = QListWidget()
        self.layer_list.setObjectName("MaskLayerList")
        self.layer_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.layer_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.layer_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.layer_list.setFixedHeight(96)
        self.layer_list.currentRowChanged.connect(self._on_list_row_changed)
        self.layer_list.itemDoubleClicked.connect(self._on_list_double_clicked)
        self.layer_list.model().rowsMoved.connect(self._on_list_reordered)
        lay.addWidget(self.layer_list)

        # Combo ẩn đồng bộ để tương thích ngược với kiểm thử/gọi cũ
        self.region_combo = QComboBox()
        self.region_combo.hide()

        # ---- 3. Chọn kiểu che bằng lưới Thumbnail 3×2 + mở rộng đủ 13 chế độ ----
        sec_mode = AccordionSection("chesub_mode", "KIỂU CHE PHỤ ĐỀ", default_open=True, accent_title=True)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        for idx, (m_code, m_title, m_sub) in enumerate(THUMB_MODES):
            card = _ModeThumbCard(m_code, m_title, m_sub)
            card.clicked.connect(self._on_thumb_mode_clicked)
            self._thumb_cards[m_code] = card
            grid.addWidget(card, idx // 3, idx % 3)
        sec_mode.content_layout.addLayout(grid)

        # Dropdown đầy đủ 13 phương pháp (kể cả AI Inpaint / Video Inpaint / PNG / Gradient / Mask+Vietsub)
        self.mode_combo = QComboBox()
        self.mode_combo.setFixedHeight(28)
        self.mode_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(10)
        for code, lbl in MASK_MODES:
            self.mode_combo.addItem(lbl, code)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        sec_mode.content_layout.addWidget(self.mode_combo)

        # Thông số động theo phương pháp đang chọn
        self.row_mosaic = CompactSliderRow("Ô Mosaic", 2, 100, 14, 1, 0, "px", tooltip="Kích thước ô vuông Mosaic / Pixelate (2–100px)")
        self.row_mosaic.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "mosaic_size", int(v))))
        sec_mode.content_layout.addWidget(self.row_mosaic)

        self.w_colors = QWidget()
        cl = QHBoxLayout(self.w_colors)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        self.btn_col1 = ColorPickButton("#0d0d12", "Màu nền tùy chỉnh")
        self.btn_col2 = ColorPickButton("#1f1429", "Màu nền 2 (Gradient)")
        self.btn_col1.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color1", c)))
        self.btn_col2.colorChanged.connect(lambda c: self._mutate(lambda r: setattr(r, "color2", c)))
        cl.addWidget(QLabel("Màu nền:"))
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
        al = QVBoxLayout(self.w_ai)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(4)
        self.ai_qual_combo = QComboBox()
        self.ai_qual_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ai_qual_combo.setMinimumContentsLength(10)
        for code, lbl in AI_QUALITY_MODES:
            self.ai_qual_combo.addItem(lbl, code)
        self.ai_qual_combo.setCurrentIndex(0)
        self.ai_qual_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "ai_quality", str(self.ai_qual_combo.currentData()))))
        self.lbl_ai_stat = QLabel("")
        self.lbl_ai_stat.setWordWrap(True)
        self.lbl_ai_stat.setStyleSheet("font-size: 10px; color: #4ade80;")
        al.addWidget(self.ai_qual_combo)
        al.addWidget(self.lbl_ai_stat)
        sec_mode.content_layout.addWidget(self.w_ai)

        self.w_vietsub = QWidget()
        vl = QVBoxLayout(self.w_vietsub)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(4)
        self.vietsub_edit = QLineEdit()
        self.vietsub_edit.setPlaceholderText("Nhập phụ đề Việt chèn giữa vùng che...")
        self.vietsub_edit.textChanged.connect(lambda t: self._mutate(lambda r: setattr(r, "vietsub_text", t)))
        btn_center = QPushButton("Căn sub Việt vào giữa")
        btn_center.setMinimumWidth(0)
        btn_center.clicked.connect(self._emit_center_vietsub)
        vl.addWidget(self.vietsub_edit)
        vl.addWidget(btn_center)
        sec_mode.content_layout.addWidget(self.w_vietsub)
        lay.addWidget(sec_mode)

        # ---- 4. Điều chỉnh hiệu ứng ----
        sec_adj = AccordionSection("chesub_adj", "ĐIỀU CHỈNH HIỆU ỨNG", default_open=True)
        self.sl_blur = CompactSliderRow("Làm mờ", 0, 100, 65, 1, 0, "%", tooltip="Cường độ làm mờ (0–100%)")
        self.sl_op = CompactSliderRow("Hiển thị", 0, 100, 100, 1, 0, "%", tooltip="Độ hiển thị hiệu ứng che (0–100%)")
        self.sl_feather = CompactSliderRow("Mềm mép", 0, 100, 12, 1, 0, "px", tooltip="Độ mềm mép Feather hòa vào nền video (0–100px)")
        self.sl_radius = CompactSliderRow("Bo góc", 0, 100, 8, 1, 0, "px", tooltip="Bo góc khung vùng che (0–100px)")
        self.sl_pad = CompactSliderRow("Mở rộng", 0, 100, 0, 1, 0, "px", tooltip="Mở rộng vùng che Padding (0–100px)")
        self.sl_bright = CompactSliderRow("Độ sáng", -100, 100, 0, 1, 0, "", show_plus=True, tooltip="Độ sáng vùng nền che")
        self.sl_sat = CompactSliderRow("Bão hòa", -100, 100, 0, 1, 0, "", show_plus=True, tooltip="Độ bão hòa màu vùng nền che")

        self.sl_blur.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "blur_strength", v)))
        self.sl_op.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "opacity", v)))
        self.sl_feather.valueChanged.connect(self._on_uniform_feather_changed)
        self.sl_radius.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "corner_radius", v)))
        self.sl_pad.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "padding", v)))
        self.sl_bright.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "brightness", v)))
        self.sl_sat.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "saturation", v)))

        for row in (self.sl_blur, self.sl_op, self.sl_feather, self.sl_radius, self.sl_pad, self.sl_bright, self.sl_sat):
            sec_adj.content_layout.addWidget(row)
        lay.addWidget(sec_adj)

        # ---- 5. Vị trí & Kích thước (2 cột X/Y, W/H, Xoay/Khóa tỷ lệ + 6 nút căn chỉnh) ----
        sec_pos = AccordionSection("chesub_pos", "VỊ TRÍ & KÍCH THƯỚC", default_open=True)
        xy_row = QHBoxLayout()
        xy_row.setSpacing(6)
        self.sp_x = self._mini_spin("X: ", 0, 100, "%", lambda v: self._mutate(lambda r: setattr(r, "x", v / 100.0)))
        self.sp_y = self._mini_spin("Y: ", 0, 100, "%", lambda v: self._mutate(lambda r: setattr(r, "y", v / 100.0)))
        xy_row.addWidget(self.sp_x, 1)
        xy_row.addWidget(self.sp_y, 1)
        sec_pos.content_layout.addLayout(xy_row)

        wh_row = QHBoxLayout()
        wh_row.setSpacing(6)
        self.sp_w = self._mini_spin("W: ", 2, 100, "%", self._on_w_changed)
        self.sp_h = self._mini_spin("H: ", 2, 100, "%", self._on_h_changed)
        wh_row.addWidget(self.sp_w, 1)
        wh_row.addWidget(self.sp_h, 1)
        sec_pos.content_layout.addLayout(wh_row)

        rot_row = QHBoxLayout()
        rot_row.setSpacing(6)
        self.sp_rot = self._mini_spin("Xoay: ", -180, 180, "°", lambda v: self._mutate(lambda r: setattr(r, "rotation", v)))
        self.btn_lock_ratio = QPushButton("🔗 Khóa tỷ lệ")
        self.btn_lock_ratio.setCheckable(True)
        self.btn_lock_ratio.setFixedHeight(26)
        self.btn_lock_ratio.setToolTip("Khóa tỷ lệ chiều rộng / chiều cao khi chỉnh W hoặc H")
        self.btn_lock_ratio.toggled.connect(lambda v: setattr(self, "_lock_ratio", v))
        rot_row.addWidget(self.sp_rot, 1)
        rot_row.addWidget(self.btn_lock_ratio, 1)
        sec_pos.content_layout.addLayout(rot_row)

        # 6 nút căn chỉnh: Trái · Giữa ngang · Phải · Trên · Giữa dọc · Dưới
        align_row = QHBoxLayout()
        align_row.setSpacing(3)
        for txt, tip, fn in (
            ("⇤", "Căn trái", lambda: self._align_mask("left")),
            ("↔", "Căn giữa ngang", lambda: self._align_mask("hcenter")),
            ("⇥", "Căn phải", lambda: self._align_mask("right")),
            ("⤒", "Căn trên", lambda: self._align_mask("top")),
            ("↕", "Căn giữa dọc", lambda: self._align_mask("vcenter")),
            ("⤓", "Căn dưới", lambda: self._align_mask("bottom")),
        ):
            b = QPushButton(txt)
            b.setMinimumWidth(0)
            b.setFixedHeight(24)
            b.setStyleSheet("QPushButton { padding: 0px 2px; min-width: 0px; }")
            b.setToolTip(tip)
            b.clicked.connect(fn)
            align_row.addWidget(b, 1)
        sec_pos.content_layout.addLayout(align_row)
        lay.addWidget(sec_pos)

        # ---- 6. Mẫu che nhanh (Quick Presets 3×2 + Lưu mẫu) ----
        sec_pre = AccordionSection("chesub_presets", "MẪU CHE NHANH", default_open=True)
        pgrid = QGridLayout()
        pgrid.setContentsMargins(0, 0, 0, 0)
        pgrid.setSpacing(5)
        self._quick_preset_btns: dict[str, QPushButton] = {}
        for idx, (pid, plbl, pspec) in enumerate(QUICK_PRESETS):
            pb = QPushButton(plbl)
            pb.setFixedHeight(26)
            pb.setToolTip(f"Áp dụng nhanh mẫu {plbl}")
            pb.clicked.connect(lambda _=False, k=pid, sp=pspec: self._apply_quick_preset(k, sp))
            self._quick_preset_btns[pid] = pb
            pgrid.addWidget(pb, idx // 3, idx % 3)
        sec_pre.content_layout.addLayout(pgrid)

        pre_custom_row = QHBoxLayout()
        pre_custom_row.setSpacing(5)
        self.preset_combo = QComboBox()
        self.preset_combo.setFixedHeight(26)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(8)
        self._refresh_preset_combo()
        btn_apply_pre = QPushButton("Áp dụng")
        btn_apply_pre.setFixedHeight(26)
        btn_apply_pre.clicked.connect(self._apply_selected_preset)
        btn_save_pre = QPushButton("Lưu mẫu")
        btn_save_pre.setFixedHeight(26)
        btn_save_pre.clicked.connect(self._save_custom_preset)
        pre_custom_row.addWidget(self.preset_combo, 1)
        pre_custom_row.addWidget(btn_apply_pre)
        pre_custom_row.addWidget(btn_save_pre)
        sec_pre.content_layout.addLayout(pre_custom_row)
        lay.addWidget(sec_pre)

        # ---- 7. Thời gian áp dụng + Lấy từ Playhead + Fade In/Out ----
        sec_time = AccordionSection("chesub_time", "THỜI GIAN ÁP DỤNG", default_open=False)
        self.chk_full_vid = QCheckBox("Áp dụng toàn bộ video")
        self.chk_full_vid.setChecked(True)
        self.chk_full_vid.toggled.connect(self._on_full_video_toggled)
        sec_time.content_layout.addWidget(self.chk_full_vid)

        t_row = QHBoxLayout()
        t_row.setSpacing(4)
        self.sp_start = QSpinBox()
        self.sp_start.setMinimumWidth(0)
        self.sp_start.setRange(0, 3_600_000)
        self.sp_start.setSuffix("ms")
        self.sp_start.setPrefix("Từ:")
        self.sp_start.setFixedHeight(26)
        self.sp_start.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "start_ms", int(v))))

        btn_ph_start = QPushButton("⌖")
        btn_ph_start.setFixedSize(24, 26)
        btn_ph_start.setStyleSheet("QPushButton { padding: 0px; min-width: 0px; }")
        btn_ph_start.setToolTip("Lấy thời điểm bắt đầu tại Playhead hiện tại")
        btn_ph_start.clicked.connect(self._set_start_from_playhead)

        self.sp_end = QSpinBox()
        self.sp_end.setMinimumWidth(0)
        self.sp_end.setRange(100, 3_600_000)
        self.sp_end.setValue(30_000)
        self.sp_end.setSuffix("ms")
        self.sp_end.setPrefix("Đến:")
        self.sp_end.setFixedHeight(26)
        self.sp_end.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "end_ms", int(v))))

        btn_ph_end = QPushButton("⌖")
        btn_ph_end.setFixedSize(24, 26)
        btn_ph_end.setStyleSheet("QPushButton { padding: 0px; min-width: 0px; }")
        btn_ph_end.setToolTip("Lấy thời điểm kết thúc tại Playhead hiện tại")
        btn_ph_end.clicked.connect(self._set_end_from_playhead)

        t_row.addWidget(self.sp_start, 1)
        t_row.addWidget(btn_ph_start)
        t_row.addWidget(self.sp_end, 1)
        t_row.addWidget(btn_ph_end)
        sec_time.content_layout.addLayout(t_row)

        fade_row = QHBoxLayout()
        fade_row.setSpacing(6)
        self.sp_fade_in = QSpinBox()
        self.sp_fade_in.setRange(0, 5000)
        self.sp_fade_in.setSingleStep(100)
        self.sp_fade_in.setPrefix("Fade In: ")
        self.sp_fade_in.setSuffix("ms")
        self.sp_fade_in.setFixedHeight(26)
        self.sp_fade_in.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "fade_in_ms", int(v))))

        self.sp_fade_out = QSpinBox()
        self.sp_fade_out.setRange(0, 5000)
        self.sp_fade_out.setSingleStep(100)
        self.sp_fade_out.setPrefix("Fade Out: ")
        self.sp_fade_out.setSuffix("ms")
        self.sp_fade_out.setFixedHeight(26)
        self.sp_fade_out.valueChanged.connect(lambda v: self._mutate(lambda r: setattr(r, "fade_out_ms", int(v))))

        fade_row.addWidget(self.sp_fade_in, 1)
        fade_row.addWidget(self.sp_fade_out, 1)
        sec_time.content_layout.addLayout(fade_row)
        lay.addWidget(sec_time)

        # ---- 8. Nâng cao (Feather 4 cạnh độc lập, Hình dạng, OCR AI, Keyframe, Xem thử 3s) ----
        sec_adv = AccordionSection("chesub_adv", "NÂNG CAO", default_open=False)

        shape_row = QHBoxLayout()
        shape_row.addWidget(QLabel("Hình dạng:"))
        self.shape_combo = QComboBox()
        self.shape_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.shape_combo.setMinimumContentsLength(8)
        for code, lbl in MASK_SHAPES:
            self.shape_combo.addItem(lbl, code)
        self.shape_combo.currentIndexChanged.connect(lambda: self._mutate(lambda r: setattr(r, "shape", str(self.shape_combo.currentData()))))
        shape_row.addWidget(self.shape_combo, 1)
        sec_adv.content_layout.addLayout(shape_row)

        # Feather 4 cạnh độc lập
        f_r1 = QHBoxLayout()
        f_r1.setSpacing(6)
        self.sp_ft = self._mini_spin("Trên: ", 0, 100, "px", lambda v: self._mutate(lambda r: setattr(r, "feather_top", v)))
        self.sp_fb = self._mini_spin("Dưới: ", 0, 100, "px", lambda v: self._mutate(lambda r: setattr(r, "feather_bottom", v)))
        f_r1.addWidget(self.sp_ft, 1)
        f_r1.addWidget(self.sp_fb, 1)
        sec_adv.content_layout.addLayout(f_r1)

        f_r2 = QHBoxLayout()
        f_r2.setSpacing(6)
        self.sp_fl = self._mini_spin("Trái: ", 0, 100, "px", lambda v: self._mutate(lambda r: setattr(r, "feather_left", v)))
        self.sp_fr = self._mini_spin("Phải: ", 0, 100, "px", lambda v: self._mutate(lambda r: setattr(r, "feather_right", v)))
        f_r2.addWidget(self.sp_fl, 1)
        f_r2.addWidget(self.sp_fr, 1)
        sec_adv.content_layout.addLayout(f_r2)

        ok_ocr, ocr_msg = get_ocr_model_status()
        ocr_r = QHBoxLayout()
        self.scan_combo = QComboBox()
        self.scan_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scan_combo.setMinimumContentsLength(8)
        for item in SCAN_MODES:
            self.scan_combo.addItem(item[1], item[0])
        self.scan_combo.setCurrentIndex(1)
        self.btn_detect = QPushButton("🔍 Quét AI")
        self.btn_detect.setEnabled(ok_ocr)
        self.btn_detect.setToolTip(ocr_msg)
        self.btn_detect.clicked.connect(self._emit_auto_detect)
        ocr_r.addWidget(self.scan_combo, 1)
        ocr_r.addWidget(self.btn_detect)
        sec_adv.content_layout.addLayout(ocr_r)

        self.chk_only_detected = QCheckBox("Chỉ che khi có phụ đề")
        self.chk_only_detected.toggled.connect(lambda v: self._mutate(lambda r: setattr(r, "only_when_detected", v)))
        sec_adv.content_layout.addWidget(self.chk_only_detected)

        self.lbl_ocr_status = QLabel(ocr_msg)
        self.lbl_ocr_status.setWordWrap(True)
        self.lbl_ocr_status.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        sec_adv.content_layout.addWidget(self.lbl_ocr_status)

        act_r = QHBoxLayout()
        btn_kf = QPushButton("◆ Keyframe")
        btn_kf.clicked.connect(self._add_keyframe_now)
        btn_p3 = QPushButton("Xem thử 3s")
        btn_p3.clicked.connect(self.preview_3s_requested.emit)
        btn_io = QPushButton("Xuất/Nhập JSON")
        btn_io.clicked.connect(self._export_presets_json)
        act_r.addWidget(btn_kf, 1)
        act_r.addWidget(btn_p3, 1)
        act_r.addWidget(btn_io, 1)
        sec_adv.content_layout.addLayout(act_r)
        lay.addWidget(sec_adv)

        lay.addStretch()
        root.addWidget(make_compact_scroll(inner), 1)

        # ---- 9. Footer cố định phía dưới (gọn vừa 270px) ----
        footer = CompactPanelFooter()
        footer.setFixedHeight(44)
        footer.btn_reset.setMinimumWidth(0)
        footer.btn_reset.setFixedHeight(30)
        footer.btn_apply.setMinimumWidth(0)
        footer.btn_apply.setFixedHeight(30)
        btn_all_q = QPushButton("Cả hàng")
        btn_all_q.setMinimumWidth(0)
        btn_all_q.setFixedHeight(30)
        btn_all_q.setToolTip("Áp dụng cấu hình Che Sub cho toàn bộ video trong Hàng đợi")
        btn_all_q.setStyleSheet(
            "QPushButton { background-color: #242428; border: 1px solid #343438; border-radius: 7px; color: #F5F5F5; font-size: 11px; padding: 0 6px; }"
            "QPushButton:hover { background-color: #29292D; border-color: #FF405F; }"
        )
        btn_all_q.clicked.connect(self.apply_all_videos_requested.emit)
        footer.layout().insertWidget(1, btn_all_q)
        footer.reset_clicked.connect(self._reset_defaults)
        footer.apply_clicked.connect(self.apply_clicked.emit)
        root.addWidget(footer)

        self._rebuild_mode_thumbnails()
        self._update_contextual_fields("gaussian_blur")
        self.refresh_model_status()

    def refresh_model_status(self) -> None:
        ok_ocr, ocr_msg = get_ocr_model_status()
        inp = get_inpaint_model_status()
        ok_m = inp.get("migan", (False, ""))[0]
        ok_l = inp.get("lama", (False, ""))[0]
        ok_s = inp.get("sttn_cuda", (False, ""))[0]
        all_ok = ok_ocr and ok_m and ok_l and ok_s
        badge = (
            f"RapidOCR:{'✓' if ok_ocr else '✗'} · "
            f"MI-GAN:{'✓' if ok_m else '✗'} · "
            f"LaMa:{'✓' if ok_l else '✗'} · "
            f"STTN CUDA:{'✓' if ok_s else '✗'}"
        )
        self.lbl_ai_models_badge.setText(badge)
        self.lbl_ai_models_badge.setStyleSheet(
            f"font-size: 10px; color: {'#4ADE80' if all_ok else '#FBBF24'}; border: none; background: transparent;"
        )
        self.lbl_ai_stat.setText(badge)
        self.btn_dl_ai_models.setVisible(not all_ok)
        self.btn_detect.setEnabled(ok_ocr)
        self.btn_detect.setToolTip(ocr_msg)
        self.lbl_ocr_status.setText(ocr_msg)

    def selected_region_id(self) -> str:
        return self._selected_id

    def _emit_auto_erase(self) -> None:
        scan_mode = str(self.scan_combo.currentData() or "standard")
        ai_model = str(self.cmb_auto_ai_model.currentData() or "migan")
        self.auto_erase_requested.emit(scan_mode, ai_model, 0.55, 1.0)

    def _mini_spin(self, prefix: str, mn: float, mx: float, suf: str, slot) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setMinimumWidth(0)
        sp.setRange(mn, mx)
        sp.setDecimals(1)
        sp.setSingleStep(1.0)
        sp.setPrefix(prefix)
        sp.setSuffix(suf)
        sp.setFixedHeight(26)
        sp.valueChanged.connect(slot)
        return sp

    # ------------------------------------------------------------------
    # Thumbnail thực tế cho lưới 3×2
    # ------------------------------------------------------------------

    def set_sample_frame(self, img: QImage) -> None:
        """Cập nhật ảnh mẫu thực tế từ video đang phát để lưới 3×2 hiển thị hiệu ứng thật."""
        if img is None or img.isNull():
            return
        self._sample_frame = img.scaled(160, 96, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        self._rebuild_mode_thumbnails()

    def _rebuild_mode_thumbnails(self) -> None:
        for code, _title, _sub in THUMB_MODES:
            card = self._thumb_cards.get(code)
            if card is None:
                continue
            demo = SubMaskRegion(
                x=0.06,
                y=0.52,
                w=0.88,
                h=0.40,
                mode=code,
                blur_strength=70.0,
                mosaic_size=10,
                opacity=95.0,
                feather=6.0,
                feather_top=6.0,
                feather_bottom=6.0,
                feather_left=6.0,
                feather_right=6.0,
                color1="#141418",
            )
            rendered = self._thumb_engine.apply_masks_to_qimage(self._sample_frame, [demo], 0)
            card.set_preview_pixmap(QPixmap.fromImage(rendered))

    def _on_thumb_mode_clicked(self, mode_code: str) -> None:
        if not self._regions:
            self.add_region()
        idx = self.mode_combo.findData(mode_code)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    # ------------------------------------------------------------------
    # Quản lý danh sách vùng che (API công khai tương thích hoàn toàn)
    # ------------------------------------------------------------------

    def regions(self) -> list[SubMaskRegion]:
        return list(self._regions) if self._master_enabled else []

    def all_regions(self) -> list[SubMaskRegion]:
        return list(self._regions)

    def selected_region(self) -> SubMaskRegion | None:
        for r in self._regions:
            if r.region_id == self._selected_id:
                return r
        return None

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
        for row_i in range(self.layer_list.count()):
            it = self.layer_list.item(row_i)
            if it and it.data(Qt.ItemDataRole.UserRole) == region_id:
                self.layer_list.setCurrentRow(row_i)
                break
        else:
            if not region_id:
                self.layer_list.clearSelection()
        self._suppress = False
        self._sync_ui_from_selected()

    def set_regions(self, regions: list[SubMaskRegion]) -> None:
        self._regions = list(regions)
        self._selected_id = self._regions[0].region_id if self._regions else ""
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def add_region(self, x: float | None = None, y: float | None = None, w: float | None = None, h: float | None = None) -> SubMaskRegion:
        self._push_undo()
        idx = len(self._regions) + 1
        # Mặc định: Gaussian Blur 85% × 12%, cách mép dưới 8% (y=0.80), blur 65%, feather 12px
        reg = SubMaskRegion(
            name=f"Vùng che {idx:02d}",
            x=0.075 if x is None else x,
            y=0.80 if y is None else y,
            w=0.85 if w is None else w,
            h=0.12 if h is None else h,
            mode="gaussian_blur",
            blur_strength=65.0,
            opacity=100.0,
            feather=12.0,
            feather_top=12.0,
            feather_bottom=12.0,
            feather_left=12.0,
            feather_right=12.0,
            end_ms=max(30_000, self._video_duration_ms),
        )
        self._regions.append(reg)
        self._selected_id = reg.region_id
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()
        self.selection_changed.emit(reg.region_id)
        return reg

    def duplicate_region(self, region_id: str | None = None) -> SubMaskRegion | None:
        rid = region_id or self._selected_id
        src = next((r for r in self._regions if r.region_id == rid), None)
        if src is None:
            return None
        self._push_undo()
        dup = src.clone(new_name=f"Vùng che {len(self._regions) + 1:02d}")
        dup.y = max(0.0, src.y - 0.04)
        self._regions.append(dup)
        self._selected_id = dup.region_id
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()
        self.selection_changed.emit(dup.region_id)
        return dup

    def delete_region(self, region_id: str | None = None) -> None:
        rid = region_id or self._selected_id
        if not rid:
            return
        self._push_undo()
        self._regions = [r for r in self._regions if r.region_id != rid]
        self._selected_id = self._regions[0].region_id if self._regions else ""
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()
        self.selection_changed.emit(self._selected_id)

    def handle_quick_action(self, region_id: str, action: str) -> None:
        """Xử lý thao tác nhanh từ Thanh công cụ nổi (Floating Toolbar) trên Video Preview."""
        r = next((x for x in self._regions if x.region_id == region_id), None)
        if r is None:
            return
        self._push_undo()
        if action == "cycle_mode":
            codes = [m[0] for m in THUMB_MODES]
            cur_i = codes.index(r.mode) if r.mode in codes else -1
            r.mode = codes[(cur_i + 1) % len(codes)]
        elif action == "blur_dec":
            r.blur_strength = max(0.0, r.blur_strength - 10.0)
        elif action == "blur_inc":
            r.blur_strength = min(100.0, r.blur_strength + 10.0)
        elif action == "toggle_lock":
            r.locked = not r.locked
        elif action == "toggle_vis":
            r.visible = not r.visible
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        snap = self._undo_stack.pop()
        self._regions = [SubMaskRegion.from_dict(d) for d in snap]
        self._selected_id = self._regions[0].region_id if self._regions else ""
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _push_undo(self) -> None:
        self._undo_stack.append([r.to_dict() for r in self._regions])
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)

    def _mutate(self, fn) -> None:
        if self._suppress:
            return
        r = self.selected_region()
        if r is None:
            return
        fn(r)
        self.regions_changed.emit()

    def _on_master_toggled(self, checked: bool) -> None:
        self._master_enabled = bool(checked)
        self.regions_changed.emit()

    def _on_list_row_changed(self, row: int) -> None:
        if self._suppress or row < 0 or row >= self.layer_list.count():
            return
        it = self.layer_list.item(row)
        rid = str(it.data(Qt.ItemDataRole.UserRole) or "") if it else ""
        if rid and rid != self._selected_id:
            self._selected_id = rid
            self._sync_ui_from_selected()
            self.selection_changed.emit(rid)

    def _on_list_double_clicked(self, item: QListWidgetItem) -> None:
        rid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        r = next((x for x in self._regions if x.region_id == rid), None)
        if r is None:
            return
        new_name, ok = QInputDialog.getText(self, "Đổi tên vùng che", "Tên hiển thị:", text=r.name)
        if ok and new_name.strip():
            r.name = new_name.strip()
            self._refresh_region_list()
            self.regions_changed.emit()

    def _on_list_reordered(self, *_args) -> None:
        if self._suppress:
            return
        id_map = {r.region_id: r for r in self._regions}
        new_order: list[SubMaskRegion] = []
        for i in range(self.layer_list.count()):
            it = self.layer_list.item(i)
            rid = str(it.data(Qt.ItemDataRole.UserRole) or "") if it else ""
            if rid in id_map:
                new_order.append(id_map[rid])
        if len(new_order) == len(self._regions):
            self._regions = new_order
            self.regions_changed.emit()

    def _on_mode_changed(self) -> None:
        mode = str(self.mode_combo.currentData() or "gaussian_blur")
        self._update_contextual_fields(mode)
        if not self._suppress:
            self._mutate(lambda r: setattr(r, "mode", mode))
            self._refresh_region_list()

    def _update_contextual_fields(self, mode: str) -> None:
        """Chỉ hiển thị thông số liên quan đến hiệu ứng đang chọn, ẩn các thông số không dùng."""
        for code, card in self._thumb_cards.items():
            card.set_selected(code == mode)

        is_mosaic = mode in {"mosaic", "pixelate"}
        is_color = mode in {"solid_color", "gradient_color", "dark_translucent", "glassmorphism"}
        is_png = mode == "custom_png"
        is_ai = mode in {"ai_inpaint", "video_inpaint"}
        is_vietsub = mode == "mask_and_vietsub"
        uses_blur = mode in {"gaussian_blur", "box_blur", "glassmorphism", "mask_and_vietsub"}

        self.row_mosaic.setVisible(is_mosaic)
        self.w_colors.setVisible(is_color)
        self.btn_col2.setVisible(mode == "gradient_color")
        self.w_png.setVisible(is_png)
        self.w_ai.setVisible(is_ai)
        self.w_vietsub.setVisible(is_vietsub)
        self.sl_blur.setVisible(uses_blur)

    def _on_uniform_feather_changed(self, v: float) -> None:
        def _apply(r: SubMaskRegion) -> None:
            r.feather = v
            r.feather_top = v
            r.feather_bottom = v
            r.feather_left = v
            r.feather_right = v

        self._mutate(_apply)

    def _on_w_changed(self, v: float) -> None:
        def _apply(r: SubMaskRegion) -> None:
            old_w = max(0.02, r.w)
            r.w = v / 100.0
            if self._lock_ratio:
                r.h = max(0.02, min(1.0, r.h * (r.w / old_w)))

        self._mutate(_apply)

    def _on_h_changed(self, v: float) -> None:
        def _apply(r: SubMaskRegion) -> None:
            old_h = max(0.02, r.h)
            r.h = v / 100.0
            if self._lock_ratio:
                r.w = max(0.02, min(1.0, r.w * (r.h / old_h)))

        self._mutate(_apply)

    def _align_mask(self, where: str) -> None:
        r = self.selected_region()
        if r is None:
            return
        if where == "left":
            r.x = 0.0
        elif where == "hcenter":
            r.x = round(max(0.0, (1.0 - r.w) * 0.5), 4)
        elif where == "right":
            r.x = round(max(0.0, 1.0 - r.w), 4)
        elif where == "top":
            r.y = 0.0
        elif where == "vcenter":
            r.y = round(max(0.0, (1.0 - r.h) * 0.5), 4)
        elif where == "bottom":
            r.y = round(max(0.0, 1.0 - r.h), 4)
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _on_full_video_toggled(self, full: bool) -> None:
        self.sp_start.setEnabled(not full)
        self.sp_end.setEnabled(not full)
        self.sp_fade_in.setEnabled(not full)
        self.sp_fade_out.setEnabled(not full)
        self._mutate(lambda r: setattr(r, "apply_full_video", full))

    def _set_start_from_playhead(self) -> None:
        self.chk_full_vid.setChecked(False)
        self.sp_start.setValue(self._current_time_ms)

    def _set_end_from_playhead(self) -> None:
        self.chk_full_vid.setChecked(False)
        self.sp_end.setValue(max(self.sp_start.value() + 100, self._current_time_ms))

    def _pick_png(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn hình ảnh PNG che phụ đề", "", "Ảnh PNG (*.png);;Mọi ảnh (*.png *.jpg *.webp)")
        if path:
            self._mutate(lambda r: setattr(r, "png_path", path))

    def _add_keyframe_now(self) -> None:
        r = self.selected_region()
        if r is None:
            return
        t = self._current_time_ms
        for prop, val in (("x", r.x), ("y", r.y), ("w", r.w), ("h", r.h), ("opacity", r.opacity)):
            kfs = [k for k in r.keyframes.get(prop, []) if abs(k.time_ms - t) > 50]
            kfs.append(SubMaskKeyframe(time_ms=t, value=float(val)))
            r.keyframes[prop] = sorted(kfs, key=lambda k: k.time_ms)
        self.regions_changed.emit()

    def _emit_auto_detect(self) -> None:
        mode = str(self.scan_combo.currentData() or "standard")
        self.auto_detect_requested.emit(mode, 0.55, 1.0)

    def _emit_center_vietsub(self) -> None:
        r = self.selected_region()
        if r is not None:
            self.center_vietsub_requested.emit(r)

    def _apply_quick_preset(self, key: str, spec: dict[str, Any]) -> None:
        self._last_quick_preset = key
        for k, b in self._quick_preset_btns.items():
            b.setStyleSheet(
                "QPushButton { background-color: rgba(255, 23, 68, 0.22); border: 1px solid #FF1744; color: #FFFFFF; font-weight: 700; }"
                if k == key
                else ""
            )
        r = self.selected_region()
        if r is None:
            r = self.add_region()
        self._push_undo()
        for attr, val in spec.items():
            setattr(r, attr, val)
        f = float(spec.get("feather", r.feather))
        r.feather_top = r.feather_bottom = r.feather_left = r.feather_right = f
        self._sync_ui_from_selected()
        self._refresh_region_list()
        self.regions_changed.emit()

    def _refresh_preset_combo(self) -> None:
        self.preset_combo.clear()
        for p in self.preset_lib.all_presets():
            self.preset_combo.addItem(f"{'★ ' if p.is_custom else ''}{p.name}", p.preset_id)

    def _apply_selected_preset(self) -> None:
        pid = str(self.preset_combo.currentData() or "")
        preset = next((p for p in self.preset_lib.all_presets() if p.preset_id == pid), None)
        if preset is None:
            return
        self._push_undo()
        if not self._regions:
            reg = preset.region.clone(new_name="Vùng che 01")
            self._regions.append(reg)
            self._selected_id = reg.region_id
        else:
            r = self.selected_region()
            if r is not None:
                src = preset.region
                for attr in ("x", "y", "w", "h", "mode", "blur_strength", "opacity", "feather", "feather_top", "feather_bottom", "feather_left", "feather_right", "corner_radius", "color1", "color2", "mosaic_size"):
                    setattr(r, attr, getattr(src, attr))
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _save_custom_preset(self) -> None:
        r = self.selected_region()
        if r is None:
            return
        name, ok = QInputDialog.getText(self, "Lưu mẫu Che Sub", "Tên mẫu vùng che:")
        if ok and name.strip():
            self.preset_lib.save_custom_preset(name.strip(), r)
            self._refresh_preset_combo()

    def _export_presets_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Preset Che Sub JSON", "sub_mask_presets.json", "JSON (*.json)")
        if path:
            self.preset_lib.export_json(Path(path))

    def _reset_defaults(self) -> None:
        r = self.selected_region()
        if r is None:
            return
        self._push_undo()
        fresh = SubMaskRegion(region_id=r.region_id, name=r.name)
        idx = self._regions.index(r)
        self._regions[idx] = fresh
        self._refresh_region_list()
        self._sync_ui_from_selected()
        self.regions_changed.emit()

    def _refresh_region_list(self) -> None:
        self._suppress = True
        self.region_combo.clear()
        self.layer_list.clear()

        mode_short = {
            "gaussian_blur": "Blur",
            "box_blur": "Box",
            "mosaic": "Mosaic",
            "pixelate": "Pixel",
            "solid_color": "Màu",
            "glassmorphism": "Kính",
            "clone_neighbor": "Nền",
            "ai_inpaint": "AI",
            "video_inpaint": "STTN",
        }
        sel_row = -1
        for i, r in enumerate(self._regions):
            self.region_combo.addItem(r.name, r.region_id)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, r.region_id)
            item.setSizeHint(QSize(0, 28))
            self.layer_list.addItem(item)

            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(4, 2, 2, 2)
            rl.setSpacing(3)

            tag = QLabel(mode_short.get(r.mode, "FX"))
            tag.setFixedWidth(30)
            tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tag.setStyleSheet("background: #242428; color: #FF405F; border-radius: 4px; font-size: 9px; font-weight: 700; padding: 1px 2px;")
            short_name = r.name if len(r.name) <= 17 else (r.name[:16] + "…")
            lbl = QLabel(short_name)
            lbl.setToolTip(r.name)
            lbl.setMinimumWidth(0)
            lbl.setStyleSheet("color: #FFFFFF; font-size: 10.5px; font-weight: 600;" if r.region_id == self._selected_id else "color: #D4D4D8; font-size: 10.5px;")
            rl.addWidget(tag)
            rl.addWidget(lbl, 1)

            for ico_t, tip, act in (
                ("👁" if r.visible else "🚫", "Ẩn / Hiện vùng che", "toggle_vis"),
                ("🔒" if r.locked else "🔓", "Khóa / Mở khóa", "toggle_lock"),
                ("⧉", "Nhân bản vùng che", "dup"),
                ("🗑", "Xóa vùng che", "del"),
            ):
                b = QPushButton(ico_t)
                b.setFixedSize(20, 20)
                b.setToolTip(tip)
                b.setStyleSheet(
                    "QPushButton { background: transparent; border: none; padding: 0; min-height: 18px; font-size: 11px; }"
                    "QPushButton:hover { background: #29292D; border-radius: 4px; }"
                )
                if act == "dup":
                    b.clicked.connect(lambda _=False, rid=r.region_id: self.duplicate_region(rid))
                elif act == "del":
                    b.clicked.connect(lambda _=False, rid=r.region_id: self.delete_region(rid))
                else:
                    b.clicked.connect(lambda _=False, rid=r.region_id, a=act: self.handle_quick_action(rid, a))
                rl.addWidget(b)

            self.layer_list.setItemWidget(item, row_w)
            if r.region_id == self._selected_id:
                sel_row = i

        if sel_row >= 0:
            self.layer_list.setCurrentRow(sel_row)
            self.region_combo.setCurrentIndex(sel_row)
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
        aq = r.ai_quality
        if aq in {"fast", "balanced"}:
            aq = "migan"
        elif aq == "high":
            aq = "lama"
        qi = self.ai_qual_combo.findData(aq)
        if qi >= 0:
            self.ai_qual_combo.setCurrentIndex(qi)
        self._update_contextual_fields(r.mode)
        si = self.shape_combo.findData(r.shape)
        if si >= 0:
            self.shape_combo.setCurrentIndex(si)
        self.sp_x.setValue(r.x * 100.0)
        self.sp_y.setValue(r.y * 100.0)
        self.sp_w.setValue(r.w * 100.0)
        self.sp_h.setValue(r.h * 100.0)
        self.sp_rot.setValue(r.rotation)
        self.sl_blur.setValue(r.blur_strength, emit_signal=False)
        self.sl_op.setValue(r.opacity, emit_signal=False)
        self.sl_feather.setValue(r.feather, emit_signal=False)
        self.sl_radius.setValue(r.corner_radius, emit_signal=False)
        self.sl_pad.setValue(r.padding, emit_signal=False)
        self.row_mosaic.setValue(r.mosaic_size, emit_signal=False)
        self.sl_bright.setValue(r.brightness, emit_signal=False)
        self.sl_sat.setValue(r.saturation, emit_signal=False)
        self.sp_ft.setValue(r.feather_top)
        self.sp_fb.setValue(r.feather_bottom)
        self.sp_fl.setValue(r.feather_left)
        self.sp_fr.setValue(r.feather_right)
        self.btn_col1.setColor(r.color1)
        self.btn_col2.setColor(r.color2)
        self.chk_full_vid.setChecked(r.apply_full_video)
        self.sp_start.setEnabled(not r.apply_full_video)
        self.sp_end.setEnabled(not r.apply_full_video)
        self.sp_fade_in.setEnabled(not r.apply_full_video)
        self.sp_fade_out.setEnabled(not r.apply_full_video)
        self.sp_start.setValue(r.start_ms)
        self.sp_end.setValue(r.end_ms)
        self.sp_fade_in.setValue(r.fade_in_ms)
        self.sp_fade_out.setValue(r.fade_out_ms)
        self.chk_only_detected.setChecked(r.only_when_detected)
        self.vietsub_edit.setText(r.vietsub_text)
        self._suppress = False
