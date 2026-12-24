from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.config_manager import ConfigManager
from core.gemini_auto_setup import (
    AI_TASK_ROLES,
    GeminiAutoSetupManager,
    audit_no_key_local_sources,
    classify_gemini_error,
    run_real_pipeline_smoke_test,
)
from core.gpu_manager import GPUManager
from providers.registry import ProviderRegistry


class _MemSecrets:
    def __init__(self) -> None:
        self._s: dict[tuple[str, str], str] = {}

    def get_secret(self, pid: str, field: str = "api_key") -> str | None:
        return self._s.get((pid, field))

    def set_secret(self, pid: str, val: str, field: str = "api_key") -> None:
        self._s[(pid, field)] = val

    def has_secret(self, pid: str, field: str = "api_key") -> bool:
        return bool(self._s.get((pid, field)))


def test_gemini_8_role_auto_discovery_and_error_classification(tmp_path: Path) -> None:
    cfg = ConfigManager(tmp_path / "cfg.json")
    sec = _MemSecrets()
    reg = ProviderRegistry(cfg, sec, GPUManager())
    mgr = GeminiAutoSetupManager(reg)

    # 1. Chưa có key -> NEED API KEY trung thực
    rep0 = mgr.discover_and_assign_8_roles(save_to_config=False)
    assert rep0.ok is False and rep0.status_code == "NEED API KEY"

    # 2. Phân loại chuẩn các mã lỗi HTTP 400 / 401 / 403 / 404 / 429
    for code, expected_st in ((400, "ERROR"), (401, "NEED API KEY"), (403, "ERROR"), (404, "ERROR"), (429, "QUOTA EXCEEDED")):
        st, guide = classify_gemini_error(code)
        assert st == expected_st and str(code) in guide

    # 3. Khám phá danh sách model thực tế & phân vai đủ 8 chức năng (loại bỏ model 1.0 cũ)
    mock_payload = {
        "models": [
            {"name": "models/gemini-1.0-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
        ]
    }
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=mock_payload))
    with httpx.Client(transport=transport) as cli:
        rep = mgr.discover_and_assign_8_roles(api_key="test-key-masked", http_client=cli, save_to_config=True)

    assert rep.ok is True
    assert rep.discovered_models_count == 4
    assert len(rep.role_assignments) == len(AI_TASK_ROLES) == 8
    assert rep.role_assignments["translate"].model_id == "gemini-2.5-flash"
    assert rep.role_assignments["translate_srt"].model_id == "gemini-2.5-flash"
    assert rep.role_assignments["context_analysis"].model_id == "gemini-2.5-pro"
    assert rep.role_assignments["review_script"].model_id == "gemini-2.5-pro"
    assert rep.role_assignments["tts"].model_id == "gemini-2.5-flash-preview-tts"
    assert rep.tts_permitted is True
    assert cfg.get("ai_center.role_models.translate") == "gemini-2.5-flash"

    # 4. Tài khoản KHÔNG có quyền TTS -> ghi nhận NO_TTS_PERMISSION trung thực
    no_tts_payload = {"models": [{"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]}]}
    transport2 = httpx.MockTransport(lambda req: httpx.Response(200, json=no_tts_payload))
    with httpx.Client(transport=transport2) as cli:
        rep2 = mgr.discover_and_assign_8_roles(api_key="test-key-masked", http_client=cli, save_to_config=False)
    assert rep2.ok is True and rep2.tts_permitted is False
    assert rep2.role_assignments["tts"].status == "NO_TTS_PERMISSION"


def test_audit_7_no_key_local_sources_and_real_pipeline_smoke(tmp_path: Path) -> None:
    rows = audit_no_key_local_sources(Path("d:/Demo98_Vietsub"))
    assert len(rows) == 7
    names = {r["name"] for r in rows}
    assert "Faster Whisper" in names and "PaddleOCR" in names and "FunASR" in names

    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, _MemSecrets(), GPUManager())
    smoke = run_real_pipeline_smoke_test(reg, translate_provider_id="mock_translate", tts_provider_id="mock_tts")
    assert smoke["translate_sentence"]["status"] == "PASS"
    assert smoke["translate_srt"]["status"] == "PASS"
    assert smoke["asr_check"]["status"] == "PASS"
    assert smoke["tts_synthesize"]["status"] == "PASS"
    assert smoke["audio_validate"]["status"] == "PASS"
    assert smoke["mux_and_verify_video"]["status"] == "PASS"
