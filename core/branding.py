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

# Biến màu thương hiệu CỐ ĐỊNH — tách riêng hoàn toàn khỏi Theme giao diện!
# Dù người dùng đổi sang Theme nào, Logo Demo98 VietSub vẫn giữ đúng Đen (#080808) · Trắng (#FFFFFF) · Đỏ (#FF0033).
BRAND_BACKGROUND = "#080808"
BRAND_WHITE = "#FFFFFF"
BRAND_RED = "#FF0033"
BRAND_RED_HOVER = "#FF264D"
BRAND_RED_PRESSED = "#D9002B"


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
    brand_background: str = BRAND_BACKGROUND
    brand_white: str = BRAND_WHITE
    brand_red: str = BRAND_RED
    brand_red_hover: str = BRAND_RED_HOVER
    brand_red_pressed: str = BRAND_RED_PRESSED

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
            bc = raw.get("brand_colors", {}) if isinstance(raw.get("brand_colors"), dict) else {}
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
                brand_background=str(bc.get("BrandBackground") or BRAND_BACKGROUND),
                brand_white=str(bc.get("BrandWhite") or BRAND_WHITE),
                brand_red=str(bc.get("BrandRed") or BRAND_RED),
                brand_red_hover=str(bc.get("BrandRedHover") or BRAND_RED_HOVER),
                brand_red_pressed=str(bc.get("BrandRedPressed") or BRAND_RED_PRESSED),
            )
        except Exception:
            pass
    return BrandConfig()


def render_brand_logo_pixmap(
    size: int = 40,
    _ignored_primary: str | None = None,
    _ignored_secondary: str | None = None,
    *,
    variant: str = "icon",
    width: int | None = None,
    height: int | None = None,
) -> QPixmap:
    """Render logo vector D98 (icon / horizontal / vertical) với màu thương hiệu CỐ ĐỊNH
    (#080808 · #FFFFFF · #FF0033), hoàn toàn độc lập với Theme giao diện."""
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
        svg_bytes = svg_path.read_bytes()
        renderer = QSvgRenderer(QByteArray(svg_bytes))
        if renderer.isValid():
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.render(p, QRectF(0.0, 0.0, float(w), float(h)))
            p.end()
    except Exception:
        pass
    return pm


def get_app_icon() -> QIcon:
    """Trả về QIcon ứng dụng (ưu tiên Demo98.ico đa kích thước 16..256px, nền đen #080808 + D98 trắng đỏ)."""
    brand = get_branding()
    if brand.icon_path.is_file():
        ico = QIcon(str(brand.icon_path))
        if not ico.isNull():
            return ico
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_brand_logo_pixmap(sz, variant="icon"))
    return icon
