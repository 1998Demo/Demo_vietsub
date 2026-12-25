from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VOICE_CATEGORIES: list[str] = [
    "Tất cả",
    "Nam miền Bắc",
    "Nữ miền Bắc",
    "Nam miền Trung",
    "Nữ miền Trung",
    "Nam miền Nam",
    "Nữ miền Nam",
    "Giọng trẻ em",
    "Giọng người lớn tuổi",
    "Giọng thuyết minh",
    "Giọng review phim",
    "Giọng nhân vật",
    "Giọng yêu thích",
    "Giọng cá nhân",
]

DUB_EMOTIONS: list[tuple[str, str]] = [
    ("natural", "Tự nhiên"),
    ("happy", "Vui vẻ"),
    ("sad", "Buồn"),
    ("angry", "Tức giận"),
    ("surprised", "Ngạc nhiên"),
    ("anxious", "Lo lắng"),
    ("serious", "Nghiêm túc"),
    ("warm", "Trầm ấm"),
    ("dramatic", "Kịch tính"),
]

SYNC_MODES: list[tuple[str, str]] = [
    ("keep_timing", "Giữ nguyên thời gian"),
    ("auto_fit", "Tự động khớp lời"),
    ("natural_voice", "Ưu tiên giọng tự nhiên"),
]

MIX_MODES: list[tuple[str, str]] = [
    ("duck_orig", "Giảm âm lượng giọng gốc (Ducking)"),
    ("keep_orig", "Giữ nguyên âm thanh gốc"),
    ("mute_orig", "Tắt toàn bộ âm thanh gốc"),
    ("ai_separate", "Tách giọng nhân vật bằng AI (Demucs/MDX) & Giữ nhạc nền"),
]

EXPORT_FORMATS: list[tuple[str, str]] = [
    ("mp4", "Video MP4 đã lồng tiếng"),
    ("mp4_with_sub", "Video MP4 lồng tiếng + Phụ đề Việt"),
    ("mkv_multi", "Video MKV nhiều track âm thanh (Việt + Gốc)"),
    ("wav", "Âm thanh WAV (chất lượng gốc)"),
    ("mp3", "Âm thanh MP3 (320kbps)"),
    ("aac", "Âm thanh AAC (192kbps)"),
    ("lines_folder", "Xuất từng câu thoại riêng biệt"),
    ("srt", "Xuất phụ đề SRT"),
]


@dataclass
class DubVoiceProfile:
    voice_id: str
    provider_id: str
    name: str
    gender: str = "Nữ"
    region: str = "Miền Bắc"
    category: str = "Giọng thuyết minh"
    engine_label: str = "Edge-TTS"
    is_offline: bool = False
    available: bool = True
    is_favorite: bool = False
    is_custom: bool = False
    sample_path: str = ""
    description: str = ""

    @property
    def unique_key(self) -> str:
        return f"{self.provider_id}::{self.voice_id}"


@dataclass
class DubAudioParams:
    speed: float = 1.0  # 0.5..2.0x
    volume_pct: int = 110  # 0..200%
    pitch_semitones: float = 0.0  # -12..+12
    pause_sentence_ms: int = 200
    pause_comma_ms: int = 120
    pause_period_ms: int = 260
    expressiveness: float = 0.5  # 0..1
    stability: float = 0.7  # 0..1
    fade_in_ms: int = 20
    fade_out_ms: int = 30
    emotion: str = "natural"
    sync_mode: str = "auto_fit"  # keep_timing | auto_fit | natural_voice

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DubAudioParams:
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in valid})


@dataclass
class DubMixConfig:
    mode: str = "duck_orig"  # keep_orig | duck_orig | mute_orig | ai_separate
    ai_voice_pct: int = 100  # Mặc định chuẩn: Giọng lồng AI 100%
    orig_voice_pct: int = 20  # Mặc định chuẩn: Âm thanh gốc 20%
    bgm_pct: int = 15  # Mặc định chuẩn: Nhạc nền 15%
    sfx_pct: int = 100  # 0..150%
    ducking_pct: int = 65  # 0..100%
    bgm_file: str = ""
    sfx_file: str = ""
    separated_vocals_path: str = ""
    separated_bgm_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DubExportOptions:
    export_format: str = "mp4_with_sub"
    resolution: str = "source"  # source | 720p | 1080p | 2k | 4k
    keep_fps: bool = True
    normalize_audio: bool = True
    subtitle_srt_path: str = ""
    subtitle_ass_path: str = ""
    hardsub_enabled: bool = True
    subtitle_mode: str = "vi"  # vi | orig | bilingual | none
    embed_softsub: bool = False
    export_srt_sidecar: bool = False
    export_ass_sidecar: bool = False
    hardsub_style: Any = None
    sub_masks: list[Any] = field(default_factory=list)
    text_layers: list[Any] = field(default_factory=list)
    text_renderer: Any = None
    prefer_gpu: bool = True


@dataclass
class CastingPreset:
    name: str
    mode: str = "multi"  # single | multi
    speaker_voices: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CastingPreset:
        return cls(
            name=str(data.get("name", "Preset")),
            mode=str(data.get("mode", "multi")),
            speaker_voices=dict(data.get("speaker_voices") or {}),
        )
