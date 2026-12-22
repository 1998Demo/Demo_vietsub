from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.color_grade import (
    BLEND_MODES,
    CURVE_PRESETS,
    HSL_BANDS,
    MOTION_FX_CATALOG,
    PRESET_CATEGORIES,
    ColorGradeEngine,
    ColorGradeStack,
    ColorKeyframe,
    MotionFXItem,
    build_builtin_color_presets,
    compute_video_scopes,
    export_cube_lut,
    export_video_with_full_pipeline,
    get_ai_enhance_model_status,
    load_lut_file,
)
from core.sub_mask import SubMaskRegion
from core.text_engine import TextExportOptions, TextLayer
from ui.widgets.color_grade import ColorFilterPanel
from ui.widgets.tracks_timeline import TracksTimelineWidget


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _sample_rgb_image(w: int = 160, h: int = 90) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGB888)
    img.fill(QColor("#2c3e50"))
    p = QPainter(img)
    p.fillRect(10, 10, 50, 70, QColor("#e8b08a"))  # vùng da mẫu
    p.fillRect(70, 10, 40, 70, QColor("#38bdf8"))  # bầu trời xanh
    p.fillRect(115, 10, 35, 70, QColor("#ef4444"))  # đỏ
    p.end()
    return img


def test_84_unique_presets_and_zero_intensity_identity(qapp):
    presets = build_builtin_color_presets()
    assert len(presets) >= 80
    assert {p.category for p in presets} == set(PRESET_CATEGORIES)
    # Xác nhận KHÔNG có 2 Preset trùng bộ thông số
    sigs = [p.signature() for p in presets]
    assert len(sigs) == len(set(sigs)), "Phát hiện Preset bị trùng bộ thông số!"

    eng = ColorGradeEngine()
    img = _sample_rgb_image()

    # Cường độ 0% phải trả về nguyên ảnh gốc
    st0 = ColorGradeStack(enabled=True, preset_id="cin_03", preset_intensity=0.0)
    out0 = eng.apply_to_qimage(img, st0, time_ms=0)
    assert out0.pixelColor(80, 40) == img.pixelColor(80, 40)

    # Cường độ 100% phải thay đổi màu thực sự
    st100 = ColorGradeStack(enabled=True, preset_id="bw_01", preset_intensity=100.0)
    out100 = eng.apply_to_qimage(img, st100, time_ms=0)
    c_red = out100.pixelColor(130, 40)
    assert abs(c_red.red() - c_red.green()) <= 3 and abs(c_red.green() - c_red.blue()) <= 3

    # Thumbnail mẫu
    th = eng.render_preset_thumbnail(img, presets[0])
    assert not th.isNull() and th.width() > 0


def test_hsl_curves_wheels_lut_beauty_fx_mask_keyframes_and_scopes(qapp, tmp_path: Path):
    eng = ColorGradeEngine()
    img = _sample_rgb_image()

    # 1. Xuất & nhập lại 3D LUT (.cube) thật
    st_warm = ColorGradeStack()
    st_warm.basic.temperature = 35.0
    st_warm.basic.contrast = 18.0
    cube_path = export_cube_lut(lambda pts: eng.apply_to_rgb_float(pts, st_warm, 0), tmp_path / "warm.cube", size=9)
    lut = load_lut_file(cube_path)
    assert lut.size == 9

    # 2. Kết hợp HSL + Curves + Wheels + LUT + Beauty + Motion FX (seed ổn định) + Mask + Keyframes
    st = ColorGradeStack()
    st.hsl.bands["blue"].hue = 15.0
    st.hsl.bands["blue"].saturation = 25.0
    st.curves.rgb = CURVE_PRESETS["S-Curve"]
    st.wheels.lift.b = 0.08
    st.wheels.gain.r = 0.10
    st.lut.enabled = True
    st.lut.lut_path = str(cube_path)
    st.lut.intensity = 80.0
    st.beauty.enabled = True
    st.beauty.smooth = 60.0
    st.beauty.brighten = 25.0
    st.effects = [
        MotionFXItem(effect_id="glow", name="Glow", intensity=45.0, blend_mode="screen", seed=77),
        MotionFXItem(effect_id="rain", name="Mưa rơi", intensity=50.0, seed=99),
        MotionFXItem(effect_id="cinematic_bars", name="Cinematic Bars", intensity=100.0),
    ]
    st.mask.enabled = True
    st.mask.shape = "ellipse"
    st.keyframes["brightness"] = [ColorKeyframe(0, -10.0), ColorKeyframe(2000, 20.0)]
    st.ai_enhance.enabled = True
    st.ai_enhance.auto_wb = True
    st.ai_enhance.low_light = 20.0

    out_a = eng.apply_to_qimage(img, st, time_ms=1000)
    out_b = eng.apply_to_qimage(img, st, time_ms=1000)
    assert not out_a.isNull()
    # Seed ổn định -> 2 lần render cùng mốc thời gian phải khớp tuyệt đối
    assert bytes(out_a.constBits()[: 160 * 90 * 3]) == bytes(out_b.constBits()[: 160 * 90 * 3])

    # Scopes & AI model status
    scopes = compute_video_scopes(out_a)
    assert "r_hist" in scopes and "luma_cols" in scopes
    status = get_ai_enhance_model_status()
    assert status["auto_color_dsp"][0] == "ready"
    assert len(HSL_BANDS) == 8 and len(BLEND_MODES) == 9 and len(MOTION_FX_CATALOG) >= 40


def test_filter_panel_15_sliders_group_reset_undo_and_real_ffmpeg_export(qapp, tmp_path: Path):
    panel = ColorFilterPanel()
    # Đúng 15 thông số, tất cả mặc định bằng 0
    assert len(panel._rows) == 15
    assert all(r.value() == 0 for r in panel._rows.values())
    assert panel.stack().basic.is_neutral() is True

    # Thiết lập đúng giá trị ảnh mẫu: Sắc nét +38, Độ rõ +27, Hạt phim +25, Làm mềm 0, Viền tối 0
    panel._rows["temperature"].setValue(18, emit_signal=True)
    panel._rows["exposure"].setValue(-12, emit_signal=True)
    panel._rows["sharpen"].setValue(38, emit_signal=True)
    panel._rows["clarity"].setValue(27, emit_signal=True)
    panel._rows["grain"].setValue(25, emit_signal=True)
    panel._rows["softness"].setValue(20, emit_signal=True)
    panel._rows["vignette"].setValue(30, emit_signal=True)

    assert panel._rows["sharpen"].val_edit.text() == "+38"
    assert panel._rows["clarity"].val_edit.text() == "+27"
    assert panel._rows["grain"].val_edit.text() == "+25"
    assert panel._rows["exposure"].val_edit.text() == "-12"

    # Reset riêng nhóm HIỆU ỨNG -> KHÔNG ảnh hưởng MÀU SẮC và ÁNH SÁNG
    panel.reset_group(["sharpen", "clarity", "grain", "softness", "vignette"])
    assert panel._rows["sharpen"].value() == 0
    assert panel._rows["temperature"].value() == 18
    assert panel._rows["exposure"].value() == -12

    # Undo khôi phục lại nhóm HIỆU ỨNG
    panel.undo()
    assert panel._rows["sharpen"].value() == 38
    panel.redo()
    assert panel._rows["sharpen"].value() == 0

    # Xuất video MP4 thật với thông số ảnh mẫu (Sắc nét +38, Độ rõ +27, Hạt phim +25) + Chữ vàng giữ nguyên màu
    eng = AudioEngine()
    ffmpeg = Path(eng._resolve_ffmpeg())
    src = tmp_path / "src_color.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=0.8",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(src),
        ],
        capture_output=True,
        check=True,
    )
    panel._rows["sharpen"].setValue(38, emit_signal=True)
    panel._rows["clarity"].setValue(27, emit_signal=True)
    panel._rows["grain"].setValue(25, emit_signal=True)
    vi_text = TextLayer(name="Sub", text="CHỮ VÀNG GIỮ NGUYÊN MÀU", start_ms=0, end_ms=1000, pos_x=0.5, pos_y=0.5, font_family="Arial", font_size=80, color1="#fde047")

    out_mp4 = tmp_path / "out_15params.mp4"
    export_video_with_full_pipeline(
        video_path=src,
        output_mp4=out_mp4,
        color_stack=panel.stack(),
        text_layers=[vi_text],
        options=TextExportOptions(resolution="720p", fps=24, aspect_ratio="16:9", prefer_gpu=False),
        audio_engine=eng,
    )
    assert out_mp4.exists() and out_mp4.stat().st_size > 5000
