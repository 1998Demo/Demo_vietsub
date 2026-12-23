from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.google_ai_manager import (
    GeminiPermissionError,
    GoogleAIManager,
    build_google_oauth_authorize_url,
    build_pkce_pair,
    mask_api_key,
    parse_google_http_error,
    redact_google_secrets,
)
from core.models import ProviderSpec
from providers.translate.gemini import GeminiTranslateProvider
from ui.widgets.google_ai_settings_panel import GoogleAISettingsPanel


class _MemSecretStore:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def set_secret(self, provider_id: str, value: str, field: str = "api_key") -> None:
        self._data[(provider_id, field)] = value

    def get_secret(self, provider_id: str, field: str = "api_key") -> str | None:
        return self._data.get((provider_id, field))

    def delete_secret(self, provider_id: str, field: str = "api_key") -> None:
        self._data.pop((provider_id, field), None)


def test_1_http_403_deep_parser_all_8_reasons_and_redaction():
    cases = [
        ("API_KEY_INVALID", "API key not valid", "không hợp lệ"),
        ("API_KEY_SERVICE_BLOCKED", "Requests to this API are blocked", "giới hạn dịch vụ"),
        ("SERVICE_DISABLED", "Generative Language API has not been used in project", "chưa được kích hoạt"),
        ("FREE_TIER_VERIFICATION_REQUIRED", "Verification required", "xác minh"),
        ("BILLING_DISABLED", "Billing must be enabled", "thanh toán"),
        ("ACCESS_TOKEN_SCOPE_INSUFFICIENT", "Insufficient authentication scopes", "phạm vi quyền"),
        ("PROJECT_RESTRICTED", "User location is not supported", "hạn chế"),
        ("PERMISSION_DENIED", "Permission denied on resource", "Từ chối quyền"),
    ]
    for reason, msg, expected_vi in cases:
        body = json.dumps({
            "error": {
                "code": 403,
                "status": "PERMISSION_DENIED",
                "message": msg,
                "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": "googleapis.com"}],
            }
        })
        diag = parse_google_http_error(403, body)
        assert diag.http_status == 403
        assert diag.retryable is False
        assert expected_vi.lower() in (diag.vi_title + " " + diag.vi_explanation).lower()

    # Đảm bảo ẩn sạch API key và OAuth token khỏi log
    secret_str = "Authorization: Bearer ya29.a0AfH6SMabc123456789 key=AIzaSyDummySecretKey1234567890"
    redacted = redact_google_secrets(secret_str)
    assert "AIzaSyDummy" not in redacted
    assert "ya29.a0AfH6" not in redacted
    assert mask_api_key("AIzaSyDummySecretKey1234567890").startswith("AIzaSy")
    assert "DummySecret" not in mask_api_key("AIzaSyDummySecretKey1234567890")


def test_2_oauth_pkce_pair_and_authorize_url():
    verifier, challenge = build_pkce_pair()
    assert len(verifier) >= 43
    assert len(challenge) >= 43
    assert verifier != challenge

    url = build_google_oauth_authorize_url(
        client_id="12345.apps.googleusercontent.com",
        redirect_uri="http://127.0.0.1:54321/callback",
        code_challenge=challenge,
        state="csrf_state_token",
    )
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "code_challenge_method=S256" in url
    assert "response_type=code" in url
    assert "state=csrf_state_token" in url


def test_3_api_key_manager_priority_conflict_and_no_plaintext_in_config(tmp_path: Path, monkeypatch):
    cfg = ConfigManager(tmp_path)
    sec = _MemSecretStore()
    mgr = GoogleAIManager(cfg, sec, project_root=tmp_path)

    # Thêm hồ sơ API Key -> KHÔNG lưu plaintext trong config.json!
    raw_key = "AIzaSyTestProfileKey1234567890ABCDEF"
    prof = mgr.add_or_update_api_key("Cá nhân", raw_key, project_id="demo98-proj", set_default=True)
    assert prof.is_default is True

    cfg_text = json.dumps(cfg.get("gemini_api_profiles", []))
    assert raw_key not in cfg_text

    # Đặt biến môi trường khác -> kiểm tra thứ tự ưu tiên (Profile > Env) & phát hiện xung đột!
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyOtherEnvKey9999999999999999999")
    res = mgr.resolve_active_api_key()
    assert res.active_key == raw_key
    assert res.source_name == "profile"
    assert len(res.conflicts) >= 1


def test_4_paginated_model_discovery_and_12_step_diagnostic(tmp_path: Path):
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.url.path.endswith("/models"):
            if request.url.params.get("pageToken") == "p2":
                return httpx.Response(200, json={
                    "models": [
                        {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]}
                    ]
                })
            return httpx.Response(200, json={
                "models": [
                    {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]}
                ],
                "nextPageToken": "p2",
            })
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    cfg = ConfigManager(tmp_path)
    sec = _MemSecretStore()
    mgr = GoogleAIManager(cfg, sec, project_root=tmp_path, http_client=client)
    mgr.add_or_update_api_key("Test", "AIzaSyValidMockKey1234567890123456", set_default=True)

    # Kiểm tra 12-Step Auto Diagnostic + phân trang 2 trang model
    steps, models = mgr.run_auto_diagnostic()
    assert len(steps) == 12
    assert all(s.status in ("ok", "warn", "skipped") for s in steps)
    assert {m.id for m in models} == {"gemini-2.5-flash", "gemini-2.5-pro"}


def test_5_gemini_provider_raises_non_retryable_403_error(tmp_path: Path):
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={
            "error": {
                "code": 403,
                "status": "PERMISSION_DENIED",
                "message": "Generative Language API has not been used in project 12345 before or it is disabled.",
                "details": [{"reason": "SERVICE_DISABLED", "domain": "googleapis.com"}],
            }
        })

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    cfg = ConfigManager(tmp_path)
    sec = _MemSecretStore()
    sec.set_secret("gemini", "AIzaSyBlockedKey123456789012345678", field="api_key")
    spec = ProviderSpec(id="gemini", name="Gemini", kind="translate", adapter="gemini", auth_type="api_key", implemented=True, stage=1)
    prov = GeminiTranslateProvider(spec=spec, secrets=sec, config=cfg, http_client=client)

    chk = prov.check_connection()
    assert chk.ok is False
    assert "SERVICE_DISABLED" in chk.message

    with pytest.raises(GeminiPermissionError) as exc_info:
        prov.list_models()
    assert exc_info.value.retryable is False
    assert exc_info.value.diagnosis.reason == "SERVICE_DISABLED"


def test_6_google_ai_settings_panel_ui(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    cfg = ConfigManager(tmp_path)
    sec = _MemSecretStore()
    panel = GoogleAISettingsPanel(cfg, secrets=sec)  # type: ignore[arg-type]
    panel.resize(960, 620)
    panel.show()
    app.processEvents()
    assert panel.btn_auto_diag.isVisible() is True
    assert panel.btn_oauth_login.isVisible() is True
    assert panel.btn_add_key.isVisible() is True
    panel.close()
    app.processEvents()
