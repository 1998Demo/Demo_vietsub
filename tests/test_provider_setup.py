from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

from connectors.browser.session_manager import SessionManager
from core.config_manager import ConfigManager
from core.database import Database
from core.gpu_manager import GPUManager
from core.models import ConnectionStatus, ProviderSpec
from core.provider_setup import (
    PAID_PROVIDER_IDS,
    PROVIDER_BADGES,
    ProviderSetupManager,
    ensure_ollama_running,
    format_bytes,
)
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry


def test_six_status_badges_and_format_bytes():
    expected = {
        "ready": "🟢 Sẵn sàng dịch",
        "setting_up": "🟡 Đang thiết lập",
        "downloading": "🔵 Đang tải xuống",
        "needs_login": "🟠 Cần đăng nhập",
        "error": "🔴 Lỗi kết nối",
        "not_installed": "⚪ Chưa cài đặt",
    }
    for k, label in expected.items():
        assert PROVIDER_BADGES[k][0] == label

    assert "MB" in format_bytes(15 * 1024 * 1024)
    assert "GB" in format_bytes(2 * 1024 * 1024 * 1024)


def test_paid_providers_never_auto_invoked_without_api_key(tmp_path: Path):
    cfg = ConfigManager()
    db = Database(tmp_path / "test.db")
    secrets = SecretStore()
    reg = ProviderRegistry(cfg, secrets, GPUManager())
    sm = SessionManager(db, secrets)
    mgr = ProviderSetupManager(reg, sm)

    openai_spec = next(s for s in reg.list_specs(kind="translate") if s.id == "openai")
    assert openai_spec.id in PAID_PROVIDER_IDS
    with patch.object(sm, "has_api_key", return_value=False):
        diag = mgr.check_single_provider(openai_spec, auto_start_ollama=False)
        assert diag.badge_key == "needs_login"
        assert diag.is_paid is True


def test_ensure_ollama_running_auto_starts_on_winerror_10061():
    # Simulate port 11434 initially refused (WinError 10061), then responds after Popen("ollama serve")
    states = iter([False, False, True])
    with (
        patch("core.provider_setup.is_ollama_reachable", side_effect=lambda *a, **kw: next(states, True)),
        patch("core.provider_setup.resolve_ollama_binary", return_value="C:\\Ollama\\ollama.exe"),
        patch("core.provider_setup.subprocess.Popen") as mock_popen,
        patch("core.provider_setup.time.sleep"),
    ):
        ok, msg = ensure_ollama_running("http://127.0.0.1:11434", timeout_s=5.0)
        assert ok is True
        assert "khởi động Ollama thành công" in msg
        mock_popen.assert_called_once()


def test_pull_ollama_model_skips_already_installed(tmp_path: Path):
    cfg = ConfigManager()
    db = Database(tmp_path / "test.db")
    secrets = SecretStore()
    reg = ProviderRegistry(cfg, secrets, GPUManager())
    sm = SessionManager(db, secrets)
    mgr = ProviderSetupManager(reg, sm)

    prog_events: list[tuple[int, int, str]] = []
    with (
        patch("core.provider_setup.ensure_ollama_running", return_value=(True, "OK")),
        patch.object(mgr, "list_ollama_installed_models", return_value=[{"name": "qwen2.5:3b"}]),
    ):
        ok, msg = mgr.pull_ollama_model(
            "qwen2.5:3b",
            force_update=False,
            on_progress=lambda c, t, m: prog_events.append((c, t, m)),
        )
        assert ok is True
        assert "đã có sẵn" in msg
        assert prog_events[-1][0] == 100


def test_connections_view_all_7_buttons_and_mainwindow_sync():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow

    app = QApplication.instance() or QApplication([])
    win = HVSubMainWindow()
    try:
        cv = win.connections_view
        labels = [b.text() for b in cv._toolbar_buttons]
        assert labels == [
            "Thiết lập tự động",
            "Kiểm tra tất cả kết nối",
            "Cài đặt thành phần còn thiếu",
            "Tải model",
            "Cập nhật model",
            "Kết nối lại",
            "Ngắt kết nối",
        ]
        win.switch_page(4)
        assert win.stack.currentIndex() == 4
        # Verify models_synced signal triggers translate_view.reload_models without error
        cv.models_synced.emit()
        app.processEvents()
    finally:
        win.close()
        app.processEvents()
