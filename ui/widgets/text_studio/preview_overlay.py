from __future__ import annotations

import bisect
import math
import time
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtMultimedia import QVideoFrame, QVideoSink
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QWidget

from core.color_grade.engine import ColorGradeEngine
from core.color_grade.models import ColorGradeStack
from core.sub_mask.engine import SubMaskEngine
from core.sub_mask.models import SubMaskRegion
from core.text_engine.models import TextLayer
from core.text_engine.renderer import TextRenderer, build_subtitle_layer_from_cue, default_subtitle_style_dict


class VideoPreviewCanvas(QWidget):
    """Khung hiển thị Video + Lớp phủ Text Studio tương tác trực tiếp (Transform Box + Smart Guides + Eyedropper).

    Sử dụng QVideoSink vẽ trực tiếp khung hình video lên QWidget giúp:
    - Không bị lỗi che phủ HWND gốc trên Windows khi vẽ chữ trong suốt đè lên video.
    - Hiển thị đồng bộ 100% cùng bộ TextRenderer với lúc xuất video FFmpeg.
    - Hỗ trợ Eyedropper hút màu trực tiếp từ pixel thật của video.
    """

    layer_selected = Signal(str)  # layer_id ("" nếu bỏ chọn)
    layer_changed = Signal(str)  # layer_id sau khi kéo/xoay/đổi kích thước/sửa chữ
    layer_delete_requested = Signal(str)
    layer_duplicate_requested = Signal(str)
    undo_requested = Signal()
    redo_requested = Signal()
    color_picked = Signal(str)  # "#rrggbb" từ công cụ hút màu

    # Tín hiệu tương tác vùng Che Sub trực tiếp trên Video Preview
    mask_selected = Signal(str)
    mask_changed = Signal(str)
    mask_drawn = Signal(float, float, float, float)  # (x, y, w, h) chuẩn hóa 0..1
    mask_delete_requested = Signal(str)
    mask_duplicate_requested = Signal(str)
    mask_undo_requested = Signal()
    mask_quick_action = Signal(str, str)  # (region_id, action: cycle_mode|blur_dec|blur_inc|toggle_lock|toggle_vis)
    frame_sampled = Signal(object)  # QImage mẫu cho lưới thumbnail 84 Preset & Scopes
    raw_frame_ready = Signal(object)  # QImage thô trước hiệu ứng chia sẻ cho khung Video gốc (tránh giải mã 2 lần)
    subtitle_edited = Signal(int, str)  # (cue_index, new_text) khi nhấp đúp sửa trực tiếp phụ đề trên video

    # Tín hiệu chỉnh sửa trực tiếp phụ đề (kéo lên/xuống, sửa lời inline, tạo lại giọng, xuất MP4)
    subtitle_cue_clicked = Signal(str)           # cue_id
    subtitle_text_edited = Signal(str, str)      # (cue_id, new_text)
    subtitle_position_changed = Signal(float)    # bottom_margin_pct (2..85)
    subtitle_transform_changed = Signal(str, float, float)  # (cue_id, pos_x, pos_y)
    subtitle_regen_requested = Signal(str)       # cue_id
    subtitle_delete_requested = Signal(str)      # cue_id khi bấm nút xóa × trên Cyan Bounding Box
    subtitle_export_requested = Signal()

    _HANDLE_R = 5.5
    _ROTATE_OFFSET = 26.0
    _SNAP_PX = 8.0

    def __init__(self, renderer: TextRenderer | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self.renderer = renderer or TextRenderer()
        self.mask_engine = SubMaskEngine()
        self.color_engine = ColorGradeEngine()
        self.video_sink = QVideoSink(self)
        self.video_sink.videoFrameChanged.connect(self._on_video_frame)

        self._current_frame: QImage = QImage()
        self._frame_rev: int = 0
        self._cache_key: tuple | None = None
        self._cached_masked: QImage = QImage()
        self._cached_graded: QImage = QImage()
        self._color_rev: int = 0
        self._mask_rev: int = 0
        self._frame_sample_emitted: bool = False
        self._color_stack: ColorGradeStack = ColorGradeStack()
        self._ba_holding_original: bool = False
        self._ba_dragging_split: bool = False
        self._layers: list[TextLayer] = []
        self._selected_id: str = ""
        self._subtitle_cues: list[Any] = []
        self._subtitle_starts_ms: list[int] = []
        self._subtitle_sorted: bool = False
        self._preview_quality: str = "auto"  # auto | full | half | quarter | proxy
        self._last_frame_mono: float = 0.0
        self._last_subtitle_rect: QRectF = QRectF()
        self._last_subtitle_idx: int = -1
        self._inline_subtitle_idx: int = -1
        self._wm_enabled: bool = False
        self._wm_items: list[Any] = []
        self._wm_img_cache: dict[str, QImage] = {}
        self._overlay_items: list[Any] = []
        self._overlay_img_cache: dict[str, QImage] = {}
        self._subtitle_style: dict[str, Any] = {
            **default_subtitle_style_dict("S2"),
            "enabled": True,
            "bilingual": False,
            "show_s1": False,
            "auto_wrap": True,
            "max_chars_per_line": 42,
            "max_lines": 2,
            "font_family": "Be Vietnam Pro",
            "font_size": 48,
            "bold": True,
            "italic": False,
            "underline": False,
            "text_color": "#FFFFFF",
            "outline_color": "#000000",
            "outline_width": 3,
            "shadow": True,
            "bg_color": "#000000",
            "bg_opacity_pct": 42,
            "corner_radius": 8,
            "align": "center",
            "bottom_margin_pct": 8,
            "safe_zone": True,
        }
        self._s1_subtitle_style: dict[str, Any] = {
            **default_subtitle_style_dict("S1"),
            "enabled": False,
        }
        self._mask_regions: list[SubMaskRegion] = []
        self._selected_mask_id: str = ""
        self._mask_edit_active: bool = False
        self._mask_draw_mode: bool = False
        self._mask_draw_origin: QPointF | None = None
        self._mask_draw_cur: QPointF | None = None
        self._time_ms: int = 0
        self._show_safe_area: bool = False
        self._eyedropper_active: bool = False
        self._flip_h: bool = False
        self._flip_v: bool = False

        # Trạng thái kéo thả Transform Box
        self._drag_mode: str = ""  # "" | move | rotate | tl|t|tr|r|br|b|bl|l
        self._hover_handle: str = ""
        self._drag_start_pos: QPointF = QPointF()
        self._orig_state: dict[str, Any] = {}
        self._snap_v: float | None = None
        self._snap_h: float | None = None
        self._hud_text: str = ""

        # Thanh công cụ nổi (Floating Toolbar) cho vùng Che Sub đang chọn (không xuất ra video)
        self._mask_toolbar = QFrame(self)
        self._mask_toolbar.setObjectName("MaskFloatingBar")
        self._mask_toolbar.setStyleSheet(
            "QFrame#MaskFloatingBar { background-color: rgba(16, 16, 18, 232); border: 1px solid #343438; border-radius: 8px; }"
            "QFrame#MaskFloatingBar QPushButton { background: transparent; border: none; color: #F5F5F5; "
            "border-radius: 5px; padding: 2px 5px; font-size: 11px; min-height: 22px; }"
            "QFrame#MaskFloatingBar QPushButton:hover { background-color: rgba(255, 23, 68, 0.25); color: #FFFFFF; }"
            "QFrame#MaskFloatingBar QLabel { color: #A1A1AA; font-size: 10px; background: transparent; }"
        )
        tb_lay = QHBoxLayout(self._mask_toolbar)
        tb_lay.setContentsMargins(6, 3, 6, 3)
        tb_lay.setSpacing(3)

        self._ftb_mode = QPushButton("✦ Kiểu")
        self._ftb_mode.setToolTip("Đổi nhanh kiểu che (Gaussian / Mosaic / Pixelate / Màu đơn / Kính mờ / Sao chép nền)")
        self._ftb_mode.clicked.connect(lambda: self._emit_mask_quick("cycle_mode"))
        self._ftb_bdec = QPushButton("−")
        self._ftb_bdec.setFixedWidth(20)
        self._ftb_bdec.setToolTip("Giảm nhanh cường độ làm mờ")
        self._ftb_bdec.clicked.connect(lambda: self._emit_mask_quick("blur_dec"))
        self._ftb_bval = QLabel("65%")
        self._ftb_bval.setFixedWidth(28)
        self._ftb_bval.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ftb_binc = QPushButton("+")
        self._ftb_binc.setFixedWidth(20)
        self._ftb_binc.setToolTip("Tăng nhanh cường độ làm mờ")
        self._ftb_binc.clicked.connect(lambda: self._emit_mask_quick("blur_inc"))
        self._ftb_dup = QPushButton("⧉")
        self._ftb_dup.setToolTip("Nhân bản vùng che (Ctrl+D)")
        self._ftb_dup.clicked.connect(lambda: self._selected_mask_id and self.mask_duplicate_requested.emit(self._selected_mask_id))
        self._ftb_lock = QPushButton("🔒")
        self._ftb_lock.setToolTip("Khóa / Mở khóa vị trí")
        self._ftb_lock.clicked.connect(lambda: self._emit_mask_quick("toggle_lock"))
        self._ftb_vis = QPushButton("👁")
        self._ftb_vis.setToolTip("Ẩn / Hiện vùng che")
        self._ftb_vis.clicked.connect(lambda: self._emit_mask_quick("toggle_vis"))
        self._ftb_del = QPushButton("🗑")
        self._ftb_del.setToolTip("Xóa vùng che (Delete)")
        self._ftb_del.clicked.connect(lambda: self._selected_mask_id and self.mask_delete_requested.emit(self._selected_mask_id))

        for w_tb in (self._ftb_mode, self._ftb_bdec, self._ftb_bval, self._ftb_binc, self._ftb_dup, self._ftb_lock, self._ftb_vis, self._ftb_del):
            tb_lay.addWidget(w_tb)
        self._mask_toolbar.adjustSize()
        self._mask_toolbar.hide()

        # Trạng thái tương tác trực tiếp với khung phụ đề dịch trên Video Preview
        self._last_sub_rect: QRectF | None = None
        self._last_sub_del_rect: QRectF | None = None
        self._last_layer_del_rect: QRectF | None = None
        self._last_sub_cue_id: str = ""
        self._sub_selected: bool = False
        self._sub_hover: bool = False
        self._inline_sub_cue_id: str = ""
        self._sub_tb_sync_scheduled: bool = False
        self._sub_tb_last_state: tuple[bool, int, int] = (False, -1, -1)

        # Thanh công cụ nổi cho phụ đề đang chọn (lên/xuống, sửa lời trực tiếp, tạo lại giọng, xuất MP4)
        self._sub_toolbar = QFrame(self)
        self._sub_toolbar.setObjectName("SubFloatingBar")
        self._sub_toolbar.setStyleSheet(
            "QFrame#SubFloatingBar { background-color: rgba(16, 16, 22, 238); border: 1px solid #FF1744; border-radius: 8px; }"
            "QFrame#SubFloatingBar QPushButton { background: transparent; border: none; color: #F5F5F5; "
            "border-radius: 5px; padding: 2px 6px; font-size: 11px; font-weight: 600; min-height: 22px; }"
            "QFrame#SubFloatingBar QPushButton:hover { background-color: rgba(255, 23, 68, 0.28); color: #FFFFFF; }"
            "QFrame#SubFloatingBar QPushButton#SubExportBtn { background-color: #FF1744; color: #FFFFFF; padding: 2px 8px; }"
            "QFrame#SubFloatingBar QPushButton#SubExportBtn:hover { background-color: #FF3358; }"
        )
        sub_tb_lay = QHBoxLayout(self._sub_toolbar)
        sub_tb_lay.setContentsMargins(6, 3, 6, 3)
        sub_tb_lay.setSpacing(3)

        self._stb_up = QPushButton("↑ Lên")
        self._stb_up.setToolTip("Đẩy phụ đề lên trên (+2%) — hoặc kéo trực tiếp bằng chuột")
        self._stb_up.clicked.connect(lambda: self._nudge_subtitle_margin(2.0))
        self._stb_down = QPushButton("↓ Xuống")
        self._stb_down.setToolTip("Hạ phụ đề xuống dưới (-2%) — hoặc kéo trực tiếp bằng chuột")
        self._stb_down.clicked.connect(lambda: self._nudge_subtitle_margin(-2.0))
        self._stb_edit = QPushButton("✎ Sửa lời")
        self._stb_edit.setToolTip("Sửa trực tiếp lời phụ đề tại đây (hoặc nhấp đúp vào phụ đề)")
        self._stb_edit.clicked.connect(self._open_subtitle_inline_editor)
        self._stb_regen = QPushButton("↻ Tạo lại giọng")
        self._stb_regen.setToolTip("Tạo lại giọng đọc AI cho câu phụ đề đang hiển thị")
        self._stb_regen.clicked.connect(self._request_regen_active_subtitle)
        self._stb_export = QPushButton("⬇ Xuất MP4")
        self._stb_export.setObjectName("SubExportBtn")
        self._stb_export.setToolTip("Xuất video MP4 kèm phụ đề ở đúng vị trí hiện tại & giọng lồng đã cập nhật")
        self._stb_export.clicked.connect(self.subtitle_export_requested.emit)

        for w_stb in (self._stb_up, self._stb_down, self._stb_edit, self._stb_regen, self._stb_export):
            sub_tb_lay.addWidget(w_stb)
        self._sub_toolbar.adjustSize()
        self._sub_toolbar.hide()

        # Trình sửa chữ trực tiếp khi nhấp đúp lên preview (hỗ trợ cả TextLayer & Phụ đề)
        self._inline_editor = QTextEdit(self)
        self._inline_editor.hide()
        self._inline_editor.setStyleSheet(
            "QTextEdit { background: rgba(15, 11, 26, 238); color: #ffffff; border: 2px solid #FF1744; "
            "border-radius: 6px; padding: 6px; font-size: 14px; font-weight: 600; }"
        )
        self._inline_editor.installEventFilter(self)
        self._inline_layer_id: str = ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_layers(self, layers: list[TextLayer], selected_id: str | None = None) -> None:
        self._layers = layers
        if selected_id is not None:
            self._selected_id = selected_id
        self.update()

    def set_subtitle_cues(self, cues: list[Any]) -> None:
        """Cập nhật danh sách phụ đề độc lập với TextLayer (kèm chỉ mục thời gian O(log N) cho 1.000+ câu)."""
        self._subtitle_cues = list(cues)
        starts: list[int] = []
        prev = -1
        is_sorted = True
        for c in self._subtitle_cues:
            s = int(getattr(c, "sub_start_ms", getattr(c, "start_ms", 0)))
            if s < prev:
                is_sorted = False
            prev = s
            starts.append(s)
        self._subtitle_starts_ms = starts
        self._subtitle_sorted = is_sorted
        self.update()

    def set_preview_quality(self, quality: str) -> None:
        """Chọn chất lượng hiển thị Preview (auto|full|half|quarter|proxy) — KHÔNG ảnh hưởng Render gốc (§08)."""
        q = str(quality or "auto").lower()
        if q in ("auto", "full", "half", "quarter", "proxy"):
            self._preview_quality = q
            self._cache_key = None
            self.update()

    def set_subtitle_style(self, style: Any) -> None:
        """Cập nhật cấu hình hiển thị phụ đề dịch S2 (hỗ trợ cả full TextLayer style & legacy dict)."""
        if style is None:
            return
        if isinstance(style, dict):
            self._subtitle_style.update(style)
        else:
            for k in list(self._subtitle_style.keys()):
                if hasattr(style, k):
                    self._subtitle_style[k] = getattr(style, k)
        self.update()

    def set_s1_subtitle_style(self, style: Any) -> None:
        """Cập nhật cấu hình hiển thị độc lập cho phụ đề gốc S1 (không tác động S2)."""
        if style is None:
            return
        if isinstance(style, dict):
            self._s1_subtitle_style.update(style)
        self.update()

    def build_export_text_layers(self, *, include_s2: bool = True, include_s1: bool | None = None) -> list[TextLayer]:
        """Hợp nhất toàn bộ T1 (Text) + S2 (Phụ đề dịch) + S1 (Phụ đề gốc) thành danh sách TextLayer thống nhất
        để Preview và Export (720p/1080p/2K/4K) render qua ĐÚNG MỘT TextRenderer."""
        out: list[TextLayer] = []
        show_s1 = (
            bool(include_s1)
            if include_s1 is not None
            else bool(self._subtitle_style.get("bilingual", False) or self._s1_subtitle_style.get("enabled", False))
        )
        if show_s1:
            for c in self._subtitle_cues:
                ly1 = build_subtitle_layer_from_cue(c, "S1", self._s1_subtitle_style)
                if ly1 is not None:
                    out.append(ly1)
        if include_s2 and self._subtitle_style.get("enabled", True):
            for c in self._subtitle_cues:
                ly2 = build_subtitle_layer_from_cue(c, "S2", self._subtitle_style)
                if ly2 is not None:
                    out.append(ly2)
        for ly in self._layers:
            if ly.visible:
                out.append(ly)
        return out

    def set_watermarks(self, enabled: bool, items: list[Any]) -> None:
        """Cập nhật danh sách Watermark (ảnh/chữ) để hiển thị trực tiếp trên Video Preview."""
        self._wm_enabled = bool(enabled)
        self._wm_items = list(items or [])
        self.update()

    def set_overlays(self, items: list[Any]) -> None:
        """Cập nhật danh sách Lớp phủ (Overlay / PIP / Khung) để hiển thị trực tiếp trên Video Preview."""
        self._overlay_items = list(items or [])
        self.update()

    def _load_cached_image(self, path_str: str, cache: dict[str, QImage]) -> QImage:
        if not path_str:
            return QImage()
        img = cache.get(path_str)
        if img is None:
            img = QImage(path_str)
            cache[path_str] = img
        return img

    def _paint_overlays(self, painter: QPainter, vrect: QRectF) -> None:
        if not self._overlay_items:
            return
        blend_map = {
            "normal": QPainter.CompositionMode.CompositionMode_SourceOver,
            "multiply": QPainter.CompositionMode.CompositionMode_Multiply,
            "screen": QPainter.CompositionMode.CompositionMode_Screen,
            "overlay": QPainter.CompositionMode.CompositionMode_Overlay,
            "soft_light": QPainter.CompositionMode.CompositionMode_SoftLight,
        }
        for item in self._overlay_items:
            if not getattr(item, "enabled", True):
                continue
            path_str = str(getattr(item, "file_path", "") or "")
            img = self._load_cached_image(path_str, self._overlay_img_cache)
            if img.isNull():
                continue
            mode = str(getattr(item, "mode", "pip") or "pip")
            op = max(0.0, min(1.0, float(getattr(item, "opacity_pct", 100)) / 100.0))
            rot = float(getattr(item, "rotation", 0.0) or 0.0)
            flip_h = bool(getattr(item, "flip_h", False))
            blend = str(getattr(item, "blend_mode", "normal") or "normal")
            if flip_h:
                img = img.mirrored(True, False)
            if mode in ("frame", "bg_image"):
                dst = QRectF(vrect)
            else:
                ow = vrect.width() * 0.36
                oh = ow * (img.height() / max(1, img.width()))
                if oh > vrect.height() * 0.45:
                    oh = vrect.height() * 0.45
                    ow = oh * (img.width() / max(1, img.height()))
                dst = QRectF(vrect.right() - ow - 14, vrect.top() + 14, ow, oh)
            painter.save()
            painter.setClipRect(vrect)
            painter.setOpacity(op)
            painter.setCompositionMode(blend_map.get(blend, QPainter.CompositionMode.CompositionMode_SourceOver))
            if abs(rot) > 0.1:
                c = dst.center()
                painter.translate(c)
                painter.rotate(rot)
                painter.translate(-c)
            painter.drawImage(dst, img)
            painter.restore()

    def _paint_watermarks(self, painter: QPainter, vrect: QRectF) -> None:
        if not self._wm_enabled or not self._wm_items:
            return
        pos_map = {
            "top_left": (0.04, 0.04, 0.0, 0.0),
            "top_center": (0.50, 0.04, 0.5, 0.0),
            "top_right": (0.96, 0.04, 1.0, 0.0),
            "mid_left": (0.04, 0.50, 0.0, 0.5),
            "center": (0.50, 0.50, 0.5, 0.5),
            "mid_right": (0.96, 0.50, 1.0, 0.5),
            "bottom_left": (0.04, 0.96, 0.0, 1.0),
            "bottom_center": (0.50, 0.96, 0.5, 1.0),
            "bottom_right": (0.96, 0.96, 1.0, 1.0),
        }
        for wm in self._wm_items:
            if not getattr(wm, "enabled", True):
                continue
            pos_code = str(getattr(wm, "position", "top_right") or "top_right")
            fx, fy, ax, ay = pos_map.get(pos_code, (0.96, 0.04, 1.0, 0.0))
            scale_pct = max(5, min(100, int(getattr(wm, "scale_pct", 18))))
            op = max(0.0, min(1.0, float(getattr(wm, "opacity_pct", 80)) / 100.0))
            rot = float(getattr(wm, "rotation", 0.0) or 0.0)
            kind = str(getattr(wm, "kind", "text") or "text")
            painter.save()
            painter.setClipRect(vrect)
            painter.setOpacity(op)
            if kind == "image":
                img = self._load_cached_image(str(getattr(wm, "file_path", "") or ""), self._wm_img_cache)
                if not img.isNull():
                    w = vrect.width() * (scale_pct / 100.0)
                    h = w * (img.height() / max(1, img.width()))
                    x = vrect.left() + fx * vrect.width() - ax * w
                    y = vrect.top() + fy * vrect.height() - ay * h
                    dst = QRectF(x, y, w, h)
                    if abs(rot) > 0.1:
                        c = dst.center()
                        painter.translate(c)
                        painter.rotate(rot)
                        painter.translate(-c)
                    painter.drawImage(dst, img)
            else:
                txt = str(getattr(wm, "text", "") or "").strip()
                if txt:
                    px_sz = max(11, int(vrect.height() * (scale_pct / 100.0) * 0.22))
                    f = QFont("Be Vietnam Pro", px_sz, QFont.Weight.Bold)
                    painter.setFont(f)
                    fm = painter.fontMetrics()
                    tw = fm.horizontalAdvance(txt) + 12
                    th = fm.height() + 6
                    x = vrect.left() + fx * vrect.width() - ax * tw
                    y = vrect.top() + fy * vrect.height() - ay * th
                    dst = QRectF(x, y, tw, th)
                    if abs(rot) > 0.1:
                        c = dst.center()
                        painter.translate(c)
                        painter.rotate(rot)
                        painter.translate(-c)
                    painter.setPen(QColor(0, 0, 0, 180))
                    painter.drawText(dst.translated(1.5, 1.5), Qt.AlignmentFlag.AlignCenter, txt)
                    painter.setPen(QColor("#FFFFFF"))
                    painter.drawText(dst, Qt.AlignmentFlag.AlignCenter, txt)
            painter.restore()

    def active_subtitle_index_at(self, time_ms: int | None = None) -> int:
        t = self._time_ms if time_ms is None else int(time_ms)
        cues = self._subtitle_cues
        if not cues:
            return -1
        if self._subtitle_sorted and len(self._subtitle_starts_ms) == len(cues):
            pos = bisect.bisect_right(self._subtitle_starts_ms, t) - 1
            # Quét lùi nhẹ tối đa 8 câu phòng trường hợp phụ đề chồng nhẹ thời gian
            for idx in range(pos, max(-1, pos - 8), -1):
                c = cues[idx]
                s_ms = self._subtitle_starts_ms[idx]
                e_ms = int(getattr(c, "sub_end_ms", getattr(c, "end_ms", 0)))
                if s_ms <= t <= e_ms:
                    return idx
            return -1
        for idx, c in enumerate(cues):
            s_ms = int(getattr(c, "sub_start_ms", getattr(c, "start_ms", 0)))
            e_ms = int(getattr(c, "sub_end_ms", getattr(c, "end_ms", 0)))
            if s_ms <= t <= e_ms:
                return idx
        return -1

    def active_subtitle_cue_at(self, time_ms: int | None = None) -> tuple[str, str]:
        """Trả về (cue_id, text) của câu phụ đề đang hiển thị tại time_ms."""
        idx = self.active_subtitle_index_at(time_ms)
        if 0 <= idx < len(self._subtitle_cues):
            c = self._subtitle_cues[idx]
            cid = str(getattr(c, "cue_id", "") or getattr(c, "index", idx + 1))
            txt = str(getattr(c, "translated_text", "") or getattr(c, "source_text", "") or "").strip()
            return cid, txt
        return "", ""

    def active_subtitle_text_at(self, time_ms: int | None = None) -> str:
        """Trả về chuỗi phụ đề đang hiển thị tại mốc time_ms (dùng cho Preview & kiểm thử)."""
        if not self._subtitle_style.get("enabled", True):
            return ""
        t = self._time_ms if time_ms is None else int(time_ms)
        lines: list[str] = []
        for c in self._subtitle_cues:
            s_ms = int(getattr(c, "sub_start_ms", getattr(c, "start_ms", 0)))
            e_ms = int(getattr(c, "sub_end_ms", getattr(c, "end_ms", 0)))
            if s_ms <= t <= e_ms:
                vi = str(getattr(c, "translated_text", "") or "").strip()
                src = str(getattr(c, "source_text", "") or "").strip()
                txt = vi or src
                if txt:
                    lines.append(txt)
                    if self._subtitle_style.get("bilingual", False) and vi and src and vi != src:
                        lines.append(src)
        return "\n".join(lines)

    def _nudge_subtitle_margin(self, delta_pct: float) -> None:
        cur = float(self._subtitle_style.get("bottom_margin_pct", 8))
        new_pct = round(max(2.0, min(85.0, cur + float(delta_pct))), 1)
        new_py = round(max(0.06, min(0.95, 1.0 - (new_pct / 100.0) - 0.04)), 4)
        self._subtitle_style["bottom_margin_pct"] = new_pct
        self._subtitle_style["pos_y"] = new_py
        idx = self.active_subtitle_index_at(self._time_ms)
        if 0 <= idx < len(self._subtitle_cues):
            c = self._subtitle_cues[idx]
            if hasattr(c, "s2_style") and isinstance(c.s2_style, dict) and c.s2_style:
                c.s2_style["pos_y"] = new_py
                c.s2_style["bottom_margin_pct"] = new_pct
        self._sub_selected = True
        self.subtitle_position_changed.emit(new_pct)
        self.update()

    def _request_regen_active_subtitle(self) -> None:
        if self._inline_editor.isVisible():
            self._commit_inline_edit()
        cid = self._last_sub_cue_id or self.active_subtitle_cue_at(self._time_ms)[0]
        if cid:
            self.subtitle_regen_requested.emit(cid)

    def _open_subtitle_inline_editor(self) -> None:
        cid, cur_txt = self.active_subtitle_cue_at(self._time_ms)
        if not cid or self._last_sub_rect is None:
            return
        self._sub_toolbar.hide()
        self._inline_layer_id = ""
        self._inline_sub_cue_id = cid
        self._inline_editor.setPlainText(cur_txt)
        box = self._last_sub_rect
        ed_w = max(260, min(self.width() - 16, int(box.width() + 48)))
        ed_h = max(62, int(box.height() + 26))
        ex = max(6, min(self.width() - ed_w - 6, int(box.center().x() - ed_w / 2)))
        ey = max(6, min(self.height() - ed_h - 6, int(box.center().y() - ed_h / 2)))
        self._inline_editor.setGeometry(ex, ey, ed_w, ed_h)
        self._inline_editor.show()
        self._inline_editor.setFocus()
        self._inline_editor.selectAll()

    def _schedule_sub_floating_toolbar_sync(self) -> None:
        if self._sub_tb_sync_scheduled:
            return
        self._sub_tb_sync_scheduled = True
        QTimer.singleShot(0, self._sync_sub_floating_toolbar)

    def _sync_sub_floating_toolbar(self) -> None:
        self._sub_tb_sync_scheduled = False
        if (
            not self._sub_selected
            or self._last_sub_rect is None
            or not self._last_sub_cue_id
            or self._drag_mode
            or self._inline_editor.isVisible()
            or self._mask_edit_active
        ):
            if self._sub_toolbar.isVisible():
                self._sub_toolbar.hide()
            self._sub_tb_last_state = (False, -1, -1)
            return
        vrect = self._video_rect()
        if vrect.width() < 80 or vrect.height() < 60:
            if self._sub_toolbar.isVisible():
                self._sub_toolbar.hide()
            self._sub_tb_last_state = (False, -1, -1)
            return
        box = self._last_sub_rect
        if self._sub_toolbar.width() <= 0 or self._sub_toolbar.height() <= 0:
            self._sub_toolbar.adjustSize()
        tw, th = self._sub_toolbar.width(), self._sub_toolbar.height()
        tx = box.center().x() - tw * 0.5
        tx = max(6.0, min(float(self.width()) - tw - 6.0, tx))
        ty = box.top() - th - 8.0
        if ty < 6.0:
            ty = min(float(self.height()) - th - 6.0, box.bottom() + 8.0)
        ix, iy = int(round(tx)), int(round(ty))
        new_state = (True, ix, iy)
        if new_state == self._sub_tb_last_state and self._sub_toolbar.isVisible():
            return
        self._sub_tb_last_state = new_state
        if self._sub_toolbar.x() != ix or self._sub_toolbar.y() != iy:
            self._sub_toolbar.move(ix, iy)
        if not self._sub_toolbar.isVisible():
            self._sub_toolbar.show()
            self._sub_toolbar.raise_()

    def _paint_active_subtitle(self, painter: QPainter, vrect: QRectF) -> None:
        """Vẽ phụ đề S1 (gốc) & S2 (dịch) độc lập qua chính TextRenderer (khớp 100% Preview ↔ Export)."""
        st = self._subtitle_style
        vw = max(2, int(round(vrect.width())))
        vh = max(2, int(round(vrect.height())))

        # Tìm các câu đang hiển thị tại mốc _time_ms
        active_cues: list[Any] = []
        for c in self._subtitle_cues:
            s_ms = int(getattr(c, "sub_start_ms", getattr(c, "start_ms", 0)) or 0)
            e_ms = int(getattr(c, "sub_end_ms", getattr(c, "end_ms", 0)) or 0)
            if s_ms <= self._time_ms <= e_ms:
                active_cues.append(c)

        show_s1 = bool(st.get("bilingual", False) or self._s1_subtitle_style.get("enabled", False))
        show_s2 = bool(st.get("enabled", True))
        if not active_cues or (not show_s1 and not show_s2):
            self._last_sub_rect = None
            self._last_sub_cue_id = ""
            if self._sub_toolbar.isVisible():
                self._schedule_sub_floating_toolbar_sync()
            return

        painter.save()
        painter.setClipRect(vrect)

        primary_rect: QRectF | None = None
        primary_cid: str = ""

        # 1. Vẽ S1 (Phụ đề gốc) độc lập nếu bật song ngữ / hiện S1
        if show_s1:
            for c in active_cues:
                ly1 = build_subtitle_layer_from_cue(c, "S1", self._s1_subtitle_style)
                if ly1 is not None:
                    painter.save()
                    painter.translate(vrect.topLeft())
                    self.renderer.render_single_layer(painter, ly1, self._time_ms, vw, vh)
                    painter.restore()
                    if not show_s2 and primary_rect is None:
                        primary_rect = self.renderer.compute_layer_rect(ly1, self._time_ms, vw, vh).translated(vrect.topLeft())
                        primary_cid = str(getattr(c, "cue_id", "") or getattr(c, "index", "1"))

        # 2. Vẽ S2 (Phụ đề dịch) độc lập với đầy đủ hiệu ứng, font, màu, viền, bóng, phát sáng, animation
        if show_s2:
            for c in active_cues:
                ly2 = build_subtitle_layer_from_cue(c, "S2", self._subtitle_style)
                if ly2 is not None:
                    painter.save()
                    painter.translate(vrect.topLeft())
                    self.renderer.render_single_layer(painter, ly2, self._time_ms, vw, vh)
                    painter.restore()
                    r2 = self.renderer.compute_layer_rect(ly2, self._time_ms, vw, vh).translated(vrect.topLeft())
                    if primary_rect is None:
                        primary_rect = r2
                        primary_cid = str(getattr(c, "cue_id", "") or getattr(c, "index", "1"))

        if primary_rect is None:
            self._last_sub_rect = None
            self._last_sub_cue_id = ""
            painter.restore()
            if self._sub_toolbar.isVisible():
                self._schedule_sub_floating_toolbar_sync()
            return

        bg_rect = QRectF(
            max(vrect.left() + 4.0, primary_rect.left()),
            max(vrect.top() + 4.0, primary_rect.top()),
            min(vrect.width() - 8.0, max(40.0, primary_rect.width())),
            min(vrect.height() - 8.0, max(24.0, primary_rect.height())),
        )
        self._last_sub_rect = QRectF(bg_rect)
        self._last_sub_cue_id = primary_cid

        # 3. Khung tương tác Cyan Bounding Box (chỉ hiển thị trên Preview khi hover/chọn/kéo, KHÔNG xuất vào video · §12)
        self._last_sub_del_rect = None
        if self._drag_mode == "subtitle_move" or self._sub_selected or self._sub_hover:
            is_act = self._drag_mode == "subtitle_move" or self._sub_selected
            cyan_col = QColor("#22D3EE") if is_act else QColor(34, 211, 238, 175)
            pen_style = Qt.PenStyle.SolidLine if is_act else Qt.PenStyle.DashLine
            box_r = bg_rect.adjusted(-3.0, -3.0, 3.0, 3.0)
            painter.setPen(QPen(cyan_col, 1.8 if is_act else 1.2, pen_style))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box_r, 5.0, 5.0)
            if is_act:
                cx = box_r.center().x()
                cy = box_r.center().y()
                # Tay nắm xoay phía trên
                rot_pt = QPointF(cx, max(vrect.top() + 8.0, box_r.top() - 20.0))
                painter.setPen(QPen(cyan_col, 1.3))
                painter.drawLine(QPointF(cx, box_r.top()), rot_pt)
                painter.setBrush(QColor("#0D0E13"))
                painter.drawEllipse(rot_pt, 5.0, 5.0)

                # 4 góc điều chỉnh kích thước
                painter.setPen(QPen(cyan_col, 1.5))
                painter.setBrush(QColor("#FFFFFF"))
                for pt in (box_r.topLeft(), box_r.topRight(), box_r.bottomLeft(), box_r.bottomRight()):
                    painter.drawRect(QRectF(pt.x() - 4.0, pt.y() - 4.0, 8.0, 8.0))

                # 4 điểm kéo cạnh
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(cyan_col)
                painter.drawRoundedRect(QRectF(cx - 12.0, box_r.top() - 2.5, 24.0, 5.0), 2.5, 2.5)
                painter.drawRoundedRect(QRectF(cx - 12.0, box_r.bottom() - 2.5, 24.0, 5.0), 2.5, 2.5)
                painter.drawRoundedRect(QRectF(box_r.left() - 2.5, cy - 10.0, 5.0, 20.0), 2.5, 2.5)
                painter.drawRoundedRect(QRectF(box_r.right() - 2.5, cy - 10.0, 5.0, 20.0), 2.5, 2.5)

                # Nhãn tên Track + Kích thước chữ (VD: S2 · 48px) ở góc trên trái
                cur_sz = int(self._subtitle_style.get("font_size", 48) or 48)
                badge_txt = f"S2 · {cur_sz}px"
                badge_r = QRectF(box_r.left(), max(vrect.top() + 4.0, box_r.top() - 22.0), 82.0, 18.0)
                painter.setPen(QPen(cyan_col, 1.0))
                painter.setBrush(QColor(13, 18, 26, 232))
                painter.drawRoundedRect(badge_r, 4.0, 4.0)
                painter.setPen(QColor("#22D3EE"))
                painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                painter.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, badge_txt)

                # Nút xóa × ở góc trên phải khung chọn
                del_r = QRectF(min(vrect.right() - 20.0, box_r.right() - 18.0), max(vrect.top() + 4.0, box_r.top() - 22.0), 18.0, 18.0)
                self._last_sub_del_rect = QRectF(del_r)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#FF1744"))
                painter.drawEllipse(del_r)
                painter.setPen(QColor("#FFFFFF"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                painter.drawText(del_r, Qt.AlignmentFlag.AlignCenter, "×")
            if self._drag_mode == "subtitle_move" and self._hud_text:
                hud_w, hud_h = 178.0, 22.0
                hx = max(vrect.left() + 6.0, min(vrect.right() - hud_w - 6.0, bg_rect.center().x() - hud_w * 0.5))
                hy = bg_rect.top() - hud_h - 28.0
                if hy < vrect.top() + 6.0:
                    hy = min(vrect.bottom() - hud_h - 6.0, bg_rect.bottom() + 8.0)
                hr = QRectF(hx, hy, hud_w, hud_h)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(16, 16, 22, 232))
                painter.drawRoundedRect(hr, 5.0, 5.0)
                painter.setPen(QColor("#22D3EE"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                painter.drawText(hr, Qt.AlignmentFlag.AlignCenter, self._hud_text)

        painter.restore()
        if self._sub_selected or self._sub_toolbar.isVisible():
            self._schedule_sub_floating_toolbar_sync()

    def set_selected_layer(self, layer_id: str) -> None:
        self._selected_id = layer_id
        self.update()

    def set_time_ms(self, time_ms: int) -> None:
        self._time_ms = max(0, int(time_ms))
        self.update()

    def set_safe_area_visible(self, visible: bool) -> None:
        self._show_safe_area = bool(visible)
        self.update()

    def set_eyedropper_mode(self, active: bool) -> None:
        self._eyedropper_active = bool(active)
        self.setCursor(Qt.CursorShape.CrossCursor if active else Qt.CursorShape.ArrowCursor)
        self.update()

    def set_flip(self, flip_h: bool, flip_v: bool) -> None:
        self._flip_h = bool(flip_h)
        self._flip_v = bool(flip_v)
        self._cache_key = None
        self.update()

    def clear_frame(self) -> None:
        self._current_frame = QImage()
        self._frame_rev += 1
        self._cache_key = None
        self._frame_sample_emitted = False
        self.update()

    def set_color_stack(self, stack: ColorGradeStack) -> None:
        self._color_stack = stack
        self._color_rev += 1
        self._cache_key = None
        self.update()

    # --- API Che Sub Pro ---
    def set_mask_regions(self, regions: list[SubMaskRegion], selected_id: str | None = None) -> None:
        self._mask_regions = regions
        self._mask_rev += 1
        self._cache_key = None
        if selected_id is not None:
            self._selected_mask_id = selected_id
        self._sync_mask_floating_toolbar()
        self.update()

    def set_selected_mask(self, region_id: str) -> None:
        self._selected_mask_id = region_id
        self._sync_mask_floating_toolbar()
        self.update()

    def set_mask_edit_active(self, active: bool) -> None:
        self._mask_edit_active = bool(active)
        if not active:
            self._mask_draw_mode = False
            self._mask_toolbar.hide()
        else:
            self._sync_mask_floating_toolbar()
        self.update()

    def is_mask_draw_mode(self) -> bool:
        return bool(self._mask_draw_mode)

    def _emit_mask_quick(self, action: str) -> None:
        if self._selected_mask_id:
            self.mask_quick_action.emit(self._selected_mask_id, action)

    def _sync_mask_floating_toolbar(self) -> None:
        if not self._mask_edit_active or self._drag_mode or self._mask_draw_mode:
            self._mask_toolbar.hide()
            return
        sm = self._selected_mask()
        if sm is None or not sm.visible:
            self._mask_toolbar.hide()
            return
        vrect = self._video_rect()
        if vrect.width() < 80 or vrect.height() < 60:
            self._mask_toolbar.hide()
            return
        ex, ey, ew, eh, _ = sm.evaluated_rect_and_opacity(self._time_ms)
        mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
        self._ftb_bval.setText(f"{int(round(sm.blur_strength))}%")
        self._ftb_lock.setText("🔓" if sm.locked else "🔒")
        self._mask_toolbar.adjustSize()
        tw, th = self._mask_toolbar.width(), self._mask_toolbar.height()
        # Đặt ngay phía trên khung (tự lật xuống dưới nếu sát mép trên) và luôn nằm trong Video Preview
        tx = mbox.center().x() - tw * 0.5
        tx = max(vrect.left() + 6.0, min(vrect.right() - tw - 6.0, tx))
        ty = mbox.top() - th - 10.0
        if ty < vrect.top() + 6.0:
            ty = min(vrect.bottom() - th - 6.0, mbox.bottom() + 10.0)
        self._mask_toolbar.move(int(round(tx)), int(round(ty)))
        self._mask_toolbar.show()
        self._mask_toolbar.raise_()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._sync_mask_floating_toolbar()
        self._sync_sub_floating_toolbar()

    def set_mask_draw_mode(self, enabled: bool) -> None:
        self._mask_draw_mode = bool(enabled)
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.update()

    def _selected_mask(self) -> SubMaskRegion | None:
        for r in self._mask_regions:
            if r.region_id == self._selected_mask_id:
                return r
        return None

    # ------------------------------------------------------------------
    # Video frame & geometry mapping
    # ------------------------------------------------------------------

    def _on_video_frame(self, frame: QVideoFrame) -> None:
        if not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        # Ghi nhận FPS Preview & số frame bị rớt thực tế vào PerformanceProfiler (§03 & §08)
        now_m = time.monotonic()
        dropped = 0
        if self._last_frame_mono > 0.0:
            dt = now_m - self._last_frame_mono
            if 0.11 < dt < 1.0:
                dropped = max(0, int(round(dt / 0.0416)) - 1)
        self._last_frame_mono = now_m
        try:
            from core.perf_profiler import get_perf_profiler
            from core.resource_manager.resource_governor import get_resource_governor

            get_perf_profiler().record_preview_frame(dropped=dropped)
            scale = get_resource_governor().preview_scale_factor(system_under_load=(dropped >= 2))
            if self._preview_quality == "full":
                scale = 1.0
            elif self._preview_quality == "half":
                scale = 0.5
            elif self._preview_quality in ("quarter", "proxy"):
                scale = 0.25
        except Exception:
            scale = 1.0

        # Thu nhỏ khung hiển thị Preview theo chế độ (1/2, 1/4, Proxy, Auto) — KHÔNG tác động Render gốc
        if scale < 0.99 and img.width() > 360 and img.height() > 360:
            tw = max(180, int(round(img.width() * scale)))
            th = max(180, int(round(img.height() * scale)))
            img = img.scaled(tw, th, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)

        # Tách bản sao CPU định dạng RGB32/ARGB32_Premultiplied ổn định để tránh nhấp nháy khi GPU tái sử dụng buffer
        if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
            img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        else:
            img = img.copy()
        self._current_frame = img
        self._frame_rev += 1
        self._cache_key = None
        if not self._frame_sample_emitted:
            self._frame_sample_emitted = True
            self.frame_sampled.emit(img)
        self.raw_frame_ready.emit(img)
        self.update()

    def _video_rect(self) -> QRectF:
        """Tính hình chữ nhật hiển thị video giữ đúng tỷ lệ gốc (mặc định 16:9 nếu chưa nạp video)."""
        w = float(max(1, self.width()))
        h = float(max(1, self.height()))
        if not self._current_frame.isNull():
            aspect = self._current_frame.width() / max(1.0, float(self._current_frame.height()))
        else:
            aspect = 16.0 / 9.0
        if w / h > aspect:
            vh = h
            vw = vh * aspect
        else:
            vw = w
            vh = vw / aspect
        return QRectF((w - vw) * 0.5, (h - vh) * 0.5, vw, vh)

    def _selected_layer(self) -> TextLayer | None:
        for ly in self._layers:
            if ly.layer_id == self._selected_id:
                return ly
        return None

    def _handle_points(self, rect: QRectF) -> dict[str, QPointF]:
        return {
            "tl": rect.topLeft(),
            "t": QPointF(rect.center().x(), rect.top()),
            "tr": rect.topRight(),
            "r": QPointF(rect.right(), rect.center().y()),
            "br": rect.bottomRight(),
            "b": QPointF(rect.center().x(), rect.bottom()),
            "bl": rect.bottomLeft(),
            "l": QPointF(rect.left(), rect.center().y()),
            "rotate": QPointF(rect.center().x(), rect.top() - self._ROTATE_OFFSET),
        }

    # ------------------------------------------------------------------
    # Painting (Video + Unified TextRenderer + Non-exported UI Guides)
    # ------------------------------------------------------------------

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Nền đen tím
        painter.fillRect(self.rect(), QColor("#0b0912"))
        vrect = self._video_rect()

        # 1. Thứ tự 14 bước chuẩn: Video gốc -> Che Sub / AI Inpaint -> Bộ lọc màu (với Before/After + cache khung hình)
        if not self._current_frame.isNull():
            has_grade = self._color_stack.enabled and self._color_stack.has_any_active_change()
            time_bucket = (self._time_ms // 40) if (self._mask_regions or (has_grade and self._color_stack.basic.grain > 0)) else 0
            key = (self._frame_rev, self._mask_rev, self._color_rev, self._flip_h, self._flip_v, has_grade, time_bucket)
            if self._cache_key != key:
                raw_img = self._current_frame
                if self._flip_h or self._flip_v:
                    raw_img = raw_img.mirrored(self._flip_h, self._flip_v)
                masked_img = self.mask_engine.apply_masks_to_qimage(raw_img, self._mask_regions, self._time_ms) if self._mask_regions else raw_img
                graded_img = self.color_engine.apply_to_qimage(masked_img, self._color_stack, self._time_ms, use_proxy=True) if has_grade else masked_img
                self._cached_masked = masked_img
                self._cached_graded = graded_img
                self._cache_key = key
            else:
                masked_img = self._cached_masked
                graded_img = self._cached_graded

            ba = self._color_stack.before_after_mode
            if ba == "hold" and self._ba_holding_original:
                painter.drawImage(vrect, masked_img)
            elif ba == "split_h" and has_grade:
                sx = vrect.left() + vrect.width() * self._color_stack.split_pos
                painter.save()
                painter.setClipRect(QRectF(vrect.left(), vrect.top(), sx - vrect.left(), vrect.height()))
                painter.drawImage(vrect, masked_img)
                painter.restore()
                painter.save()
                painter.setClipRect(QRectF(sx, vrect.top(), vrect.right() - sx, vrect.height()))
                painter.drawImage(vrect, graded_img)
                painter.restore()
                painter.setPen(QPen(QColor("#FF1744"), 2.0))
                painter.drawLine(QPointF(sx, vrect.top()), QPointF(sx, vrect.bottom()))
            elif ba == "split_v" and has_grade:
                sy = vrect.top() + vrect.height() * self._color_stack.split_pos
                painter.save()
                painter.setClipRect(QRectF(vrect.left(), vrect.top(), vrect.width(), sy - vrect.top()))
                painter.drawImage(vrect, masked_img)
                painter.restore()
                painter.save()
                painter.setClipRect(QRectF(vrect.left(), sy, vrect.width(), vrect.bottom() - sy))
                painter.drawImage(vrect, graded_img)
                painter.restore()
                painter.setPen(QPen(QColor("#FF1744"), 2.0))
                painter.drawLine(QPointF(vrect.left(), sy), QPointF(vrect.right(), sy))
            elif ba == "side_by_side" and has_grade:
                half_w = vrect.width() * 0.5
                painter.drawImage(QRectF(vrect.left(), vrect.top(), half_w - 1, vrect.height()), masked_img)
                painter.drawImage(QRectF(vrect.left() + half_w + 1, vrect.top(), half_w - 1, vrect.height()), graded_img)
                painter.setPen(QPen(QColor("#FF1744"), 2.0))
                painter.drawLine(QPointF(vrect.left() + half_w, vrect.top()), QPointF(vrect.left() + half_w, vrect.bottom()))
            else:
                painter.drawImage(vrect, graded_img)

            # Nhãn tên bộ lọc đang sử dụng (nếu có)
            if has_grade and (self._color_stack.preset_name or ba != "off"):
                badge_txt = f"Bộ lọc: {self._color_stack.preset_name or 'Tùy chỉnh'}" + (f" · {ba}" if ba != "off" else "")
                br = QRectF(vrect.left() + 8, vrect.top() + 8, min(280.0, vrect.width() - 16), 20.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(17, 17, 19, 195))
                painter.drawRoundedRect(br, 5, 5)
                painter.setPen(QColor("#ff8a9e"))
                painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                painter.drawText(br.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, badge_txt)
        else:
            painter.fillRect(vrect, QColor("#120e1e"))
            painter.setPen(QPen(QColor("#2c2345"), 1))
            painter.drawRect(vrect)
            # Khi chưa nạp video, vẫn minh họa khung vùng Che Sub để căn chỉnh trước
            for r in self._mask_regions:
                if r.is_active_at(self._time_ms):
                    ex, ey, ew, eh, op = r.evaluated_rect_and_opacity(self._time_ms)
                    mr = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                    painter.save()
                    painter.setOpacity(max(0.25, op * 0.7))
                    painter.fillRect(mr, QColor(r.color1 or "#18181f"))
                    painter.restore()

        # 1.4. Vẽ Lớp phủ (Overlay / PIP) & Watermark
        self._paint_overlays(painter, vrect)
        self._paint_watermarks(painter, vrect)

        # 1.5. Vẽ Phụ đề dịch (độc lập với TextLayer, hiển thị khi phát lẫn tạm dừng)
        self._last_subtitle_idx = self.active_subtitle_index_at(self._time_ms)
        margin_b = max(0.02, min(0.45, float(self._subtitle_style.get("bottom_margin_pct", 8)) / 100.0))
        sub_h = max(36.0, vrect.height() * 0.14)
        self._last_subtitle_rect = QRectF(
            vrect.left() + vrect.width() * 0.05,
            vrect.bottom() - vrect.height() * margin_b - sub_h,
            vrect.width() * 0.90,
            sub_h,
        )
        self._paint_active_subtitle(painter, vrect)

        # 2. Vẽ toàn bộ TextLayer theo đúng hệ tọa độ video (khớp 100% lúc Export)
        painter.save()
        painter.setClipRect(vrect)
        painter.translate(vrect.topLeft())
        self.renderer.render_layers(
            painter,
            self._layers,
            self._time_ms,
            max(2, int(round(vrect.width()))),
            max(2, int(round(vrect.height()))),
        )
        painter.restore()

        # 3. Safe Area (chỉ hiện trên Preview, không bao giờ xuất ra video)
        if self._show_safe_area:
            painter.save()
            pen_safe = QPen(QColor(56, 189, 248, 150), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen_safe)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            mx = vrect.width() * 0.08
            my = vrect.height() * 0.08
            painter.drawRect(vrect.adjusted(mx, my, -mx, -my))
            painter.drawText(vrect.adjusted(mx + 4, my + 2, -mx, -my), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, "Vùng an toàn (Safe Area)")
            painter.restore()

        # 4. Smart Guides (khi đang kéo thả)
        if self._snap_v is not None:
            painter.setPen(QPen(QColor("#f43f5e"), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(self._snap_v, vrect.top()), QPointF(self._snap_v, vrect.bottom()))
        if self._snap_h is not None:
            painter.setPen(QPen(QColor("#f43f5e"), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(vrect.left(), self._snap_h), QPointF(vrect.right(), self._snap_h))

        # 5. Transform Box Cyan trên layer đang chọn (4 góc + 4 cạnh + nút xoay + nút xóa + nhãn Track/Size · §12)
        self._last_layer_del_rect = None
        sel = self._selected_layer()
        if sel is not None and sel.visible and sel.start_ms <= self._time_ms <= sel.end_ms:
            local_rect = self.renderer.compute_layer_rect(
                sel, self._time_ms, max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
            )
            box = local_rect.translated(vrect.topLeft())
            painter.save()
            box_color = QColor("#f59e0b") if sel.locked else QColor("#22D3EE")
            painter.setPen(QPen(box_color, 1.8, Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box)

            if not sel.locked:
                handles = self._handle_points(box)
                # Đường nối tới nút xoay
                painter.drawLine(handles["t"], handles["rotate"])
                for key, pt in handles.items():
                    r = self._HANDLE_R + (1.0 if key == "rotate" else 0.0)
                    painter.setPen(QPen(QColor("#22D3EE"), 1.5))
                    painter.setBrush(QColor("#0D0E13") if key == "rotate" else QColor("#FFFFFF"))
                    if key in ("tl", "tr", "bl", "br"):
                        painter.drawRect(QRectF(pt.x() - 4.0, pt.y() - 4.0, 8.0, 8.0))
                    else:
                        painter.drawEllipse(pt, r, r)

                # Nhãn Track + Cỡ chữ (T1 · 56px)
                tr_name = getattr(sel, "track_id", "") or "T1"
                b_rect = QRectF(box.left(), max(vrect.top() + 4.0, box.top() - 22.0), 82.0, 18.0)
                painter.setPen(QPen(QColor("#22D3EE"), 1.0))
                painter.setBrush(QColor(13, 18, 26, 232))
                painter.drawRoundedRect(b_rect, 4.0, 4.0)
                painter.setPen(QColor("#22D3EE"))
                painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, f"{tr_name} · {int(sel.font_size)}px")

                # Nút xóa × ở góc trên phải
                del_r = QRectF(min(vrect.right() - 20.0, box.right() - 18.0), max(vrect.top() + 4.0, box.top() - 22.0), 18.0, 18.0)
                self._last_layer_del_rect = QRectF(del_r)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#FF1744"))
                painter.drawEllipse(del_r)
                painter.setPen(QColor("#FFFFFF"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                painter.drawText(del_r, Qt.AlignmentFlag.AlignCenter, "×")

                # Điểm neo trung tâm (Anchor Point)
                ax = box.left() + box.width() * sel.anchor_x
                ay = box.top() + box.height() * sel.anchor_y
                painter.setPen(QPen(QColor("#22d3ee"), 1.4))
                painter.drawLine(QPointF(ax - 6, ay), QPointF(ax + 6, ay))
                painter.drawLine(QPointF(ax, ay - 6), QPointF(ax, ay + 6))

            # Hiển thị tọa độ và kích thước khi kéo
            if self._hud_text:
                hud_rect = QRectF(box.left(), max(4.0, box.top() - 48.0), 175.0, 20.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(15, 11, 26, 215))
                painter.drawRoundedRect(hud_rect, 4, 4)
                painter.setPen(QColor("#e9d5ff"))
                painter.setFont(QFont("Consolas", 8))
                painter.drawText(hud_rect, Qt.AlignmentFlag.AlignCenter, self._hud_text)
            painter.restore()

        # 5b. Transform Box hiện đại (CapCut/Premiere): viền trắng 1.5px, 4 tròn góc, 4 thanh cạnh, điểm xoay, hover đỏ
        if self._mask_edit_active:
            sm = self._selected_mask()
            if sm is not None and sm.visible:
                ex, ey, ew, eh, _op = sm.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                painter.save()
                border_col = QColor("#f59e0b") if sm.locked else QColor("#FFFFFF")
                painter.setPen(QPen(border_col, 1.5, Qt.PenStyle.SolidLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(mbox)
                if not sm.locked:
                    handles = self._handle_points(mbox)
                    painter.setPen(QPen(QColor(255, 255, 255, 190), 1.2))
                    painter.drawLine(handles["t"], handles["rotate"])
                    for key, pt in handles.items():
                        is_hov = (self._hover_handle == f"mask_{key}") or (self._drag_mode == f"mask_{key}")
                        fill_c = QColor("#FF1744") if is_hov else QColor("#FFFFFF")
                        pen_c = QColor("#FFFFFF") if is_hov else QColor("#101012")
                        painter.setPen(QPen(pen_c, 1.3))
                        painter.setBrush(fill_c)
                        if key in {"tl", "tr", "bl", "br"}:
                            painter.drawEllipse(pt, 5.5, 5.5)
                        elif key in {"t", "b"}:
                            painter.drawRoundedRect(QRectF(pt.x() - 7.5, pt.y() - 2.3, 15.0, 4.6), 2.3, 2.3)
                        elif key in {"l", "r"}:
                            painter.drawRoundedRect(QRectF(pt.x() - 2.3, pt.y() - 7.5, 4.6, 15.0), 2.3, 2.3)
                        elif key == "rotate":
                            painter.drawEllipse(pt, 6.0, 6.0)
                # HUD kích thước W × H hoặc tọa độ X / Y khi đang kéo
                if self._hud_text:
                    hr = QRectF(mbox.left(), min(vrect.bottom() - 22.0, mbox.bottom() + 6.0), 196.0, 20.0)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(16, 16, 18, 225))
                    painter.drawRoundedRect(hr, 5, 5)
                    painter.setPen(QColor("#F5F5F5"))
                    painter.setFont(QFont("Consolas", 8))
                    painter.drawText(hr, Qt.AlignmentFlag.AlignCenter, self._hud_text)
                painter.restore()

            if self._mask_draw_origin is not None and self._mask_draw_cur is not None:
                dr = QRectF(self._mask_draw_origin, self._mask_draw_cur).normalized()
                painter.save()
                painter.setPen(QPen(QColor("#FF1744"), 1.8, Qt.PenStyle.DashLine))
                painter.setBrush(QColor(255, 23, 68, 45))
                painter.drawRect(dr)
                painter.restore()

        if self._eyedropper_active:
            painter.setPen(QColor("#fde047"))
            painter.drawText(vrect.adjusted(10, 8, -10, -8), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, "Chế độ hút màu: Nhấp vào video để lấy màu (Esc để hủy)")

        painter.end()

    # ------------------------------------------------------------------
    # Mouse & Keyboard Interaction
    # ------------------------------------------------------------------

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj is self._inline_editor and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (mods & Qt.KeyboardModifier.ShiftModifier):
                self._commit_inline_edit()
                return True
            if key == Qt.Key.Key_Escape:
                self._inline_editor.hide()
                self._inline_layer_id = ""
                self._inline_sub_cue_id = ""
                self._sync_sub_floating_toolbar()
                self.update()
                return True
        return super().eventFilter(obj, event)

    def _commit_inline_edit(self) -> None:
        if not self._inline_editor.isVisible():
            return
        new_text = self._inline_editor.toPlainText()
        self._inline_editor.hide()
        if self._inline_sub_cue_id:
            cid = self._inline_sub_cue_id
            self._inline_sub_cue_id = ""
            clean = new_text.strip()
            matched_idx = -1
            for idx, c in enumerate(self._subtitle_cues):
                c_key = str(getattr(c, "cue_id", "") or getattr(c, "index", idx + 1))
                if c_key == cid:
                    if hasattr(c, "translated_text"):
                        c.translated_text = clean
                    if hasattr(c, "manual_text_edited"):
                        c.manual_text_edited = True
                    matched_idx = idx
                    break
            self.subtitle_text_edited.emit(cid, clean)
            if matched_idx >= 0:
                self.subtitle_edited.emit(matched_idx, clean)
            self._sync_sub_floating_toolbar()
            self.update()
            return
        for ly in self._layers:
            if ly.layer_id == self._inline_layer_id:
                if ly.text != new_text:
                    ly.text = new_text
                    self.layer_changed.emit(ly.layer_id)
                break
        if self._inline_subtitle_idx >= 0:
            idx = self._inline_subtitle_idx
            self._inline_subtitle_idx = -1
            if 0 <= idx < len(self._subtitle_cues):
                cue = self._subtitle_cues[idx]
                old_txt = str(getattr(cue, "translated_text", "") or "")
                if new_text != old_txt:
                    if hasattr(cue, "translated_text"):
                        cue.translated_text = new_text
                    self.subtitle_edited.emit(idx, new_text)
        self._inline_layer_id = ""
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        vrect = self._video_rect()
        sel = self._selected_layer()
        if sel is not None and not sel.locked:
            box = self.renderer.compute_layer_rect(
                sel, self._time_ms, max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
            ).translated(vrect.topLeft())
            if box.adjusted(-12, -12, 12, 12).contains(event.position()):
                self._inline_subtitle_idx = -1
                self._inline_layer_id = sel.layer_id
                self._inline_editor.setPlainText(sel.text)
                ed_w = max(220, int(box.width() + 24))
                ed_h = max(64, int(box.height() + 24))
                ex = max(6, min(self.width() - ed_w - 6, int(box.center().x() - ed_w / 2)))
                ey = max(6, min(self.height() - ed_h - 6, int(box.center().y() - ed_h / 2)))
                self._inline_editor.setGeometry(ex, ey, ed_w, ed_h)
                self._inline_editor.show()
                self._inline_editor.setFocus()
                return

        # Nhấp đúp trực tiếp lên dòng Phụ đề đang hiện trên Video để sửa lời thoại tức thì
        if (
            self._subtitle_style.get("enabled", True)
            and self._last_sub_rect is not None
            and self._last_sub_cue_id
            and self._last_sub_rect.adjusted(-14, -12, 14, 12).contains(event.position())
        ):
            self._sub_selected = True
            self._open_subtitle_inline_editor()
            return

        if (
            self._subtitle_style.get("enabled", True)
            and self._last_subtitle_idx >= 0
            and not self._last_subtitle_rect.isNull()
            and self._last_subtitle_rect.adjusted(-12, -12, 12, 12).contains(event.position())
        ):
            cue = self._subtitle_cues[self._last_subtitle_idx]
            cur_txt = str(getattr(cue, "translated_text", "") or getattr(cue, "source_text", "") or "")
            self._inline_layer_id = ""
            self._inline_subtitle_idx = self._last_subtitle_idx
            self._inline_editor.setPlainText(cur_txt)
            box = self._last_subtitle_rect
            ed_w = max(260, min(self.width() - 16, int(box.width())))
            ed_h = 68
            ex = max(8, min(self.width() - ed_w - 8, int(box.center().x() - ed_w / 2)))
            ey = max(8, min(self.height() - ed_h - 8, int(box.center().y() - ed_h / 2)))
            self._inline_editor.setGeometry(ex, ey, ed_w, ed_h)
            self._inline_editor.show()
            self._inline_editor.setFocus()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._inline_editor.isVisible():
            self._commit_inline_edit()

        pos = event.position()
        vrect = self._video_rect()

        # Chế độ hút màu (Eyedropper)
        if self._eyedropper_active and event.button() == Qt.MouseButton.LeftButton:
            if not self._current_frame.isNull() and vrect.contains(pos):
                fx = int(((pos.x() - vrect.left()) / max(1.0, vrect.width())) * self._current_frame.width())
                fy = int(((pos.y() - vrect.top()) / max(1.0, vrect.height())) * self._current_frame.height())
                fx = max(0, min(self._current_frame.width() - 1, fx))
                fy = max(0, min(self._current_frame.height() - 1, fy))
                col = self._current_frame.pixelColor(fx, fy)
                self.color_picked.emit(col.name())
            self.set_eyedropper_mode(False)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # Chế độ So sánh Trước/Sau (Nhấn giữ xem gốc hoặc kéo thanh chia)
        ba = self._color_stack.before_after_mode
        if ba == "hold" and vrect.contains(pos):
            self._ba_holding_original = True
            self.update()
            return
        if ba in {"split_h", "split_v"} and vrect.contains(pos):
            self._ba_dragging_split = True
            if ba == "split_h":
                self._color_stack.split_pos = max(0.05, min(0.95, (pos.x() - vrect.left()) / max(1.0, vrect.width())))
            else:
                self._color_stack.split_pos = max(0.05, min(0.95, (pos.y() - vrect.top()) / max(1.0, vrect.height())))
            self.update()
            return

        # Chế độ vẽ trực tiếp vùng Che Sub bằng chuột
        if self._mask_draw_mode and vrect.contains(pos):
            self._mask_draw_origin = pos
            self._mask_draw_cur = pos
            self.update()
            return

        # Nếu đang mở chế độ chỉnh sửa Che Sub -> ưu tiên tương tác tay cầm & vùng Che Sub (vùng bắt chuột rộng 12px)
        if self._mask_edit_active and self._mask_regions:
            sm = self._selected_mask()
            if sm is not None and sm.visible and not sm.locked:
                ex, ey, ew, eh, _ = sm.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                for key, pt in self._handle_points(mbox).items():
                    if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= 12.0:
                        self._drag_mode = f"mask_{key}"
                        self._drag_start_pos = pos
                        self._orig_state = {"x": sm.x, "y": sm.y, "w": sm.w, "h": sm.h, "rotation": sm.rotation, "center": mbox.center()}
                        self._mask_toolbar.hide()
                        return
            for r in reversed(self._mask_regions):
                if not r.visible:
                    continue
                ex, ey, ew, eh, _ = r.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                if mbox.contains(pos):
                    self._selected_mask_id = r.region_id
                    self.mask_selected.emit(r.region_id)
                    if not r.locked:
                        self._drag_mode = "mask_move"
                        self._drag_start_pos = pos
                        self._orig_state = {"x": r.x, "y": r.y, "w": r.w, "h": r.h}
                        self._mask_toolbar.hide()
                    else:
                        self._sync_mask_floating_toolbar()
                    self.update()
                    return
            # Nhấp ra ngoài vùng che -> bỏ chọn & ẩn thanh công cụ nổi (KHÔNG đóng Panel!)
            if self._selected_mask_id:
                self._selected_mask_id = ""
                self.mask_selected.emit("")
                self._mask_toolbar.hide()
                self.update()
                return

        vw, vh = max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
        # 0. Kiểm tra bấm nút xóa × trên Cyan Bounding Box của TextLayer hoặc Phụ đề
        if self._last_layer_del_rect is not None and self._selected_id and self._last_layer_del_rect.adjusted(-3, -3, 3, 3).contains(pos):
            self.layer_delete_requested.emit(self._selected_id)
            return
        if self._last_sub_del_rect is not None and self._sub_selected and self._last_sub_cue_id and self._last_sub_del_rect.adjusted(-3, -3, 3, 3).contains(pos):
            self.subtitle_delete_requested.emit(self._last_sub_cue_id)
            return

        # 1. Kiểm tra click vào tay cầm của layer đang chọn
        sel = self._selected_layer()
        if sel is not None and sel.visible and not sel.locked and sel.start_ms <= self._time_ms <= sel.end_ms:
            box = self.renderer.compute_layer_rect(sel, self._time_ms, vw, vh).translated(vrect.topLeft())
            for key, pt in self._handle_points(box).items():
                if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= self._HANDLE_R + 5.0:
                    self._drag_mode = key
                    self._drag_start_pos = pos
                    self._orig_state = {
                        "pos_x": sel.pos_x,
                        "pos_y": sel.pos_y,
                        "box_w": sel.box_w,
                        "box_h": sel.box_h,
                        "font_size": sel.font_size,
                        "rotation": sel.rotation,
                        "center": box.center(),
                    }
                    return

        # 2. Hit-test chọn layer từ trên xuống dưới (z_index cao nhất trước)
        for ly in sorted(self._layers, key=lambda x: x.z_index, reverse=True):
            if not ly.visible or not (ly.start_ms <= self._time_ms <= ly.end_ms):
                continue
            box = self.renderer.compute_layer_rect(ly, self._time_ms, vw, vh).translated(vrect.topLeft())
            if box.adjusted(-6, -6, 6, 6).contains(pos):
                self._selected_id = ly.layer_id
                self.layer_selected.emit(ly.layer_id)
                if not ly.locked:
                    self._drag_mode = "move"
                    self._drag_start_pos = pos
                    self._orig_state = {
                        "pos_x": ly.pos_x,
                        "pos_y": ly.pos_y,
                        "region_x": ly.marquee.region_x,
                        "region_y": ly.marquee.region_y,
                    }
                self.update()
                return

        # 3. Hit-test khung phụ đề dịch trực tiếp trên Video Preview (chọn + kéo lên/xuống)
        if self._last_sub_rect is not None and self._last_sub_cue_id and self._last_sub_rect.adjusted(-10, -8, 10, 8).contains(pos):
            self._selected_id = ""
            self.layer_selected.emit("")
            self._sub_selected = True
            self._drag_mode = "subtitle_move"
            self._drag_start_pos = pos
            cur_px = float(self._subtitle_style.get("pos_x", 0.5))
            cur_py = float(self._subtitle_style.get("pos_y", 0.88))
            idx = self.active_subtitle_index_at(self._time_ms)
            if 0 <= idx < len(self._subtitle_cues):
                c_ov = getattr(self._subtitle_cues[idx], "s2_style", None) or {}
                if "pos_x" in c_ov:
                    cur_px = float(c_ov["pos_x"])
                if "pos_y" in c_ov:
                    cur_py = float(c_ov["pos_y"])
            self._orig_state = {
                "bottom_margin_pct": float(self._subtitle_style.get("bottom_margin_pct", 8)),
                "pos_x": cur_px,
                "pos_y": cur_py,
            }
            self._sub_toolbar.hide()
            self.subtitle_cue_clicked.emit(self._last_sub_cue_id)
            self.update()
            return

        if self._sub_selected:
            self._sub_selected = False
            self._sub_toolbar.hide()
        self._selected_id = ""
        self.layer_selected.emit("")
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        if self._ba_dragging_split:
            vrect = self._video_rect()
            if self._color_stack.before_after_mode == "split_h":
                self._color_stack.split_pos = max(0.05, min(0.95, (pos.x() - vrect.left()) / max(1.0, vrect.width())))
            else:
                self._color_stack.split_pos = max(0.05, min(0.95, (pos.y() - vrect.top()) / max(1.0, vrect.height())))
            self.update()
            return
        if self._mask_draw_origin is not None:
            self._mask_draw_cur = pos
            self.update()
            return

        if self._drag_mode.startswith("mask_"):
            sm = self._selected_mask()
            if sm is None or sm.locked:
                return
            vrect = self._video_rect()
            dx_n = (pos.x() - self._drag_start_pos.x()) / max(1.0, vrect.width())
            dy_n = (pos.y() - self._drag_start_pos.y()) / max(1.0, vrect.height())
            mods = event.modifiers()
            shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            alt_held = bool(mods & Qt.KeyboardModifier.AltModifier)
            sub = self._drag_mode[5:]
            self._snap_v = None
            self._snap_h = None

            fw = self._current_frame.width() if not self._current_frame.isNull() else int(round(vrect.width()))
            fh = self._current_frame.height() if not self._current_frame.isNull() else int(round(vrect.height()))

            if sub == "move":
                nx = max(0.0, min(1.0 - sm.w, self._orig_state["x"] + dx_n))
                ny = max(0.0, min(1.0 - sm.h, self._orig_state["y"] + dy_n))
                # Smart Guides (giữ Alt để tạm tắt bắt dính)
                if not alt_held:
                    tol_x = self._SNAP_PX / max(1.0, vrect.width())
                    tol_y = self._SNAP_PX / max(1.0, vrect.height())
                    cx = nx + sm.w * 0.5
                    cy = ny + sm.h * 0.5
                    other_cx = [r.x + r.w * 0.5 for r in self._mask_regions if r.region_id != sm.region_id and r.visible]
                    other_cy = [r.y + r.h * 0.5 for r in self._mask_regions if r.region_id != sm.region_id and r.visible]
                    for tx in [0.5] + other_cx:
                        if abs(cx - tx) <= tol_x:
                            nx = max(0.0, min(1.0 - sm.w, tx - sm.w * 0.5))
                            self._snap_v = vrect.left() + tx * vrect.width()
                            break
                    else:
                        if abs(nx) <= tol_x:
                            nx = 0.0
                            self._snap_v = vrect.left()
                        elif abs((nx + sm.w) - 1.0) <= tol_x:
                            nx = 1.0 - sm.w
                            self._snap_v = vrect.right()
                    for ty in [0.5] + other_cy:
                        if abs(cy - ty) <= tol_y:
                            ny = max(0.0, min(1.0 - sm.h, ty - sm.h * 0.5))
                            self._snap_h = vrect.top() + ty * vrect.height()
                            break
                    else:
                        if abs(ny) <= tol_y:
                            ny = 0.0
                            self._snap_h = vrect.top()
                        elif abs((ny + sm.h) - 1.0) <= tol_y:
                            ny = 1.0 - sm.h
                            self._snap_h = vrect.bottom()
                sm.x = round(nx, 4)
                sm.y = round(ny, 4)
                self._hud_text = f"X: {int(round(sm.x * fw))}px · Y: {int(round(sm.y * fh))}px"
            elif sub == "rotate":
                center: QPointF = self._orig_state["center"]
                ang = (math.degrees(math.atan2(pos.y() - center.y(), pos.x() - center.x())) + 90.0) % 360.0
                if shift_held:
                    ang = round(ang / 15.0) * 15.0
                sm.rotation = round(ang, 1)
                self._hud_text = f"Xoay: {sm.rotation:.1f}°"
            else:
                ox, oy, ow, oh = self._orig_state["x"], self._orig_state["y"], self._orig_state["w"], self._orig_state["h"]
                nx, ny, nw, nh = ox, oy, ow, oh
                if "r" in sub:
                    nw = max(0.04, min(1.0 - ox, ow + dx_n))
                    if alt_held:
                        nx = max(0.0, ox - (nw - ow) * 0.5)
                        nw = min(1.0 - nx, nw)
                if "l" in sub:
                    nx = max(0.0, min(ox + ow - 0.04, ox + dx_n))
                    nw = (ox + ow) - nx
                    if alt_held:
                        nw = min(1.0 - nx, ow + (ox - nx) * 2.0)
                if "b" in sub:
                    nh = max(0.03, min(1.0 - oy, oh + dy_n))
                    if alt_held:
                        ny = max(0.0, oy - (nh - oh) * 0.5)
                        nh = min(1.0 - ny, nh)
                if "t" in sub:
                    ny = max(0.0, min(oy + oh - 0.03, oy + dy_n))
                    nh = (oy + oh) - ny
                    if alt_held:
                        nh = min(1.0 - ny, oh + (oy - ny) * 2.0)
                # Giữ Shift để khóa tỷ lệ khi kéo góc
                if shift_held and len(sub) == 2 and ow > 0.01 and oh > 0.01:
                    ratio = oh / ow
                    nh = max(0.03, min(1.0 - ny, nw * ratio))
                sm.x, sm.y, sm.w, sm.h = round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4)
                self._hud_text = f"W: {int(round(sm.w * fw))} × H: {int(round(sm.h * fh))}px"

            self._mask_rev += 1
            self._cache_key = None
            self.mask_changed.emit(sm.region_id)
            self.update()
            return

        # Cập nhật con trỏ chuột & trạng thái Hover tay cầm Transform Box khi không kéo
        if not self._drag_mode and self._mask_edit_active and not self._mask_draw_mode and not self._eyedropper_active:
            sm = self._selected_mask()
            new_hov = ""
            cur_shape = Qt.CursorShape.ArrowCursor
            if sm is not None and sm.visible and not sm.locked:
                vrect = self._video_rect()
                ex, ey, ew, eh, _ = sm.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                cursor_map = {
                    "tl": Qt.CursorShape.SizeFDiagCursor,
                    "br": Qt.CursorShape.SizeFDiagCursor,
                    "tr": Qt.CursorShape.SizeBDiagCursor,
                    "bl": Qt.CursorShape.SizeBDiagCursor,
                    "l": Qt.CursorShape.SizeHorCursor,
                    "r": Qt.CursorShape.SizeHorCursor,
                    "t": Qt.CursorShape.SizeVerCursor,
                    "b": Qt.CursorShape.SizeVerCursor,
                    "rotate": Qt.CursorShape.OpenHandCursor,
                }
                for key, pt in self._handle_points(mbox).items():
                    if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= 12.0:
                        new_hov = f"mask_{key}"
                        cur_shape = cursor_map[key]
                        break
                if not new_hov and mbox.contains(pos):
                    cur_shape = Qt.CursorShape.SizeAllCursor
            self.setCursor(cur_shape)
            if new_hov != self._hover_handle:
                self._hover_handle = new_hov
                self.update()
            return

        if self._drag_mode == "subtitle_move":
            vrect = self._video_rect()
            dx_n = (pos.x() - self._drag_start_pos.x()) / max(1.0, vrect.width())
            dy_n = (pos.y() - self._drag_start_pos.y()) / max(1.0, vrect.height())
            new_px = max(0.05, min(0.95, float(self._orig_state.get("pos_x", 0.5)) + dx_n))
            new_py = max(0.06, min(0.95, float(self._orig_state.get("pos_y", 0.88)) + dy_n))
            self._snap_v = None
            self._snap_h = None
            alt_held = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            if not alt_held:
                if abs(new_px - 0.5) <= 0.02:
                    new_px = 0.5
                    self._snap_v = vrect.left() + vrect.width() * 0.5
                for snap_y in (0.15, 0.50, 0.88):
                    if abs(new_py - snap_y) <= 0.02:
                        new_py = snap_y
                        self._snap_h = vrect.top() + vrect.height() * snap_y
                        break
            new_px = round(new_px, 4)
            new_py = round(new_py, 4)
            new_pct = round(max(2.0, min(85.0, (1.0 - new_py - 0.04) * 100.0)), 1)
            self._subtitle_style["pos_x"] = new_px
            self._subtitle_style["pos_y"] = new_py
            self._subtitle_style["bottom_margin_pct"] = new_pct
            idx = self.active_subtitle_index_at(self._time_ms)
            if 0 <= idx < len(self._subtitle_cues):
                c = self._subtitle_cues[idx]
                if hasattr(c, "s2_style") and isinstance(c.s2_style, dict) and c.s2_style:
                    c.s2_style["pos_x"] = new_px
                    c.s2_style["pos_y"] = new_py
                    c.s2_style["bottom_margin_pct"] = new_pct
            self._hud_text = f"X: {new_px*100:.0f}% · Y: {new_py*100:.0f}%"
            self.subtitle_position_changed.emit(new_pct)
            if self._last_sub_cue_id:
                self.subtitle_transform_changed.emit(self._last_sub_cue_id, new_px, new_py)
            self.update()
            return

        if not self._drag_mode:
            # Hover vào khung phụ đề -> đổi con trỏ kéo lên/xuống & hiện khung hướng dẫn
            if not self._eyedropper_active and not self._mask_draw_mode:
                over_sub = bool(
                    self._last_sub_rect is not None
                    and self._last_sub_cue_id
                    and self._last_sub_rect.adjusted(-10, -8, 10, 8).contains(pos)
                )
                if over_sub != self._sub_hover:
                    self._sub_hover = over_sub
                    self.setCursor(Qt.CursorShape.SizeVerCursor if over_sub else Qt.CursorShape.ArrowCursor)
                    self.update()
            return
        sel = self._selected_layer()
        if sel is None or sel.locked:
            return

        pos = event.position()
        vrect = self._video_rect()
        dx = pos.x() - self._drag_start_pos.x()
        dy = pos.y() - self._drag_start_pos.y()
        mods = event.modifiers()
        shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt_held = bool(mods & Qt.KeyboardModifier.AltModifier)

        self._snap_v = None
        self._snap_h = None

        if self._drag_mode == "move":
            if sel.marquee.enabled:
                sel.marquee.preset_pos = "custom"
                sel.marquee.region_x = max(0.0, min(0.9, self._orig_state["region_x"] + dx / max(1.0, vrect.width())))
                sel.marquee.region_y = max(0.0, min(0.95, self._orig_state["region_y"] + dy / max(1.0, vrect.height())))
            else:
                nx = self._orig_state["pos_x"] + dx / max(1.0, vrect.width())
                ny = self._orig_state["pos_y"] + dy / max(1.0, vrect.height())
                # Smart Guides: bắt dính tâm video, mép video (0.08 / 0.92), và các layer khác
                snap_x_targets = [0.5, 0.08, 0.92] + [ly.pos_x for ly in self._layers if ly.layer_id != sel.layer_id]
                snap_y_targets = [0.5, 0.1, 0.85, 0.92] + [ly.pos_y for ly in self._layers if ly.layer_id != sel.layer_id]
                tol_x = self._SNAP_PX / max(1.0, vrect.width())
                tol_y = self._SNAP_PX / max(1.0, vrect.height())
                for tx in snap_x_targets:
                    if abs(nx - tx) <= tol_x:
                        nx = tx
                        self._snap_v = vrect.left() + tx * vrect.width()
                        break
                for ty in snap_y_targets:
                    if abs(ny - ty) <= tol_y:
                        ny = ty
                        self._snap_h = vrect.top() + ty * vrect.height()
                        break
                sel.pos_x = max(-0.2, min(1.2, nx))
                sel.pos_y = max(-0.2, min(1.2, ny))
                self._hud_text = f"X:{sel.pos_x*100:.1f}%  Y:{sel.pos_y*100:.1f}%"

        elif self._drag_mode == "rotate":
            center: QPointF = self._orig_state["center"]
            ang = math.degrees(math.atan2(pos.y() - center.y(), pos.x() - center.x())) + 90.0
            if shift_held:
                ang = round(ang / 15.0) * 15.0
            sel.rotation = ang % 360.0
            self._hud_text = f"Xoay: {sel.rotation:.1f}°"

        elif self._drag_mode in {"tl", "tr", "bl", "br"}:
            # Kéo góc: phóng to / thu nhỏ cỡ chữ (phân biệt rõ với kéo cạnh thay đổi khung!)
            sign_x = 1.0 if "r" in self._drag_mode else -1.0
            sign_y = 1.0 if "b" in self._drag_mode else -1.0
            delta = (dx * sign_x + dy * sign_y) * (0.45 if alt_held else 0.30)
            new_size = max(8.0, min(1000.0, self._orig_state["font_size"] + delta))
            sel.font_size = round(new_size, 1)
            self._hud_text = f"Cỡ chữ: {sel.font_size:.0f}px"

        elif self._drag_mode in {"l", "r", "t", "b"}:
            # Kéo cạnh: thay đổi kích thước khung chữ (box_w / box_h)
            mult = 2.0 if alt_held else 1.0
            if self._drag_mode in {"l", "r"}:
                sign = 1.0 if self._drag_mode == "r" else -1.0
                nw = max(0.1, min(1.0, self._orig_state["box_w"] + sign * mult * dx / max(1.0, vrect.width())))
                sel.box_w = round(nw, 3)
                if shift_held or sel.lock_ratio:
                    ratio = sel.box_w / max(0.05, self._orig_state["box_w"])
                    sel.box_h = max(0.06, min(1.0, round(self._orig_state["box_h"] * ratio, 3)))
            else:
                sign = 1.0 if self._drag_mode == "b" else -1.0
                nh = max(0.06, min(1.0, self._orig_state["box_h"] + sign * mult * dy / max(1.0, vrect.height())))
                sel.box_h = round(nh, 3)
            self._hud_text = f"Khung: {sel.box_w*100:.0f}% × {sel.box_h*100:.0f}%"

        self.layer_changed.emit(sel.layer_id)
        self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        if self._ba_holding_original or self._ba_dragging_split:
            self._ba_holding_original = False
            self._ba_dragging_split = False
            self.update()
            return
        if self._mask_draw_origin is not None and self._mask_draw_cur is not None:
            vrect = self._video_rect()
            dr = QRectF(self._mask_draw_origin, self._mask_draw_cur).normalized()
            self._mask_draw_origin = None
            self._mask_draw_cur = None
            self.set_mask_draw_mode(False)
            if dr.width() >= 12 and dr.height() >= 8:
                nx = max(0.0, min(0.95, (dr.left() - vrect.left()) / max(1.0, vrect.width())))
                ny = max(0.0, min(0.95, (dr.top() - vrect.top()) / max(1.0, vrect.height())))
                nw = max(0.05, min(1.0 - nx, dr.width() / max(1.0, vrect.width())))
                nh = max(0.04, min(1.0 - ny, dr.height() / max(1.0, vrect.height())))
                self.mask_drawn.emit(round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4))
            self.update()
            return
        if self._drag_mode:
            was_mask = self._drag_mode.startswith("mask_")
            was_sub = self._drag_mode == "subtitle_move"
            self._drag_mode = ""
            self._snap_v = None
            self._snap_h = None
            self._hud_text = ""
            if was_mask:
                self._sync_mask_floating_toolbar()
            if was_sub:
                self._sync_sub_floating_toolbar()
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key.Key_Escape and (self._eyedropper_active or self._mask_draw_mode):
            self.set_eyedropper_mode(False)
            self.set_mask_draw_mode(False)
            return

        # Phím tắt cho vùng Che Sub khi đang mở chế độ chỉnh sửa Che Sub
        if self._mask_edit_active and self._selected_mask() is not None:
            sm = self._selected_mask()
            assert sm is not None
            if mods & Qt.KeyboardModifier.ControlModifier:
                if key == Qt.Key.Key_Z:
                    self.mask_undo_requested.emit()
                    return
                if key == Qt.Key.Key_D:
                    self.mask_duplicate_requested.emit(sm.region_id)
                    return
            if key in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}:
                self.mask_delete_requested.emit(sm.region_id)
                return
            if not sm.locked and key in {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down}:
                vrect = self._video_rect()
                step_px = 10.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
                dx = (-step_px if key == Qt.Key.Key_Left else (step_px if key == Qt.Key.Key_Right else 0.0)) / max(1.0, vrect.width())
                dy = (-step_px if key == Qt.Key.Key_Up else (step_px if key == Qt.Key.Key_Down else 0.0)) / max(1.0, vrect.height())
                sm.x = round(max(0.0, min(1.0 - sm.w, sm.x + dx)), 4)
                sm.y = round(max(0.0, min(1.0 - sm.h, sm.y + dy)), 4)
                self._mask_rev += 1
                self._cache_key = None
                self._sync_mask_floating_toolbar()
                self.mask_changed.emit(sm.region_id)
                self.update()
                return

        if mods & Qt.KeyboardModifier.ControlModifier:
            if key == Qt.Key.Key_Z:
                self.undo_requested.emit()
                return
            if key == Qt.Key.Key_Y:
                self.redo_requested.emit()
                return
            if key == Qt.Key.Key_D and self._selected_id:
                self.layer_duplicate_requested.emit(self._selected_id)
                return

        # Phím tắt khi đang chọn khung phụ đề trên Preview (↑/↓ đẩy lên xuống, Enter/F2 sửa lời, Esc bỏ chọn)
        if self._sub_selected and self._last_sub_cue_id and not self._inline_editor.isVisible():
            if key == Qt.Key.Key_Up:
                step = 5.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
                self._nudge_subtitle_margin(step)
                return
            if key == Qt.Key.Key_Down:
                step = 5.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
                self._nudge_subtitle_margin(-step)
                return
            if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2}:
                self._open_subtitle_inline_editor()
                return
            if key == Qt.Key.Key_Escape:
                self._sub_selected = False
                self._sub_toolbar.hide()
                self.update()
                return

        sel = self._selected_layer()
        if sel is None:
            super().keyPressEvent(event)
            return

        if key in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace} and not self._inline_editor.isVisible():
            self.layer_delete_requested.emit(sel.layer_id)
            return

        if not sel.locked and key in {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down}:
            vrect = self._video_rect()
            step_px = 10.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
            dx = (-step_px if key == Qt.Key.Key_Left else (step_px if key == Qt.Key.Key_Right else 0.0)) / max(1.0, vrect.width())
            dy = (-step_px if key == Qt.Key.Key_Up else (step_px if key == Qt.Key.Key_Down else 0.0)) / max(1.0, vrect.height())
            sel.pos_x = max(-0.2, min(1.2, sel.pos_x + dx))
            sel.pos_y = max(-0.2, min(1.2, sel.pos_y + dy))
            self.layer_changed.emit(sel.layer_id)
            self.update()
            return

        super().keyPressEvent(event)
