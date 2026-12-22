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

    _HANDLE_R = 5.5
    _ROTATE_OFFSET = 26.0
    _SNAP_PX = 8.0

    def __init__(self, renderer: TextRenderer | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self.renderer = renderer or TextRenderer()
        self.video_sink = QVideoSink(self)
        self.video_sink.videoFrameChanged.connect(self._on_video_frame)

        self._current_frame: QImage = QImage()
        self._layers: list[TextLayer] = []
        self._selected_id: str = ""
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
        self.update()

    def clear_frame(self) -> None:
        self._current_frame = QImage()
        self.update()

    # ------------------------------------------------------------------
    # Video frame & geometry mapping
    # ------------------------------------------------------------------

    def _on_video_frame(self, frame: QVideoFrame) -> None:
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                self._current_frame = img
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

        # 1. Vẽ khung hình video thật (hoặc khung preview tối nếu chưa nạp video)
        if not self._current_frame.isNull():
            img = self._current_frame
            if self._flip_h or self._flip_v:
                img = img.mirrored(self._flip_h, self._flip_v)
            painter.drawImage(vrect, img)
        else:
            painter.fillRect(vrect, QColor("#120e1e"))
            painter.setPen(QPen(QColor("#2c2345"), 1))
            painter.drawRect(vrect)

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
        if self._drag_mode:
            self._drag_mode = ""
            self._snap_v = None
            self._snap_h = None
            self._hud_text = ""
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key.Key_Escape and self._eyedropper_active:
            self.set_eyedropper_mode(False)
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
