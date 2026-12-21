from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from connectors.browser.chrome_connector import (
    ChromeConnector,
    UnsafeProfilePathError,
    WebSessionDisabledError,
)
from connectors.browser.session_manager import SessionManager
from core.config_manager import ConfigManager
from core.database import Database
from core.models import ConnectionStatus, ProviderSpec
from core.secret_store import SecretStore


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_chrome_connector_enforces_isolated_profile_and_blocks_personal_chrome(tmp_path: Path) -> None:
    root = tmp_path / "HikariStudio" / "browser_profiles"
    safe = ChromeConnector.assert_isolated_profile(root / "gemini", root)
    assert safe == (root / "gemini").resolve()

    with pytest.raises(UnsafeProfilePathError):
        ChromeConnector.assert_isolated_profile(Path("C:/Users/Test/AppData/Local/Google/Chrome/User Data"), root)

    with pytest.raises(UnsafeProfilePathError):
        ChromeConnector.assert_isolated_profile(tmp_path / "outside", root)


def test_chrome_connector_blocks_web_session_when_disabled_by_default(tmp_path: Path) -> None:
    cfg = ConfigManager(root_dir=Path(__file__).resolve().parent.parent)
    cfg.set("web_session_mode_enabled", False, save=False)
    sm = SessionManager(Database(tmp_path / "db.sqlite"), SecretStore(backend=_MemKeyring()), app_data_dir=tmp_path)
    conn = ChromeConnector(cfg, sm)

    spec = ProviderSpec(
        id="capcut_tts",
        name="CapCut TTS",
        kind="tts",
        adapter="",
        implemented=False,
        auth_type="browser_session",
    )
    with pytest.raises(WebSessionDisabledError):
        conn.validate_open_policy(spec)


def test_chrome_connector_launches_real_chrome_channel_and_disconnect_wipes_profile(tmp_path: Path) -> None:
    launched: list[dict] = []

    class _FakePage:
        def goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
            launched.append({"goto": url})

        def wait_for_timeout(self, ms: int) -> None:
            raise RuntimeError("closed")

    class _FakeContext:
        def __init__(self) -> None:
            self.pages = [_FakePage()]
            self._close_cb = None

        def on(self, event: str, cb) -> None:
            if event == "close":
                self._close_cb = cb
                cb()

        def close(self) -> None:
            launched.append({"closed": True})

    class _FakeChromium:
        def launch_persistent_context(self, **kwargs):
            launched.append(kwargs)
            return _FakeContext()

    class _FakePW:
        def __enter__(self):
            return SimpleNamespace(chromium=_FakeChromium())

        def __exit__(self, *args):
            return False

    cfg = ConfigManager(root_dir=Path(__file__).resolve().parent.parent)
    secrets = SecretStore(backend=_MemKeyring())
    sm = SessionManager(Database(tmp_path / "db.sqlite"), secrets, app_data_dir=tmp_path)
    conn = ChromeConnector(cfg, sm, playwright_factory=_FakePW)

    spec = ProviderSpec(
        id="gemini",
        name="Gemini",
        kind="translate",
        adapter="",
        implemented=True,
        auth_type="api_key",
        api_key_url="https://aistudio.google.com/apikey",
    )
    pdir = conn.open_for_provider(spec, blocking=True)
    assert pdir.exists()
    assert launched[0]["channel"] == "chrome"
    assert launched[0]["headless"] is False
    assert launched[0]["user_data_dir"] == str(pdir)
    assert launched[1]["goto"] == "https://aistudio.google.com/apikey"

    # Lưu secret rồi Ngắt kết nối + Xóa phiên phải xóa cả secret lẫn thư mục profile
    sm.save_api_key("gemini", "sk-test")
    assert sm.has_api_key("gemini")
    sm.disconnect("gemini", wipe_profile=True)
    assert not sm.has_api_key("gemini")
    assert not pdir.exists()
    assert sm.get_status(spec)[0] == ConnectionStatus.DISCONNECTED
