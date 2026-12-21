from __future__ import annotations

import io
import zipfile
from pathlib import Path

import httpx
import pytest

from core.config_manager import ConfigManager
from core.model_hub import ModelHubManager
from core.task_queue import TaskCancelledError, TaskControl


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_model_hub_loads_all_19_catalog_assets(tmp_path: Path) -> None:
    cfg = ConfigManager(root_dir=Path(__file__).resolve().parent.parent)
    hub = ModelHubManager(cfg, models_root=tmp_path / "models")
    assets = hub.list_assets()
    assert len(assets) == 19
    ids = {a.id for a in assets}
    assert "whisper-large-v3-turbo" in ids
    assert "funasr-paraformer-zh" in ids
    assert "rapidocr-multilingual" in ids
    assert "ai-mask-lama" in ids
    assert "htdemucs-onnx" in ids
    assert "campp-speaker-onnx" in ids
    assert "hy-mt3-7b" in ids


def test_model_hub_download_extract_and_remove(tmp_path: Path) -> None:
    payload = _make_zip_bytes({"model.onnx": b"ONNX-FAKE-DATA", "config.json": b"{}"})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload, headers={"content-length": str(len(payload))})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = ConfigManager(root_dir=Path(__file__).resolve().parent.parent)
    hub = ModelHubManager(cfg, models_root=tmp_path / "models", http_client=client)

    asset = hub.get_asset("silero-vad-onnx")
    assert not hub.is_installed(asset)

    out_dir = hub.download_and_extract(asset)
    assert hub.is_installed(asset)
    assert (out_dir / "model.onnx").read_bytes() == b"ONNX-FAKE-DATA"

    hub.remove_asset(asset)
    assert not hub.is_installed(asset)


def test_model_hub_blocks_zip_slip_and_respects_cancel(tmp_path: Path) -> None:
    bad_zip = _make_zip_bytes({"../../evil.txt": b"hack"})

    def handler_bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bad_zip)

    cfg = ConfigManager(root_dir=Path(__file__).resolve().parent.parent)
    hub = ModelHubManager(cfg, models_root=tmp_path / "models", http_client=httpx.Client(transport=httpx.MockTransport(handler_bad)))
    asset = hub.get_asset("silero-vad-onnx")
    with pytest.raises(ValueError):
        hub.download_and_extract(asset)

    # Kiểm tra hủy tác vụ tải
    ctrl = TaskControl()
    ctrl.cancel()
    with pytest.raises(TaskCancelledError):
        hub.download_and_extract(asset, control=ctrl)
