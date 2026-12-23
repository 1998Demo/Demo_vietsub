from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ROOT_DIR = Path(__file__).resolve().parent.parent
BRANDING_JSON_PATH = ROOT_DIR / "branding.json"


@dataclass(frozen=True)
class BrandConfig:
    app_name: str = "Demo98 VietSub"
    short_name: str = "D98"
    developer: str = "Demo98"
    slogan: str = "Dịch phim • Lồng tiếng • AI Review"
    logo: str = "assets/branding/Demo98.svg"
    logo_horizontal: str = "assets/branding/Demo98_horizontal.svg"
    logo_vertical: str = "assets/branding/Demo98_vertical.svg"
    icon: str = "assets/branding/Demo98.ico"
    executable: str = "Demo98VietSub.exe"
    primary_color: str = "#FF174D"
    secondary_color: str = "#FF453A"
    accent_color: str = "#00D9FF"
    bg_color: str = "#0B0B0F"
    surface_color: str = "#17171F"
    text_color: str = "#F5F7FA"
    muted_color: str = "#9CA3AF"

    @property
    def logo_path(self) -> Path:
        return ROOT_DIR / self.logo

    @property
    def logo_horizontal_path(self) -> Path:
        return ROOT_DIR / self.logo_horizontal

    @property
    def logo_vertical_path(self) -> Path:
        return ROOT_DIR / self.logo_vertical

    @property
    def icon_path(self) -> Path:
        return ROOT_DIR / self.icon


@lru_cache(maxsize=1)
def get_branding() -> BrandConfig:
    """Nạp cấu hình thương hiệu tập trung từ branding.json ở thư mục gốc dự án."""
    if BRANDING_JSON_PATH.is_file():
        try:
            raw: dict[str, Any] = json.loads(BRANDING_JSON_PATH.read_text(encoding="utf-8"))
            cols = raw.get("colors", {}) if isinstance(raw.get("colors"), dict) else {}
            return BrandConfig(
                app_name=str(raw.get("app_name") or "Demo98 VietSub"),
                short_name=str(raw.get("short_name") or "D98"),
                developer=str(raw.get("developer") or "Demo98"),
                slogan=str(raw.get("slogan") or "Dịch phim • Lồng tiếng • AI Review"),
                logo=str(raw.get("logo") or "assets/branding/Demo98.svg"),
                logo_horizontal=str(raw.get("logo_horizontal") or "assets/branding/Demo98_horizontal.svg"),
                logo_vertical=str(raw.get("logo_vertical") or "assets/branding/Demo98_vertical.svg"),
                icon=str(raw.get("icon") or "assets/branding/Demo98.ico"),
                executable=str(raw.get("executable") or "Demo98VietSub.exe"),
                primary_color=str(cols.get("primary") or "#FF174D"),
                secondary_color=str(cols.get("secondary") or "#FF453A"),
                accent_color=str(cols.get("accent") or "#00D9FF"),
                bg_color=str(cols.get("background") or "#0B0B0F"),
                surface_color=str(cols.get("surface") or "#17171F"),
                text_color=str(cols.get("text") or "#F5F7FA"),
                muted_color=str(cols.get("muted") or "#9CA3AF"),
            )
        except Exception:
            pass
    return BrandConfig()


def render_brand_logo_pixmap(
    size: int = 40,
    primary_color: str = "#FF174D",
    secondary_color: str = "#00D9FF",
    *,
    variant: str = "icon",
    width: int | None = None,
    height: int | None = None,
) -> QPixmap:
    """Render logo vector D98 (icon / horizontal / vertical) nền trong suốt, sắc nét ở mọi kích thước."""
    brand = get_branding()
    if variant == "horizontal":
        svg_path = brand.logo_horizontal_path
        w = width or int(round(size * 3.2))
        h = height or size
    elif variant == "vertical":
        svg_path = brand.logo_vertical_path
        w = width or size
        h = height or size
    else:
        svg_path = brand.logo_path
        w = width or size
        h = height or size

    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    if not svg_path.is_file():
        return pm
    try:
        svg_text = svg_path.read_text(encoding="utf-8")
        if primary_color and primary_color.upper() != "#FF174D":
            svg_text = svg_text.replace("#FF174D", primary_color)
        if secondary_color and secondary_color.upper() != "#00D9FF":
            svg_text = svg_text.replace("#00D9FF", secondary_color)
        renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
        if renderer.isValid():
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.render(p, QRectF(0.0, 0.0, float(w), float(h)))
            p.end()
    except Exception:
        pass
    return pm


def get_app_icon(primary_color: str | None = None, secondary_color: str | None = None) -> QIcon:
    """Trả về QIcon ứng dụng (ưu tiên Demo98.ico đa kích thước 16..256px, fallback SVG D98)."""
    brand = get_branding()
    if primary_color is None and brand.icon_path.is_file():
        ico = QIcon(str(brand.icon_path))
        if not ico.isNull():
            return ico
    icon = QIcon()
    p_col = primary_color or brand.primary_color
    s_col = secondary_color or brand.accent_color
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_brand_logo_pixmap(sz, p_col, s_col))
    return icon
