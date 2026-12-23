from __future__ import annotations

import os
from pathlib import Path

from core.offline_translate_manager import (
    NLLB_LANG_CODES,
    OFFLINE_TRANSLATION_MODELS,
    TRANSLATION_STYLES,
    VERIFIED_MARIAN_PAIRS,
    OfflineTranslationManager,
    evaluate_hardware_compatibility,
    strip_reasoning_tags,
)


def test_1_all_8_offline_models_specs_and_deepseek_think_filter():
    assert len(OFFLINE_TRANSLATION_MODELS) == 8
    assert len(TRANSLATION_STYLES) == 10
    assert ("en", "vi") in VERIFIED_MARIAN_PAIRS
    assert NLLB_LANG_CODES["vi"] == "vie_Latn"

    # Hy-MT3 7B không dùng 250MB giả và đánh dấu chưa xác minh nguồn tải
    hymt = next(m for m in OFFLINE_TRANSLATION_MODELS if m.id == "hy-mt3-7b")
    assert hymt.source_verified is False
    assert hymt.size_mb == 0.0

    # DeepSeek-R1 phải lọc sạch hoàn toàn thẻ <think>...</think> trước khi xuất phụ đề
    raw_r1 = "<think>\nNgười nói đang chào hỏi, cần dịch tự nhiên.\n</think>\nXin chào, rất vui được gặp bạn!"
    assert strip_reasoning_tags(raw_r1) == "Xin chào, rất vui được gặp bạn!"
    raw_unclosed = "<think>suy luận bị cắt dở..."
    assert strip_reasoning_tags(raw_unclosed) == ""


def test_2_rtx_3050_4gb_hardware_evaluation_with_kv_cache():
    qwen3b = next(m for m in OFFLINE_TRANSLATION_MODELS if m.id == "qwen2.5-3b-q4")
    qwen7b = next(m for m in OFFLINE_TRANSLATION_MODELS if m.id == "qwen2.5-7b-q4")
    hymt = next(m for m in OFFLINE_TRANSLATION_MODELS if m.id == "hy-mt3-7b")

    # RTX 3050 4GB + 16GB RAM: 3B -> Khuyến dùng (ctx 4096), 7B -> Hybrid GPU+RAM (tự giảm ctx xuống 2048)
    lbl3, ctx3 = evaluate_hardware_compatibility(qwen3b, vram_gb=4.0, ram_gb=16.0, backend_available=True)
    assert lbl3.startswith("✓ Khuyến dùng") and ctx3 == 4096

    lbl7, ctx7 = evaluate_hardware_compatibility(qwen7b, vram_gb=4.0, ram_gb=16.0, backend_available=True)
    assert "Hybrid" in lbl7 and ctx7 == 2048

    # Hy-MT3 -> chưa xác minh nguồn tải
    lbl_hy, _ = evaluate_hardware_compatibility(hymt, vram_gb=8.0, ram_gb=32.0, backend_available=True)
    assert "Chưa xác minh" in lbl_hy


def test_3_gguf_import_and_offline_center_ui(tmp_path: Path):
    mgr = OfflineTranslationManager(models_root=tmp_path / "models")
    fake_gguf = tmp_path / "hy-mt3-7b-q4_k_m.gguf"
    fake_gguf.write_bytes(b"GGUF_TEST_BYTES" * 100)
    dest = mgr.import_gguf_file(fake_gguf, model_id="hy-mt3-7b")
    assert dest.is_file()

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from ui.dialogs.offline_translate_center_dialog import OfflineTranslateCenterDialog

    app = QApplication.instance() or QApplication([])
    dlg = OfflineTranslateCenterDialog(models_root=tmp_path / "models")
    try:
        assert dlg.table.columnCount() == 12
        assert dlg.table.rowCount() == 8
    finally:
        dlg.close()
        app.processEvents()
