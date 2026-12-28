"""Comprehensive Real Stress Test & Benchmark for TunVN v5.2.0
(PlaybackController, Play/Pause 200x, Seek Gen ID, Real PCM Stereo VU Meter, Compact Timeline)."""
import math
import os
import py_compile
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import playback_controller as PC
import realtime_audio_mixer as RAM
import timeline


def _p95(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * 0.95))]


def test_1_compile():
    for fn in ('playback_controller.py', 'realtime_audio_mixer.py', 'timeline.py', 'studio.py', 'release_tunvn.py'):
        py_compile.compile(str(ROOT / fn), doraise=True)
    print('[PASS] Test 1: Compile 5 core modules cleanly')


def test_2_play_pause_200x_and_seek():
    state_log = []
    halted = [0]
    started = [0]

    ui = SimpleNamespace(
        m={'file': 'dummy.mp4', 'dur': 60000, 'fps': 25.0},
        at=0,
        playing=False,
        perf_stats=SimpleNamespace(last_play_response_ms=0.0, last_seek_response_ms=0.0),
        _halt_backend_pipeline=lambda: halted.__setitem__(0, halted[0] + 1),
        _start_playback_pipeline=lambda sid, ms, rate=1.0: started.__setitem__(0, started[0] + 1),
        _schedule_scrub_frame=lambda gen, ms: None,
        _schedule_single_frame=lambda gen, ms: None,
        head=lambda: None,
        form=lambda: None,
        _update_live_timecode=lambda ms: None,
        _update_active_timeline_highlights=lambda ms, is_playing=False: None,
    )
    ctrl = PC.PlaybackController(ui)
    ctrl.add_listener(lambda st, err='': state_log.append(st))
    ctrl.notify_media_loaded(True)
    assert ctrl.state == PC.PlaybackState.READY

    # 200 rapid Play/Pause toggles (§21.01)
    for i in range(200):
        ctrl.toggle_play_pause()
        expected = PC.PlaybackState.PLAYING if (i % 2 == 0) else PC.PlaybackState.PAUSED
        assert ctrl.state == expected, f'Toggle #{i}: expected {expected}, got {ctrl.state}'
        assert ui.playing == (expected == PC.PlaybackState.PLAYING)

    p95_play = _p95(ctrl.play_latencies_ms)
    p95_pause = _p95(ctrl.pause_latencies_ms)
    assert p95_play < 50.0, f'Play P95 too slow: {p95_play:.2f}ms'
    assert p95_pause < 50.0, f'Pause P95 too slow: {p95_pause:.2f}ms'

    # 100 rapid Scrub Seeks preserving Playing state (§13, §21.04)
    ctrl.play()
    assert ctrl.state == PC.PlaybackState.PLAYING
    for i in range(100):
        ctrl.seek(i * 500, scrubbing=True)
    assert ctrl.state == PC.PlaybackState.SEEKING
    ctrl.seek(25000, scrubbing=False)
    assert ctrl.state == PC.PlaybackState.PLAYING and ui.at == 25000
    p95_seek = _p95(ctrl.seek_latencies_ms)
    assert p95_seek < 33.0, f'Seek P95 too slow: {p95_seek:.2f}ms'

    # Reset Empty on Delete Media (§18, §21.19)
    ctrl.reset_empty()
    assert ctrl.state == PC.PlaybackState.EMPTY and not ui.playing
    print(f'[PASS] Test 2: 200x Play/Pause (Play P95={p95_play:.3f}ms, Pause P95={p95_pause:.3f}ms) & 100x Seek (P95={p95_seek:.3f}ms) — 0 desync')


def test_3_real_pcm_vu_meter():
    eng = RAM.RealtimeAudioMixerEngine(sample_rate=48000)
    eng.set_from_state({'bgm': 30, 'orig': 100, 'dub': 100, 'separated': False, 'ducking': False})
    n = RAM.BLOCK_SAMPLES
    t = np.arange(n, dtype=np.float32) / 48000.0

    # 1) Normal -6 dBFS sine wave
    sine_l = (0.5 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)
    sine_r = (0.25 * np.sin(2.0 * math.pi * 880.0 * t)).astype(np.float32)
    blk = np.stack([sine_l, sine_r], axis=1)
    for _ in range(5):
        eng.mix_block(None, blk, None)
    assert -15.0 < eng.dbfs_l < -3.0, f'Expected L around -6..-9 dBFS, got {eng.dbfs_l:.1f}'
    assert eng.dbfs_l > eng.dbfs_r + 3.0, f'Expected L > R, got L={eng.dbfs_l:.1f} R={eng.dbfs_r:.1f}'
    assert not eng.meter_clip

    # 2) Loud 200% gain -> real clipping indicator + soft limiter safety
    eng.orig_gain = 2.0
    hot = np.stack([0.8 * np.sin(2.0 * math.pi * 440.0 * t), 0.8 * np.sin(2.0 * math.pi * 440.0 * t)], axis=1).astype(np.float32)
    out_hot = eng.mix_block(None, hot, None)
    assert eng.meter_clip and eng.clip_l and eng.clip_r, f'Expected clipping flag, got clip={eng.meter_clip}'
    assert float(np.max(np.abs(out_hot))) <= 0.95, 'Soft limiter failed to cap output!'

    # 3) Silence & Master Mute -> meters must drop to -60 dBFS (no fake animation!)
    eng.master_mute = True
    for _ in range(60):
        eng.mix_block(None, hot, None)
    assert eng.dbfs_l < -58.0 and eng.dbfs_r < -58.0, f'Muted meter must drop to -60 dBFS, got {eng.dbfs_l:.1f}/{eng.dbfs_r:.1f}'
    assert not eng.meter_clip
    print(f'[PASS] Test 3: Real PCM Stereo L/R VU Meter (normal, clip+limiter, mute->-60dBFS)')


def test_4_compact_timeline_and_text_truncation():
    assert timeline.DEFAULT_TRACK_HEIGHTS['T1'] == 22
    assert timeline.DEFAULT_TRACK_HEIGHTS['V1'] == 36
    assert timeline.DEFAULT_TRACK_HEIGHTS['A1'] == 22
    assert timeline.TIMELINE_HEIGHT_MODES['Siêu gọn']['V1'] == 24
    assert timeline.TIMELINE_HEIGHT_MODES['Chi tiết']['V1'] == 64
    h_mid = timeline.scale_track_heights(35.0)
    assert h_mid['V1'] == 36 and h_mid['T1'] == 22 and h_mid['A1'] == 22
    short = timeline.truncate_clip_text('Anh đi đâu vậy đợi em với!', 48)
    assert short.endswith('…') and len(short) <= 9, f'Bad truncation: {short!r}'
    full = timeline.truncate_clip_text('Đợi em!', 120)
    assert full == 'Đợi em!'
    print('[PASS] Test 4: Compact Professional Timeline heights (16/24/16, 22/36/22, 36/64/42) & subtitle ellipsis')


if __name__ == '__main__':
    test_1_compile()
    test_2_play_pause_200x_and_seek()
    test_3_real_pcm_vu_meter()
    test_4_compact_timeline_and_text_truncation()
    print('\nALL 4/4 PLAYBACK, AUDIO VISUALIZER & COMPACT TIMELINE TESTS PASSED!')
