from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.database import Database
from core.text_engine import (
    AnimationSpec,
    BackgroundSpec,
    FontLibraryManager,
    IN_ANIMATIONS,
    LOOP_ANIMATIONS,
    MARQUEE_MODES,
    OUT_ANIMATIONS,
    PresetLibrary,
    ShadowSpec,
    StrokeSpec,
    TextExportOptions,
    TextKeyframe,
    TextLayer,
    TextRenderer,
    build_builtin_presets,
    evaluate_layer_at,
    export_video_with_text_layers,
    resolve_target_dimensions,
)
from ui.widgets.text_studio import TextStudioPanel, VideoPreviewCanvas
from ui.widgets.tracks_timeline import TracksTimelineWidget


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def _count_non_transparent(img: QImage) -> int:
    """Đếm số pixel có alpha > 10 để xác nhận chữ thực sự được vẽ."""
    w, h = img.width(), img.height()
    ptr = img.constBits()
    raw = bytes(ptr[: w * h * 4])
    # Format_RGBA8888: byte thứ 4 (index 3) là alpha
    return sum(1 for i in range(3, len(raw), 4) if raw[i] > 10)


def _create_sample_video(ffmpeg: Path, out_mp4: Path, size: str = "640x360", duration_s: float = 1.5) -> Path:
    cmd = [
        str(ffmpeg),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x111827:s={size}:d={duration_s}:r=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0 and out_mp4.exists(), f"Không tạo được video test: {res.stderr[-300:]}"
    return out_mp4


def test_presets_count_and_json_roundtrip(qapp, tmp_path: Path):
    presets = build_builtin_presets()
    assert len(presets) >= 60, f"Cần tối thiểu 60 mẫu chữ, hiện có {len(presets)}"
    categories = {p.category for p in presets}
    assert len(categories) >= 18

    lib = PresetLibrary(storage_path=tmp_path / "custom_presets.json")
    renderer = TextRenderer()
    # Render thử thumbnail thật cho 6 mẫu đại diện
    for p in presets[:6]:
        pix = renderer.render_preset_thumbnail(p)
        assert not pix.isNull() and pix.width() > 0

    layer = TextLayer(name="Mẫu riêng", text="Thử nghiệm tiếng Việt")
    lib.save_custom_from_layer("Mẫu Custom Test", "Review phim", layer)
    export_file = tmp_path / "exported.json"
    lib.export_json(export_file)
    assert export_file.exists()

    lib2 = PresetLibrary(storage_path=tmp_path / "custom_presets_2.json")
    imported = lib2.import_json(export_file)
    assert imported >= 1


def test_vietnamese_unicode_effects_and_marquee_render(qapp):
    renderer = TextRenderer()
    layer = TextLayer(
        name="Tiếng Việt",
        text="Tiếng Việt đầy đủ dấu: Ắ Ă Â Đ Ê Ô Ơ Ư ỹ ệ ộ!",
        font_family="Arial",
        font_size=64.0,
        start_ms=0,
        end_ms=5000,
        color_mode="linear",
        color1="#fde047",
        color2="#f43f5e",
        strokes=[
            StrokeSpec(enabled=True, color="#000000", width=5.0, position="outer"),
            StrokeSpec(enabled=True, color="#ffffff", width=2.0, position="inner"),
        ],
        shadow=ShadowSpec(enabled=True, style="long", color="#000000", distance=8.0),
        background=BackgroundSpec(enabled=True, style="glass", color="#1e1b4b", opacity=0.75),
        art_effect="neon",
    )
    img = renderer.render_rgba_image([layer], 1000, 640, 360)
    assert _count_non_transparent(img) > 1500

    # Kiểm tra toàn bộ 13 kiểu chữ chạy Marquee đều render mượt và dịch chuyển theo thời gian
    layer.marquee.enabled = True
    layer.marquee.bar_enabled = True
    layer.marquee.bar_title = "TIN NÓNG"
    for mode_code, _label in MARQUEE_MODES:
        layer.marquee.mode = mode_code
        img_t1 = renderer.render_rgba_image([layer], 300, 640, 360)
        img_t2 = renderer.render_rgba_image([layer], 1500, 640, 360)
        assert _count_non_transparent(img_t1) > 200
        if mode_code in {"rtl", "ltr", "continuous", "breaking_news", "led", "pingpong", "btt", "credits"}:
            # Vị trí pixel phải thay đổi giữa 2 mốc thời gian
            b1 = bytes(img_t1.constBits()[: 640 * 360 * 4])
            b2 = bytes(img_t2.constBits()[: 640 * 360 * 4])
            assert b1 != b2, f"Marquee mode {mode_code} không chuyển động!"


def test_combined_animations_keyframes_and_scrubbing():
    layer = TextLayer(
        text="Hiệu ứng kết hợp IN + LOOP + OUT",
        start_ms=1000,
        end_ms=6000,
        anim_in=AnimationSpec(name="slide_left", duration_ms=600, easing="ease_out"),
        anim_loop=AnimationSpec(name="pulse", duration_ms=1000, intensity=1.2),
        anim_out=AnimationSpec(name="fade_out", duration_ms=500, easing="ease_in"),
        keyframes={
            "pos_x": [TextKeyframe(1000, 0.2), TextKeyframe(6000, 0.8)],
            "rotation": [TextKeyframe(1000, 0.0), TextKeyframe(6000, 90.0)],
        },
    )
    # Trước thời điểm xuất hiện -> ẩn
    assert evaluate_layer_at(layer, 500, 1280, 720).visible is False
    # Tua tới giữa clip -> pos_x ở giữa 0.2..0.8 và rotation ~ 45°
    st_mid_1 = evaluate_layer_at(layer, 3500, 1280, 720)
    assert st_mid_1.visible is True
    assert 0.45 <= st_mid_1.pos_x <= 0.55
    assert 40.0 <= st_mid_1.rotation <= 50.0
    # Tua ra cuối rồi tua ngược lại cùng thời điểm -> trạng thái phải khớp tuyệt đối (deterministic scrubbing)
    _ = evaluate_layer_at(layer, 5900, 1280, 720)
    st_mid_2 = evaluate_layer_at(layer, 3500, 1280, 720)
    assert st_mid_1 == st_mid_2
    assert len(IN_ANIMATIONS) >= 20 and len(LOOP_ANIMATIONS) >= 17 and len(OUT_ANIMATIONS) >= 13


def test_panel_crud_undo_redo_and_timeline_sync(qapp):
    panel = TextStudioPanel()
    canvas = VideoPreviewCanvas(renderer=panel.renderer)
    tracks = TracksTimelineWidget()

    panel.layers_changed.connect(lambda: (canvas.set_layers(panel.layers()), tracks.load_text_layers(panel.layers())))

    ly1 = panel.add_layer("Dòng một tiếng Việt", name="Lớp 1", start_ms=0, end_ms=4000)
    assert len(panel.layers()) == 1
    panel.duplicate_layer(ly1.layer_id)
    assert len(panel.layers()) == 2
    assert sum(len(t.clips) for t in tracks.tracks if t.kind == "T") == 2

    panel.delete_layer(ly1.layer_id)
    assert len(panel.layers()) == 1
    panel.undo()
    assert len(panel.layers()) == 2
    panel.redo()
    assert len(panel.layers()) == 1


def test_sqlite_persistence_roundtrip(tmp_path: Path):
    db = Database(tmp_path / "test_text.db")
    ly = TextLayer(
        name="Review Hook",
        text="Cú twist cuối phim khiến khán giả ngỡ ngàng!",
        start_ms=500,
        end_ms=7500,
        font_family="Arial",
        font_size=72.0,
        color_mode="rainbow",
        art_effect="3d_extrude",
        keyframes={"opacity": [TextKeyframe(500, 0.0), TextKeyframe(1500, 100.0)]},
    )
    ly.marquee.enabled = True
    ly.marquee.mode = "breaking_news"
    ly.karaoke.enabled = True
    ly.karaoke.bilingual_enabled = True
    ly.karaoke.secondary_text = "The plot twist shocked everyone!"

    db.save_text_layers(42, [ly])
    loaded_dicts = db.load_text_layers(42)
    assert len(loaded_dicts) == 1
    restored = TextLayer.from_dict(loaded_dicts[0])
    assert restored.text == ly.text
    assert restored.art_effect == "3d_extrude"
    assert restored.marquee.enabled is True and restored.marquee.mode == "breaking_news"
    assert restored.karaoke.bilingual_enabled is True and restored.karaoke.secondary_text == ly.karaoke.secondary_text
    assert len(restored.keyframes["opacity"]) == 2


def test_real_ffmpeg_export_horizontal_vertical_and_preview_match(qapp, tmp_path: Path):
    engine = AudioEngine()
    ffmpeg_exe = Path(engine._resolve_ffmpeg())
    renderer = TextRenderer()

    # 1. Tạo video ngang 16:9 (640x360, 1.2s) và xuất thực tế kèm 2 lớp văn bản (Tiêu đề + Chữ chạy)
    src_h = _create_sample_video(ffmpeg_exe, tmp_path / "src_h.mp4", size="640x360", duration_s=1.2)
    ly_title = TextLayer(
        name="Tiêu đề",
        text="REVIEW PHIM ĐỈNH CAO",
        start_ms=0,
        end_ms=1200,
        pos_x=0.5,
        pos_y=0.45,
        font_family="Arial",
        font_size=90.0,
        color1="#fde047",
        strokes=[StrokeSpec(enabled=True, color="#000000", width=6.0)],
        art_effect="3d_extrude",
    )
    ly_mq = TextLayer(
        name="Ticker",
        text="ĐĂNG KÝ KÊNH HVSUB ĐỂ XEM PHẦN TIẾP THEO",
        start_ms=0,
        end_ms=1200,
        font_family="Arial",
        font_size=42.0,
        color1="#ffffff",
    )
    ly_mq.marquee.enabled = True
    ly_mq.marquee.mode = "breaking_news"
    ly_mq.marquee.bar_title = "TIN NÓNG"

    out_h = tmp_path / "out_h.mp4"
    export_video_with_text_layers(
        video_path=src_h,
        layers=[ly_title, ly_mq],
        output_mp4=out_h,
        options=TextExportOptions(resolution="720p", fps=24, aspect_ratio="16:9", prefer_gpu=False),
        audio_engine=engine,
        renderer=renderer,
    )
    assert out_h.exists() and out_h.stat().st_size > 8000

    # Trích 1 khung hình tại t=0.5s từ video đã xuất ra và so sánh với Preview (1280x720)
    frame_png = tmp_path / "exported_frame.png"
    subprocess.run(
        [str(ffmpeg_exe), "-y", "-ss", "0.5", "-i", str(out_h), "-vframes", "1", str(frame_png)],
        capture_output=True,
        check=True,
    )
    exported_img = QImage(str(frame_png))
    assert not exported_img.isNull() and exported_img.width() == 1280 and exported_img.height() == 720

    # Kiểm tra các pixel vàng của chữ tiêu đề thực sự xuất hiện ở vùng giữa video đã xuất (khớp Preview)
    preview_img = renderer.render_rgba_image([ly_title, ly_mq], 500, 1280, 720)
    assert _count_non_transparent(preview_img) > 5000
    yellow_hits = 0
    for y in range(250, 420, 4):
        for x in range(250, 1030, 4):
            c = exported_img.pixelColor(x, y)
            if c.red() > 190 and c.green() > 160 and c.blue() < 120:
                yellow_hits += 1
    assert yellow_hits > 120, f"Khung hình xuất ra thiếu chữ tiêu đề màu vàng (yellow_hits={yellow_hits})"

    # 2. Kiểm tra xuất video dọc 9:16
    src_v = _create_sample_video(ffmpeg_exe, tmp_path / "src_v.mp4", size="360x640", duration_s=0.8)
    out_v = tmp_path / "out_v.mp4"
    export_video_with_text_layers(
        video_path=src_v,
        layers=[ly_title],
        output_mp4=out_v,
        options=TextExportOptions(resolution="720p", fps=24, aspect_ratio="9:16", prefer_gpu=False),
        audio_engine=engine,
        renderer=renderer,
    )
    assert out_v.exists() and out_v.stat().st_size > 5000
    assert resolve_target_dimensions(1920, 1080, "4K", "16:9") == (3840, 2160)
    assert resolve_target_dimensions(1920, 1080, "2K", "9:16") == (1440, 2560)
    assert resolve_target_dimensions(1920, 1080, "1080p", "4:5") == (1080, 1350)


def test_multi_layer_render_performance(qapp):
    renderer = TextRenderer()
    layers = [
        TextLayer(
            name=f"Lớp {i}",
            text=f"Lớp chữ thứ {i} — Tiếng Việt sắc nét",
            pos_x=0.5,
            pos_y=0.08 + i * 0.075,
            font_family="Arial",
            font_size=36.0,
            start_ms=0,
            end_ms=10_000,
            z_index=i,
        )
        for i in range(12)
    ]
    t0 = time.perf_counter()
    img = renderer.render_rgba_image(layers, 1200, 1280, 720)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert _count_non_transparent(img) > 3000
    assert elapsed_ms < 2500.0, f"Render 12 lớp quá chậm: {elapsed_ms:.1f}ms"
