from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.sub_mask import (
    MASK_MODES,
    MASK_SHAPES,
    SubMaskEngine,
    SubMaskKeyframe,
    SubMaskPresetLibrary,
    SubMaskRegion,
    build_builtin_mask_presets,
    detect_subtitle_regions_in_video,
    export_video_with_sub_masks,
    get_inpaint_model_status,
    get_ocr_model_status,
)
from core.text_engine import TextExportOptions, TextLayer
from ui.widgets.sub_mask_panel import SubMaskPanel
from ui.widgets.tracks_timeline import TracksTimelineWidget


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _make_frame_with_hardsub(w: int = 640, h: int = 360) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGB888)
    img.fill(QColor("#1e293b"))
    p = QPainter(img)
    p.setPen(QColor("#ffffff"))
    f = QFont("Arial", 28)
    f.setBold(True)
    p.setFont(f)
    p.drawText(0, int(h * 0.78), w, int(h * 0.18), 0x84, "HARD SUBTITLE TEST 12345")
    p.end()
    return img


def test_all_13_modes_4_shapes_keyframes_and_presets(qapp, tmp_path: Path):
    engine = SubMaskEngine(prefer_gpu=False)
    base = _make_frame_with_hardsub(320, 180)
    png_file = tmp_path / "overlay.png"
    base.scaled(80, 30).save(str(png_file))

    assert len(MASK_MODES) == 13
    for mode_code, _label in MASK_MODES:
        reg = SubMaskRegion(
            name=mode_code,
            x=0.1,
            y=0.74,
            w=0.8,
            h=0.22,
            mode=mode_code,
            blur_strength=70.0,
            opacity=95.0,
            feather_top=8,
            feather_bottom=8,
            feather_left=8,
            feather_right=8,
            png_path=str(png_file),
            ai_quality="fast",  # dùng MI-GAN thật (nhanh)
            vietsub_text="Phụ đề tiếng Việt mới",
        )
        out = engine.apply_masks_to_qimage(base, [reg], 1000)
        assert not out.isNull() and out.width() == 320 and out.height() == 180

    # 4 hình dạng + Keyframe nội suy + Tự ẩn khi không phát hiện phụ đề
    for shape_code, _sl in MASK_SHAPES:
        reg = SubMaskRegion(shape=shape_code, mode="solid_color", color1="#ff1744")
        out = engine.apply_masks_to_qimage(base, [reg], 500)
        assert not out.isNull()

    kf_reg = SubMaskRegion(
        x=0.1,
        y=0.8,
        w=0.8,
        h=0.15,
        only_when_detected=True,
        detected_intervals=[[1000, 3000]],
        keyframes={"opacity": [SubMaskKeyframe(1000, 0.0), SubMaskKeyframe(3000, 100.0)]},
    )
    assert kf_reg.is_active_at(500) is False
    assert kf_reg.is_active_at(2000) is True
    assert kf_reg.evaluated_rect_and_opacity(2000)[4] == pytest.approx(0.5, abs=0.05)

    # 12 Preset có sẵn + Lưu/Đổi tên/Xóa/Xuất/Nhập JSON
    presets = build_builtin_mask_presets()
    assert len(presets) == 12
    lib = SubMaskPresetLibrary(storage_path=tmp_path / "mask_presets.json")
    cp = lib.save_custom("Mẫu riêng", SubMaskRegion())
    assert lib.rename_custom(cp.preset_id, "Mẫu đã đổi tên") is True
    exp = lib.export_json(tmp_path / "exp_masks.json")
    lib2 = SubMaskPresetLibrary(storage_path=tmp_path / "mask_presets_2.json")
    assert lib2.import_json(exp) >= 1
    assert lib.delete_custom(cp.preset_id) is True


def test_real_ocr_auto_detect_and_ffmpeg_export_16_9_and_9_16(qapp, tmp_path: Path):
    ok_ocr, _ = get_ocr_model_status()
    inp_stat = get_inpaint_model_status()
    assert ok_ocr is True
    assert inp_stat["migan"][0] is True and inp_stat["lama"][0] is True

    engine = AudioEngine()
    ffmpeg = Path(engine._resolve_ffmpeg())

    # Tạo video thật 16:9 (1.2s) có chữ hardsub trắng rõ ở mép dưới
    frame_png = tmp_path / "hardsub_frame.png"
    _make_frame_with_hardsub(640, 360).save(str(frame_png))
    src_16_9 = tmp_path / "src_16_9.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-y", "-loop", "1", "-i", str(frame_png),
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
            "-t", "1.2", "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(src_16_9),
        ],
        capture_output=True,
        check=True,
    )

    # 1. Chạy nhận diện phụ đề tự động bằng PP-OCRv4 DBNet thật
    det = detect_subtitle_regions_in_video(src_16_9, scan_mode="standard", cache_root=tmp_path / "ocr_cache", audio_engine=engine)
    assert det.frames_scanned >= 1
    assert len(det.regions) == 1
    assert det.regions[0].y >= 0.60

    # Chạy lần 2 phải lấy từ disk cache
    det2 = detect_subtitle_regions_in_video(src_16_9, scan_mode="standard", cache_root=tmp_path / "ocr_cache", audio_engine=engine)
    assert det2.from_cache is True

    # 2. Xuất video thật 16:9 với Che Sub + Phụ đề tiếng Việt vẽ ĐÈ lên trên (không bị làm mờ!)
    out_16_9 = tmp_path / "out_chesub_16_9.mp4"
    mask_reg = det.regions[0]
    mask_reg.mode = "solid_color"
    mask_reg.color1 = "#0a0a0f"
    mask_reg.only_when_detected = False
    vi_layer = TextLayer(name="Vietsub", text="PHỤ ĐỀ TIẾNG VIỆT SẮC NÉT", start_ms=0, end_ms=1200, pos_x=0.5, pos_y=0.86, font_family="Arial", font_size=64, color1="#fde047")

    export_video_with_sub_masks(
        video_path=src_16_9,
        regions=[mask_reg],
        output_mp4=out_16_9,
        text_layers=[vi_layer],
        options=TextExportOptions(resolution="720p", fps=24, aspect_ratio="16:9", prefer_gpu=False),
        audio_engine=engine,
    )
    assert out_16_9.exists() and out_16_9.stat().st_size > 6000

    # 3. Xuất video dọc 9:16 (chế độ xem thử 0.6s)
    out_9_16 = tmp_path / "out_chesub_9_16.mp4"
    export_video_with_sub_masks(
        video_path=src_16_9,
        regions=[mask_reg],
        output_mp4=out_9_16,
        options=TextExportOptions(resolution="720p", fps=24, aspect_ratio="9:16", prefer_gpu=False),
        audio_engine=engine,
        preview_start_sec=0.2,
        preview_duration_sec=0.6,
    )
    assert out_9_16.exists() and out_9_16.stat().st_size > 4000

    # 4. Kiểm tra đồng bộ Panel & Track CHE SUB trên Timeline
    panel = SubMaskPanel(preset_storage=tmp_path / "panel_pre.json")
    tracks = TracksTimelineWidget()
    panel.regions_changed.connect(lambda: tracks.load_sub_mask_regions(panel.regions()))
    panel.add_region()
    assert any(t.kind == "M" and t.name == "CHE SUB" for t in tracks.tracks)
