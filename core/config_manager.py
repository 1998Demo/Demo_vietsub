from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from core.models import ProviderSpec


class ConfigManager:
    """Quản lý cấu hình ứng dụng và danh mục nhà cung cấp khai báo trong JSON."""

    def __init__(self, root_dir: Path | None = None) -> None:
        if root_dir is not None:
            self.root_dir = Path(root_dir)
            self.data_root = self.root_dir
        elif getattr(sys, "frozen", False):
            # Khi chạy từ file .exe đóng gói bởi PyInstaller:
            # - config/ nằm cạnh bundle (_MEIPASS hoặc thư mục chứa .exe)
            # - data/ (DB, cache, exports, settings) lưu tại %LOCALAPPDATA%\HikariStudio để không vướng quyền Program Files
            self.root_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
            local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            self.data_root = Path(local_app) / "HikariStudio"
        else:
            self.root_dir = Path(__file__).resolve().parent.parent
            self.data_root = self.root_dir
        self.defaults_path = self.root_dir / "config" / "defaults.json"
        self.providers_path = self.root_dir / "config" / "providers.json"
        self.user_settings_path = self.data_root / "data" / "settings.json"
        self._settings: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        defaults: dict[str, Any] = {}
        if self.defaults_path.exists():
            defaults = json.loads(self.defaults_path.read_text(encoding="utf-8"))
        user_overrides: dict[str, Any] = {}
        if self.user_settings_path.exists():
            user_overrides = json.loads(self.user_settings_path.read_text(encoding="utf-8"))
        self._settings = {**defaults, **user_overrides}

    def get(self, key: str, default: Any = None) -> Any:
        return self._settings.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self._settings[key] = value
        if save:
            self.save()

    def all_settings(self) -> dict[str, Any]:
        return dict(self._settings)

    def save(self) -> None:
        self.user_settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_settings_path.write_text(
            json.dumps(self._settings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def resolve_path(self, key: str) -> Path:
        raw = Path(str(self.get(key, "data")))
        if raw.is_absolute():
            return raw
        return self.data_root / raw

    def load_provider_specs(self, kind: str | None = None) -> list[ProviderSpec]:
        if not self.providers_path.exists():
            return []
        raw = json.loads(self.providers_path.read_text(encoding="utf-8"))
        kinds = [kind] if kind else ["translate", "tts"]
        specs: list[ProviderSpec] = []
        for k in kinds:
            for item in raw.get(k, []):
                specs.append(
                    ProviderSpec(
                        id=item["id"],
                        name=item["name"],
                        kind=k,
                        adapter=item["adapter"],
                        implemented=bool(item.get("implemented", False)),
                        stage=int(item.get("stage", 5)),
                        auth_type=item.get("auth_type", "none"),
                        api_key_url=item.get("api_key_url", ""),
                        uses_local_gpu=bool(item.get("uses_local_gpu", False)),
                        supports_voice_clone=bool(item.get("supports_voice_clone", False)),
                        description=item.get("description", ""),
                        default_options=dict(item.get("default_options", {})),
                    )
                )
        return specs
