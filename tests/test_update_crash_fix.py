from __future__ import annotations

import http.server
import json
import os
import threading
import time
from pathlib import Path

from core.update_service import (
    check_model_catalog_update_safe,
    check_software_update_safe,
    sanitize_log_text,
    validate_uvr_json_structure_safe,
)


def _start_mock_server(status_code: int, body: bytes, content_type: str = "application/json"):
    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def test_1_all_error_scenarios_offline_html_corrupt_json_and_vietnamese_path(tmp_path: Path):
    vn_dir = tmp_path / "Thư mục Tiếng Việt Có Dấu"
    vn_dir.mkdir(parents=True, exist_ok=True)

    # 1. File version.json bị hỏng JSON
    bad_v = vn_dir / "bad_version.json"
    bad_v.write_text("{broken json!!!", encoding="utf-8")
    r_bad = check_software_update_safe(bad_v, timeout_sec=2.0, max_retries=0)
    assert r_bad.ok is False and r_bad.status == "data_error"

    # 2. Mất mạng / cổng không tồn tại
    off_v = vn_dir / "offline_version.json"
    off_v.write_text(json.dumps({"version": "2.4.0", "update_feed_url": "https://127.0.0.1:1/nonexistent"}), encoding="utf-8")
    r_off = check_software_update_safe(off_v, timeout_sec=1.5, max_retries=0)
    assert r_off.ok is False and r_off.status == "network_error"
    assert "Internet" in r_off.user_message

    # 3. Kiểm tra cấu trúc UVR JSON có list rỗng, None, dict lồng nhau, string lạ (không crash .items())
    raw_weird = {
        "vr_download_list": [],
        "mdx_download_list": None,
        "demucs_download_list": {"htdemucs": {"file": "a.onnx"}},
        "mdx23_download_list": "unexpected_string",
        "roformer_download_list": [{"name": "bs"}],
    }
    cnt, warns = validate_uvr_json_structure_safe(raw_weird)
    assert cnt == 2
    assert len(warns) == 1

    # 4. Kiểm tra ẩn API Key / token trong log
    clean = sanitize_log_text("Bearer sk-secret12345 api_key=MY_KEY token:abc999")
    assert "sk-secret12345" not in clean and "MY_KEY" not in clean and "abc999" not in clean

    # 5. Kiểm tra đủ 4 file log được tạo
    for fn in ("update.log", "model_update.log", "error.log", "crash.log"):
        assert (Path("logs") / fn).is_file()


def test_2_check_model_catalog_safe_independent():
    res = check_model_catalog_update_safe(Path("models"), app_version="2.4.0")
    assert res.ok is True
    assert res.ready_models >= 3
    assert res.mdx_records >= 5
    assert res.vr_records >= 10


def test_3_click_check_update_20_times_and_close_midflight_no_crash(tmp_path: Path, monkeypatch):
    """Stress test: nhấn Kiểm tra cập nhật liên tục 20 lần + đóng popup giữa chừng -> 0 crash QThread!"""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from core.update_service import ModelCatalogCheckResult, SoftwareUpdateCheckResult
    from ui.dialogs import update_check_dialog as ucd

    # Mock nhẹ để chạy đủ 20 lượt thật trên QThread nhanh mà vẫn test trọn vòng đời Thread/Signal/Close
    def _fast_sw(_vpath=None):
        time.sleep(0.02)
        return SoftwareUpdateCheckResult(
            ok=True,
            status="up_to_date",
            current_version="2.4.0",
            latest_version="2.4.0",
            user_message="Bạn đang sử dụng phiên bản mới nhất.",
        )

    def _fast_mod(_mroot, app_version="2.4.0"):
        return ModelCatalogCheckResult(ok=True, ready_models=3, user_message="Kho Model AI: 3 sẵn sàng.")

    monkeypatch.setattr(ucd, "check_software_update_safe", _fast_sw)
    monkeypatch.setattr(ucd, "check_model_catalog_update_safe", _fast_mod)

    app = QApplication.instance() or QApplication([])
    dlg = ucd.UpdateCheckDialog(models_root=Path("models"))
    try:
        for i in range(20):
            dlg.show()
            dlg.start_check()
            app.processEvents()
            if i % 3 == 0:
                # Đóng popup ngay khi đang kiểm tra
                dlg.close()
                app.processEvents()
            # Chờ thread thoát sạch
            for _ in range(40):
                app.processEvents()
                if not dlg.is_checking():
                    break
                time.sleep(0.01)

        # Chờ toàn bộ retiring threads thoát sạch hoàn toàn
        for _ in range(60):
            app.processEvents()
            if not ucd.UpdateCheckDialog._retiring_threads:
                break
            time.sleep(0.01)

        assert len(ucd.UpdateCheckDialog._retiring_threads) == 0
    finally:
        dlg.close()
        app.processEvents()
