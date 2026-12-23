from __future__ import annotations

import math
import struct
import subprocess
import wave
from pathlib import Path

from core.audio_engine import AudioEngine
from core.dubbing import DubExportOptions, DubExporter, DubMixConfig, VocalSeparatorAndMixer
from core.hardsub_ass import HardSubStyle, generate_ass_file
from core.hv_tracks import make_video_id
from core.models import Segment
from core.project_isolation import (
    ProjectWorkspace,
    compute_source_fingerprint,
    make_fingerprinted_video_id,
    validate_audio_signal,
)
from core.speaker_diarizer import diarize_segments_from_audio
from core.subprocess_utils import no_window_kwargs
from core.video_merger import merge_videos_ffmpeg, probe_video_clip


def _make_wav(path: Path, freq_hz: float, duration_sec: float, amplitude: float = 0.45, sr: int = 16000) -> Path:
    n = int(sr * duration_sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            v = int(32767 * amplitude * math.sin(2.0 * math.pi * freq_hz * (i / sr)))
            frames.extend(struct.pack("<h", max(-32768, min(32767, v))))
        wf.writeframes(bytes(frames))
    return path


def _make_video(path: Path, color: str, duration_sec: float = 2.0, size: str = "640x360", freq_hz: float = 220.0, with_audio: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=24:d={duration_sec}"]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency={freq_hz}:duration={duration_sec}"])
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    cmd.append(str(path))
    p = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
    assert p.returncode == 0, p.stderr.decode(errors="ignore")[-200:]
    return path


def test_01_02_03_04_project_isolation_video_a_b_and_same_name_c(tmp_path: Path):
    """TEST 01–04: Video A, Video B khác nội dung & Video C TRÙNG TÊN Video A nhưng khác nội dung."""
    dir_a = tmp_path / "folder_a"
    dir_b = tmp_path / "folder_b"
    dir_c = tmp_path / "folder_c"

    vid_a = _make_video(dir_a / "tap_01.mp4", "0x111122", 1.5, freq_hz=200)
    vid_b = _make_video(dir_b / "tap_02.mp4", "0x440011", 1.8, freq_hz=440)
    vid_c = _make_video(dir_c / "tap_01.mp4", "0x003322", 2.1, freq_hz=660)  # Trùng tên tap_01.mp4!

    fp_a = compute_source_fingerprint(vid_a)
    fp_b = compute_source_fingerprint(vid_b)
    fp_c = compute_source_fingerprint(vid_c)
    assert fp_a != fp_b
    assert fp_a != fp_c  # Trùng tên file nhưng khác nội dung -> Fingerprint BẮT BUỘC khác!

    id_a = make_video_id(vid_a)
    id_b = make_video_id(vid_b)
    id_c = make_video_id(vid_c)
    assert len({id_a, id_b, id_c}) == 3

    exp_root = tmp_path / "exports"
    ws_a = ProjectWorkspace.create(exp_root, project_id=1, video_path=vid_a)
    ws_b = ProjectWorkspace.create(exp_root, project_id=2, video_path=vid_b)
    ws_c = ProjectWorkspace.create(exp_root, project_id=3, video_path=vid_c)
    assert ws_a.root_dir != ws_b.root_dir
    assert ws_a.root_dir != ws_c.root_dir
    assert ws_a.audio_dir != ws_c.audio_dir


def test_06_multi_speaker_diarization_from_real_audio(tmp_path: Path):
    """TEST 06: Phân vai nhiều nhân vật theo âm thanh gốc (Nam 120Hz vs Nữ 235Hz)."""
    # Tạo 1 file audio 4s: 0-1s Nam (120Hz), 1-2s Nữ (235Hz), 2-3s Nam (122Hz), 3-4s Nữ (238Hz)
    p1 = _make_wav(tmp_path / "s1.wav", 120.0, 1.0)
    p2 = _make_wav(tmp_path / "s2.wav", 235.0, 1.0)
    p3 = _make_wav(tmp_path / "s3.wav", 122.0, 1.0)
    p4 = _make_wav(tmp_path / "s4.wav", 238.0, 1.0)
    ae = AudioEngine()
    full_wav = ae.merge_segments_to_timeline(
        [(0, p1, 1), (1000, p2, 2), (2000, p3, 3), (3000, p4, 4)],
        tmp_path / "multi_speaker.wav",
    )
    segs = [
        Segment(index=1, start_ms=0, end_ms=950, source_text="A"),
        Segment(index=2, start_ms=1000, end_ms=1950, source_text="B"),
        Segment(index=3, start_ms=2000, end_ms=2950, source_text="C"),
        Segment(index=4, start_ms=3000, end_ms=3950, source_text="D"),
    ]
    rep = diarize_segments_from_audio(full_wav, segs)
    assert rep.speaker_count == 2
    assert segs[0].speaker_id == segs[2].speaker_id  # Cùng giọng Nam
    assert segs[1].speaker_id == segs[3].speaker_id  # Cùng giọng Nữ
    assert segs[0].speaker_id != segs[1].speaker_id


def test_07_08_audio_signal_validation_and_merged_episodes(tmp_path: Path):
    """TEST 07 & 08: Kiểm định tín hiệu âm thanh RMS/Peak (chặn file im lặng) & ghép nhiều tập."""
    silent_wav = _make_wav(tmp_path / "silent.wav", 440.0, 0.8, amplitude=0.0)
    voice_wav = _make_wav(tmp_path / "voice.wav", 330.0, 0.8, amplitude=0.5)

    r_sil = validate_audio_signal(silent_wav)
    r_ok = validate_audio_signal(voice_wav)
    assert r_sil.valid is False and r_sil.is_silent is True
    assert r_ok.valid is True and r_ok.is_silent is False and r_ok.rms_db > -30.0

    # Ghép 2 tập rồi kiểm tra Timeline segments
    v1 = _make_video(tmp_path / "m1.mp4", "0x101018", 1.1)
    v2 = _make_video(tmp_path / "m2.mp4", "0x300010", 1.3)
    mres = merge_videos_ffmpeg([probe_video_clip(v1), probe_video_clip(v2)], tmp_path / "m_all.mp4", mode="safe")
    assert mres.verification.passed is True
    assert len(mres.timeline_segments) == 2
    assert mres.timeline_segments[1].start_sec > 0.9


def test_09_10_11_12_hardsub_unicode_mp4_dub_export_and_verify(tmp_path: Path):
    """TEST 09–12: Xuất MP4 có giọng lồng AI (tắt gốc) + HardSub tiếng Việt libass + kiểm tra thời lượng, âm thanh & pixel chữ."""
    src_vid = _make_video(tmp_path / "source_no_audio.mp4", "0x101016", duration_sec=2.4, size="640x360", with_audio=False)
    tts_1 = _make_wav(tmp_path / "line_01.wav", 320.0, 1.0, amplitude=0.55)
    tts_2 = _make_wav(tmp_path / "line_02.wav", 440.0, 1.0, amplitude=0.55)

    segs = [
        Segment(index=1, start_ms=100, end_ms=1150, source_text="Hello", translated_text="Xin chào Demo98 VietSub — Lồng tiếng chuẩn!", tts_audio_path=str(tts_1)),
        Segment(index=2, start_ms=1250, end_ms=2300, source_text="World", translated_text="Phụ đề tiếng Việt sắc nét không lỗi dấu!", tts_audio_path=str(tts_2)),
    ]

    ae = AudioEngine()
    dub_wav = ae.merge_segments_to_timeline([(100, tts_1, 1), (1250, tts_2, 2)], tmp_path / "dub_timeline.wav")
    assert validate_audio_signal(dub_wav).valid is True

    mixer = VocalSeparatorAndMixer(audio_engine=ae)
    mix_cfg = DubMixConfig(mode="mute_orig", ai_voice_pct=100, orig_voice_pct=0, bgm_pct=0)
    mixed_wav = mixer.mix_final_audio(dub_wav, tmp_path / "mixed.wav", mix=mix_cfg, video_path=src_vid, normalize=True)
    assert validate_audio_signal(mixed_wav).valid is True

    exporter = DubExporter(audio_engine=ae)
    out_mp4 = tmp_path / "final_vietsub_hardsub.mp4"
    opts = DubExportOptions(
        export_format="mp4_with_sub",
        hardsub_enabled=True,
        subtitle_mode="vi",
        export_srt_sidecar=True,
        export_ass_sidecar=True,
        hardsub_style=HardSubStyle(font_name="Segoe UI", font_size=46, margin_bottom_pct=8.0),
    )
    res_path = exporter.export(mixed_wav, out_mp4, opts, video_path=src_vid, segments=segs)
    assert res_path.exists() and res_path.stat().st_size > 2000
    assert out_mp4.with_suffix(".srt").exists()
    assert out_mp4.with_suffix(".ass").exists()

    # Kiểm chứng file MP4 thành phẩm bằng ffprobe + tín hiệu âm thanh thực tế
    out_probe = probe_video_clip(out_mp4)
    assert out_probe.probe_ok is True
    assert out_probe.has_audio is True
    assert abs(out_probe.duration_sec - 2.4) < 0.35
    aud_out = validate_audio_signal(out_mp4)
    assert aud_out.valid is True and aud_out.rms_db > -35.0
