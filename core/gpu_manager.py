from __future__ import annotations

import gc
import threading
from collections.abc import Callable
from typing import Any


class GPUManager:
    """Quản lý nạp model cục bộ an toàn cho RTX 3050 4 GB VRAM.

    Quy tắc cứng: chỉ nạp TỐI ĐA 1 model cục bộ trên GPU tại một thời điểm.
    Khi chuyển sang model khác, tự động giải phóng model cũ trước khi nạp model mới.
    """

    def __init__(self, compute_mode: str = "gpu", vram_limit_gb: float = 0.0) -> None:
        self._lock = threading.RLock()
        self.compute_mode = compute_mode  # "gpu" | "cpu"
        self.vram_limit_gb = float(vram_limit_gb) if vram_limit_gb > 0 else 8.0
        self._active_gpu_model_id: str | None = None
        self._active_gpu_model: Any = None
        self._active_gpu_unloader: Callable[[Any], None] | None = None
        self._cpu_models: dict[str, Any] = {}
        self._cpu_max_models: int = 3  # Giới hạn tối đa 3 model CPU cùng lúc tránh phình RAM

    def set_vram_limit_gb(self, vram_gb: float) -> None:
        with self._lock:
            self.vram_limit_gb = max(1.0, float(vram_gb))

    @property
    def active_gpu_model_id(self) -> str | None:
        with self._lock:
            return self._active_gpu_model_id

    def set_compute_mode(self, mode: str) -> None:
        if mode not in ("gpu", "cpu"):
            raise ValueError("Chế độ tính toán chỉ hỗ trợ 'gpu' hoặc 'cpu'.")
        with self._lock:
            if mode == "cpu" and self._active_gpu_model_id is not None:
                self.release_gpu()
            self.compute_mode = mode

    def acquire(
        self,
        model_id: str,
        loader: Callable[[str], Any],
        unloader: Callable[[Any], None] | None = None,
        force_cpu: bool = False,
    ) -> Any:
        with self._lock:
            device = "cpu" if (force_cpu or self.compute_mode == "cpu") else "gpu"
            if device == "cpu":
                if model_id not in self._cpu_models:
                    # Giới hạn LRU đơn giản để tránh rò rỉ RAM khi chuyển nhiều model
                    while len(self._cpu_models) >= self._cpu_max_models:
                        oldest_id = next(iter(self._cpu_models))
                        self._cpu_models.pop(oldest_id, None)
                    self._cpu_models[model_id] = loader("cpu")
                return self._cpu_models[model_id]

            if self._active_gpu_model_id == model_id and self._active_gpu_model is not None:
                return self._active_gpu_model

            if self._active_gpu_model_id is not None:
                self.release_gpu()

            model = loader("gpu")
            self._active_gpu_model_id = model_id
            self._active_gpu_model = model
            self._active_gpu_unloader = unloader
            return model

    def release_gpu(self) -> None:
        with self._lock:
            if self._active_gpu_model is not None and self._active_gpu_unloader is not None:
                try:
                    self._active_gpu_unloader(self._active_gpu_model)
                except Exception:
                    pass
            self._active_gpu_model = None
            self._active_gpu_model_id = None
            self._active_gpu_unloader = None
            gc.collect()
            self._empty_cuda_cache()

    @staticmethod
    def _empty_cuda_cache() -> None:
        try:
            import sys as _sys

            loaded_torch = _sys.modules.get("torch")
            if loaded_torch is not None and loaded_torch.cuda.is_available():
                loaded_torch.cuda.empty_cache()
        except Exception:
            pass
