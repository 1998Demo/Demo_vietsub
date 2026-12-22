"""Hệ thống biên tập và kết xuất văn bản chuyên nghiệp (Text Studio Engine) cho HVSub."""

from core.text_engine.animation import (
    EASINGS,
    IN_ANIMATIONS,
    LOOP_ANIMATIONS,
    MARQUEE_MODES,
    OUT_ANIMATIONS,
    EvaluatedTextState,
    apply_easing,
    evaluate_layer_at,
    interpolate_keyframes,
)
from core.text_engine.exporter import (
    TextExportOptions,
    export_video_with_text_layers,
    probe_video_info,
    resolve_target_dimensions,
)
from core.text_engine.font_manager import FontLibraryManager
from core.text_engine.models import (
    AnimationSpec,
    BackgroundSpec,
    KaraokeSpec,
    MarqueeSpec,
    ShadowSpec,
    StrokeSpec,
    TextKeyframe,
    TextLayer,
)
from core.text_engine.presets import PRESET_CATEGORIES, PresetLibrary, TextPreset, build_builtin_presets
from core.text_engine.renderer import TextRenderer

__all__ = [
    "AnimationSpec",
    "BackgroundSpec",
    "EASINGS",
    "EvaluatedTextState",
    "FontLibraryManager",
    "IN_ANIMATIONS",
    "KaraokeSpec",
    "LOOP_ANIMATIONS",
    "MARQUEE_MODES",
    "MarqueeSpec",
    "OUT_ANIMATIONS",
    "PRESET_CATEGORIES",
    "PresetLibrary",
    "ShadowSpec",
    "StrokeSpec",
    "TextExportOptions",
    "TextKeyframe",
    "TextLayer",
    "TextPreset",
    "TextRenderer",
    "apply_easing",
    "build_builtin_presets",
    "evaluate_layer_at",
    "export_video_with_text_layers",
    "interpolate_keyframes",
    "probe_video_info",
    "resolve_target_dimensions",
]
