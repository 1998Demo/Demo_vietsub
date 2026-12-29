"""TunVN • Adaptive Memory Pressure Guard & Lightweight Performance Telemetry (§02, §06)."""
import gc
import psutil


def get_memory_snapshot() -> dict:
    vm = psutil.virtual_memory()
    proc = psutil.Process()
    return {
        'proc_rss_mb': round(proc.memory_info().rss / 1048576.0, 1),
        'sys_avail_gb': round(vm.available / 1073741824.0, 2),
        'sys_pct': float(vm.percent),
    }


def trim_caches_if_memory_pressure(ui=None, min_avail_gb: float = 1.5) -> bool:
    """Adaptively trim LRU preview/text/effect caches when system available RAM drops below threshold (§06).
    Never deletes user data, models, or active playback buffers."""
    try:
        avail_gb = psutil.virtual_memory().available / 1073741824.0
        if avail_gb >= min_avail_gb:
            return False
        if ui is not None and hasattr(ui, '_frame_lru') and isinstance(ui._frame_lru, dict):
            while len(ui._frame_lru) > 4:
                ui._frame_lru.popitem(last=False)
        try:
            import subtitle_renderer as SR
            while len(SR._LAYER_CACHE) > 16:
                SR._LAYER_CACHE.popitem(last=False)
        except Exception:
            pass
        try:
            import text_effects_engine as TE
            while len(TE._PREVIEW_FRAME_CACHE) > 64:
                TE._PREVIEW_FRAME_CACHE.popitem(last=False)
        except Exception:
            pass
        gc.collect(0)
        return True
    except Exception:
        return False
