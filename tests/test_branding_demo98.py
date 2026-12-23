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
    assert raw["short_name"] == "Demo98"
    assert raw["developer"] == "Demo98"
    assert raw["slogan"] == "Dịch phim • Lồng tiếng • AI Review"
    assert raw["logo"] == "assets/branding/Demo98.svg"
    assert raw["icon"] == "assets/branding/Demo98.ico"
    assert raw["executable"] == "Demo98VietSub.exe"

    brand = get_branding()
    assert brand.logo_path.is_file()
    svg_text = brand.logo_path.read_text(encoding="utf-8")
    assert "VietSub" not in svg_text  # Không thêm dòng chữ nhỏ VietSub bên dưới logo

    # Render theo cả 2 Theme Đen Cam và Đen Đỏ
    pm_orange = render_brand_logo_pixmap(64, "#FF7900", "#FFB347")
    pm_red = render_brand_logo_pixmap(64, "#FF1744", "#FF405F")
    assert not pm_orange.isNull() and pm_orange.width() == 64
    assert not pm_red.isNull() and pm_red.width() == 64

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
