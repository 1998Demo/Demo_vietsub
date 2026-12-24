from __future__ import annotations

from typing import Protocol

import keyring
from keyring.errors import PasswordDeleteError


class KeyringBackendLike(Protocol):
    def get_password(self, service_name: str, username: str) -> str | None: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


class SecretStore:
    """Lưu API key/token vào Windows Credential Manager qua keyring.

    Tuyệt đối không ghi bí mật ra file văn bản hoặc log.
    """

    SERVICE_NAME = "HVSub"

    def __init__(self, service_name: str | None = None, backend: KeyringBackendLike | None = None) -> None:
        self.service_name = service_name or self.SERVICE_NAME
        self._backend = backend

    def _key_name(self, provider_id: str, field: str = "api_key") -> str:
        return f"{provider_id}:{field}"

    def set_secret(self, provider_id: str, value: str, field: str = "api_key") -> None:
        cleaned = value.strip()
        if not cleaned:
            self.delete_secret(provider_id, field=field)
            return
        key = self._key_name(provider_id, field)
        if self._backend is not None:
            self._backend.set_password(self.service_name, key, cleaned)
        else:
            keyring.set_password(self.service_name, key, cleaned)

    def get_secret(self, provider_id: str, field: str = "api_key") -> str | None:
        key = self._key_name(provider_id, field)
        try:
            if self._backend is not None:
                return self._backend.get_password(self.service_name, key)
            return keyring.get_password(self.service_name, key)
        except Exception:
            return None

    def has_secret(self, provider_id: str, field: str = "api_key") -> bool:
        val = self.get_secret(provider_id, field=field)
        return bool(val and val.strip())

    def delete_secret(self, provider_id: str, field: str = "api_key") -> None:
        key = self._key_name(provider_id, field)
        try:
            if self._backend is not None:
                self._backend.delete_password(self.service_name, key)
            else:
                keyring.delete_password(self.service_name, key)
        except PasswordDeleteError:
            pass

    @staticmethod
    def mask(value: str | None) -> str:
        if not value:
            return ""
        if len(value) <= 6:
            return "*" * len(value)
        return f"{value[:3]}***{value[-3:]}"
