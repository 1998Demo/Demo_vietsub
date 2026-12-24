from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import pytest
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.branding import (
    BRANDING_ASSETS_DIR,
    BRANDING_JSON_PATH,
    ROOT_DIR,
    get_app_icon,
    get_branding,
    render_brand_logo_pixmap,
)
from core.config_manager import ConfigManager
from ui.dialogs.system_tools_dialogs import SupportDialog
from ui.views.home_view import HomeView
from ui.widgets.sidebar_nav import HVSubSidebar
from ui.widgets.splash_screen import Demo98PixelSplashScreen


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_branding_json_and_dm_tool_assets(qapp):
    assert BRANDING_JSON_PATH.is_file()
    raw = json.loads(BRANDING_JSON_PATH.read_text(encoding="utf-8"))
    assert raw["app_name"] == "Demo98 VietSub"
    assert raw["developer"] == "Demo98"
    assert raw["logo"] == "assets/branding/logo_master.png"
    assert raw["icon"] == "assets/branding/app.ico"
    assert raw["executable"] == "Demo98VietSub.exe"

    brand = get_branding()
    assert brand.logo_path.is_file()
    assert brand.icon_path.is_file()

    # 1. Xác nhận bản sao lưu logo cũ còn nguyên để khôi phục
    assert (BRANDING_ASSETS_DIR / "_backup_legacy" / "Demo98.ico").is_file()

    # 2. Kiểm tra đầy đủ 11 file PNG DM Tool (logo_master + 1024..16) giữ Alpha Transparency
    master_img = QImage(str(BRANDING_ASSETS_DIR / "logo_master.png"))
    assert not master_img.isNull()
    assert master_img.width() == master_img.height()
    assert master_img.hasAlphaChannel()
    assert master_img.pixelColor(0, 0).alpha() == 0

    for sz in (1024, 512, 256, 128, 96, 64, 48, 32, 24, 16):
        p = BRANDING_ASSETS_DIR / f"logo_{sz}.png"
        assert p.is_file(), f"Thiếu {p.name}"
        im = QImage(str(p))
        assert im.width() == sz and im.height() == sz
        assert im.hasAlphaChannel()

    # 3. Kiểm tra app.ico chứa đủ 10 độ phân giải chuẩn Windows: 16..256px
    ico_bytes = brand.icon_path.read_bytes()
    _res, _type, count = struct.unpack("<HHH", ico_bytes[:6])
    assert _type == 1 and count == 10
    ico_dims = set()
    for i in range(count):
        w, h = struct.unpack("<BB", ico_bytes[6 + i * 16 : 8 + i * 16])
        ico_dims.add((256 if w == 0 else w, 256 if h == 0 else h))
    expected_ico_sizes = {16, 20, 24, 32, 40, 48, 64, 96, 128, 256}
    for sz in expected_ico_sizes:
        assert (sz, sz) in ico_dims, f"app.ico thiếu size {sz}x{sz}"

    ico = QIcon(str(brand.icon_path))
    assert not ico.isNull()
    assert not get_app_icon().isNull()

    # 4. Kiểm tra render HiDPI 100%, 125%, 150%, 200% không méo tỷ lệ
    for dpr in (1.0, 1.25, 1.5, 2.0):
        pm = render_brand_logo_pixmap(48, dpr=dpr)
        assert not pm.isNull()
        assert pm.width() == pm.height()
        assert pm.devicePixelRatio() == pytest.approx(dpr)


def test_splash_screen_and_main_window_branding(qapp):
    splash = Demo98PixelSplashScreen(app_version="2.4.0", low_power_mode=True)
    splash.set_progress(60, "Đang kiểm tra nhận diện thương hiệu...")
    assert not splash.windowIcon().isNull()
    splash.grab()
    splash.close()

    cfg = ConfigManager()
    sb = HVSubSidebar(config=cfg, app_version="2.4.0")
    assert "Demo98 VietSub" in sb.lbl_brand.text()
    assert "HVSub" not in sb.lbl_brand.text()
    assert sb.lbl_logo.width() in (38, 48)
    assert "Demo98 VietSub" in sb.lbl_logo.toolTip()
    was_collapsed = sb.is_collapsed()
    sb.toggle_collapsed()
    assert sb.lbl_logo.width() == (48 if was_collapsed else 38)
    sb.toggle_collapsed()
    sb.close()

    hv = HomeView(
        on_new_project=lambda: None,
        on_add_video=lambda: None,
        on_open_downloader=lambda: None,
        on_open_project=lambda _pid: None,
        on_open_ai_manager=lambda: None,
        on_open_settings=lambda: None,
    )
    assert not hv.lbl_home_logo.pixmap().isNull()
    hv.close()

    dlg = SupportDialog(config=cfg)
    assert "Demo98 VietSub" in dlg.windowTitle()
    assert not dlg.windowIcon().isNull()
    dlg.close()


def test_launchers_packaging_and_data_preservation():
    bat_new = ROOT_DIR / "Run_Demo98VietSub.bat"
    bat_old = ROOT_DIR / "run_hvsub.bat"
    assert bat_new.is_file() and "Demo98 VietSub" in bat_new.read_text(encoding="utf-8")
    assert bat_old.is_file() and "Run_Demo98VietSub.bat" in bat_old.read_text(encoding="utf-8")

    spec_txt = (ROOT_DIR / "packaging" / "hvsub.spec").read_text(encoding="utf-8")
    iss_txt = (ROOT_DIR / "packaging" / "hvsub.iss").read_text(encoding="utf-8")
    ver_txt = (ROOT_DIR / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert 'name="Demo98VietSub"' in spec_txt and "app.ico" in spec_txt
    assert 'MyAppName "Demo98 VietSub"' in iss_txt and "app.ico" in iss_txt
    assert "Demo98VietSub.exe" in ver_txt and "Demo98 VietSub" in ver_txt

    defaults = json.loads((ROOT_DIR / "config" / "defaults.json").read_text(encoding="utf-8"))
    assert defaults["db_path"] == "data/hvsub.db"
