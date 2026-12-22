from __future__ import annotations

from PySide6.QtGui import QIcon, QPixmap

from ui.icons import get_icon_manager


def get_3d_png_pixmap(
    icon_key: str,
    accent_hex: str = "#FF8500",
    size: int = 26,
    active: bool = False,
) -> QPixmap:
    """Tương thích ngược: trả về Icon Card Flat 2D Duotone SVG (bo góc 10px, nền màu nhẹ, sắc nét HiDPI)."""
    return get_icon_manager().duotone_badge_pixmap(icon_key, accent_hex=accent_hex, size=size, active=active)


def get_3d_png_icon(
    icon_key: str,
    accent_hex: str = "#FF8500",
    size: int = 24,
    active: bool = False,
) -> QIcon:
    return QIcon(get_3d_png_pixmap(icon_key, accent_hex=accent_hex, size=size, active=active))
