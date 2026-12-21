from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from providers.registry import ProviderNotImplementedError, ProviderRegistry


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.store.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.store[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        self.store.pop((service_name, username), None)


def test_secret_store_lifecycle_and_mask() -> None:
    backend = _MemoryKeyring()
    store = SecretStore(backend=backend)

    assert not store.has_secret("gemini")
    store.set_secret("gemini", "sk-secret-123456")
    assert store.has_secret("gemini")
    assert store.get_secret("gemini") == "sk-secret-123456"
    assert SecretStore.mask("sk-secret-123456") == "sk-***456"

    store.delete_secret("gemini")
    assert not store.has_secret("gemini")


def test_registry_loads_new_provider_purely_from_config(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "defaults.json").write_text("{}", encoding="utf-8")
    providers_cfg = {
        "translate": [
            {
                "id": "custom_mock",
                "name": "Nguồn Dịch Mới Khai Báo Config",
                "adapter": "providers.translate.mock_translate:MockTranslateProvider",
                "implemented": True,
                "stage": 1,
            },
            {
                "id": "future_provider",
                "name": "Nguồn Tương Lai",
                "adapter": "providers.translate.future:FutureProvider",
                "implemented": False,
                "stage": 5,
            },
        ],
        "tts": [],
    }
    (tmp_path / "config" / "providers.json").write_text(
        json.dumps(providers_cfg, ensure_ascii=False), encoding="utf-8"
    )

    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(backend=_MemoryKeyring()), GPUManager())

    prov = reg.get_translate_provider("custom_mock")
    assert prov.check_connection().ok is True

    with pytest.raises(ProviderNotImplementedError):
        reg.get_translate_provider("future_provider")
