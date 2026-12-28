"""TunVN Smart Sub Remover — Offline AI Subtitle Removal Engine Package."""
from .device_manager import DeviceManager, find_subremover_python
from .model_manager import SubRemoverModelManager, MODEL_CATALOG, resolve_app_root
from .text_detector import SubtitleTextDetector
from .mask_generator import AdaptiveMaskGenerator
from .subtitle_tracker import SubtitleTracker
from .inpaint_engines import OpenCVInpaintEngine, LaMaInpaintEngine, STTNInpaintEngine, create_inpaint_engine
from .pipeline import SmartSubRemoverPipeline, SubRemoveConfig

__all__ = [
    'DeviceManager', 'find_subremover_python',
    'SubRemoverModelManager', 'MODEL_CATALOG', 'resolve_app_root',
    'SubtitleTextDetector', 'AdaptiveMaskGenerator', 'SubtitleTracker',
    'OpenCVInpaintEngine', 'LaMaInpaintEngine', 'STTNInpaintEngine', 'create_inpaint_engine',
    'SmartSubRemoverPipeline', 'SubRemoveConfig',
]
