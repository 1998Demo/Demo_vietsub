from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.branding import BRANDING_JSON_PATH, ROOT_DIR, get_app_icon, get_branding, render_brand_logo_pixmap
from ui.main_window import HVSubMainWindow
from ui.widgets.splash_screen import Demo98PixelSplashScreen


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_branding_json_and_assets(qapp):
    assert BRANDING_JSON_PATH.is_file()
    raw = json.loads(BRANDING_JSON_PATH.read_text(encoding="utf-8"))
    assert raw["app_name"] == "Demo98 VietSub"
    assert raw["short_name"] == "D98"
    assert raw["developer"] == "Demo98"
    assert raw["slogan"] == "Dịch phim • Lồng tiếng • AI Review"
    assert raw["logo"] == "assets/branding/Demo98.svg"
    assert raw["logo_horizontal"] == "assets/branding/Demo98_horizontal.svg"
    assert raw["logo_vertical"] == "assets/branding/Demo98_vertical.svg"
    assert raw["icon"] == "assets/branding/Demo98.ico"
    assert raw["executable"] == "Demo98VietSub.exe"
    bc = raw["brand_colors"]
    assert bc["BrandBackground"] == "#080808"
    assert bc["BrandWhite"] == "#FFFFFF"
    assert bc["BrandRed"] == "#FF0033"
    assert bc["BrandRedHover"] == "#FF264D"
    assert bc["BrandRedPressed"] == "#D9002B"

    brand = get_branding()
    assert brand.logo_path.is_file()
    assert brand.logo_horizontal_path.is_file()
    assert brand.logo_vertical_path.is_file()

    # Xác nhận logo chỉ dùng bảng màu cố định Đen (#080808) · Trắng (#FFFFFF) · Đỏ (#FF0033), không chứa cyan/xanh
    for svg_p in (brand.logo_path, brand.logo_horizontal_path, brand.logo_vertical_path):
        txt = svg_p.read_text(encoding="utf-8")
        assert "#080808" in txt and "#FFFFFF" in txt and "#FF0033" in txt
        assert "#00D9FF" not in txt and "cyan" not in txt.lower()

    # Render đủ 3 phiên bản SVG (icon, horizontal, vertical) — cố định màu dù truyền màu theme khác
    pm_icon = render_brand_logo_pixmap(64, variant="icon")
    pm_horiz = render_brand_logo_pixmap(100, variant="horizontal")
    pm_vert = render_brand_logo_pixmap(128, variant="vertical")
    assert not pm_icon.isNull() and pm_icon.width() == 64
    assert not pm_horiz.isNull() and pm_horiz.width() > pm_horiz.height()
    assert not pm_vert.isNull() and pm_vert.width() == 128

    # Kiểm tra đủ 8 file PNG nền trong suốt (16..512px)
    png_dir = ROOT_DIR / "assets" / "branding" / "png"
    for sz in (16, 24, 32, 48, 64, 128, 256, 512):
        assert (png_dir / f"Demo98_{sz}.png").is_file()

    # Icon ICO đa kích thước đủ 7 size: 16, 24, 32, 48, 64, 128, 256
    assert brand.icon_path.is_file()
    ico = QIcon(str(brand.icon_path))
    assert not ico.isNull()
    sizes = {(s.width(), s.height()) for s in ico.availableSizes()}
    for sz in (16, 24, 32, 48, 64, 128, 256):
        assert (sz, sz) in sizes

    assert not get_app_icon().isNull()


def test_splash_screen_and_main_window_branding(qapp):
    splash = Demo98PixelSplashScreen(app_version="2.4.0")
    splash.set_progress(60, "Đang kiểm tra...")
    splash.grab()  # Trigger paintEvent
    splash.close()

    win = HVSubMainWindow()
    assert win.windowTitle().startswith("Demo98 VietSub")
    assert "HVSub" not in win.windowTitle()
    assert "Hikari" not in win.windowTitle()
    assert not win.windowIcon().isNull()
    assert "Demo98 VietSub" in win._sidebar.lbl_brand.text()
    assert "HVSub" not in win._sidebar.lbl_brand.text()
    win.close()


def test_launchers_packaging_and_data_preservation():
    bat_new = ROOT_DIR / "Run_Demo98VietSub.bat"
    bat_old = ROOT_DIR / "run_hvsub.bat"
    assert bat_new.is_file() and "Demo98 VietSub" in bat_new.read_text(encoding="utf-8")
    assert bat_old.is_file() and "Run_Demo98VietSub.bat" in bat_old.read_text(encoding="utf-8")

    spec_txt = (ROOT_DIR / "packaging" / "hvsub.spec").read_text(encoding="utf-8")
    iss_txt = (ROOT_DIR / "packaging" / "hvsub.iss").read_text(encoding="utf-8")
    ver_txt = (ROOT_DIR / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert 'name="Demo98VietSub"' in spec_txt and "Demo98.ico" in spec_txt
    assert 'MyAppName "Demo98 VietSub"' in iss_txt and 'MyAppExeName "Demo98VietSub.exe"' in iss_txt
    assert "Demo98VietSub.exe" in ver_txt and "Demo98 VietSub" in ver_txt

    # Bảo toàn dữ liệu cũ & đường dẫn DB
    defaults = json.loads((ROOT_DIR / "config" / "defaults.json").read_text(encoding="utf-8"))
    assert defaults["db_path"] == "data/hvsub.db"
