from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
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
from PySide6.QtWidgets import QTextEdit, QWidget

from core.color_grade.engine import ColorGradeEngine
from core.color_grade.models import ColorGradeStack
from core.sub_mask.engine import SubMaskEngine
from core.sub_mask.models import SubMaskRegion
from core.text_engine.models import TextLayer
from core.text_engine.renderer import TextRenderer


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
    frame_sampled = Signal(object)  # QImage mẫu cho lưới thumbnail 84 Preset & Scopes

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
        self._drag_start_pos: QPointF = QPointF()
        self._orig_state: dict[str, Any] = {}
        self._snap_v: float | None = None
        self._snap_h: float | None = None
        self._hud_text: str = ""

        # Trình sửa chữ trực tiếp khi nhấp đúp lên preview
        self._inline_editor = QTextEdit(self)
        self._inline_editor.hide()
        self._inline_editor.setStyleSheet(
            "QTextEdit { background: rgba(15, 11, 26, 225); color: #ffffff; border: 2px solid #a855f7; "
            "border-radius: 6px; padding: 4px; font-size: 14px; }"
        )
        self._inline_layer_id: str = ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_layers(self, layers: list[TextLayer], selected_id: str | None = None) -> None:
        self._layers = layers
        if selected_id is not None:
            self._selected_id = selected_id
        self.update()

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
        self.update()

    def set_selected_mask(self, region_id: str) -> None:
        self._selected_mask_id = region_id
        self.update()

    def set_mask_edit_active(self, active: bool) -> None:
        self._mask_edit_active = bool(active)
        if not active:
            self._mask_draw_mode = False
        self.update()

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

        # 5. Transform Box trên layer đang chọn (8 điểm kéo + nút xoay + điểm neo)
        sel = self._selected_layer()
        if sel is not None and sel.visible and sel.start_ms <= self._time_ms <= sel.end_ms:
            local_rect = self.renderer.compute_layer_rect(
                sel, self._time_ms, max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
            )
            box = local_rect.translated(vrect.topLeft())
            painter.save()
            box_color = QColor("#f59e0b") if sel.locked else QColor("#a855f7")
            painter.setPen(QPen(box_color, 1.6, Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box)

            if not sel.locked:
                handles = self._handle_points(box)
                # Đường nối tới nút xoay
                painter.drawLine(handles["t"], handles["rotate"])
                for key, pt in handles.items():
                    r = self._HANDLE_R + (1.0 if key == "rotate" else 0.0)
                    painter.setPen(QPen(QColor("#ffffff"), 1.4))
                    painter.setBrush(QColor("#f43f5e") if key == "rotate" else QColor("#7c3aed"))
                    painter.drawEllipse(pt, r, r)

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

        # 5b. Khung chọn 8 điểm kéo + nút xoay cho Vùng Che Sub đang chọn (khi bật Che Sub)
        if self._mask_edit_active:
            sm = self._selected_mask()
            if sm is not None and sm.visible:
                ex, ey, ew, eh, _op = sm.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                painter.save()
                m_col = QColor("#f59e0b") if sm.locked else QColor("#FF1744")
                painter.setPen(QPen(m_col, 1.8, Qt.PenStyle.SolidLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(mbox)
                if not sm.locked:
                    handles = self._handle_points(mbox)
                    painter.drawLine(handles["t"], handles["rotate"])
                    for key, pt in handles.items():
                        rad = self._HANDLE_R + (1.0 if key == "rotate" else 0.0)
                        painter.setPen(QPen(QColor("#ffffff"), 1.3))
                        painter.setBrush(QColor("#22D3EE") if key == "rotate" else QColor("#FF1744"))
                        painter.drawEllipse(pt, rad, rad)
                # Nhãn tọa độ X, Y, W, H
                info = self._hud_text or f"X:{ex*100:.1f}% Y:{ey*100:.1f}% W:{ew*100:.1f}% H:{eh*100:.1f}%"
                hr = QRectF(mbox.left(), max(4.0, mbox.top() - 22.0), 210.0, 18.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(17, 17, 19, 220))
                painter.drawRoundedRect(hr, 4, 4)
                painter.setPen(QColor("#ff8a9e"))
                painter.setFont(QFont("Consolas", 8))
                painter.drawText(hr, Qt.AlignmentFlag.AlignCenter, info)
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

    def _commit_inline_edit(self) -> None:
        if not self._inline_editor.isVisible():
            return
        new_text = self._inline_editor.toPlainText()
        self._inline_editor.hide()
        for ly in self._layers:
            if ly.layer_id == self._inline_layer_id:
                if ly.text != new_text:
                    ly.text = new_text
                    self.layer_changed.emit(ly.layer_id)
                break
        self._inline_layer_id = ""
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        sel = self._selected_layer()
        if sel is None or sel.locked:
            return
        vrect = self._video_rect()
        box = self.renderer.compute_layer_rect(
            sel, self._time_ms, max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
        ).translated(vrect.topLeft())
        if box.adjusted(-12, -12, 12, 12).contains(event.position()):
            self._inline_layer_id = sel.layer_id
            self._inline_editor.setPlainText(sel.text)
            ed_w = max(220, int(box.width() + 24))
            ed_h = max(64, int(box.height() + 24))
            ex = max(6, min(self.width() - ed_w - 6, int(box.center().x() - ed_w / 2)))
            ey = max(6, min(self.height() - ed_h - 6, int(box.center().y() - ed_h / 2)))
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

        # Nếu đang mở chế độ chỉnh sửa Che Sub -> ưu tiên tương tác tay cầm & vùng Che Sub
        if self._mask_edit_active and self._mask_regions:
            sm = self._selected_mask()
            if sm is not None and sm.visible and not sm.locked:
                ex, ey, ew, eh, _ = sm.evaluated_rect_and_opacity(self._time_ms)
                mbox = QRectF(vrect.left() + ex * vrect.width(), vrect.top() + ey * vrect.height(), ew * vrect.width(), eh * vrect.height())
                for key, pt in self._handle_points(mbox).items():
                    if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= self._HANDLE_R + 5.0:
                        self._drag_mode = f"mask_{key}"
                        self._drag_start_pos = pos
                        self._orig_state = {"x": sm.x, "y": sm.y, "w": sm.w, "h": sm.h, "rotation": sm.rotation, "center": mbox.center()}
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
                    self.update()
                    return

        vw, vh = max(2, int(round(vrect.width()))), max(2, int(round(vrect.height())))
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
            sub = self._drag_mode[5:]
            self._snap_v = None
            self._snap_h = None

            if sub == "move":
                nx = max(0.0, min(1.0 - sm.w, self._orig_state["x"] + dx_n))
                ny = max(0.0, min(1.0 - sm.h, self._orig_state["y"] + dy_n))
                # Smart Guides căn giữa ngang
                if abs((nx + sm.w * 0.5) - 0.5) < 0.015:
                    nx = 0.5 - sm.w * 0.5
                    self._snap_v = vrect.left() + 0.5 * vrect.width()
                sm.x = round(nx, 4)
                sm.y = round(ny, 4)
            elif sub == "rotate":
                center: QPointF = self._orig_state["center"]
                sm.rotation = round((math.degrees(math.atan2(pos.y() - center.y(), pos.x() - center.x())) + 90.0) % 360.0, 1)
            else:
                ox, oy, ow, oh = self._orig_state["x"], self._orig_state["y"], self._orig_state["w"], self._orig_state["h"]
                nx, ny, nw, nh = ox, oy, ow, oh
                if "r" in sub:
                    nw = max(0.04, min(1.0 - ox, ow + dx_n))
                if "l" in sub:
                    nx = max(0.0, min(ox + ow - 0.04, ox + dx_n))
                    nw = (ox + ow) - nx
                if "b" in sub:
                    nh = max(0.03, min(1.0 - oy, oh + dy_n))
                if "t" in sub:
                    ny = max(0.0, min(oy + oh - 0.03, oy + dy_n))
                    nh = (oy + oh) - ny
                sm.x, sm.y, sm.w, sm.h = round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4)
            self._hud_text = f"X:{sm.x*100:.1f}% Y:{sm.y*100:.1f}% W:{sm.w*100:.1f}% H:{sm.h*100:.1f}%"
            self.mask_changed.emit(sm.region_id)
            self.update()
            return

        if not self._drag_mode:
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
            self._drag_mode = ""
            self._snap_v = None
            self._snap_h = None
            self._hud_text = ""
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
