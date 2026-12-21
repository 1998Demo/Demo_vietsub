from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ConnectionStatus(str, Enum):
    DISCONNECTED = "chưa kết nối"
    CONNECTED = "đã kết nối"
    EXPIRED = "hết hạn"
    ERROR = "lỗi"
    UNIMPLEMENTED = "chưa triển khai"


@dataclass
class ProviderSpec:
    id: str
    name: str
    kind: str  # "translate" | "tts"
    adapter: str
    implemented: bool = False
    stage: int = 5
    auth_type: str = "none"  # "none" | "api_key" | "local" | "browser_session"
    api_key_url: str = ""
    uses_local_gpu: bool = False
    supports_voice_clone: bool = False
    description: str = ""
    default_options: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConnectionCheckResult:
    ok: bool
    status: ConnectionStatus
    message: str
    latency_ms: float | None = None


@dataclass
class ModelInfo:
    id: str
    name: str
    description: str = ""


@dataclass
class VoiceInfo:
    id: str
    name: str
    language: str = "vi-VN"
    gender: str = "không rõ"
    description: str = ""
    supports_clone: bool = False


@dataclass
class Segment:
    index: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str = ""
    speaker_id: str = "NV1"
    id: int | None = None
    ass_meta: dict[str, str] = field(default_factory=dict)
    tts_audio_path: str = ""
    tts_duration_ms: int = 0
    tts_speed_applied: float = 1.0
    duration_warning: str = ""

    @property
    def target_duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)


@dataclass
class SubtitleDocument:
    format: str  # "srt" | "ass" | "txt"
    source_path: str
    segments: list[Segment] = field(default_factory=list)
    ass_header: str = ""


@dataclass
class CharacterVoiceConfig:
    speaker_id: str
    display_name: str
    provider_id: str = "mock_tts"
    voice_id: str = "mock_vi_female_1"
    speed: float = 1.0
    pitch: float = 0.0
    extra_options: dict[str, Any] = field(default_factory=dict)


@dataclass
class GlossaryEntry:
    source_term: str
    target_term: str
    case_sensitive: bool = False
    note: str = ""
    id: int | None = None


@dataclass
class PronounRule:
    speaker: str
    listener: str
    self_pronoun: str
    other_pronoun: str
    note: str = ""
    id: int | None = None


@dataclass
class TranslateContext:
    before_segments: list[Segment] = field(default_factory=list)
    after_segments: list[Segment] = field(default_factory=list)
    pronouns: list[PronounRule] = field(default_factory=list)
    source_lang: str = "auto"
    target_lang: str = "vi"
    model: str = ""


@dataclass
class SynthesisOptions:
    speed: float = 1.0
    pitch: float = 0.0
    compute_mode: str = "gpu"  # "gpu" | "cpu"
    clone_reference_path: str = ""
    clone_consent_confirmed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Project:
    name: str
    source_path: str = ""
    source_format: str = "srt"
    ass_header: str = ""
    id: int | None = None
    created_at: str = ""
    updated_at: str = ""
