from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.dubbing import DubExportOptions, DubExporter, DubMixConfig, VocalSeparatorAndMixer
from core.gpu_manager import GPUManager
from core.hv_tracks import AutoTrackProjectStore, make_cue_id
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


def _make_wav(ae: AudioEngine, out_wav: Path, duration_s: float = 0.5, freq: int = 520) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=24000:duration={duration_s}",
        "-ac", "1", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0
    return out_wav


def _make_30s_video(ae: AudioEngine, out_mp4: Path) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=0x16171a:s=320x180:r=24:d=30",
        "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=24000:duration=30",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    assert res.returncode == 0
    return out_mp4


def test_p0_audio_sync_subtitles_text_and_p1_marquee_50_clips(qapp, tmp_path: Path):
    ae = AudioEngine()
    vid_30s = _make_30s_video(ae, tmp_path / "test_30s.mp4")
    wav_a = _make_wav(ae, tmp_path / "tts_a.wav", duration_s=0.45, freq=480)
    wav_b = _make_wav(ae, tmp_path / "tts_b.wav", duration_s=0.45, freq=620)

    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    view = TTSView(
        on_open_voice_by_id=lambda: None,
        on_preview_row=lambda _r: None,
        on_synthesize_all=lambda: None,
        on_speaker_edited=lambda _r, _s: None,
        registry=reg,
    )
    view.tracks_bridge.store = AutoTrackProjectStore(storage_dir=tmp_path / "tracks_store")
    view._load_video_into_preview(vid_30s)
    vid_id = view.current_video_id()
    tl = view.video_player.tracks_widget
    vc = view.video_player.video_canvas

    # 1. Populate 50 translated + TTS cues across NV1/NV2/NV3 (spanning 30+ seconds)
    segs: list[Segment] = []
    for i in range(1, 51):
        s_ms = (i - 1) * 600
        e_ms = s_ms + 500
        wav = wav_a if (i % 2 == 1) else wav_b
        seg = Segment(
            index=i,
            start_ms=s_ms,
            end_ms=e_ms,
            speaker_id=f"NV{((i - 1) % 3) + 1}",
            source_text=f"Source line {i}",
            translated_text=f"Phụ đề tiếng Việt câu số {i}",
            tts_audio_path=str(wav),
            tts_duration_ms=450,
        )
        segs.append(seg)
        view.tracks_bridge.on_segment_translated(vid_id, seg, auto_save=False)
        view.tracks_bridge.on_segment_synthesized(vid_id, seg, voice_id="vi-VN-NamMinhNeural", auto_save=False)
    view.tracks_bridge.store.save_video_state(vid_id)
    qapp.processEvents()

    # P0 CHECK 1: Live Subtitle Overlay on VideoPreviewCanvas (playing or paused)
    vc.set_time_ms(100)
    assert vc.active_subtitle_text_at(100) == "Phụ đề tiếng Việt câu số 1"
    vc.set_time_ms(600 * 9 + 100)
    assert vc.active_subtitle_text_at() == "Phụ đề tiếng Việt câu số 10"
    assert not vc.grab().isNull()

    # P0 CHECK 2: Live Dub Audio Syncer + Real VU Meter (combined / orig_only / dub_only)
    vu_seen: list[tuple[float, float, float]] = []
    view.dub_syncer.vu_levels_updated.connect(lambda o, d, b: vu_seen.append((o, d, b)))
    view.dub_syncer.on_playback_state_changed(QMediaPlayer.PlaybackState.PlayingState)
    view.dub_syncer.sync_to_position(120, orig_peak=0.4)
    assert view.dub_syncer._active_cue_id == make_cue_id(1)
    assert vu_seen and vu_seen[-1][1] > 0.0  # Real dubbing VU signal!

    # orig_only mutes dub; dub_only mutes orig
    view.cmb_listen_mode.setCurrentIndex(view.cmb_listen_mode.findData("orig_only"))
    assert view.dub_syncer.effective_dub_volume() == 0.0
    assert view.dub_syncer.effective_orig_volume() > 0.0
    view.cmb_listen_mode.setCurrentIndex(view.cmb_listen_mode.findData("dub_only"))
    assert view.dub_syncer.effective_orig_volume() == 0.0
    assert view.dub_syncer.effective_dub_volume() > 0.0
    view.cmb_listen_mode.setCurrentIndex(view.cmb_listen_mode.findData("combined"))

    # Pause stops dub audio immediately
    view.dub_syncer.on_playback_state_changed(QMediaPlayer.PlaybackState.PausedState)
    assert view.dub_syncer._active_cue_id == ""

    # P0 CHECK 3: Text Layer independent of Subtitle + renders on Preview & syncs to T1
    view.text_studio_panel.add_layer()
    qapp.processEvents()
    assert len(vc._layers) >= 1
    assert vc.active_subtitle_text_at(100) == "Phụ đề tiếng Việt câu số 1"  # Subtitle untouched!
    assert not vc.grab().isNull()

    # P1 CHECK 4: Marquee Box Selection of 50 Subtitle Clips + 50 Audio Clips
    sub_tr = tl._find_track("SUB_VI")
    dub_tr = tl._find_track("DUB_AI")
    assert sub_tr is not None and len(sub_tr.clips) == 50
    assert dub_tr is not None and len(dub_tr.clips) == 50

    sub_idx = tl.tracks.index(sub_tr)
    dub_idx = tl.tracks.index(dub_tr)
    sy, sh = tl.canvas.track_y_bounds(sub_idx)
    ay, ah = tl.canvas.track_y_bounds(dub_idx)

    # Marquee select all 50 Subtitle clips
    sel_subs = tl.canvas.select_clips_in_rect(QRectF(0.0, float(sy + 1), float(tl.canvas.width()), float(sh - 2)))
    assert len(sel_subs) == 50

    # Marquee select all 50 Audio clips
    sel_auds = tl.canvas.select_clips_in_rect(QRectF(0.0, float(ay + 1), float(tl.canvas.width()), float(ah - 2)))
    assert len(sel_auds) == 50

    # Locked track is NEVER selected by marquee
    sub_tr.locked = True
    sel_locked = tl.canvas.select_clips_in_rect(QRectF(0.0, float(sy + 1), float(tl.canvas.width()), float(sh - 2)))
    assert len(sel_locked) == 0
    sub_tr.locked = False

    # P1 CHECK 5: Batch Move +500ms in 1 Undo step (preserving relative spacing)
    orig_first_aud_start = dub_tr.clips[0].start_ms
    orig_second_aud_start = dub_tr.clips[1].start_ms
    moved = tl.batch_shift_clips(sel_auds, 500)
    assert moved == 50
    assert dub_tr.clips[0].start_ms == orig_first_aud_start + 500
    assert dub_tr.clips[1].start_ms - dub_tr.clips[0].start_ms == orig_second_aud_start - orig_first_aud_start

    # P1 CHECK 6: Batch Delete + Tombstone (never resurrected by background sync) + WAV preserved on disk + Undo/Redo
    del_target_ids = [sub_tr.clips[0].clip_id, dub_tr.clips[0].clip_id]
    tl.canvas.selected_clip_ids = set(del_target_ids)
    deleted = tl.delete_selected_clips(ripple=False)
    qapp.processEvents()
    assert len(deleted) == 2
    assert len(sub_tr.clips) == 49 and len(dub_tr.clips) == 49
    assert wav_a.is_file()  # Original WAV file on disk is NEVER deleted!
    assert vc.active_subtitle_text_at(100) == ""  # Deleted subtitle gone from Preview!

    # Background translation/TTS sync MUST NOT resurrect deleted cue #1
    assert view.tracks_bridge.on_segment_translated(vid_id, segs[0]) is None
    assert view.tracks_bridge.on_segment_synthesized(vid_id, segs[0]) is None

    # Undo restores deleted clips in 1 step, Redo removes them again
    tl.undo()
    assert len(tl._find_track("SUB_VI").clips) == 50
    tl.redo()
    assert len(tl._find_track("SUB_VI").clips) == 49

    # P2 CHECK 7: Real 30-second Video Export from Timeline data (verified with ffprobe!)
    export_clips = view.tracks_bridge.store.build_export_audio_clips(vid_id)
    assert len(export_clips) == 49  # Deleted clip #1 excluded from Export!
    merged_wav = tmp_path / "merged_30s.wav"
    ae.merge_segments_to_timeline(export_clips, merged_wav)
    assert merged_wav.is_file() and merged_wav.stat().st_size > 10_000

    mixer = VocalSeparatorAndMixer(audio_engine=ae)
    mixed_wav = tmp_path / "mixed_30s.wav"
    mixer.mix_final_audio(
        dub_wav=merged_wav,
        output_wav=mixed_wav,
        mix=DubMixConfig(mode="duck_orig", orig_voice_pct=20, ai_voice_pct=100, bgm_pct=0),
        video_path=vid_30s,
        normalize=False,
    )
    assert mixed_wav.is_file() and mixed_wav.stat().st_size > 10_000

    out_mp4 = tmp_path / "exported_30s_dubbed.mp4"
    exporter = DubExporter(audio_engine=ae)
    exporter.export(
        mixed_wav=mixed_wav,
        output_path=out_mp4,
        options=DubExportOptions(export_format="mp4"),
        video_path=vid_30s,
        segments=segs[1:],
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 50_000

    # Verify exported 30s MP4 has both video and audio streams and >= 29.5s duration via ffprobe
    ffprobe = ae._resolve_ffprobe()
    assert ffprobe
    probe = subprocess.run(
        [str(ffprobe), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(out_mp4)],
        capture_output=True, text=True, check=False, **no_window_kwargs(),
    )
    assert probe.returncode == 0
    info = json.loads(probe.stdout)
    codec_types = {s.get("codec_type") for s in info.get("streams", [])}
    assert "video" in codec_types and "audio" in codec_types
    assert float(info["format"]["duration"]) >= 29.5

    view.close()
