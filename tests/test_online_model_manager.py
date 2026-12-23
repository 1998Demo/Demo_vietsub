from __future__ import annotations

import hashlib
import http.server
import threading
from pathlib import Path

import pytest

from core.online_model_manager import (
    OnlineModelManager,
    RegistryModelItem,
    ResumableDownloadManager,
    check_github_release_update,
)


def _start_range_http_server(payload: bytes):
    class _RangeHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                start = int(rng.split("=", 1)[1].split("-", 1)[0])
                chunk = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def test_1_registry_7_categories_and_hardware_recommendation():
    mgr = OnlineModelManager(models_root=Path("models"))
    cats = {it.category for it in mgr.items}
    for req_cat in ("stt", "translate", "tts", "audio_sep", "diarization", "ocr", "system"):
        assert req_cat in cats

    # Kiểm tra đề xuất cho máy 8GB VRAM (không hardcode tên GPU)
    st_8gb = mgr.list_statuses(vram_gb=8.0, ram_gb=16.0, profile_mode="balanced")
    ready_ids = {s.item.id for s in st_8gb if s.status_code == "ready"}
    assert "uvr-mdx-inst-hq3" in ready_ids
    assert "uvr-kim-vocal-2" in ready_ids
    assert "htdemucs-onnx" in ready_ids

    # Model gated cần token phải báo token_required
    gated = [s for s in st_8gb if s.item.id == "pyannote-audio-gated"][0]
    assert gated.status_code == "token_required"


def test_2_resumable_download_http206_sha256_and_corrupt_guard(tmp_path: Path):
    payload = b"DEMO98_ONLINE_MODEL_PAYLOAD_" * 4000  # ~112 KB
    good_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _start_range_http_server(payload)
    try:
        dl = ResumableDownloadManager(models_root=tmp_path / "models")
        item = RegistryModelItem(
            id="mini-test-model",
            name="Mini Test Model",
            version="1.0",
            developer="Demo98",
            category="stt",
            kind="model",
            description="Test",
            source="Local HTTP",
            repo_id="local/test",
            revision="main",
            download_url=f"http://127.0.0.1:{port}/mini.bin",
            size_mb=0.2,
            min_ram_gb=1,
            min_vram_gb=0.0,
            device_support="CPU",
            install_rel="stt/mini.bin",
            sha256=good_sha,
        )
        # Giả lập đã tải dở 40KB trước khi mất mạng (.part tồn tại) -> kiểm chứng HTTP 206 Resume!
        part_file = dl.staging_dir / "mini-test-model.part"
        part_file.write_bytes(payload[:40960])

        installed_path = dl.download_and_install(item)
        assert installed_path.is_file()
        assert installed_path.read_bytes() == payload

        # Kiểm chứng từ chối khi sai SHA-256 (không ghi đè bản đang hoạt động!)
        bad_item = RegistryModelItem(**{**item.__dict__, "sha256": "0" * 64})
        with pytest.raises(RuntimeError, match="SHA-256"):
            dl.download_and_install(bad_item)
        # Bản cũ vẫn nguyên vẹn
        assert installed_path.read_bytes() == payload
    finally:
        srv.shutdown()


def test_3_verify_real_onnx_and_detect_corrupted_onnx(tmp_path: Path):
    mgr = OnlineModelManager(models_root=Path("models"))
    hq3 = next(i for i in mgr.items if i.id == "uvr-mdx-inst-hq3")
    ok, msg = mgr.verify_model_integrity(hq3)
    assert ok is True and "ONNX" in msg

    # File ONNX bị hỏng phải bị phát hiện ngay
    mgr_tmp = OnlineModelManager(models_root=tmp_path / "models")
    bad_onnx = tmp_path / "models" / "audio_sep" / "mdxnet-models" / "UVR-MDX-NET-Inst_HQ_3.onnx"
    bad_onnx.parent.mkdir(parents=True, exist_ok=True)
    bad_onnx.write_bytes(b"CORRUPTED_ONNX_HEADER_DATA" * 50)
    ok_bad, msg_bad = mgr_tmp.verify_model_integrity(hq3)
    assert ok_bad is False and "hỏng" in msg_bad.lower()


def test_4_unconfigured_release_server_does_not_block():
    info = check_github_release_update("", "2.4.0")
    assert info.has_update is False
    assert "Hugging Face" in info.message
