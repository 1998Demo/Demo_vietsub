from __future__ import annotations

import os
import urllib.error
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.auto_source_manager import (
    HuggingFaceProvider,
    ModelSourceManager,
    classify_http_error,
)
from core.resource_manager.hardware import HardwareProfile, classify_hardware_compatibility
from ui.widgets.smart_model_source_panel import SmartModelSourcePanel


def test_hardware_compatibility_6_categories_no_hardcoded_rtx3050() -> None:
    # Máy GPU 4GB VRAM, 16GB RAM
    hw_4g = HardwareProfile(
        os_name="Windows 11", cpu_name="Intel", cpu_cores=8,
        ram_total_gb=16.0, ram_available_gb=10.0,
        gpu_name="NVIDIA GeForce GTX 1650", gpu_vendor="NVIDIA",
        vram_total_gb=4.0, driver_version="555.0", cuda_available=True, cuda_version="12.1",
        torch_version="2.4", onnxruntime_version="1.18", onnx_providers=["CUDAExecutionProvider"],
        disk_free_gb=80.0, disk_total_gb=256.0,
    )
    c_small, d_small = classify_hardware_compatibility(hw_4g, min_ram_gb=2.0, min_vram_gb=0.6, est_size_mb=300.0)
    assert c_small == "recommended"
    assert "3050" not in d_small

    # Model 7B (~4.7GB -> cần ~6.1GB VRAM gồm runtime/context) trên GPU 4GB -> PHẢI là gpu_offload, KHÔNG được là recommended!
    c_7b, _ = classify_hardware_compatibility(hw_4g, min_ram_gb=10.0, min_vram_gb=5.5, est_size_mb=4700.0)
    assert c_7b == "gpu_offload"

    # Máy không có GPU CUDA -> model 3B phải là cpu_only
    hw_cpu = HardwareProfile(
        os_name="Windows 11", cpu_name="Intel", cpu_cores=8,
        ram_total_gb=16.0, ram_available_gb=11.0,
        gpu_name="iGPU", gpu_vendor="CPU-only",
        vram_total_gb=0.0, driver_version="—", cuda_available=False, cuda_version="—",
        torch_version="2.4", onnxruntime_version="1.18", onnx_providers=["CPUExecutionProvider"],
        disk_free_gb=80.0, disk_total_gb=256.0,
    )
    c_cpu, _ = classify_hardware_compatibility(hw_cpu, min_ram_gb=6.0, min_vram_gb=2.6, est_size_mb=1950.0)
    assert c_cpu == "cpu_only"

    # Thiếu ổ cứng -> insufficient
    hw_low_disk = HardwareProfile(
        os_name="Windows 11", cpu_name="Intel", cpu_cores=4,
        ram_total_gb=8.0, ram_available_gb=3.0,
        gpu_name="iGPU", gpu_vendor="CPU-only",
        vram_total_gb=0.0, driver_version="—", cuda_available=False, cuda_version="—",
        torch_version="", onnxruntime_version="", onnx_providers=[],
        disk_free_gb=1.0, disk_total_gb=100.0,
    )
    c_ins, _ = classify_hardware_compatibility(hw_low_disk, min_ram_gb=6.0, min_vram_gb=2.6, est_size_mb=1950.0)
    assert c_ins == "insufficient"


def test_hf_manifest_selects_single_weight_format_no_duplicates() -> None:
    files = [
        {"filename": "config.json", "size_bytes": 1024},
        {"filename": "tokenizer_config.json", "size_bytes": 512},
        {"filename": "sentencepiece.bpe.model", "size_bytes": 4_000_000},
        {"filename": "model.safetensors", "size_bytes": 1_200_000_000},
        {"filename": "pytorch_model.bin", "size_bytes": 1_200_000_000},
    ]
    mf = HuggingFaceProvider.select_minimal_manifest(files)
    assert "model.safetensors" in mf["files"]
    assert "pytorch_model.bin" not in mf["files"]  # Không tải trùng 2 định dạng trọng số!
    assert "sentencepiece.bpe.model" in mf["files"]


def test_http_error_classification_and_secret_redaction() -> None:
    e403 = urllib.error.HTTPError("https://huggingface.co", 403, "Forbidden", {}, None)
    assert "HTTP 403" in classify_http_error(e403, "HuggingFace")
    e429 = urllib.error.HTTPError("https://api.github.com", 429, "Too Many Requests", {}, None)
    assert "HTTP 429" in classify_http_error(e429, "GitHub")
    red = classify_http_error(RuntimeError("failed with hf_SecretToken1234567890"), "HF")
    assert "hf_SecretToken" not in red and "[REDACTED]" in red


def test_smart_model_source_panel_9_columns_and_7_priority_models(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    mgr = ModelSourceManager(models_root=tmp_path / "models")
    assert len(mgr.records) == 7
    expected_ids = {
        "qwen2.5:3b",
        "qwen2.5:7b",
        "gemma2:2b",
        "llama3.2:3b",
        "deepseek-r1:7b",
        "facebook/nllb-200-distilled-600M",
        "Helsinki-NLP/opus-mt-en-vi",
    }
    assert set(mgr.records.keys()) == expected_ids

    panel = SmartModelSourcePanel(mgr)
    assert panel.table.columnCount() == 9
    assert panel.table.rowCount() == 7
    panel.close()
