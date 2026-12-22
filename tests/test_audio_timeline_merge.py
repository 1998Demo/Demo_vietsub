from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from core.audio_engine import AudioEngine
from core.dubbing import DubExportOptions, DubExporter, DubMixConfig, VocalSeparatorAndMixer
from core.models import Segment
from core.subprocess_utils import no_window_kwargs


def _make_wav(ae: AudioEngine, path: Path, duration_s: float = 0.4, freq: int = 440, sr: int = 24000, ch: int = 1) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff, "FFmpeg is required"
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate={sr}:duration={duration_s}",
        "-ac", str(ch), "-c:a", "pcm_s16le",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0, proc.stderr
    return path


def _make_mp4(ae: AudioEngine, path: Path, duration_s: float = 3.0) -> Path:
    ff = ae._resolve_ffmpeg()
    assert ff, "FFmpeg is required"
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x111113:s=320x180:d={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=24000:duration={duration_s}",
        "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0, proc.stderr
    return path


def test_audio_engine_has_merge_segments_to_timeline():
    ae = AudioEngine()
    assert hasattr(ae, "merge_segments_to_timeline")
    assert callable(ae.merge_segments_to_timeline)


def test_merge_1_clip_10_clips_and_chunked_40_clips_with_gaps(tmp_path: Path):
    ae = AudioEngine()

    # 1 clip at 500ms (dur 400ms) -> total ~900ms (silence preserved before clip)
    c1 = _make_wav(ae, tmp_path / "Dự án tiếng Việt" / "câu 01.wav", duration_s=0.4, freq=440)
    out1 = ae.merge_segments_to_timeline([(500, c1, 1)], tmp_path / "Dự án tiếng Việt" / "out_1.wav")
    assert out1.is_file()
    dur1 = ae.get_duration_ms(out1)
    assert 820 <= dur1 <= 1050, f"Expected ~900ms, got {dur1}ms"

    # 10 clips passed OUT OF ORDER with mixed sample rates (16k/44.1k) and channels (mono/stereo)
    clips_10 = []
    for i in range(10):
        sr = 16000 if i % 2 == 0 else 44100
        ch = 1 if i % 3 == 0 else 2
        p = _make_wav(ae, tmp_path / f"line_{i:02d}.wav", duration_s=0.35, freq=360 + i * 30, sr=sr, ch=ch)
        clips_10.append((i * 800, p, i + 1))
    clips_10_unsorted = list(reversed(clips_10))
    out10 = ae.merge_segments_to_timeline(clips_10_unsorted, tmp_path / "out_10.wav", sample_rate=24000, channels=1)
    dur10 = ae.get_duration_ms(out10)
    # Last clip starts at 9*800=7200ms + 350ms = 7550ms
    assert 7400 <= dur10 <= 7800, f"Expected ~7550ms preserving silence gaps, got {dur10}ms"

    # 40 clips -> exercises chunked multi-pass merge (>32 clips) & progress callback
    base_clip = _make_wav(ae, tmp_path / "base_short.wav", duration_s=0.2, freq=500)
    clips_40 = [(i * 300, base_clip, i + 1) for i in range(40)]
    progress_calls: list[tuple[int, int, str]] = []
    out40 = ae.merge_segments_to_timeline(
        clips_40,
        tmp_path / "out_40.wav",
        on_progress=lambda cur, tot, msg: progress_calls.append((cur, tot, msg)),
    )
    assert out40.is_file()
    dur40 = ae.get_duration_ms(out40)
    # Last clip at 39*300 = 11700 + 200 = 11900ms
    assert 11700 <= dur40 <= 12200, f"Expected ~11900ms, got {dur40}ms"
    assert len(progress_calls) >= 3


def test_merge_overlapping_modes_and_validation_errors(tmp_path: Path):
    ae = AudioEngine()
    w1 = _make_wav(ae, tmp_path / "ov1.wav", duration_s=0.8, freq=440)
    w2 = _make_wav(ae, tmp_path / "ov2.wav", duration_s=0.8, freq=660)

    # Overlapping at 300ms: mix preserves timestamp (~1100ms), shift pushes w2 to 800ms (~1600ms)
    out_mix = ae.merge_segments_to_timeline([(0, w1, 1), (300, w2, 2)], tmp_path / "ov_mix.wav", overlap_mode="mix")
    out_shift = ae.merge_segments_to_timeline([(0, w1, 1), (300, w2, 2)], tmp_path / "ov_shift.wav", overlap_mode="shift")
    dur_mix = ae.get_duration_ms(out_mix)
    dur_shift = ae.get_duration_ms(out_shift)
    assert 1020 <= dur_mix <= 1220
    assert 1520 <= dur_shift <= 1720

    # Validation: missing file reports exact line ID
    with pytest.raises(FileNotFoundError, match="dòng #7"):
        ae.merge_segments_to_timeline([(0, tmp_path / "missing.wav", 7)], tmp_path / "err1.wav")

    # Validation: empty/corrupted file reports exact line ID
    bad_wav = tmp_path / "empty.wav"
    bad_wav.write_bytes(b"RIFF" + b"\x00" * 10)
    with pytest.raises(ValueError, match="dòng #9"):
        ae.merge_segments_to_timeline([(0, bad_wav, 9)], tmp_path / "err2.wav")

    # Validation: negative timestamp reports exact line ID
    with pytest.raises(ValueError, match="dòng #3"):
        ae.merge_segments_to_timeline([(-250, w1, 3)], tmp_path / "err3.wav")


def test_merge_segments_objects_and_export_mp4(tmp_path: Path):
    ae = AudioEngine()
    video = _make_mp4(ae, tmp_path / "source.mp4", duration_s=3.0)
    w1 = _make_wav(ae, tmp_path / "seg1.wav", duration_s=0.6, freq=480)
    w2 = _make_wav(ae, tmp_path / "seg2.wav", duration_s=0.7, freq=580)
    segs = [
        Segment(index=1, start_ms=200, end_ms=900, speaker_id="NV1", source_text="A", translated_text="Câu một", tts_audio_path=str(w1)),
        Segment(index=2, start_ms=1400, end_ms=2200, speaker_id="NV2", source_text="B", translated_text="Câu hai", tts_audio_path=str(w2)),
    ]

    merged_wav = ae.merge_segments_to_timeline(segs, tmp_path / "merged_dub.wav", total_duration_ms=3000)
    assert merged_wav.is_file()
    assert ae.get_duration_ms(merged_wav) >= 2900

    mixer = VocalSeparatorAndMixer(audio_engine=ae)
    mixed = mixer.mix_final_audio(merged_wav, tmp_path / "mixed.wav", DubMixConfig(mode="duck_orig"), video_path=video)
    exporter = DubExporter(audio_engine=ae)
    out_mp4 = exporter.export(mixed, tmp_path / "final_dubbed.mp4", DubExportOptions(export_format="mp4"), video_path=video)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
