from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from core.uvr_engine import DEVICE_MODES, UVR_MODES, analyze_audio_sample
from core.vr_model_manager import (
    KNOWN_VR_MODEL_PARAMS,
    VR_PRIMARY_STEMS,
    VRModelConfigManager,
    resolve_vr_stem_routing,
)


def test_1_all_13_vr_model_params_and_7_primary_stems_routing():
    assert len(KNOWN_VR_MODEL_PARAMS) == 13
    assert len(VR_PRIMARY_STEMS) == 7

    # primary_stem = Noise -> KHÔNG đưa primary (nhiễu) vào Whisper, phải lấy secondary (No Noise)
    r_noise = resolve_vr_stem_routing("Noise")
    assert r_noise.whisper_input_track == "secondary"
    assert r_noise.role_category == "denoise"
    assert r_noise.allow_default_for_dialogue is False

    # primary_stem = No Piano / No Woodwinds -> không dùng mặc định cho thoại phim
    assert resolve_vr_stem_routing("No Piano").allow_default_for_dialogue is False
    assert resolve_vr_stem_routing("No Woodwinds").allow_default_for_dialogue is False

    # primary_stem = Instrumental -> primary=background, secondary=whisper vocals
    r_inst = resolve_vr_stem_routing("Instrumental")
    assert r_inst.background_track == "primary"
    assert r_inst.whisper_input_track == "secondary"

    # primary_stem = Vocals -> primary=whisper vocals, secondary=background
    r_voc = resolve_vr_stem_routing("Vocals")
    assert r_voc.whisper_input_track == "primary"
    assert r_voc.background_track == "secondary"

    # Karaoke không dùng mặc định cho phim hội thoại
    assert resolve_vr_stem_routing("Vocals", is_karaoke=True).allow_default_for_dialogue is False


def test_2_vr_model_manager_reads_metadata_fields():
    mgr = VRModelConfigManager(models_root=Path("models"))
    st = mgr.get_stats()
    assert st["total_vr_records"] >= 10
    assert st["unique_vr_params"] >= 10
    recs = mgr.build_vr_records()
    assert len(recs) == st["total_vr_records"]
    assert all(r.architecture == "VR Architecture" for r in recs)


def test_3_smart_audio_analyzer_and_8_modes():
    assert len(UVR_MODES) == 8
    assert len(DEVICE_MODES) == 5

    sr = 44100
    # 1. Âm thanh im lặng -> không có lời thoại
    sil = np.zeros((2, sr * 2), dtype=np.float32)
    a_sil = analyze_audio_sample(sil, sr)
    assert a_sil.speech_presence is False

    # 2. Âm thanh có nền nhiễu lớn -> bật recommend_denoise
    rng = np.random.default_rng(42)
    noisy = (rng.normal(0.0, 0.08, size=(2, sr * 2))).astype(np.float32)
    a_noisy = analyze_audio_sample(noisy, sr)
    assert a_noisy.is_noisy is True and a_noisy.recommend_denoise is True


def test_4_unified_ai_model_center_and_ab_panel_ui():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from ui.widgets.ai_audio_separator_panel import AIAudioSeparatorPanel
    from ui.widgets.ai_model_center_dialog import AIModelCenterDialog

    app = QApplication.instance() or QApplication([])
    panel = AIAudioSeparatorPanel(models_root=Path("models"))
    dlg = AIModelCenterDialog(models_root=Path("models"))
    try:
        assert panel.cmb_mode.count() == 8
        assert panel.cmb_device_mode.count() == 5
        assert panel.cmb_preview_sec.count() == 4
        assert dlg.cmb_filter.count() == 14
        # Lọc VR Architecture phải hiện các bản ghi từ vr_model_data.json
        idx_vr = dlg.cmb_filter.findData("arch_vr")
        dlg.cmb_filter.setCurrentIndex(idx_vr)
        app.processEvents()
        assert dlg.table.rowCount() >= 10
    finally:
        panel.close()
        dlg.close()
        app.processEvents()
