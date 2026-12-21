from __future__ import annotations

from abc import ABC, abstractmethod

from core.models import (
    ConnectionCheckResult,
    GlossaryEntry,
    ModelInfo,
    ProviderSpec,
    Segment,
    TranslateContext,
)


class TranslateProvider(ABC):
    """Giao diện chuẩn cho mọi nhà cung cấp dịch thuật."""

    def __init__(self, spec: ProviderSpec) -> None:
        self.spec = spec

    @property
    def provider_id(self) -> str:
        return self.spec.id

    @abstractmethod
    def check_connection(self) -> ConnectionCheckResult:
        """Kiểm tra trạng thái kết nối thực tế."""

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        """Lấy danh sách model từ API hoặc cấu hình (không hardcode)."""

    @abstractmethod
    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        """Dịch một lô câu, trả về danh sách chuỗi có đúng len(segments) phần tử."""
