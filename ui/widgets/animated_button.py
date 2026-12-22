from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QSize, QVariantAnimation
from PySide6.QtGui import QColor, QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QPushButton, QWidget

from ui.icons import make_3d_icon


class Animated3DButton(QPushButton):
    """Nút bấm có icon 3D nổi khối kèm hoạt họa mượt khi rê chuột (phóng to OutBack + phát sáng neon) và nhấn xuống."""

    def __init__(
        self,
        text: str = "",
        icon_name: str = "projects",
        accent: tuple[str, str] = ("#f43f5e", "#a855f7"),
        base_icon_size: int = 20,
        glow_color: str = "#c026d3",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._accent = accent
        self._base_size = base_icon_size
        self._hover_size = base_icon_size + 4
        self._press_size = max(12, base_icon_size - 2)
        self._glow_color = glow_color

        self.setIcon(make_3d_icon(icon_name, accent[0], accent[1], size=base_icon_size + 6))
        self.setIconSize(QSize(base_icon_size, base_icon_size))

        # Hiệu ứng bóng đổ phát sáng 3D
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(0)
        self._shadow.setOffset(0, 2)
        c = QColor(glow_color)
        c.setAlpha(0)
        self._shadow.setColor(c)
        self.setGraphicsEffect(self._shadow)

        # Hoạt họa kích thước icon mượt theo đường cong OutBack
        self._size_anim = QVariantAnimation(self)
        self._size_anim.setDuration(150)
        self._size_anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._size_anim.valueChanged.connect(self._apply_icon_size)

        # Hoạt họa cường độ phát sáng neon
        self._glow_anim = QVariantAnimation(self)
        self._glow_anim.setDuration(170)
        self._glow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glow_anim.valueChanged.connect(self._apply_glow)

    def set_3d_icon(self, icon_name: str, accent: tuple[str, str] | None = None) -> None:
        self._icon_name = icon_name
        if accent is not None:
            self._accent = accent
        self.setIcon(make_3d_icon(self._icon_name, self._accent[0], self._accent[1], size=self._base_size + 6))

    def _apply_icon_size(self, val: object) -> None:
        px = int(round(float(val)))
        self.setIconSize(QSize(px, px))

    def _apply_glow(self, val: object) -> None:
        blur = float(val)
        self._shadow.setBlurRadius(blur)
        c = QColor(self._glow_color)
        c.setAlpha(int(min(185, blur * 10)))
        self._shadow.setColor(c)

    def _animate_to(self, target_px: int, target_glow: float) -> None:
        self._size_anim.stop()
        self._size_anim.setStartValue(float(self.iconSize().width()))
        self._size_anim.setEndValue(float(target_px))
        self._size_anim.start()

        self._glow_anim.stop()
        self._glow_anim.setStartValue(float(self._shadow.blurRadius()))
        self._glow_anim.setEndValue(float(target_glow))
        self._glow_anim.start()

    def enterEvent(self, event: QEnterEvent) -> None:  # type: ignore[override]
        self._animate_to(self._hover_size, 18.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        is_act = bool(self.property("active"))
        self._animate_to(self._base_size + (1 if is_act else 0), 10.0 if is_act else 0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self._animate_to(self._press_size, 22.0)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self.rect().contains(event.position().toPoint()):
            self._animate_to(self._hover_size, 18.0)
        else:
            self._animate_to(self._base_size, 0.0)
        super().mouseReleaseEvent(event)
