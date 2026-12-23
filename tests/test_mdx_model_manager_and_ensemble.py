from __future__ import annotations

import os
import subprocess
from pathlib import Path

from core.mdx_model_manager import (
    MDXModelConfigManager,
    MDXModelMetadata,
    validate_yaml_config,
)
from core.subprocess_utils import no_window_kwargs
from core.uvr_engine import Demo98AudioSeparator, SeparationOptions


def _make_video(path: Path, dur_sec: float = 1.4) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c=0x181822:s=320x180:r=24:d={dur_sec}",
        "-f", "lavfi", "-i", f"sine=frequency=320:duration={dur_sec}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(path),
    ]
    p = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
    assert p.returncode == 0
    return path


def test_1_uvr5_hash_resolver_and_dim_t_single_conversion():
    """Kiểm chứng Hash UVR5 10MB cuối khớp đúng Kim_Vocal_2 & Inst_HQ_3, không lũy thừa 2 hai lần."""
    mgr = MDXModelConfigManager(models_root=Path("models"))
    p_kim = Path("models/audio_sep/mdxnet-models/Kim_Vocal_2.onnx")
    p_inst = Path("models/audio_sep/mdxnet-models/UVR-MDX-NET-Inst_HQ_3.onnx")

    h_kim, m_kim, _ = mgr.resolve_file_metadata(p_kim)
    h_inst, m_inst, _ = mgr.resolve_file_metadata(p_inst)
    assert h_kim == "970b3f9492014d18fefeedfe4773cb42"
    assert m_kim is not None and m_kim.primary_stem == "Vocals" and m_kim.resolved_dim_t == 256
    assert h_inst == "55657dd70583b0fedfba5f67df11d711"
    assert m_inst is not None and m_inst.primary_stem == "Instrumental" and m_inst.resolved_dim_t == 256

    # Nếu mdx_dim_t_set đã là 256 thì KHÔNG lũy thừa 2 hai lần
    meta_already = MDXModelMetadata(model_hash="abcd", mdx_dim_t_set=256)
    assert meta_already.resolved_dim_t == 256


def test_2_unknown_model_message_custom_override_and_yaml_validator(tmp_path: Path):
    """Kiểm tra thông báo khi thiếu metadata, lưu cấu hình thủ công riêng & kiểm tra YAML."""
    mgr = MDXModelConfigManager(models_root=tmp_path / "models")
    unknown_file = tmp_path / "models" / "MDX-Net" / "unknown_model.onnx"
    unknown_file.write_bytes(b"DEMO98_TEST_MODEL_BYTES" * 100)

    h, meta, msg = mgr.resolve_file_metadata(unknown_file)
    assert meta is None
    assert msg == "Chưa tìm thấy cấu hình tương thích cho model này."

    # Bổ sung cấu hình thủ công lưu riêng (không sửa file gốc)
    saved = mgr.save_user_custom_config(h, {
        "display_name": "unknown_model.onnx",
        "mdx_n_fft_scale_set": 6144,
        "mdx_dim_f_set": 3072,
        "mdx_dim_t_set": 8,
        "compensate": 1.035,
        "primary_stem": "Vocals",
    })
    assert saved.resolved_dim_t == 256
    _, meta2, _ = mgr.resolve_file_metadata(unknown_file)
    assert meta2 is not None and meta2.primary_stem == "Vocals"

    # Kiểm tra YAML thiếu vs YAML hợp lệ
    missing_y = validate_yaml_config("model_2_stem_full_band_8k.yaml", mgr.configs_dir)
    assert missing_y.exists is False and "model_2_stem_full_band_8k.yaml" in missing_y.error

    good_y_path = mgr.configs_dir / "mdx23c" / "test_valid.yaml"
    good_y_path.write_text("audio:\n  sample_rate: 44100\n  num_channels: 2\n  chunk_size: 131584\n", encoding="utf-8")
    ok_y = validate_yaml_config("test_valid.yaml", mgr.configs_dir)
    assert ok_y.valid is True and ok_y.sample_rate == 44100 and ok_y.chunk_size == 131584


def test_3_cinematic_separation_and_real_2model_ensemble(tmp_path: Path):
    """Chạy thật AI Cinematic Separation & AI Ensemble (Inst_HQ_3 + Kim_Vocal_2) với 3 phương pháp."""
    sep = Demo98AudioSeparator(models_root=Path("models"))
    vid = _make_video(tmp_path / "cine_test.mp4", dur_sec=1.3)

    # 1. AI Cinematic Separation (tự chuyển 2-track & báo rõ giới hạn khi chưa có Bandit 3-track)
    c_res, c_note = sep.separate_cinematic(vid, tmp_path / "cine_out")
    assert c_res.vocals_wav.is_file() and c_res.background_wav.is_file()
    assert "Bandit" in c_note and abs(c_res.duration_sec - 1.3) < 0.15

    # 2. AI Ensemble kết hợp 2 model thật (Weighted Average & Spectral)
    e_res = sep.separate_ensemble(
        media_path=vid,
        out_dir=tmp_path / "ens_out",
        model_names=["UVR-MDX-NET-Inst_HQ_3.onnx", "Kim_Vocal_2.onnx"],
        weights=[0.55, 0.45],
        method="spectral",
    )
    assert e_res.vocals_wav.is_file() and e_res.background_wav.is_file()
    assert "Ensemble[spectral]" in e_res.model_used
    assert abs(e_res.duration_sec - 1.3) < 0.15


def test_4_ai_model_center_dialog_ui():
    """Kiểm tra giao diện AI MODEL CENTER với 10 bộ lọc và bảng 10 cột."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from ui.widgets.ai_model_center_dialog import AIModelCenterDialog

    app = QApplication.instance() or QApplication([])
    dlg = AIModelCenterDialog(models_root=Path("models"))
    try:
        assert dlg.cmb_filter.count() == 14
        assert dlg.table.columnCount() == 10
        assert dlg.table.rowCount() >= 3
        # Lọc "Model đã cài đặt" phải thấy ít nhất 3 model ONNX thật (Kim_Vocal_2, Inst_HQ_3, htdemucs)
        idx_inst = dlg.cmb_filter.findData("installed")
        dlg.cmb_filter.setCurrentIndex(idx_inst)
        app.processEvents()
        assert dlg.table.rowCount() >= 3
    finally:
        dlg.close()
        app.processEvents()
