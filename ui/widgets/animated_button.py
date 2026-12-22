from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QPushButton, QWidget

from ui.icons import get_icon_manager


class Animated3DButton(QPushButton):
    """Nút bấm Modern Flat UI 2D Vector SVG: đổi màu nhẹ khi Hover (#A1A1AA -> #FFFFFF), không phóng to/xoay/3D."""

    def __init__(
        self,
        text: str = "",
        icon_name: str = "house",
        accent: tuple[str, str] = ("#A1A1AA", "#FFFFFF"),
        base_icon_size: int = 22,
        glow_color: str = "#FF8500",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._accent = accent
        self._base_size = base_icon_size
        self._hover_color = "#FFFFFF"
        self._is_hovered = False

        self.setIconSize(QSize(base_icon_size, base_icon_size))
        self._refresh_icon()

    def set_3d_icon(self, icon_name: str, accent: tuple[str, str] | None = None) -> None:
        self._icon_name = icon_name
        if accent is not None:
            self._accent = accent
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        is_active = bool(self.property("active"))
        if is_active:
            color = self._accent[0]
        elif self._is_hovered:
            color = self._hover_color
        else:
            color = self._accent[0]
        self.setIcon(get_icon_manager().icon(self._icon_name, color=color, size=self._base_size))

    def enterEvent(self, event: QEnterEvent) -> None:  # type: ignore[override]
        self._is_hovered = True
        self._refresh_icon()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._is_hovered = False
        self._refresh_icon()
        super().leaveEvent(event)
