from __future__ import annotations

from abc import ABC, abstractmethod

from core.models import ConnectionCheckResult, ProviderSpec, SynthesisOptions, VoiceInfo


class TTSProvider(ABC):
    """Giao diện chuẩn cho mọi nhà cung cấp lồng tiếng TTS."""

    def __init__(self, spec: ProviderSpec) -> None:
        self.spec = spec

    @property
    def provider_id(self) -> str:
        return self.spec.id

    @abstractmethod
    def check_connection(self) -> ConnectionCheckResult:
        """Kiểm tra kết nối hoặc tính sẵn sàng của model cục bộ."""

    @abstractmethod
    def list_voices(self) -> list[VoiceInfo]:
        """Lấy danh sách giọng đọc khả dụng."""

    @abstractmethod
    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        """Tổng hợp văn bản thành âm thanh, trả về (audio_bytes, file_extension)."""
