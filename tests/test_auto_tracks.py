from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.bridge import AutoTracksBridge
from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.hv_tracks import (
    AutoTrackProjectStore,
    detect_sync_issues,
    extract_audio_waveform_peaks,
    make_cue_id,
    make_video_id,
    speaker_color_hex,
)
from core.models import Segment
from core.secret_store import SecretStore
from core.subprocess_utils import no_window_kwargs
from providers.registry import ProviderRegistry
from ui.views.tts_view import TTSView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_wav(audio_engine: AudioEngine, out_wav: Path, duration_s: float = 1.2, freq: int = 440) -> Path:
    ff = audio_engine._resolve_ffmpeg()
    assert ff, "FFmpeg required"
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=24000:duration={duration_s}",
        "-ac", "1", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0
    return out_wav


def _make_video(audio_engine: AudioEngine, out_mp4: Path, duration_s: float = 6.0) -> Path:
    ff = audio_engine._resolve_ffmpeg()
    assert ff, "FFmpeg required"
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x111113:s=320x180:d={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency=300:sample_rate=24000:duration={duration_s}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0
    return out_mp4


def test_auto_tracks_streaming_multi_speaker_timeline(qapp, tmp_path: Path):
    ae = AudioEngine()
    vid_a = _make_video(ae, tmp_path / "multi_speaker_ep1.mp4", duration_s=6.0)
    wav1 = _make_wav(ae, tmp_path / "nv1_line1.wav", duration_s=1.0, freq=420)
    wav2 = _make_wav(ae, tmp_path / "nv2_line2.wav", duration_s=1.1, freq=560)
    wav3 = _make_wav(ae, tmp_path / "nv3_line3.wav", duration_s=0.9, freq=680)

    # Real waveform extraction works directly on PCM WAV
    peaks1 = extract_audio_waveform_peaks(wav1, num_bars=40)
    assert len(peaks1) == 40
    assert max(peaks1) > 0.05

    # Distinct speaker colors
    assert len({speaker_color_hex("NV1"), speaker_color_hex("NV2"), speaker_color_hex("NV3")}) == 3

    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    view = TTSView(
        on_open_voice_by_id=lambda: None,
        on_preview_row=lambda _r: None,
        on_synthesize_all=lambda: None,
        on_speaker_edited=lambda _r, _s: None,
        registry=reg,
    )
    # Isolate store in tmp_path
    view.tracks_bridge.store = AutoTrackProjectStore(storage_dir=tmp_path / "auto_tracks")
    view._load_video_into_preview(vid_a)
    vid_id = view.current_video_id()
    assert vid_id == make_video_id(vid_a)

    # Move playhead to 2500ms and verify background updates NEVER change playhead_ms
    tl = view.video_player.tracks_widget
    tl.canvas.playhead_ms = 2500

    segs = [
        Segment(index=1, start_ms=0, end_ms=1200, speaker_id="NV1", source_text="你好", translated_text="Xin chào mọi người"),
        Segment(index=2, start_ms=1500, end_ms=2800, speaker_id="NV2", source_text="快走吧", translated_text="Đi nhanh lên nào"),
        Segment(index=3, start_ms=3200, end_ms=4400, speaker_id="NV3", source_text="等等我", translated_text="Chờ tôi với"),
    ]

    # 1. Stream translations line-by-line -> Subtitle Clips appear immediately!
    for seg in segs:
        view.tracks_bridge.on_segment_translated(vid_id, seg)
        qapp.processEvents()

    sub_track = tl._find_track("SUB_VI")
    assert sub_track is not None
    assert len(sub_track.clips) == 3
    assert sub_track.clips[0].label == "Xin chào mọi người"
    assert sub_track.clips[1].speaker_id == "NV2"
    assert tl.canvas.playhead_ms == 2500  # Playhead untouched!

    # Toggle original subtitle track ON/OFF
    view.chk_show_orig_track.setChecked(True)
    qapp.processEvents()
    orig_track = tl._find_track("SUB_ORIG")
    assert orig_track is not None and len(orig_track.clips) == 3
    view.chk_show_orig_track.setChecked(False)
    qapp.processEvents()
    assert tl._find_track("SUB_ORIG") is None

    # 2. Stream TTS line-by-line -> Audio Clips + real waveforms appear immediately WITHOUT merge_segments_to_timeline!
    for seg, wav, voice in zip(segs, (wav1, wav2, wav3), ("vi-VN-NamMinhNeural", "vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural")):
        seg.tts_audio_path = str(wav)
        seg.tts_duration_ms = ae.get_duration_ms(wav)
        view.tracks_bridge.on_segment_synthesized(vid_id, seg, voice_id=voice, provider_id="edge_tts")
        qapp.processEvents()

    dub_track = tl._find_track("DUB_AI")
    assert dub_track is not None
    assert len(dub_track.clips) == 3
    assert all(len(c.waveform_peaks) > 10 for c in dub_track.clips)
    assert tl.canvas.playhead_ms == 2500

    # 3. Bật Link trên cue #2 (linked=True) -> di chuyển đồng thời audio & subtitle + lưu bền vững
    cue2_id = make_cue_id(2)
    c2_pre = view.tracks_bridge.store.get_cue(vid_id, cue2_id)
    assert c2_pre is not None
    c2_pre.linked = True
    view.tracks_bridge.update_cue_timing(vid_id, cue2_id, is_audio=True, start_ms=1700, end_ms=2800)
    qapp.processEvents()
    c2 = view.tracks_bridge.store.get_cue(vid_id, cue2_id)
    assert c2 is not None
    assert c2.audio_start_ms == 1700
    assert c2.sub_start_ms == 1700  # linked moved together!
    assert c2.manual_audio_pos is True

    # 4. Edit translation on cue #2 -> marks ONLY cue #2 dirty_tts, shows regen button
    view.tracks_bridge.mark_translation_edited(vid_id, cue2_id, "Mau đi thôi nào!")
    qapp.processEvents()
    c2 = view.tracks_bridge.store.get_cue(vid_id, cue2_id)
    assert c2 is not None and c2.dirty_tts is True
    assert view.btn_regen_dirty.isHidden() is False

    # Re-synthesizing ONLY cue #2 preserves manual audio_start_ms (1700) and creates NO duplicates
    wav2_new = _make_wav(ae, tmp_path / "nv2_line2_v2.wav", duration_s=0.95, freq=600)
    segs[1].translated_text = "Mau đi thôi nào!"
    segs[1].tts_audio_path = str(wav2_new)
    segs[1].tts_duration_ms = ae.get_duration_ms(wav2_new)
    view.tracks_bridge.on_segment_synthesized(vid_id, segs[1], voice_id="vi-VN-HoaiMyNeural", provider_id="edge_tts")
    qapp.processEvents()
    c2_after = view.tracks_bridge.store.get_cue(vid_id, cue2_id)
    assert c2_after is not None
    assert c2_after.dirty_tts is False
    assert c2_after.audio_start_ms == 1700  # manual edit preserved!
    assert len(dub_track.clips) == 3  # zero duplicates!

    # 5. Export clips match exact Timeline timing
    export_clips = view.tracks_bridge.store.build_export_audio_clips(vid_id)
    assert len(export_clips) == 3
    assert export_clips[1][0] == 1700

    # 6. Persistence: reload from disk into a fresh store restores manual positions & audio
    fresh_store = AutoTrackProjectStore(storage_dir=tmp_path / "auto_tracks")
    restored = fresh_store.load_video_state(vid_id)
    assert len(restored) == 3
    assert restored[1].audio_start_ms == 1700
    assert restored[1].translated_text == "Mau đi thôi nào!"
    assert restored[1].has_valid_audio() is True

    view.close()


def test_sync_issue_detector_all_six_rules(tmp_path: Path):
    ae = AudioEngine()
    wav_long = _make_wav(ae, tmp_path / "long.wav", duration_s=2.5, freq=440)
    wav_ok = _make_wav(ae, tmp_path / "ok.wav", duration_s=1.0, freq=520)

    store = AutoTrackProjectStore(storage_dir=tmp_path / "issues_store")
    bridge = AutoTracksBridge(store=store)
    vid = "video_issues_test"
    store.set_video_duration(vid, 4000)

    # Cue 1: TTS longer than sub (2500ms > 1000ms) AND overlaps Cue 2 (starts at 1800ms)
    s1 = Segment(index=1, start_ms=0, end_ms=1000, speaker_id="NV1", source_text="A", translated_text="Câu rất dài", tts_audio_path=str(wav_long), tts_duration_ms=2500)
    # Cue 2: Exceeds video duration (starts 3500ms + 1000ms = 4500ms > 4000ms)
    s2 = Segment(index=2, start_ms=1800, end_ms=2800, speaker_id="NV2", source_text="B", translated_text="Câu hai", tts_audio_path=str(wav_ok), tts_duration_ms=1000)
    # Cue 3: Untranslated
    s3 = Segment(index=3, start_ms=2900, end_ms=3400, speaker_id="NV1", source_text="未翻译", translated_text="")
    # Cue 4: Translated but missing TTS
    s4 = Segment(index=4, start_ms=3500, end_ms=3900, speaker_id="NV2", source_text="D", translated_text="Chưa tạo giọng")
    # Cue 5: Audio file missing on disk
    s5 = Segment(index=5, start_ms=3600, end_ms=3950, speaker_id="NV3", source_text="E", translated_text="Mất file", tts_audio_path=str(tmp_path / "nonexistent.wav"), tts_duration_ms=500)

    for seg in (s1, s2, s3, s4, s5):
        bridge.on_segment_translated(vid, seg, auto_save=False)
        if seg.tts_audio_path:
            bridge.on_segment_synthesized(vid, seg, auto_save=False)

    # Push Cue 2 past video duration to also trigger exceeds_video
    c2 = store.get_cue(vid, make_cue_id(2))
    assert c2 is not None
    c2.audio_start_ms = 3500
    c2.audio_end_ms = 4500
    # Add a Cue 6 that overlaps Cue 1 at 1500ms
    s6 = Segment(index=6, start_ms=1500, end_ms=2400, speaker_id="NV1", source_text="F", translated_text="Chồng lấn", tts_audio_path=str(wav_ok), tts_duration_ms=1000)
    bridge.on_segment_synthesized(vid, s6, auto_save=False)

    issues = detect_sync_issues(store.get_cues(vid), video_duration_ms=4000)
    codes = {it.code for it in issues}
    assert "tts_longer_than_sub" in codes
    assert "overlap" in codes
    assert "untranslated" in codes
    assert "missing_tts" in codes
    assert "missing_audio_file" in codes
    assert "exceeds_video" in codes


def test_align_subtitle_to_audio_tail_trims_long_silence_and_respects_manual_edits(tmp_path: Path):
    """Tái hiện đúng lỗi ảnh chụp: S1/S2 kéo dài 4.8s (gồm 2.4s vỗ tay/im lặng) trong khi A1 chỉ 2.4s."""
    ae = AudioEngine()
    wav_24 = _make_wav(ae, tmp_path / "nv2_2400ms.wav", duration_s=2.4, freq=480)
    dur_ms = ae.get_duration_ms(wav_24)
    assert 2350 <= dur_ms <= 2450

    store = AutoTrackProjectStore(storage_dir=tmp_path / "tail_align_store")
    bridge = AutoTracksBridge(store=store)
    vid = "video_tail_align"

    # 1. ASR tách câu 0..4800ms (kèm 2.4s vỗ tay sau lời thoại)
    seg = Segment(
        index=1,
        start_ms=0,
        end_ms=4800,
        speaker_id="NV2",
        source_text="對我剛剛的表演滿意嗎",
        translated_text="Mọi người có hài lòng với màn biểu diễn vừa rồi của tôi không",
    )
    bridge.on_segment_translated(vid, seg, auto_save=True)
    cue_before = store.get_cue(vid, make_cue_id(1))
    assert cue_before is not None
    assert cue_before.sub_end_ms == 4800

    # 2. Khi TTS tạo xong clip 2.4s -> S1/S2 tự thu gọn khớp A1 (+180ms pad), giữ nguyên orig_end_ms=4800
    emitted_subs: list[int] = []
    bridge.subtitle_cue_ready.connect(lambda _v, c: emitted_subs.append(c.sub_end_ms))
    seg.tts_audio_path = str(wav_24)
    seg.tts_duration_ms = dur_ms
    bridge.on_segment_synthesized(vid, seg, voice_id="vi-VN-NamMinhNeural", provider_id="edge_tts", auto_save=True)

    cue_after = store.get_cue(vid, make_cue_id(1))
    assert cue_after is not None
    assert cue_after.orig_end_ms == 4800
    assert cue_after.sub_end_ms == cue_after.effective_audio_end_ms + 180
    assert emitted_subs and emitted_subs[-1] == cue_after.sub_end_ms

    # 3. Nếu người dùng đã chỉnh tay (manual_audio_pos=True) hoặc bỏ liên kết (linked=False) -> KHÔNG tự cắt
    cue_after.sub_end_ms = 4800
    cue_after.manual_audio_pos = True
    assert cue_after.align_subtitle_to_audio_tail() is False
    assert cue_after.sub_end_ms == 4800

    cue_after.manual_audio_pos = False
    cue_after.linked = False
    assert cue_after.align_subtitle_to_audio_tail() is False
    assert cue_after.sub_end_ms == 4800


def test_translated_subtitle_editable_on_preview_table_and_protected_from_overwrite(qapp, tmp_path: Path):
    """Kiểm thử sửa trực tiếp phụ đề dịch trên Video Preview, bảng Lời thoại và bảo vệ bản sửa tay."""
    ae = AudioEngine()
    vid = _make_video(ae, tmp_path / "edit_sub_ep1.mp4", duration_s=5.0)
    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    view = TTSView(
        on_open_voice_by_id=lambda: None,
        on_preview_row=lambda _r: None,
        on_synthesize_all=lambda: None,
        on_speaker_edited=lambda _r, _s: None,
        registry=reg,
    )
    view.tracks_bridge.store = AutoTrackProjectStore(storage_dir=tmp_path / "edit_sub_store")
    view._load_video_into_preview(vid)

    segs = [
        Segment(index=1, start_ms=0, end_ms=2000, speaker_id="NV1", source_text="別亂動", translated_text="Đừng nhúc nhích"),
        Segment(index=2, start_ms=2200, end_ms=4200, speaker_id="NV2", source_text="快走吧", translated_text="Đi nhanh lên"),
    ]
    view.set_data(segs, {})
    qapp.processEvents()

    view.show()
    canvas = view.video_player.video_canvas
    canvas.resize(640, 360)
    canvas.set_time_ms(500)
    canvas.grab()  # Vẽ để thiết lập _last_sub_rect & _last_sub_cue_id
    assert canvas._last_sub_rect is not None
    assert canvas._last_sub_cue_id == make_cue_id(1)

    # 1. Mở trình sửa trực tiếp trên Preview & lưu bản dịch mới
    canvas._open_subtitle_inline_editor()
    assert canvas._inline_editor.isHidden() is False
    canvas._inline_editor.setPlainText("Đứng yên đó, đừng cử động!")
    canvas._commit_inline_edit()
    qapp.processEvents()

    cue1 = view.tracks_bridge.store.get_cue(view.current_video_id(), make_cue_id(1))
    assert cue1 is not None
    assert cue1.translated_text == "Đứng yên đó, đừng cử động!"
    assert cue1.manual_text_edited is True
    assert view._segments[0].translated_text == "Đứng yên đó, đừng cử động!"
    assert view.table.item(0, 4).text() == "Đứng yên đó, đừng cử động!"
    sub_track = view.video_player.tracks_widget._find_track("SUB_VI")
    assert sub_track is not None and sub_track.clips[0].label == "Đứng yên đó, đừng cử động!"

    # 2. Bảo vệ bản sửa tay: sync_with_segments với bản dịch cũ KHÔNG được ghi đè
    stale_seg = Segment(index=1, start_ms=0, end_ms=2000, speaker_id="NV1", source_text="別亂動", translated_text="Bản dịch cũ bị đè")
    view.tracks_bridge.store.sync_with_segments(view.current_video_id(), [stale_seg])
    cue1_after = view.tracks_bridge.store.get_cue(view.current_video_id(), make_cue_id(1))
    assert cue1_after is not None and cue1_after.translated_text == "Đứng yên đó, đừng cử động!"

    # 3. Sửa trực tiếp ô cột 4 trong bảng Lời thoại -> đồng bộ xuống Timeline & Preview
    view.table.item(1, 4).setText("Mau rời khỏi đây ngay!")
    qapp.processEvents()
    cue2 = view.tracks_bridge.store.get_cue(view.current_video_id(), make_cue_id(2))
    assert cue2 is not None and cue2.translated_text == "Mau rời khỏi đây ngay!"
    assert cue2.manual_text_edited is True
    assert view._segments[1].translated_text == "Mau rời khỏi đây ngay!"

    # 4. Mở bảng Text -> mặc định chọn chế độ 'Phụ đề dịch', KHÔNG tạo hộp Text giả đè lên video
    view.toggle_tool_panel("text")
    qapp.processEvents()
    tp = view.text_studio_panel
    assert tp.target_mode() == "subtitle"
    assert len(tp.layers()) == 0
    assert tp.text_edit.toPlainText() == "Đứng yên đó, đừng cử động!"

    # Chỉnh phông/cỡ chữ/màu/nội dung trong bảng Text -> áp thẳng vào Phụ đề dịch trên Preview
    tp.sp_font_size.setValue(34)
    tp.btn_color1.setColor("#FFE600")
    tp.btn_color1.colorChanged.emit("#FFE600")
    tp.text_edit.setPlainText("Tôi nói thật đấy chứ!")
    qapp.processEvents()
    assert canvas._subtitle_style["font_size"] == 34
    assert canvas._subtitle_style["text_color"].upper() == "#FFE600"
    cue1_sub = view.tracks_bridge.store.get_cue(view.current_video_id(), make_cue_id(1))
    assert cue1_sub is not None and cue1_sub.translated_text == "Tôi nói thật đấy chứ!"

    view.close()


