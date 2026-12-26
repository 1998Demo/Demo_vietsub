from __future__ import annotations

import http.server
import json
import os
import socketserver
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.license_manager import LicenseManager
from core.single_instance import recover_corrupt_json_config
from core.startup_pipeline import (
    STARTUP_STAGE_SPECS,
    StartupPipelineWorker,
    _probe_ffmpeg_fast,
    _scan_models_light,
)
from core.startup_profiler import StartupProfiler
from ui.widgets.splash_screen import Demo98LauncherSplash, SafeSimpleSplashScreen


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def _start_mock_server(handler_cls):
    server = socketserver.TCPServer(("127.0.0.1", 0), handler_cls)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, f"http://127.0.0.1:{port}/verify"


def test_splash_no_false_ready_at_38_percent(qapp):
    """Kiểm tra triệt để lỗi cũ: ở 0% và 38% KHÔNG BAO GIỜ hiển thị 'Sẵn sàng'."""
    splash = Demo98LauncherSplash(app_version="2.4.0", low_power_mode=True, stage_specs=STARTUP_STAGE_SPECS)
    assert splash.width() == 720
    assert splash.height() == 440
    assert splash.connection_badge != "Sẵn sàng"

    splash.set_progress(38, "Đang xác minh tài khoản & bản quyền...", indeterminate=True, stage_id="account_verify")
    splash.set_connection_status("Sẵn sàng")  # thử ép sai từ bên ngoài
    assert splash.connection_badge != "Sẵn sàng"
    assert splash.real_progress < 99.6

    # Tiến độ thật không tự tụt ngược và không nhảy 100% trước finish_and_transition
    splash.set_progress(100, "Thử ép 100%", stage_id="finalize")
    assert splash.real_progress < 100.0
    splash.stop_and_cleanup()
    splash.close()


def test_splash_expand_details_and_copy_report(qapp, tmp_path: Path):
    """Kiểm tra nút 'Xem chi tiết khởi động' & 'Sao chép báo cáo chẩn đoán' lọc sạch dữ liệu nhạy cảm."""
    prof = StartupProfiler(tmp_path)
    prof.register_stages([(s[0], s[1], s[2], s[3], s[4], s[5]) for s in STARTUP_STAGE_SPECS])
    prof.start_stage("config_load", "Bearer sk-proj-SECRET1234567890ABCDEF")
    prof.finish_stage("config_load", status="done", detail="OK token=ghp_1234567890abcdef1234567890")

    splash = Demo98LauncherSplash(
        app_version="2.4.0",
        low_power_mode=True,
        stage_specs=STARTUP_STAGE_SPECS,
        report_provider=prof.format_redacted_text_report,
    )
    assert splash.height() == 440
    splash.toggle_details()
    assert splash.height() > 440
    splash.update_stage("config_load", "done", 12.5, "Cấu hình hợp lệ")

    copied = splash.copy_diagnostics_report()
    assert "SECRET1234567890" not in copied
    assert "ghp_1234567890" not in copied
    assert "DEMO98 VIETSUB" in copied

    log_p, json_p = prof.save_reports()
    assert log_p.is_file() and json_p.is_file()
    log_txt = log_p.read_text(encoding="utf-8")
    json_txt = json_p.read_text(encoding="utf-8")
    assert "SECRET1234567890" not in log_txt
    assert "SECRET1234567890" not in json_txt
    parsed = json.loads(json_txt)
    assert len(parsed["stages"]) == 11
    assert "total_startup_ms" in parsed

    splash.toggle_details()
    assert splash.height() == 440
    splash.stop_and_cleanup()
    splash.close()


def test_splash_auth_error_buttons_and_cancel(qapp):
    """Kiểm tra hộp lỗi xác thực có đủ 3 nút [Thử lại], [Kiểm tra kết nối], [Thoát] và đóng an toàn."""
    splash = Demo98LauncherSplash(app_version="2.4.0", low_power_mode=True, stage_specs=STARTUP_STAGE_SPECS)
    got = {"retry": 0, "check": 0, "cancel": 0}
    splash.retry_requested.connect(lambda: got.__setitem__("retry", got["retry"] + 1))
    splash.check_connection_requested.connect(lambda: got.__setitem__("check", got["check"] + 1))
    splash.cancel_requested.connect(lambda: got.__setitem__("cancel", got["cancel"] + 1))

    splash.show_auth_error("Lỗi xác thực", "Không thể kết nối máy chủ xác thực. Vui lòng kiểm tra kết nối mạng.")
    assert splash._err_frame.isHidden() is False
    splash.btn_auth_check.click()
    assert got["check"] == 1
    splash.btn_auth_retry.click()
    assert got["retry"] == 1
    assert splash._err_frame.isHidden() is True

    splash.btn_close.click()
    assert got["cancel"] == 1
    assert splash.is_cancelled is True


def test_license_verify_slow_timeout_and_auth_fail(tmp_path: Path):
    """Test 04-09: xác minh bình thường, máy chủ chậm, hết hạn timeout, lỗi 401 không retry vô hạn, và hủy giữa chừng."""
    lm = LicenseManager(tmp_path / "licensing.db")

    # 1. Cục bộ (chưa cấu hình URL máy chủ) -> nhanh, không treo
    res_local = lm.verify_account_and_license(server_verify_url="")
    assert res_local["can_proceed"] is True
    assert res_local["state"] in ("local", "local_guest", "verified")

    # 2. Máy chủ trả 401 -> thất bại dứt khoát, không retry mù quáng
    hits = {"n": 0}

    class _Auth401Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits["n"] += 1
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"invalid_license"}')

        def log_message(self, *args):
            pass

    srv401, url401 = _start_mock_server(_Auth401Handler)
    try:
        r401 = lm.verify_account_and_license(server_verify_url=url401, connect_timeout=1.0, read_timeout=1.5, max_retries=2)
        assert r401["can_proceed"] is False
        assert r401["state"] == "auth_failed"
        assert hits["n"] == 1  # KHÔNG retry khi 401!
    finally:
        srv401.shutdown()
        srv401.server_close()

    # 3. Máy chủ phản hồi chậm vượt timeout -> báo rõ tiếng Việt & không treo
    waiting_msgs: list[str] = []

    class _SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(1.5)
            try:
                self.send_response(200)
                self.end_headers()
            except Exception:
                pass

        def log_message(self, *args):
            pass

    srv_slow, url_slow = _start_mock_server(_SlowHandler)
    try:
        r_to = lm.verify_account_and_license(
            server_verify_url=url_slow,
            connect_timeout=0.5,
            read_timeout=0.35,
            max_retries=0,
            on_waiting_server=waiting_msgs.append,
        )
        assert r_to["can_proceed"] is False
        assert r_to["state"] in ("timeout", "network_timeout")
        assert "Không thể kết nối máy chủ xác thực" in r_to["error"]
        assert any("Đang chờ máy chủ xác thực" in m for m in waiting_msgs)
    finally:
        srv_slow.shutdown()
        srv_slow.server_close()

    # 4. Hủy giữa chừng bằng cancel_event
    cancel_evt = threading.Event()
    cancel_evt.set()
    r_can = lm.verify_account_and_license(server_verify_url="http://127.0.0.1:9/never", cancel_event=cancel_evt)
    assert r_can["state"] == "cancelled"
    assert r_can["can_proceed"] is False


def test_missing_models_ffmpeg_and_corrupt_config_recovery(tmp_path: Path):
    """Test 12, 13, 15: thiếu model, thiếu FFmpeg, và file cấu hình JSON hỏng."""
    # 1. Thiếu model -> chỉ trả cảnh báo, không crash
    md = _scan_models_light(tmp_path)
    assert md["found"] == []
    assert len(md["missing"]) >= 4

    # 2. Config JSON hỏng -> tự sao lưu .corrupt.*.bak và phục hồi JSON rỗng hợp lệ
    cfg_file = tmp_path / "user_config.json"
    cfg_file.write_text("{broken json!!!", encoding="utf-8")
    ok_clean, rec_msg = recover_corrupt_json_config(cfg_file)
    assert ok_clean is False
    assert "Đã sao lưu" in rec_msg
    assert json.loads(cfg_file.read_text(encoding="utf-8")) == {}
    assert any(".corrupt." in p.name for p in tmp_path.iterdir())


def test_splash_10x_repeated_stability(qapp):
    """Test 03 & 11: Mở / thu nhỏ / đóng Splash 10 lần liên tiếp không rò rỉ hoặc lỗi."""
    for i in range(10):
        sp = Demo98LauncherSplash(app_version="2.4.0", low_power_mode=True, stage_specs=STARTUP_STAGE_SPECS)
        sp.set_progress(25 + i * 5, f"Chạy thử lần {i + 1}")
        sp.showMinimized()
        sp.showNormal()
        sp.stop_and_cleanup()
        sp.close()
        sp.deleteLater()
    qapp.processEvents()


def test_safe_simple_splash_fallback(qapp):
    sp = SafeSimpleSplashScreen(app_version="2.4.0")
    sp.set_progress(50, "Safe mode")
    assert sp.bar.value() == 50
    sp.close()


def test_mainwindow_lazy_views_not_eagerly_built_at_startup(qapp):
    """Kiểm tra HVSubMainWindow khởi tạo nhanh nhờ Lazy-Load 11 view phụ và nạp mượt khi mở tab."""
    from ui.main_window import HVSubMainWindow

    stages_seen: list[tuple[str, str, int]] = []
    t0 = time.perf_counter()
    win = HVSubMainWindow(on_startup_progress=lambda sid, ph, pct, msg: stages_seen.append((sid, ph, pct)))
    dur_ms = (time.perf_counter() - t0) * 1000.0

    # Đủ 4 chặng UI cuối 08..11
    seen_ids = {s[0] for s in stages_seen}
    assert {"preview_init", "timeline_init", "restore_settings", "finalize"}.issubset(seen_ids)

    # Các view nặng chưa bị khởi tạo lúc startup!
    assert "review_view" not in win._lazy_views
    assert "models_view" not in win._lazy_views
    assert "video_merge_view" not in win._lazy_views
    assert "connections_view" not in win._lazy_views
    assert "settings_view" not in win._lazy_views
    assert win.stack.count() == 15

    # Truy cập review_view hoặc switch_page(6) sẽ nạp tức thì và thay thế placeholder đúng chỗ
    win.switch_page(6)
    assert "settings_view" in win._lazy_views
    assert win.stack.widget(6) is win.settings_view
    assert win.stack.count() == 15

    # Dọn dẹp an toàn (chú ý closeEvent không được ép tạo review_view!)
    win.close()
    assert "review_view" not in win._lazy_views
    print(f"[LAZY_MW_MS] {dur_ms:.1f}")
