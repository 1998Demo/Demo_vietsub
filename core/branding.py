from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap


def _resolve_root_dir() -> Path:
    """Xác định thư mục gốc dự án cho cả chế độ nguồn Python và bản build PyInstaller (.exe)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(str(getattr(sys, "_MEIPASS")))
        if (meipass / "assets" / "branding").is_dir():
            return meipass
    return Path(__file__).resolve().parent.parent


ROOT_DIR = _resolve_root_dir()
BRANDING_JSON_PATH = ROOT_DIR / "branding.json"
BRANDING_ASSETS_DIR = ROOT_DIR / "assets" / "branding"

# Biến màu thương hiệu CỐ ĐỊNH — đồng bộ nhận diện DM Tool / Demo98 VietSub (Đen · Trắng · Đỏ)
BRAND_BACKGROUND = "#080808"
BRAND_WHITE = "#FFFFFF"
BRAND_RED = "#FF0033"
BRAND_RED_HOVER = "#FF264D"
BRAND_RED_PRESSED = "#D9002B"

_PREBUILT_PNG_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 96, 128, 256, 512, 1024)


@dataclass(frozen=True)
class BrandConfig:
    app_name: str = "Demo98 VietSub"
    short_name: str = "D98"
    developer: str = "Demo98"
    slogan: str = "Dịch phim • Lồng tiếng • AI Review"
    logo: str = "assets/branding/logo_master.png"
    logo_horizontal: str = "assets/branding/logo_master.png"
    logo_vertical: str = "assets/branding/logo_master.png"
    icon: str = "assets/branding/app.ico"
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
                logo=str(raw.get("logo") or "assets/branding/logo_master.png"),
                logo_horizontal=str(raw.get("logo_horizontal") or "assets/branding/logo_master.png"),
                logo_vertical=str(raw.get("logo_vertical") or "assets/branding/logo_master.png"),
                icon=str(raw.get("icon") or "assets/branding/app.ico"),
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


def get_brand_logo_png_path(target_px: int = 128) -> Path:
    """Chọn file PNG độ phân giải phù hợp nhất từ bộ assets/branding/logo_*.png (ưu tiên sắc nét HiDPI)."""
    brand = get_branding()
    for sz in _PREBUILT_PNG_SIZES:
        if sz >= target_px:
            cand = BRANDING_ASSETS_DIR / f"logo_{sz}.png"
            if cand.is_file():
                return cand
    if brand.logo_path.is_file():
        return brand.logo_path
    return BRANDING_ASSETS_DIR / "logo_master.png"


def render_brand_logo_pixmap(
    size: int = 48,
    _ignored_primary: str | None = None,
    _ignored_secondary: str | None = None,
    *,
    variant: str = "icon",
    width: int | None = None,
    height: int | None = None,
    dpr: float = 1.0,
) -> QPixmap:
    """
    Trả về QPixmap nguyên bản của logo DM Tool (giữ nguyên tỷ lệ 1:1, giữ Alpha Transparency,
    KHÔNG vẽ lại, KHÔNG biến dạng, hỗ trợ HiDPI 100%/125%/150%/200%).
    """
    del variant  # Giữ tham số tương thích ngược; luôn dùng đúng nguyên bản logo DM Tool 1:1
    logical_side = max(16, int(min(width, height) if (width and height) else (height or width or size)))
    eff_dpr = max(1.0, float(dpr))
    phys_side = max(logical_side, int(round(logical_side * eff_dpr)))

    src_path = get_brand_logo_png_path(phys_side)
    if not src_path.is_file():
        pm = QPixmap(logical_side, logical_side)
        pm.fill(Qt.GlobalColor.transparent)
        return pm

    img = QImage(str(src_path))
    if img.isNull():
        pm = QPixmap(logical_side, logical_side)
        pm.fill(Qt.GlobalColor.transparent)
        return pm

    if img.width() != phys_side or img.height() != phys_side:
        img = img.scaled(
            phys_side,
            phys_side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    pm = QPixmap.fromImage(img)
    if eff_dpr > 1.0:
        pm.setDevicePixelRatio(eff_dpr)
    return pm


def get_app_icon() -> QIcon:
    """Trả về QIcon ứng dụng từ bộ nhận diện chính thức assets/branding/app.ico (đa độ phân giải 16..256px)."""
    brand = get_branding()
    icon = QIcon()
    if brand.icon_path.is_file():
        ico = QIcon(str(brand.icon_path))
        if not ico.isNull():
            return ico
    for sz in (16, 24, 32, 48, 64, 96, 128, 256):
        p = BRANDING_ASSETS_DIR / f"logo_{sz}.png"
        if p.is_file():
            icon.addFile(str(p))
    if icon.isNull():
        icon.addPixmap(render_brand_logo_pixmap(128))
    return icon
