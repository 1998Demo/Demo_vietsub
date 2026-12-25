from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Protocol

import keyring
from keyring.errors import PasswordDeleteError


class KeyringBackendLike(Protocol):
    def get_password(self, service_name: str, username: str) -> str | None: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(data: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("DPAPI chỉ hỗ trợ Windows")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("DPAPI chỉ hỗ trợ Windows")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class _WindowsDPAPIBackend:
    """Kho lưu khóa mã hóa bằng Windows DPAPI (gắn chặt tài khoản Windows hiện tại, không lưu plaintext)."""

    def __init__(self, vault_path: Path | None = None) -> None:
        if vault_path is None:
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Demo98VietSub"
            vault_path = base / "secrets.dpapi"
        self._path = vault_path

    def _load(self) -> dict[str, str]:
        if not self._path.is_file():
            return {}
        try:
            raw = self._path.read_bytes()
            plain = _dpapi_unprotect(raw)
            obj = json.loads(plain.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def _save(self, store: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(store, ensure_ascii=False).encode("utf-8")
        enc = _dpapi_protect(payload)
        tmp = self._path.with_suffix(".dpapi.tmp")
        tmp.write_bytes(enc)
        tmp.replace(self._path)

    def get_password(self, service_name: str, username: str) -> str | None:
        return self._load().get(f"{service_name}::{username}")

    def set_password(self, service_name: str, username: str, password: str) -> None:
        store = self._load()
        store[f"{service_name}::{username}"] = password
        self._save(store)

    def delete_password(self, service_name: str, username: str) -> None:
        store = self._load()
        k = f"{service_name}::{username}"
        if k in store:
            del store[k]
            self._save(store)


def _resolve_default_backend() -> KeyringBackendLike | None:
    """Ưu tiên Windows Credential Manager (WinVaultKeyring), dự phòng Windows DPAPI nếu PyInstaller thiếu entry-point."""
    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring

            wb = WinVaultKeyring()
            if getattr(wb, "priority", 0) > 0:
                try:
                    keyring.set_keyring(wb)
                except Exception:
                    pass
                return wb
        except Exception:
            pass
        return _WindowsDPAPIBackend()
    try:
        kr = keyring.get_keyring()
        if "fail" not in type(kr).__module__.lower():
            return kr
    except Exception:
        pass
    return None


class SecretStore:
    """Lưu API key/token vào Windows Credential Manager (hoặc Windows DPAPI mã hóa cục bộ).

    Tuyệt đối không ghi bí mật ra file văn bản thuần hoặc log.
    """

    SERVICE_NAME = "HVSub"

    def __init__(self, service_name: str | None = None, backend: KeyringBackendLike | None = None) -> None:
        self.service_name = service_name or self.SERVICE_NAME
        self._backend = backend if backend is not None else _resolve_default_backend()
        self._dpapi_fallback: _WindowsDPAPIBackend | None = (
            _WindowsDPAPIBackend() if (backend is None and sys.platform == "win32") else None
        )

    def _key_name(self, provider_id: str, field: str = "api_key") -> str:
        return f"{provider_id}:{field}"

    def set_secret(self, provider_id: str, value: str, field: str = "api_key") -> None:
        cleaned = value.strip()
        if not cleaned:
            self.delete_secret(provider_id, field=field)
            return
        key = self._key_name(provider_id, field)
        try:
            if self._backend is not None:
                self._backend.set_password(self.service_name, key, cleaned)
            else:
                keyring.set_password(self.service_name, key, cleaned)
        except Exception:
            if self._dpapi_fallback is not None:
                self._dpapi_fallback.set_password(self.service_name, key, cleaned)
            else:
                raise

    def get_secret(self, provider_id: str, field: str = "api_key") -> str | None:
        key = self._key_name(provider_id, field)
        try:
            val = (
                self._backend.get_password(self.service_name, key)
                if self._backend is not None
                else keyring.get_password(self.service_name, key)
            )
            if val:
                return val
        except Exception:
            pass
        if self._dpapi_fallback is not None:
            try:
                return self._dpapi_fallback.get_password(self.service_name, key)
            except Exception:
                return None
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
        except (PasswordDeleteError, Exception):
            pass
        if self._dpapi_fallback is not None:
            try:
                self._dpapi_fallback.delete_password(self.service_name, key)
            except Exception:
                pass

    @staticmethod
    def mask(value: str | None) -> str:
        if not value:
            return ""
        if len(value) <= 6:
            return "*" * len(value)
        return f"{value[:3]}***{value[-3:]}"
