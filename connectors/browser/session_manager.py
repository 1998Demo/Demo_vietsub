from __future__ import annotations

import os
import shutil
from pathlib import Path

from core.database import Database
from core.models import ConnectionStatus, ProviderSpec
from core.secret_store import SecretStore


class SessionManager:
    """Quản lý trạng thái kết nối, API key (keyring) và thư mục profile cô lập theo nhà cung cấp."""

    def __init__(self, db: Database, secrets: SecretStore, app_data_dir: Path | None = None) -> None:
        self.db = db
        self.secrets = secrets
        if app_data_dir is not None:
            self.app_data_dir = Path(app_data_dir)
        else:
            local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            self.app_data_dir = Path(local_app_data) / "HikariStudio"
        self.profiles_root = self.app_data_dir / "browser_profiles"

    def profile_dir_for(self, provider_id: str) -> Path:
        return self.profiles_root / provider_id

    def get_status(self, spec: ProviderSpec) -> tuple[ConnectionStatus, str]:
        if not spec.implemented:
            return ConnectionStatus.UNIMPLEMENTED, f"Chưa triển khai (dự kiến Giai đoạn {spec.stage})."
        status, msg = self.db.get_provider_state(spec.id)
        if spec.auth_type == "none" and status == ConnectionStatus.DISCONNECTED:
            return ConnectionStatus.CONNECTED, "Sẵn sàng (không cần đăng nhập)."
        return status, msg

    def set_status(self, provider_id: str, status: ConnectionStatus, message: str = "") -> None:
        self.db.set_provider_state(provider_id, status, message)

    def save_api_key(self, provider_id: str, api_key: str) -> None:
        self.secrets.set_secret(provider_id, api_key, field="api_key")

    def has_api_key(self, provider_id: str) -> bool:
        return self.secrets.has_secret(provider_id, field="api_key")

    def disconnect(self, provider_id: str, wipe_profile: bool = False) -> None:
        self.secrets.delete_secret(provider_id, field="api_key")
        self.secrets.delete_secret(provider_id, field="oauth_token")
        if wipe_profile:
            pdir = self.profile_dir_for(provider_id)
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)
        self.db.set_provider_state(
            provider_id,
            ConnectionStatus.DISCONNECTED,
            "Đã ngắt kết nối và xóa phiên." if wipe_profile else "Đã ngắt kết nối.",
        )
