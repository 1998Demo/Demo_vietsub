from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from core.bridge import AutoTracksBridge
from core.hv_tracks import AutoTrackCue, AutoTrackProjectStore
from core.models import Segment
from core.timeline_controller import TRACK_COLORS
from core.video_export_service import ExportOptions, VideoExportService
from ui.dialogs.export_video_dialog import ExportVideoDialog
from ui.widgets.dual_subtitle_bar import DualSubtitleInlineBar
from ui.widgets.tracks_timeline import TimelineClip, TimelineTrack, TracksTimelineWidget


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _wav(path: Path, dur: float = 0.8) -> Path:
    sr = 16000
    n = int(round(dur * sr))
    samples = [int(round(8000 * math.sin(2.0 * math.pi * 440.0 * (i / sr)))) for i in range(n)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return path


def test_10_independent_tracks_colors_heights_and_default_unlocked():
    """§01, §02, §08, §13: Đủ 10 track độc lập theo đúng thứ tự T1->S1->S2->V1->V2->C1->F1->A1->A2->A3, mặc định mở khóa & không Link cứng."""
    _app()
    tl = TracksTimelineWidget()
    order = tl.ensure_10_track_skeleton(collapse_empty=False)
    assert order == [
        "T1",
        "SUB_ORIG",
        "SUB_VI",
        "V1",
        "V2",
        "C1",
        "F1",
        "DUB_AI",
        "A2",
        "A3",
    ]
    # Mặc định TẤT CẢ 10 track đều mở khóa (§01)
    assert all(not t.locked for t in tl.tracks)

    # Kiểm tra chiều cao mặc định (§13)
    by_id = {t.track_id: t for t in tl.tracks}
    assert tl.canvas.row_height_for(by_id["T1"]) == 30
    assert tl.canvas.row_height_for(by_id["SUB_ORIG"]) == 32
    assert tl.canvas.row_height_for(by_id["SUB_VI"]) == 32
    assert tl.canvas.row_height_for(by_id["V1"]) >= 52
    assert tl.canvas.row_height_for(by_id["V2"]) == 30
    assert tl.canvas.row_height_for(by_id["C1"]) == 28
    assert tl.canvas.row_height_for(by_id["F1"]) == 28
    assert tl.canvas.row_height_for(by_id["DUB_AI"]) == 40
    assert tl.canvas.row_height_for(by_id["A2"]) == 40
    assert tl.canvas.row_height_for(by_id["A3"]) == 40

    # Kiểm tra mã màu nhận diện chuẩn (§13)
    assert TRACK_COLORS["T1"] == "#4385F5"
    assert TRACK_COLORS["S1"] == "#3184CF"
    assert TRACK_COLORS["S2"] == "#9654E8"
    assert TRACK_COLORS["V2"] == "#CC8A35"
    assert TRACK_COLORS["C1"] == "#DC557A"
    assert TRACK_COLORS["F1"] == "#4F78C4"
    assert TRACK_COLORS["A1"] == "#16C995"
    assert TRACK_COLORS["A2"] == "#697383"
    assert TRACK_COLORS["A3"] == "#4176BB"

    # Kiểm tra nạp live các track C1 (Che sub), V2 (Lớp phủ), F1 (Bộ lọc)
    class _MockMask:
        region_id = "m1"
        name = "Che sub dưới"
        apply_full_video = True
        visible = True

    class _MockOverlay:
        layer_id = "ov1"
        name = "logo.png"
        start_ms = 0
        end_ms = 5000
        visible = True

    class _MockFilter:
        preset_name = "Điện ảnh"
        def is_neutral(self):
            return False

    tl.load_sub_mask_regions([_MockMask()])
    tl.load_overlay_layers([_MockOverlay()])
    tl.load_color_filters(_MockFilter())
    tmap = {t.track_id: t for t in tl.tracks}
    assert len(tmap["C1"].clips) == 1
    assert len(tmap["V2"].clips) == 1
    assert len(tmap["F1"].clips) == 1

    # Mặc định clip không khóa cứng Link; bật Ctrl+L sẽ đảo trạng thái Link
    cue = AutoTrackCue(cue_id="cue_1", video_id="v1", index=1, source_text="你好", translated_text="Xin chào")
    assert cue.linked is False
    clip = TimelineClip(clip_id="c1", label="Xin chào", start_ms=0, end_ms=1500, cue_id="cue_1")
    assert clip.linked is False


def test_dual_subtitle_bar_live_edit_and_voice_options_and_field_protection(tmp_path):
    """§06 & §11: Hai hàng sửa trực tiếp Chữ gốc/Bản dịch (KHÔNG ReadOnly), 3 tùy chọn giọng, bảo vệ trường sửa tay khỏi AI ghi đè."""
    _app()
    bar = DualSubtitleInlineBar()
    assert bar.edt_orig.isReadOnly() is False
    assert bar.edt_tr.isReadOnly() is False

    bar.load_cue(0, "怎么，求饶了？", "Sao, xin tha rồi à?")
    got_orig: list[tuple[int, str]] = []
    got_tr: list[tuple[int, str]] = []
    got_dub: list[tuple[int, str]] = []
    bar.source_edited.connect(lambda r, t: got_orig.append((r, t)))
    bar.translation_edited.connect(lambda r, t: got_tr.append((r, t)))
    bar.dubbing_text_synced.connect(lambda r, t: got_dub.append((r, t)))

    # Gõ trực tiếp vào S1 và S2 -> cập nhật ngay KHÔNG cần nhấn Enter hay Áp dụng
    bar.edt_orig.setText("怎么，求饶了吗？")
    assert got_orig and got_orig[-1] == (0, "怎么，求饶了吗？")

    bar.edt_tr.setText("Sao thế, xin tha rồi à?")
    assert got_tr and got_tr[-1] == (0, "Sao thế, xin tha rồi à?")
    assert bar.voice_prompt_bar.isHidden() is False  # Hiện ngay 3 lựa chọn giọng!

    bar.btn_sync_dub_text.click()
    assert got_dub and got_dub[-1] == (0, "Sao thế, xin tha rồi à?")

    # Bảo vệ chỉnh sửa thủ công theo từng trường + lưu đề xuất AI khi AI chạy lại (§11)
    store = AutoTrackProjectStore(tmp_path / "store")
    bridge = AutoTracksBridge(store)
    seg = Segment(index=1, start_ms=0, end_ms=1500, source_text="怎么", translated_text="Bản dịch AI ban đầu")
    bridge.on_segment_translated("vid1", seg)
    cue = store.get_cue("vid1", "cue_idx_00001")
    assert cue is not None

    # Người dùng sửa bản dịch & sửa style S2 độc lập
    bridge.mark_translation_edited("vid1", "cue_idx_00001", "Bản dịch người dùng sửa")
    bridge.update_cue_style("vid1", "cue_idx_00001", "S2", {"font_family": "Arial", "font_size": 64, "color": "#FFD700"})

    # AI trả về bản dịch mới sau đó -> KHÔNG ĐƯỢC ghi đè bản sửa tay, mà lưu vào ai_suggestions!
    seg_ai_late = Segment(index=1, start_ms=0, end_ms=1500, source_text="怎么", translated_text="Bản AI trả về muộn")
    bridge.on_segment_translated("vid1", seg_ai_late)
    cue_after = store.get_cue("vid1", "cue_idx_00001")
    assert cue_after is not None
    assert cue_after.translated_text == "Bản dịch người dùng sửa"
    assert cue_after.ai_suggestions.get("translated_text") == "Bản AI trả về muộn"
    assert cue_after.s2_style["font_size"] == 64
    assert cue_after.s1_style == {}  # S1 không bị ảnh hưởng khi sửa S2!

    # Khôi phục / chấp nhận đề xuất AI khi người dùng chủ động yêu cầu
    assert cue_after.accept_ai_suggestion("translated_text") is True
    assert cue_after.translated_text == "Bản AI trả về muộn"


def test_multiformat_export_sidecars_and_softsub_and_real_render(tmp_path):
    """§12 & §15 (#20): Xuất đa định dạng (HardSub / NoSub / SoftSub + SRT gốc/dịch + ASS + Audio AI + Audio gốc + Timeline JSON)."""
    _app()
    vid = Path(r"C:\Users\Admin\Videos\Hongguo\三年期满，困龙出山\S01E431.mp4")
    if not vid.is_file():
        pytest.skip("S01E431.mp4 not present")

    svc = VideoExportService(
        ffmpeg_path=r"D:\Demo98_Vietsub\bin\ffmpeg.exe",
        ffprobe_path=r"D:\Demo98_Vietsub\bin\ffprobe.exe",
    )
    segs = [
        Segment(index=1, start_ms=500, end_ms=2000, source_text="年轻就是好啊", translated_text="Trẻ trung thật là tốt!", dubbing_text="Trẻ thật tốt!"),
        Segment(index=2, start_ms=3200, end_ms=4500, source_text="莫大哥", translated_text="Anh Mạc!", dubbing_text="Anh Mạc!"),
    ]
    ai_wav = _wav(tmp_path / "ai_voice.wav", 1.5)
    from core.hardsub_ass import HardSubStyle, generate_ass_file

    live_ass = tmp_path / "live_styled.ass"
    generate_ass_file(segs, live_ass, video_width=1080, video_height=1920, style=HardSubStyle(font_name="Arial", font_size=64, text_color="#FFD700"), mode="vi")
    assert live_ass.is_file()
    ass_txt = live_ass.read_text(encoding="utf-8")
    assert "Arial" in ass_txt and "Trẻ trung thật là tốt!" in ass_txt

    # Kiểm tra hộp thoại Export có đủ chế độ HardSub / NoSub / SoftSub & 6 tệp phụ trợ (và KHÔNG có Video nguồn)
    dlg = ExportVideoDialog(input_video=vid, subtitle_path=live_ass, dub_audio_path=ai_wav, default_out_dir=tmp_path, segments=segs)
    assert dlg.cmb_sub_mode.count() == 3
    assert dlg.chk_exp_orig_srt is not None
    assert dlg.chk_exp_vi_srt is not None
    assert dlg.chk_exp_ass is not None
    assert dlg.chk_exp_ai_aud is not None
    assert dlg.chk_exp_orig_aud is not None
    assert dlg.chk_exp_tl_json is not None

    # Xuất thật video HardSub + đầy đủ tất cả 6 tệp phụ trợ (§12) và hậu kiểm FFprobe
    out_mp4 = tmp_path / "S01E431_unlock_verified.mp4"
    opts = ExportOptions(
        input_video=vid,
        output_path=out_mp4,
        dub_audio_path=ai_wav,
        subtitle_path=live_ass,
        hardsub=True,
        subtitle_embed_mode="hardsub",
        export_orig_srt=True,
        export_vi_srt=True,
        export_styled_ass=True,
        export_ai_audio=True,
        export_orig_audio=True,
        export_timeline_json=True,
        segments=segs,
        use_gpu=True,
    )
    rep = svc.export_video(opts)
    assert rep.ok is True
    assert rep.has_video is True and rep.has_audio is True
    assert rep.width == 1080 and rep.height == 1920
    # Xác nhận tất cả 6 tệp phụ trợ đã được xuất thực tế!
    assert len(rep.sidecar_files) == 6
    for sf in rep.sidecar_files:
        assert Path(sf).is_file() and Path(sf).stat().st_size > 20
    tl_json = json.loads(Path(f"{out_mp4.with_suffix('')}_timeline.json").read_text(encoding="utf-8"))
    assert len(tl_json["segments"]) == 2
