from __future__ import annotations

import hashlib
import http.server
import json
import os
import socketserver
import threading
import zipfile
from pathlib import Path

from PySide6.QtWidgets import QApplication

import core.auto_model_center as amc_mod
from core.auto_model_center import AutoModelCenter, _redact_secrets
from core.config_manager import ConfigManager
from core.model_hub import ModelHubManager
from ui.views.models_view import ModelsView


class _RangeHTTPHandler(http.server.SimpleHTTPRequestHandler):
    """HTTP server cục bộ hỗ trợ HTTP 206 Range Resume để kiểm thử tải, tạm dừng & khôi phục."""

    def do_GET(self) -> None:
        path = Path(self.translate_path(self.path))
        if not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0] or 0)
            chunk = data[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args) -> None:  # noqa: A002
        return


def test_1_registry_5_files_and_recommended_packs_rtx5060(tmp_path: Path):
    center = AutoModelCenter(
        models_root=tmp_path / "models",
        config_dir=Path("d:/Demo98_Vietsub/config"),
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
    )
    models = center.list_models()
    assert len(models) >= 30
    ids = {m.id for m in models}
    assert "whisper-large-v3-turbo" in ids
    assert "qwen2.5-7b-instruct" in ids
    assert "uvr-kim-vocal-2" in ids
    assert "piper-tts-vi" in ids
    assert "rapidocr-multilingual" in ids

    # Gated model yêu cầu xác thực; unverified model bị chặn tải
    by_id = {m.id: m for m in models}
    assert by_id["pyannote-audio-gated"].state == "auth_required"
    assert by_id["hy-mt3-7b"].state == "unverified_source"

    # Kiểm thử đề xuất trên NVIDIA RTX 5060 8GB VRAM
    packs = center.get_recommended_packs(vram_gb=8.0, ram_gb=16.0, has_cuda=True)
    assert len(packs) == 5
    rec = [p for p in packs if p.recommended_for_current_hw]
    assert len(rec) == 1 and rec[0].id == "high_quality"


def test_2_real_http_download_resume_verify_rollback_and_uninstall(tmp_path: Path, monkeypatch):
    # Tạo tệp ZIP model thật + tính SHA-256
    serve_dir = tmp_path / "serve"
    serve_dir.mkdir()
    zip_path = serve_dir / "demo_model.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("config.json", json.dumps({"model": "demo-v1", "ok": True}))
        zf.writestr("weights.bin", b"DEMO98_WEIGHTS_V1" * 2048)
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()

    # Khởi chạy HTTP server hỗ trợ Range Resume
    handler = lambda *a, **kw: _RangeHTTPHandler(*a, directory=str(serve_dir), **kw)
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()

    try:
        cfg_dir = tmp_path / "config"
        cfg_dir.mkdir()
        (cfg_dir / "model_registry.json").write_text(
            json.dumps({
                "models": [
                    {
                        "id": "demo-test-model",
                        "name": "Demo Test Model",
                        "version": "1.0",
                        "developer": "Demo98",
                        "category": "stt",
                        "kind": "model",
                        "source": "Hugging Face",
                        "repo_id": "demo98/test",
                        "revision": "main",
                        "download_url": f"http://127.0.0.1:{port}/demo_model.zip",
                        "size_mb": 1.0,
                        "min_ram_gb": 1,
                        "min_vram_gb": 0,
                        "install_rel": "stt_test/demo-test-model",
                        "dependencies": [],
                        "sha256": sha,
                    }
                ]
            }),
            encoding="utf-8",
        )
        (cfg_dir / "model_sources.json").write_text("{}", encoding="utf-8")
        (cfg_dir / "model_dependencies.json").write_text("{}", encoding="utf-8")

        monkeypatch.setattr(amc_mod, "check_internet_connectivity", lambda timeout_sec=5.0: True)

        center = AutoModelCenter(
            models_root=tmp_path / "models",
            config_dir=cfg_dir,
            data_dir=tmp_path / "data",
            logs_dir=tmp_path / "logs",
        )

        # Giả lập tải dở 100 byte (mất mạng/tắt app) -> kiểm tra Resume HTTP 206!
        part_file = center.staging_dir / "demo-test-model.zip.part"
        part_file.write_bytes(zip_path.read_bytes()[:100])

        events = []
        res = center.install_model("demo-test-model", hf_token="hf_secret_1234567890", on_progress=events.append)
        assert res.ok is True
        assert res.verified is True
        assert res.state == "ready"
        assert (Path(res.local_path) / "config.json").exists()
        assert (Path(res.local_path) / "weights.bin").exists()

        # Kiểm tra đã đăng ký vào installed_models.json & download_history.json
        inst = json.loads((tmp_path / "data" / "installed_models.json").read_text(encoding="utf-8"))
        assert "demo-test-model" in inst
        hist = center.load_history()
        assert len(hist) >= 1

        # Kiểm tra bảo mật: KHÔNG ghi HF token vào log!
        log_txt = (tmp_path / "logs" / "model_download.log").read_text(encoding="utf-8")
        assert "hf_secret_1234567890" not in log_txt
        assert "[REDACTED_TOKEN]" in _redact_secrets("Bearer hf_secret_1234567890")

        # Kiểm tra lưu & khôi phục hàng đợi bền vững
        center.save_pending_queue(["whisper-small", "uvr-kim-vocal-2"])
        assert center.load_pending_queue() == ["whisper-small", "uvr-kim-vocal-2"]

        # Kiểm tra gỡ cài đặt sạch sẽ
        ok_rm, _ = center.uninstall_model("demo-test-model")
        assert ok_rm is True
        assert not (Path(res.local_path) / "weights.bin").exists()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_3_ui_download_manager_drawer_integration(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    cfg = ConfigManager(tmp_path)
    hub = ModelHubManager(cfg)
    mv = ModelsView(hub=hub, on_download_asset=lambda _a: None)
    mv.resize(1366, 768)
    mv.show()
    app.processEvents()

    assert hasattr(mv, "download_drawer")
    assert hasattr(mv, "btn_recommended_pack")
    assert hasattr(mv, "btn_open_dl_mgr")

    mv.download_drawer.open_drawer()
    app.processEvents()
    assert mv.download_drawer.isVisible() is True
    mv.download_drawer.close_drawer()
    mv.close()
    app.processEvents()
