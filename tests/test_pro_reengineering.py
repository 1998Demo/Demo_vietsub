from __future__ import annotations

import datetime
import os
import subprocess
from pathlib import Path

from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.license_manager import LICENSE_PLANS, LicenseManager
from core.models import Project
from core.notification_center import NotificationCenter
from core.video_export_service import ExportOptions, VideoExportService
from core.workspace_layout import WORKSPACE_PRESETS, WorkspaceLayoutManager
from ui.dialogs.account_license_dialog import AccountLicenseDialog
from ui.dialogs.export_video_dialog import ExportVideoDialog
from ui.theme import get_theme_manager
from ui.views.home_view import HomeView
from ui.views.video_download_view import VideoDownloadView
from ui.widgets.account_card import AccountCard


def _app() -> QApplication:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    return QApplication.instance() or QApplication([])


def test_1_commercial_licensing_full_lifecycle(tmp_path: Path):
    assert len(LICENSE_PLANS) == 7
    mgr = LicenseManager(tmp_path / "licensing.db")

    # Đăng ký & Đăng nhập
    ok, _, cid = mgr.register_customer("pro@demo98.vn", "Nguyễn Demo98", "secret123")
    assert ok is True and cid.startswith("CUS-")

    # Tạo key gói 30 ngày & kích hoạt
    keys = mgr.generate_license_keys("plan_30d", count=2)
    assert len(keys) == 2 and keys[0].startswith("D98-")

    t0 = datetime.datetime(2026, 12, 24, 0, 0, 0, tzinfo=datetime.timezone.utc)
    ok_a, _ = mgr.activate_license(keys[0], server_now=t0)
    assert ok_a is True

    # Kiểm tra đếm ngược & nhắc gia hạn (7d / 3d / 24h / 1h / expired)
    st_now = mgr.get_current_status(server_now=t0 + datetime.timedelta(hours=1))
    assert st_now.verified is True
    assert "Còn 29 ngày" in st_now.countdown_text
    assert st_now.reminder_level == ""

    st_24h = mgr.get_current_status(server_now=t0 + datetime.timedelta(days=29, hours=12))
    assert st_24h.reminder_level == "24h"

    st_exp = mgr.get_current_status(server_now=t0 + datetime.timedelta(days=31))
    assert st_exp.is_expired is True
    assert st_exp.reminder_level == "expired"

    # Gia hạn +30 ngày & Reset thiết bị & Thu hồi
    ok_r, _ = mgr.renew_license(keys[0], 30)
    assert ok_r is True
    ok_rd, _ = mgr.reset_license_devices(keys[0])
    assert ok_rd is True
    ok_rv, _ = mgr.revoke_license(keys[0])
    assert ok_rv is True

    # Kiểm tra gói Vĩnh viễn
    life_keys = mgr.generate_license_keys("lifetime", count=1)
    ok_l, _ = mgr.activate_license(life_keys[0], server_now=t0)
    assert ok_l is True
    st_life = mgr.get_current_status(server_now=t0 + datetime.timedelta(days=5000))
    assert st_life.is_lifetime is True and st_life.is_expired is False

    mgr.logout()
    assert mgr.get_current_status().signed_in is False


def test_2_workspace_presets_and_pro_themes(tmp_path: Path):
    cfg = ConfigManager(tmp_path)
    wm = WorkspaceLayoutManager(cfg)
    assert set(WORKSPACE_PRESETS.keys()) == {"basic", "editor", "translate", "dubbing"}

    st = wm.apply_preset("translate")
    assert st.preset_id == "translate" and st.sidebar_collapsed is True
    assert wm.load().preset_id == "translate"

    adapted = wm.adapt_for_viewport(wm.apply_preset("dubbing"), width=1100, height=700)
    assert adapted.sidebar_collapsed is True and adapted.timeline_height_pct <= 24

    tm = get_theme_manager()
    tm.set_theme("pro_dark")
    assert tm.tokens().bg_main == "#0D1017" and tm.tokens().accent == "#3478F6"
    tm.set_theme("light")
    assert tm.tokens().bg_main == "#F3F5F9" and tm.tokens().accent == "#2563EB"
    tm.set_theme("dark")


def test_3_real_video_export_and_ffprobe_verification(tmp_path: Path):
    src = tmp_path / "src_demo.mp4"
    out = tmp_path / "out_demo.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-t", "2", "-c:v", "libx264", "-c:a", "aac",
            str(src),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    svc = VideoExportService()
    rep = svc.export_video(ExportOptions(input_video=src, output_path=out, use_gpu=True))
    assert rep.ok is True, f"Export failed: {rep.error}"
    assert rep.exists is True
    assert rep.has_video is True
    assert rep.has_audio is True
    assert rep.width == 640 and rep.height == 360
    assert rep.duration_delta_sec < 0.5


def test_4_pro_ui_views_and_dialogs(tmp_path: Path):
    app = _app()
    hv = HomeView(
        on_new_project=lambda: None,
        on_add_video=lambda: None,
        on_open_downloader=lambda: None,
        on_open_project=lambda _i: None,
        on_open_ai_manager=lambda: None,
        on_open_settings=lambda: None,
    )
    hv.set_projects([Project(id=1, name="Tap_01_Pro", source_format="srt", source_path="D:/Tap01.srt", updated_at="2026-12-24T07:50:00")])
    hv.resize(1366, 768)
    hv.show()
    app.processEvents()
    hv.close()

    vd = VideoDownloadView(download_dir=tmp_path / "dl")
    vd.resize(1366, 768)
    vd.show()
    app.processEvents()
    vd.close()

    mgr = LicenseManager(tmp_path / "lic_ui.db")
    card = AccountCard()
    card.update_snapshot(mgr.get_current_status())
    card.show()
    app.processEvents()
    card.close()

    dlg_acc = AccountLicenseDialog(mgr)
    dlg_acc.show()
    app.processEvents()
    dlg_acc.close()

    dlg_exp = ExportVideoDialog(default_out_dir=tmp_path / "exports")
    dlg_exp.show()
    app.processEvents()
    dlg_exp.close()

    nc = NotificationCenter()
    nc.push(level="info", code="D98-TEST", title="Kiểm thử", message="Hoạt động bình thường")
    assert nc.unread_count() == 1
    nc.mark_all_read()
    assert nc.unread_count() == 0


def test_5_admin_license_full_key_display_search_and_clipboard(tmp_path: Path):
    app = _app()
    mgr = LicenseManager(tmp_path / "admin_lic.db")
    mgr.register_customer("vip@demo98.vn", "Lê Văn VIP", "pass1234")
    k_active = mgr.generate_license_keys("plan_30d", 1)[0]
    k_unused = mgr.generate_license_keys("trial_3d", 1)[0]
    mgr.activate_license(k_active)

    dlg = AccountLicenseDialog(mgr)
    assert dlg.width() >= 1000 and dlg.height() >= 650
    dlg.tabs.setCurrentIndex(2)
    dlg.show()
    app.processEvents()

    assert dlg.tbl_keys.columnCount() == 10
    assert dlg.tbl_keys.rowCount() == 2

    # Xác nhận hiển thị ĐẦY ĐỦ mã key gốc (không dấu "...", không che ký tự)
    displayed_keys = [dlg.tbl_keys.item(r, 1).text() for r in range(dlg.tbl_keys.rowCount())]
    assert k_active in displayed_keys
    assert k_unused in displayed_keys
    assert all("..." not in dk and "•" not in dk for dk in displayed_keys)

    # Xác nhận trạng thái & gói tiếng Việt
    statuses = [dlg.tbl_keys.item(r, 4).text() for r in range(dlg.tbl_keys.rowCount())]
    assert "Đang hoạt động" in statuses
    assert "Chưa sử dụng" in statuses

    # Xác nhận sao chép vào Clipboard khớp chính xác key gốc, không khoảng trắng thừa
    dlg.tbl_keys.selectRow(0)
    expected_key = dlg.tbl_keys.item(0, 1).text()
    dlg._admin_copy_selected_keys()
    assert QApplication.clipboard().text() == expected_key
    assert QApplication.clipboard().text() == expected_key.strip()

    # Xác nhận tìm kiếm theo tên khách hàng
    dlg.edt_admin_search.setText("Lê Văn VIP")
    app.processEvents()
    assert dlg.tbl_keys.rowCount() == 1
    assert dlg.tbl_keys.item(0, 1).text() == k_active

    dlg.close()
    app.processEvents()
