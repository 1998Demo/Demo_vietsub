from __future__ import annotations

import importlib
from typing import Any

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.models import ProviderSpec
from core.secret_store import SecretStore
from providers.translate.base import TranslateProvider
from providers.tts.base import TTSProvider


class ProviderNotImplementedError(NotImplementedError):
    """Báo lỗi rõ ràng khi nhà cung cấp chưa được triển khai ở giai đoạn hiện tại."""


class ProviderRegistry:
    """Nạp động các adapter Dịch và TTS từ config/providers.json.

    Thêm nhà cung cấp mới chỉ cần tạo file adapter và khai báo trong config/providers.json,
    không cần sửa lớp core hay giao diện UI.
    """

    def __init__(
        self,
        config: ConfigManager,
        secrets: SecretStore,
        gpu_manager: GPUManager,
    ) -> None:
        self.config = config
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self._specs_by_id: dict[str, ProviderSpec] = {}
        self._instances: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        self._specs_by_id.clear()
        self._instances.clear()
        for spec in self.config.load_provider_specs():
            self._specs_by_id[spec.id] = spec

    def list_specs(self, kind: str | None = None, only_implemented: bool = False) -> list[ProviderSpec]:
        specs = list(self._specs_by_id.values())
        if kind:
            specs = [s for s in specs if s.kind == kind]
        if only_implemented:
            specs = [s for s in specs if s.implemented]
        return specs

    def get_spec(self, provider_id: str) -> ProviderSpec:
        if provider_id not in self._specs_by_id:
            raise KeyError(f"Không tìm thấy nhà cung cấp '{provider_id}' trong cấu hình.")
        return self._specs_by_id[provider_id]

    def get_translate_provider(self, provider_id: str) -> TranslateProvider:
        inst = self._load_instance(provider_id)
        if not isinstance(inst, TranslateProvider):
            raise TypeError(f"Adapter '{provider_id}' không kế thừa TranslateProvider.")
        return inst

    def get_tts_provider(self, provider_id: str) -> TTSProvider:
        inst = self._load_instance(provider_id)
        if not isinstance(inst, TTSProvider):
            raise TypeError(f"Adapter '{provider_id}' không kế thừa TTSProvider.")
        return inst

    def _load_instance(self, provider_id: str) -> Any:
        if provider_id in self._instances:
            return self._instances[provider_id]
        spec = self.get_spec(provider_id)
        if not spec.implemented:
            raise ProviderNotImplementedError(
                f"Nhà cung cấp '{spec.name}' chưa được triển khai (dự kiến Giai đoạn {spec.stage})."
            )
        module_path, class_name = spec.adapter.split(":", 1)
        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)
        instance = cls(
            spec=spec,
            secrets=self.secrets,
            gpu_manager=self.gpu_manager,
            config=self.config,
        )
        self._instances[provider_id] = instance
        return instance
