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
    short_name: str = "Demo98"
    developer: str = "Demo98"
    slogan: str = "Dịch phim • Lồng tiếng • AI Review"
    logo: str = "assets/branding/Demo98.svg"
    icon: str = "assets/branding/Demo98.ico"
    executable: str = "Demo98VietSub.exe"

    @property
    def logo_path(self) -> Path:
        return ROOT_DIR / self.logo

    @property
    def icon_path(self) -> Path:
        return ROOT_DIR / self.icon


@lru_cache(maxsize=1)
def get_branding() -> BrandConfig:
    """Nạp cấu hình thương hiệu tập trung từ branding.json ở thư mục gốc dự án."""
    if BRANDING_JSON_PATH.is_file():
        try:
            raw: dict[str, Any] = json.loads(BRANDING_JSON_PATH.read_text(encoding="utf-8"))
            return BrandConfig(
                app_name=str(raw.get("app_name") or "Demo98 VietSub"),
                short_name=str(raw.get("short_name") or "Demo98"),
                developer=str(raw.get("developer") or "Demo98"),
                slogan=str(raw.get("slogan") or "Dịch phim • Lồng tiếng • AI Review"),
                logo=str(raw.get("logo") or "assets/branding/Demo98.svg"),
                icon=str(raw.get("icon") or "assets/branding/Demo98.ico"),
                executable=str(raw.get("executable") or "Demo98VietSub.exe"),
            )
        except Exception:
            pass
    return BrandConfig()


def render_brand_logo_pixmap(
    size: int = 40,
    primary_color: str = "#FF7900",
    secondary_color: str = "#FFB347",
) -> QPixmap:
    """Render logo vector Demo98.svg nền trong suốt, tự đổi màu theo Theme Đen Cam / Đen Đỏ."""
    brand = get_branding()
    svg_path = brand.logo_path
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    if not svg_path.is_file():
        return pm
    try:
        svg_text = svg_path.read_text(encoding="utf-8")
        svg_text = svg_text.replace("#FF7900", primary_color).replace("#FFB347", secondary_color)
        renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
        if renderer.isValid():
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.render(p, QRectF(0.0, 0.0, float(size), float(size)))
            p.end()
    except Exception:
        pass
    return pm


def get_app_icon(primary_color: str | None = None, secondary_color: str | None = None) -> QIcon:
    """Trả về QIcon ứng dụng (ưu tiên Demo98.ico đa kích thước 16..256px, fallback SVG theo theme)."""
    brand = get_branding()
    if primary_color is None and brand.icon_path.is_file():
        ico = QIcon(str(brand.icon_path))
        if not ico.isNull():
            return ico
    icon = QIcon()
    p_col = primary_color or "#FF7900"
    s_col = secondary_color or "#FFB347"
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_brand_logo_pixmap(sz, p_col, s_col))
    return icon
