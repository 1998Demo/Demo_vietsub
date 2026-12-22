from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QEnterEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSplitter, QSplitterHandle, QWidget

from ui.theme import get_theme_manager


class ProSplitterHandle(QSplitterHandle):
    """Thanh phân cách chuyên nghiệp rộng 7px:
    - Con trỏ ns-resize (dọc) / ew-resize (ngang).
    - Sáng màu tím khi rê chuột hoặc đang kéo.
    - Nhấp đúp (Double-click) để khôi phục tỷ lệ mặc định (VD: 80/20).
    """

    double_clicked = Signal()

    def __init__(self, orientation: Qt.Orientation, parent: QSplitter) -> None:
        super().__init__(orientation, parent)
        self._hovered = False
        self._dragging = False
        self.setMouseTracking(True)
        self.setCursor(
            Qt.CursorShape.SplitVCursor
            if orientation == Qt.Orientation.Vertical
            else Qt.CursorShape.SplitHCursor
        )
        self.setToolTip(
            "Kéo lên/xuống để chỉnh tỷ lệ Video & Timeline · Nhấp đúp để khôi phục 80/20"
            if orientation == Qt.Orientation.Vertical
            else "Kéo trái/phải để đổi chiều rộng bảng · Nhấp đúp để khôi phục mặc định"
        )

    def enterEvent(self, event: QEnterEvent) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging = False
        self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()

        t = get_theme_manager().tokens()
        if self._dragging:
            bg = QColor(t.accent)
            grip = QColor("#FFFFFF")
        elif self._hovered:
            bg = QColor(t.accent_active)
            grip = QColor("#FFF4E6")
        else:
            bg = QColor(t.bg_card)
            grip = QColor("#4A4A54")

        p.fillRect(r, bg)
        # Vẽ vạch nắm tinh tế ở giữa thanh phân cách
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grip)
        if self.orientation() == Qt.Orientation.Vertical:
            gw = min(52, max(24, r.width() // 12))
            p.drawRoundedRect(QRectF((r.width() - gw) * 0.5, (r.height() - 3) * 0.5, gw, 3), 1.5, 1.5)
        else:
            gh = min(48, max(24, r.height() // 10))
            p.drawRoundedRect(QRectF((r.width() - 3) * 0.5, (r.height() - gh) * 0.5, 3, gh), 1.5, 1.5)
        p.end()


class ProSplitter(QSplitter):
    """QSplitter chuẩn Studio với tay nắm 7px phát sáng tím, resize thời gian thực và Double-click reset."""

    handle_double_clicked = Signal()

    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self.setHandleWidth(7)
        self.setOpaqueResize(True)
        self.setChildrenCollapsible(False)

    def createHandle(self) -> QSplitterHandle:  # type: ignore[override]
        h = ProSplitterHandle(self.orientation(), self)
        h.double_clicked.connect(self.handle_double_clicked.emit)
        return h


class CornerResizeHandle(QWidget):
    """Tay nắm góc ↘ / ↙ cho phép kéo đồng thời cả chiều rộng lẫn chiều cao của panel."""

    dragged = Signal(int, int)  # (dx, dy) tính theo pixel màn hình toàn cục
    drag_finished = Signal()

    def __init__(self, mode: str = "nwse", tooltip: str = "Kéo góc để chỉnh đồng thời chiều rộng & chiều cao", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = mode
        self._hovered = False
        self._dragging = False
        self._last_global = QPointF()
        self.setFixedSize(16, 16)
        self.setMouseTracking(True)
        self.setToolTip(tooltip)
        self.setCursor(
            Qt.CursorShape.SizeFDiagCursor if mode == "nwse" else Qt.CursorShape.SizeBDiagCursor
        )

    def enterEvent(self, event: QEnterEvent) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last_global = event.globalPosition()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._dragging:
            cur = event.globalPosition()
            dx = int(round(cur.x() - self._last_global.x()))
            dy = int(round(cur.y() - self._last_global.y()))
            if dx != 0 or dy != 0:
                self._last_global = cur
                self.dragged.emit(dx, dy)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._dragging:
            self._dragging = False
            self.update()
            self.drag_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        t = get_theme_manager().tokens()
        col = QColor(t.accent_hover) if (self._hovered or self._dragging) else QColor("#686870")
        p.setPen(QPen(col, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self._mode == "nwse":
            p.drawLine(w - 4, h - 12, w - 12, h - 4)
            p.drawLine(w - 4, h - 8, w - 8, h - 4)
            p.drawLine(w - 4, h - 4, w - 4, h - 4)
        else:
            p.drawLine(4, h - 12, 12, h - 4)
            p.drawLine(4, h - 8, 8, h - 4)
            p.drawLine(4, h - 4, 4, h - 4)
        p.end()
