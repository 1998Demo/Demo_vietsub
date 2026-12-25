"""Module Che Sub & Xóa Phụ Đề AI chuyên nghiệp (SubMask Engine) cho HVSub."""

from core.sub_mask.detector import (
    SCAN_MODES,
    SubtitleDetectResult,
    detect_subtitle_regions_in_video,
    get_ocr_model_status,
    register_cuda_dll_dirs,
)
from core.sub_mask.engine import (
    SubMaskEngine,
    export_video_with_sub_masks,
    get_inpaint_model_status,
)
from core.sub_mask.models import (
    AI_QUALITY_MODES,
    MASK_MODES,
    MASK_SHAPES,
    SubMaskKeyframe,
    SubMaskPreset,
    SubMaskPresetLibrary,
    SubMaskRegion,
    build_builtin_mask_presets,
)
from core.sub_mask.vsr_cuda import VSRSTTNInpainter, get_sttn_model_status

__all__ = [
    "AI_QUALITY_MODES",
    "MASK_MODES",
    "MASK_SHAPES",
    "SCAN_MODES",
    "SubMaskEngine",
    "SubMaskKeyframe",
    "SubMaskPreset",
    "SubMaskPresetLibrary",
    "SubMaskRegion",
    "SubtitleDetectResult",
    "VSRSTTNInpainter",
    "build_builtin_mask_presets",
    "detect_subtitle_regions_in_video",
    "export_video_with_sub_masks",
    "get_inpaint_model_status",
    "get_ocr_model_status",
    "get_sttn_model_status",
    "register_cuda_dll_dirs",
]
