from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.ai_provider_center import (
    ASR_PROVIDER_CATALOG,
    CUSTOMER_AI_PRESETS,
    LICENSE_AI_POLICIES,
    AIProviderCenter,
    RouteRequest,
)
from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from connectors.browser.session_manager import SessionManager
from providers.registry import ProviderRegistry


class _MemSecrets:
    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_secret(self, provider_id: str, field: str = "api_key") -> str | None:
        return self._store.get((provider_id, field))

    def set_secret(self, provider_id: str, value: str, field: str = "api_key") -> None:
        self._store[(provider_id, field)] = value

    def delete_secret(self, provider_id: str, field: str = "api_key") -> None:
        self._store.pop((provider_id, field), None)

    def has_secret(self, provider_id: str, field: str = "api_key") -> bool:
        return bool(self._store.get((provider_id, field)))


def _make_center(tmp_path: Path) -> tuple[AIProviderCenter, ProviderRegistry, _MemSecrets]:
    cfg = ConfigManager()
    sec = _MemSecrets()
    reg = ProviderRegistry(cfg, sec, GPUManager())
    center = AIProviderCenter(reg, usage_ledger_path=tmp_path / "usage.json", root_dir=Path("d:/Demo98_Vietsub"))
    return center, reg, sec


def test_scenarios_01_to_05_no_key_offline_free_byok_and_cloud(tmp_path: Path) -> None:
    center, reg, sec = _make_center(tmp_path)

    # 01. Khách hàng không có API Key -> báo NEED API KEY trung thực (không giả lập)
    gem_spec = reg.get_spec("gemini")
    st_no_key = center.check_single_provider_status(gem_spec, online_ok=True, active_probe=False)
    assert st_no_key["status"] == "NEED API KEY"

    # 02. Chỉ chạy Offline -> tuyệt đối chỉ chọn Local (ollama/llama_cpp/piper)
    dec_off = center.select_provider(RouteRequest(task="translate", preset_id="offline", source_mode="local_offline"))
    assert dec_off.selected_provider_id in ("ollama", "llama_cpp")
    assert all(p in ("ollama", "llama_cpp") for p in dec_off.fallback_chain)

    # 03. Miễn phí -> KHÔNG tự chuyển sang Paid (openai/anthropic/deepseek)
    dec_free = center.select_provider(RouteRequest(task="translate", preset_id="free", source_mode="free_online", allow_paid=True))
    assert dec_free.selected_provider_id == "google_translate"
    assert "openai" not in dec_free.fallback_chain and "anthropic" not in dec_free.fallback_chain

    # 04. API Key cá nhân (BYOK) -> nhận diện READY khi đã lưu key & tất cả adapter mới khởi tạo được
    for pid in ("groq", "deepl", "microsoft_translator", "custom_openai", "llama_cpp"):
        inst = reg.get_translate_provider(pid)
        assert inst.provider_id == pid
    az_tts = reg.get_tts_provider("azure_speech")
    assert az_tts.provider_id == "azure_speech"
    sec.set_secret("groq", "gsk_test_key_only")
    assert center.check_single_provider_status(reg.get_spec("groq"), online_ok=True, active_probe=False)["status"] == "READY"

    # 05. Demo98 AI Cloud chưa cấu hình máy chủ -> trả NOT CONFIGURED (không báo giả!)
    cloud = center.get_demo98_cloud_status()
    assert cloud["status"] == "NOT CONFIGURED"
    assert cloud["connected"] is False


def test_scenarios_06_to_15_resilience_fallback_budget_privacy_vram(tmp_path: Path) -> None:
    center, reg, _sec = _make_center(tmp_path)

    # 06 & 08. Xử lý mã lỗi HTTP 429 (hết hạn mức) & 404 (model ngừng hỗ trợ)
    msg_429, retry_429 = center.resilience.classify_http_error(429)
    assert "429" in msg_429 and retry_429 is True
    msg_404, retry_404 = center.resilience.classify_http_error(404)
    assert "404" in msg_404 and retry_404 is False

    # 07. Mất Internet -> provider online báo UNAVAILABLE
    st_offline = center.check_single_provider_status(reg.get_spec("google_translate"), online_ok=False, active_probe=False)
    assert st_offline["status"] == "UNAVAILABLE"

    # 09 & 11. TTS lỗi giữa video: KHÔNG tự đổi giọng khác khi không có giọng tương đương
    fb_pause = center.resolve_tts_fallback("elevenlabs", "voice_nam_01", RouteRequest(task="tts", preset_id="balanced"))
    assert fb_pause.requires_user_confirmation is True
    assert "không tự đổi giọng" in fb_pause.user_prompt.lower()
    # Nếu có giọng tương đương -> chuyển mượt
    fb_ok = center.resolve_tts_fallback(
        "elevenlabs",
        "voice_nam_01",
        RouteRequest(task="tts", preset_id="balanced"),
        equivalent_voices_map={"piper": "vi_VN-vais1000-medium"},
    )
    assert fb_ok.requires_user_confirmation is False
    assert fb_ok.selected_provider_id == "piper"

    # 10. GPU VRAM thấp (2GB) -> tự loại model ASR nặng (4.5GB) khỏi đề xuất
    dec_vram = center.select_provider(RouteRequest(task="asr", preset_id="balanced", available_vram_gb=2.0))
    assert dec_vram.selected_provider_id != "faster_whisper_large_v3"

    # 13. Circuit Breaker & Request Deduplication (chống gửi trùng gây tính phí 2 lần)
    assert center.resilience.acquire_dedup_key("seg1:hello") is True
    assert center.resilience.acquire_dedup_key("seg1:hello") is False
    center.resilience.release_dedup_key("seg1:hello")
    for _ in range(3):
        center.resilience.record_failure("openai", cooldown_sec=30.0)
    assert center.resilience.is_circuit_open("openai") is True
    center.resilience.record_success("openai")
    assert center.resilience.is_circuit_open("openai") is False

    # 14. Ngân sách 0 USD mặc định -> chặn tác vụ trả phí; tăng ngân sách -> cảnh báo 50/80/90/100%
    assert center.usage_ledger.check_budget_for_paid_task("openai", 0.5)["allowed"] is False
    center.usage_ledger.limits.per_month_usd = 10.0
    center.usage_ledger.record_usage("openai", model="gpt-4o-mini", tokens_in=1000, tokens_out=500, cost_usd=8.2)
    chk80 = center.usage_ledger.check_budget_for_paid_task("openai", 0.1)
    assert chk80["allowed"] is True and chk80["threshold"] == 80
    chk_over = center.usage_ledger.check_budget_for_paid_task("openai", 2.5)
    assert chk_over["allowed"] is False and chk_over["threshold"] == 100

    # 15. Chính sách riêng tư & 6 gói License (LIFETIME không đồng nghĩa API Cloud vô hạn)
    assert len(CUSTOMER_AI_PRESETS) == 6
    assert len(ASR_PROVIDER_CATALOG) >= 14
    assert LICENSE_AI_POLICIES["lifetime"]["allow_local"] is True
    assert LICENSE_AI_POLICIES["lifetime"]["monthly_cost_cap_usd"] == 0.0


def test_scenario_16_connections_view_ui_offscreen(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from ui.views.connections_view import ConnectionsView

    app = QApplication.instance() or QApplication([])
    _center, reg, _sec = _make_center(tmp_path)
    sm = SessionManager(tmp_path / "sessions.json", _sec)
    view = ConnectionsView(registry=reg, session_manager=sm, on_connect_browser=lambda _s: None)
    assert view.cmb_mode.count() == 5
    assert view.cmb_preset.count() == 6
    assert view.tabs.count() == 3
    assert view._cards_grid.count() >= 15
    view._set_filter("offline")
    assert view._cards_grid.count() >= 3
    app.processEvents()
    view.close()
