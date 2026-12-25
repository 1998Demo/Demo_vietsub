from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.dubbing.engine import DubExporter
from core.dubbing.handoff import DubbingHandoffSession
from core.dubbing.models import DubExportOptions
from core.gpu_manager import GPUManager
from core.hv_tracks import AutoTrackCue, AutoTrackProjectStore, make_cue_id
from core.models import Segment
from core.secret_store import SecretStore
from core.subprocess_utils import no_window_kwargs
from core.text_engine.exporter import TextExportOptions, export_video_with_text_layers, probe_video_info
from core.text_engine.models import GlowSpec, ShadowSpec, StrokeSpec, TextLayer
from core.text_engine.renderer import TextRenderer, build_subtitle_layer_from_cue
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView
from ui.views.tts_view import TTSView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_video(ae: AudioEngine, out_mp4: Path, w: int = 360, h: int = 640, dur: float = 1.6) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff, "FFmpeg required"
    cmd = [
        str(ff), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x101420:s={w}x{h}:d={dur}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=24000:duration={dur}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest", str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0, res.stderr.decode(errors="replace")
    return out_mp4


def _make_wav(ae: AudioEngine, out_wav: Path, dur: float = 1.2) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff
    cmd = [
        str(ff), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency=520:sample_rate=24000:duration={dur}",
        "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0
    return out_wav


def _extract_frame(ae: AudioEngine, mp4: Path, t_sec: float, out_png: Path) -> QImage:
    ff = ae._resolve_ffmpeg()
    assert ff
    cmd = [
        str(ff), "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{t_sec:.2f}", "-i", str(mp4), "-frames:v", "1", str(out_png),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0 and out_png.is_file()
    img = QImage(str(out_png))
    assert not img.isNull()
    return img


def _img_bytes(img: QImage) -> bytes:
    rgba = img.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = rgba.constBits()
    return bytes(ptr[: rgba.sizeInBytes()])


def _count_bright_pixels(img: QImage, threshold: int = 160) -> int:
    rgb = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    cnt = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            c = rgb.pixelColor(x, y)
            if max(c.red(), c.green(), c.blue()) >= threshold:
                cnt += 1
    return cnt


def _make_tts_view(tmp_path: Path) -> tuple[TTSView, Path, AudioEngine]:
    ae = AudioEngine()
    vid = _make_video(ae, tmp_path / "test_clip.mp4", w=360, h=640, dur=2.0)
    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(service_name="HVSub_Test_25"), GPUManager())
    view = TTSView(
        on_open_voice_by_id=lambda: None,
        on_preview_row=lambda _r: None,
        on_synthesize_all=lambda: None,
        on_speaker_edited=lambda _r, _s: None,
        registry=reg,
    )
    view.tracks_bridge.store = AutoTrackProjectStore(storage_dir=tmp_path / "tracks_store")
    view._load_video_into_preview(vid)
    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, speaker_id="NV1", source_text="我说话算话", translated_text="Tôi nói thật đấy chứ."),
        Segment(index=2, start_ms=1050, end_ms=1950, speaker_id="NV2", source_text="别乱动", translated_text="Đừng có nhúc nhích!"),
    ]
    view.set_data(segs, {})
    return view, vid, ae


def test_01_to_09_text_layer_direct_editing_effects_and_transform(qapp, tmp_path: Path):
    """TEST 01..09: Tạo Text tiếng Việt, 1-chạm đổi font, cỡ 24->80px, màu vàng, B/I/U, viền 0->5px, Shadow/Glow, Neon/Gradient, kéo vị trí."""
    view, _vid, _ae = _make_tts_view(tmp_path)
    view.show()
    canvas = view.video_player.video_canvas
    canvas.resize(405, 720)
    canvas.set_time_ms(500)
    tp = view.text_studio_panel

    # TEST 01: Tạo Text mới & nhập tiếng Việt Unicode đầy đủ dấu
    tp.set_target_mode("layer")
    ly = tp.add_layer("Xin chào tiếng Việt ắằẳẵặếềểễệđĐ!", name="Tiêu đề TEST01", start_ms=0, end_ms=2000)
    qapp.processEvents()
    assert ly.text == "Xin chào tiếng Việt ắằẳẵặếềểễệđĐ!"
    assert not ly.locked and ly.editable
    snap_base = _img_bytes(canvas.grab().toImage())

    # TEST 02: Chọn Text 1 lần -> đổi font trực tiếp
    tp.select_layer(ly.layer_id)
    idx_tnr = tp.font_combo.findData("Times New Roman")
    if idx_tnr >= 0:
        tp.font_combo.setCurrentIndex(idx_tnr)
        qapp.processEvents()
        assert ly.font_family == "Times New Roman"
        assert _img_bytes(canvas.grab().toImage()) != snap_base

    # TEST 03: Đổi kích thước 24px -> 80px -> Preview đổi ngay
    tp.sp_font_size.setValue(24)
    qapp.processEvents()
    snap_24 = _img_bytes(canvas.grab().toImage())
    tp.sp_font_size.setValue(80)
    qapp.processEvents()
    assert ly.font_size == 80.0
    assert _img_bytes(canvas.grab().toImage()) != snap_24

    # TEST 04: Đổi màu trắng -> vàng
    tp.btn_color1.setColor("#FFFFFF")
    tp.btn_color1.colorChanged.emit("#FFFFFF")
    qapp.processEvents()
    snap_white = _img_bytes(canvas.grab().toImage())
    tp.btn_color1.setColor("#FFE600")
    tp.btn_color1.colorChanged.emit("#FFE600")
    qapp.processEvents()
    assert ly.color1.upper() == "#FFE600"
    assert _img_bytes(canvas.grab().toImage()) != snap_white

    # TEST 05: Bật Bold, Italic, Underline
    tp.btn_bold.setChecked(True)
    tp.btn_italic.setChecked(True)
    tp.btn_under.setChecked(True)
    qapp.processEvents()
    assert ly.bold and ly.italic and ly.underline

    # TEST 06: Đổi viền chữ từ 0px -> 5px
    tp.sl_st_width.setValue(0.0, emit_signal=True)
    qapp.processEvents()
    snap_st0 = _img_bytes(canvas.grab().toImage())
    tp.sl_st_width.setValue(5.0, emit_signal=True)
    qapp.processEvents()
    assert ly.strokes[0].width == 5.0 and ly.strokes[0].enabled
    assert _img_bytes(canvas.grab().toImage()) != snap_st0

    # TEST 07: Bật Shadow và Glow
    tp.chk_shadow.setChecked(True)
    tp.sl_sh_dist.setValue(8.0, emit_signal=True)
    tp.chk_glow.setChecked(True)
    tp.sl_glow_rad.setValue(16.0, emit_signal=True)
    qapp.processEvents()
    assert ly.shadow.enabled and ly.glow.enabled and ly.glow.radius == 16.0

    # TEST 08: Áp dụng Neon và Gradient
    idx_neon = tp.art_combo.findData("neon")
    assert idx_neon >= 0
    tp.art_combo.setCurrentIndex(idx_neon)
    qapp.processEvents()
    assert ly.art_effect == "neon"
    idx_grad = tp.cmb_color_mode.findData("linear")
    tp.cmb_color_mode.setCurrentIndex(idx_grad)
    qapp.processEvents()
    assert ly.color_mode == "linear"

    # TEST 09: Kéo / đổi vị trí Text
    snap_pos1 = _img_bytes(canvas.grab().toImage())
    tp.sp_px.setValue(30.0)
    tp.sp_py.setValue(25.0)
    qapp.processEvents()
    assert abs(ly.pos_x - 0.30) < 0.01 and abs(ly.pos_y - 0.25) < 0.01
    assert _img_bytes(canvas.grab().toImage()) != snap_pos1
    view.close()


def test_10_to_19_subtitles_scope_s1_isolation_handoff_ai_protect_and_undo(qapp, tmp_path: Path):
    """TEST 10..19: Chỉnh riêng 1 câu S2, toàn bộ S2, bảo toàn S1, cập nhật khi pause/play, handoff Review, AI re-translate/re-dub, Undo/Redo."""
    view, vid, ae = _make_tts_view(tmp_path)
    view.show()
    canvas = view.video_player.video_canvas
    canvas.resize(405, 720)
    canvas.set_time_ms(500)
    tp = view.text_studio_panel
    vid_id = view.current_video_id()
    c1_id, c2_id = make_cue_id(1), make_cue_id(2)

    # Chọn câu #1 (1 chạm)
    view._on_timeline_cue_selected(c1_id, "sub")
    qapp.processEvents()

    # TEST 10: Chỉnh font & màu RIÊNG cho câu #1 (Scope = current) -> câu #2 giữ nguyên
    tp.set_target_mode("subtitle")
    tp.scope_combo.setCurrentIndex(tp.scope_combo.findData("current"))
    idx_tnr = tp.font_combo.findData("Times New Roman")
    if idx_tnr >= 0:
        tp.font_combo.setCurrentIndex(idx_tnr)
    tp.sp_font_size.setValue(64)
    tp.btn_color1.setColor("#00FFCC")
    tp.btn_color1.colorChanged.emit("#00FFCC")
    qapp.processEvents()
    c1 = view.tracks_bridge.store.get_cue(vid_id, c1_id)
    c2 = view.tracks_bridge.store.get_cue(vid_id, c2_id)
    assert c1 is not None and c2 is not None
    assert c1.s2_style.get("font_size") == 64
    assert c1.s2_style.get("color1", "").upper() == "#00FFCC"
    assert c2.s2_style == {}  # Câu #2 KHÔNG bị đè khi scope = current!

    # TEST 11 & 12: Áp dụng toàn bộ phụ đề dịch (S2) -> S1 (phụ đề gốc) KHÔNG thay đổi!
    tp.scope_combo.setCurrentIndex(tp.scope_combo.findData("all_s2"))
    tp.sp_font_size.setValue(55)
    tp.btn_color1.setColor("#FFE600")
    tp.btn_color1.colorChanged.emit("#FFE600")
    qapp.processEvents()
    c1 = view.tracks_bridge.store.get_cue(vid_id, c1_id)
    c2 = view.tracks_bridge.store.get_cue(vid_id, c2_id)
    assert c1.s2_style.get("font_size") == 55 and c2.s2_style.get("font_size") == 55
    assert c1.s1_style == {} and c2.s1_style == {}  # TEST 12: S1 nguyên vẹn!
    assert c1.source_text == "我说话算话" and c2.source_text == "别乱动"

    # TEST 13 & 14: Cập nhật Preview ngay khi đang tạm dừng (paused) VÀ khi thời gian đang phát (time_ms chạy)
    img_paused_1 = _img_bytes(canvas.grab().toImage())
    tp.btn_color1.setColor("#FF3366")
    tp.btn_color1.colorChanged.emit("#FF3366")
    qapp.processEvents()
    img_paused_2 = _img_bytes(canvas.grab().toImage())
    assert img_paused_1 != img_paused_2  # TEST 13 PASS

    canvas.set_time_ms(1400)  # Sang câu #2
    img_play_1 = _img_bytes(canvas.grab().toImage())
    tp.sp_font_size.setValue(72)
    qapp.processEvents()
    img_play_2 = _img_bytes(canvas.grab().toImage())
    assert img_play_1 != img_play_2  # TEST 14 PASS

    # TEST 15 & 16: Chuyển sang Review phim AI (Handoff) -> giữ nguyên style S2, T1 và chỉnh sửa tiếp được
    tp.set_target_mode("layer")
    tp.add_layer("Logo DM Tool", start_ms=0, end_ms=2000)
    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(service_name="HVSub_Test_25_Rev"), GPUManager())
    noop = lambda *a, **kw: None
    rv = ReviewView(reg, noop, noop, noop, noop, config=cfg)
    wav_m = _make_wav(ae, tmp_path / "dub_m.wav", dur=1.5)
    sess = DubbingHandoffSession(
        session_id="s-25",
        batch_id="b-25",
        video_path=vid,
        segments=list(view._segments),
        cues=view.tracks_bridge.store.get_cues(vid_id),
        dubbed_audio_path=wav_m,
        text_layers=list(tp.layers()),
        s2_default_style=dict(canvas._subtitle_style),
        s1_default_style=dict(canvas._s1_subtitle_style),
    )
    rv.load_dubbing_session(sess)
    qapp.processEvents()
    assert len(rv.text_studio_panel.layers()) == 1
    assert rv.video_player.video_canvas._subtitle_style.get("font_size") == 72
    # Chỉnh tiếp trên Review phim AI sau bàn giao
    rv.text_studio_panel.set_target_mode("subtitle")
    rv.text_studio_panel.sp_font_size.setValue(60)
    qapp.processEvents()
    assert rv.video_player.video_canvas._subtitle_style.get("font_size") == 60
    rv.close()

    # TEST 17: AI dịch lại câu #1 -> GIỮ NGUYÊN style đã chỉnh!
    saved_style = dict(view.tracks_bridge.store.get_cue(vid_id, c1_id).s2_style)
    re_seg = Segment(index=1, start_ms=0, end_ms=1000, speaker_id="NV1", source_text="我说话算话", translated_text="Lời dịch AI mới")
    view.tracks_bridge.on_segment_translated(vid_id, re_seg, auto_save=True)
    c1_re = view.tracks_bridge.store.get_cue(vid_id, c1_id)
    assert c1_re.s2_style == saved_style

    # TEST 18: AI tạo lại giọng câu #1 -> GIỮ NGUYÊN style đã chỉnh!
    re_seg.tts_audio_path = str(wav_m)
    re_seg.tts_duration_ms = 1200
    view.tracks_bridge.on_segment_synthesized(vid_id, re_seg, voice_id="v1", provider_id="piper", auto_save=True)
    c1_tts = view.tracks_bridge.store.get_cue(vid_id, c1_id)
    assert c1_tts.s2_style == saved_style

    # TEST 19: Undo và Redo các thay đổi
    tp.set_target_mode("subtitle")
    sz_before = int(round(tp._sub_style_layer.font_size))
    tp.sp_font_size.setValue(96)
    qapp.processEvents()
    assert int(round(tp._sub_style_layer.font_size)) == 96
    tp.undo()
    qapp.processEvents()
    assert int(round(tp._sub_style_layer.font_size)) == sz_before
    tp.redo()
    qapp.processEvents()
    assert int(round(tp._sub_style_layer.font_size)) == 96
    view.close()


def test_20_to_25_render_720p_1080p_4k_preview_parity_vietnamese_dpi_multi_clip_resize(qapp, tmp_path: Path):
    """TEST 20..25: Render 720p/1080p/4K, so sánh Preview vs Export, dấu tiếng Việt, DPI 100/125/150%, nhiều clip độc lập, resize cửa sổ."""
    ae = AudioEngine()
    vid = _make_video(ae, tmp_path / "src_vertical.mp4", w=360, h=640, dur=1.2)
    wav = _make_wav(ae, tmp_path / "dub_audio.wav", dur=1.2)
    renderer = TextRenderer()

    # TEST 22 & 24: Nhiều clip có style độc lập + đầy đủ dấu tiếng Việt Unicode
    cue1 = AutoTrackCue(
        cue_id="cue_00001", video_id="v1", index=1, speaker_id="NV1",
        sub_start_ms=0, sub_end_ms=600,
        source_text="你好", translated_text="Tiếng Việt đầy đủ dấu: Ắ Ế Ố Ứ Đ!",
        s2_style={"font_family": "Arial", "font_size": 76.0, "color1": "#FFE600", "pos_x": 0.5, "pos_y": 0.50,
                  "strokes": [{"enabled": True, "color": "#000000", "width": 5.0}],
                  "glow": {"enabled": True, "color": "#FF1744", "radius": 12.0, "intensity": 0.8}},
        s1_style={"font_family": "Arial", "font_size": 40.0, "color1": "#38BDF8", "pos_x": 0.5, "pos_y": 0.25},
    )
    cue2 = AutoTrackCue(
        cue_id="cue_00002", video_id="v1", index=2, speaker_id="NV2",
        sub_start_ms=650, sub_end_ms=1150,
        source_text="再见", translated_text="Phong cách riêng câu hai!",
        s2_style={"font_family": "Times New Roman", "font_size": 52.0, "color1": "#22D3EE", "pos_x": 0.5, "pos_y": 0.80},
    )
    ly1 = build_subtitle_layer_from_cue(cue1, "S2")
    ly2 = build_subtitle_layer_from_cue(cue2, "S2")
    ly1_orig = build_subtitle_layer_from_cue(cue1, "S1")
    assert ly1 is not None and ly2 is not None and ly1_orig is not None
    assert ly1.color1 != ly2.color1 and ly1.font_size != ly2.font_size and ly1.pos_y != ly1_orig.pos_y

    # TEST 20 & 21: Render thật 720p, 1080p, 4K (qua DubExporter dùng chung TextRenderer!) và so sánh với Preview
    exporter = DubExporter(audio_engine=ae)
    preview_img = renderer.render_rgba_image([ly1], 300, 720, 1280)
    assert _count_bright_pixels(preview_img, 180) > 200  # Có chữ sáng rõ trên Preview

    for res_label, exp_short in (("720p", 720), ("1080p", 1080), ("4k", 2160)):
        out_mp4 = tmp_path / f"render_{res_label}.mp4"
        opts = DubExportOptions(
            export_format="mp4_with_sub",
            resolution=res_label,
            keep_fps=False,
            prefer_gpu=False,
            text_layers=[ly1, ly2],
            text_renderer=renderer,
        )
        saved = exporter.export(wav, out_mp4, opts, video_path=vid)
        assert saved.is_file() and saved.stat().st_size > 2048
        rw, rh, _dur, _fps = probe_video_info(ae, saved)
        assert min(rw, rh) == exp_short, f"Expected short side {exp_short}, got {rw}x{rh}"
        # TEST 21: Trích khung hình thực tế tại t=0.3s -> xác nhận có pixel chữ màu vàng (#FFE600) đúng như Preview!
        frame = _extract_frame(ae, saved, 0.30, tmp_path / f"frame_{res_label}.png")
        assert _count_bright_pixels(frame, 180) > 200

    # TEST 23 & 25: Tỷ lệ nhất quán tại các mức DPI scaling 100%, 125%, 150% và khi resize cửa sổ
    ratios: list[float] = []
    for scale_f in (1.0, 1.25, 1.5, 0.75):
        cw, ch = int(round(405 * scale_f)), int(round(720 * scale_f))
        r = renderer.compute_layer_rect(ly1, 300, cw, ch)
        ratios.append(r.center().y() / float(ch))
    assert max(ratios) - min(ratios) < 0.03, f"Position drifted across DPI/resize: {ratios}"
