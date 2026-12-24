from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
from PySide6.QtWidgets import QApplication

from core.ai_auto_connect import (
    AUTO_RECONNECT_DELAYS_SEC,
    AIAutoConnectEngine,
    AutoReconnectRunner,
    auto_select_models_for_tasks,
)
from core.config_manager import ConfigManager
from core.google_ai_manager import GeminiModelCapability, GeminiPermissionError, parse_google_http_error
from ui.widgets.google_ai_settings_panel import GoogleAISettingsPanel


class _MemSecrets:
    def __init__(self) -> None:
        self._d: dict[tuple[str, str], str] = {}

    def set_secret(self, p: str, v: str, field: str = "api_key") -> None:
        self._d[(p, field)] = v

    def get_secret(self, p: str, field: str = "api_key") -> str | None:
        return self._d.get((p, field))

    def delete_secret(self, p: str, field: str = "api_key") -> None:
        self._d.pop((p, field), None)


def test_1_independent_checks_local_audio_tts_stay_green_when_gemini_403(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    def _403_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={
            "error": {"code": 403, "status": "PERMISSION_DENIED", "message": "API key not valid", "details": [{"reason": "API_KEY_INVALID"}]}
        })

    cfg = ConfigManager(tmp_path)
    sec = _MemSecrets()
    sec.set_secret("gemini", "AIzaSyInvalidTestKey1234567890", field="api_key")

    eng = AIAutoConnectEngine(
        cfg,
        sec,  # type: ignore[arg-type]
        models_root=Path("d:/Demo98_Vietsub/models"),
        http_client=httpx.Client(transport=httpx.MockTransport(_403_handler)),
    )
    rep = eng.check_all_capabilities(use_reconnect=False)

    # Nhóm phụ thuộc Gemini (Tạo nội dung & Review) báo ĐỎ (denied) chính xác nguyên nhân API_KEY_INVALID
    assert rep.capabilities["content"].state == "denied"
    assert rep.capabilities["content"].error_code == "API_KEY_INVALID"
    assert rep.capabilities["content"].color_hex == "#FF003C"

    # Nhóm xử lý âm thanh cục bộ & TTS cục bộ PHẢI XANH LÁ (KHÔNG bị nhuộm đỏ theo Gemini!)
    assert rep.capabilities["audio"].state == "connected"
    assert rep.capabilities["audio"].color_hex == "#25D695"
    assert rep.capabilities["tts"].state == "connected"
    assert rep.capabilities["tts"].color_hex == "#25D695"


def test_2_auto_select_models_primary_fallback_fast_and_all_5_green(tmp_path: Path):
    def _ok_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "models": [
                {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.0-flash-lite", "displayName": "Gemini 2.0 Flash Lite", "supportedGenerationMethods": ["generateContent"]},
            ]
        })

    cfg = ConfigManager(tmp_path)
    sec = _MemSecrets()
    sec.set_secret("gemini", "AIzaSyValidTestKey1234567890123", field="api_key")
    eng = AIAutoConnectEngine(
        cfg,
        sec,  # type: ignore[arg-type]
        models_root=Path("d:/Demo98_Vietsub/models"),
        http_client=httpx.Client(transport=httpx.MockTransport(_ok_handler)),
    )
    rep = eng.check_all_capabilities(use_reconnect=False)

    for cid in ("translate", "content", "audio", "video", "tts"):
        assert rep.capabilities[cid].state == "connected", f"{cid} không connected: {rep.capabilities[cid]}"

    # Kiểm tra chọn Primary / Fallback / Fast tự động
    assert rep.selections["content"].primary == "gemini-2.5-pro"
    assert rep.selections["translate"].fast == "gemini-2.0-flash-lite"


def test_3_auto_reconnect_backoff_schedule_and_never_retries_403():
    assert AUTO_RECONNECT_DELAYS_SEC == (2, 5, 10, 30, 60)
    slept: list[float] = []
    runner = AutoReconnectRunner(delays=(2, 5, 10, 30, 60), sleep_fn=slept.append)

    calls = {"n": 0}

    def _flaky():
        calls["n"] += 1
        if calls["n"] < 4:
            raise httpx.ConnectError("Network down")
        return "CONNECTED"

    assert runner.execute(_flaky, enabled=True) == "CONNECTED"
    assert slept == [2.0, 5.0, 10.0]

    # Tuyệt đối KHÔNG retry HTTP 403!
    slept.clear()
    with pytest.raises(GeminiPermissionError):
        runner.execute(lambda: (_ for _ in ()).throw(GeminiPermissionError(parse_google_http_error(403, "{}"))), enabled=True)
    assert slept == []


def test_4_redesigned_google_ai_settings_panel_ui(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    cfg = ConfigManager(tmp_path)
    sec = _MemSecrets()
    panel = GoogleAISettingsPanel(cfg, secrets=sec, models_root=Path("d:/Demo98_Vietsub/models"))  # type: ignore[arg-type]
    panel.resize(980, 680)
    panel.show()
    app.processEvents()

    assert len(panel._cap_rows) == 5
    assert panel.sw_auto_connect.isChecked() is True
    assert panel.sw_auto_model.isChecked() is True
    assert panel.sw_auto_reconnect.isChecked() is True

    # Chạy đồng bộ trực tiếp không cần mạng để xác minh trạng thái phân tầng (không còn 5 dòng đỏ giống nhau!)
    rep = panel.auto_engine.check_all_capabilities(use_reconnect=False)
    for st in rep.capabilities.values():
        panel._apply_capability_status(st)
    app.processEvents()
    assert "Sẵn sàng" in panel._cap_rows["audio"]["status_lbl"].text()
    assert "Sẵn sàng" in panel._cap_rows["tts"]["status_lbl"].text()

    panel.close()
    app.processEvents()
