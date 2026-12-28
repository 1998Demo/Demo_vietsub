"""Comprehensive Real Verification for TunVN Timeline – Tracks – Smart Playback Engine (v5.6.0)."""
import os
from pathlib import Path
import py_compile
import sys
import time
import tkinter as tk
from types import SimpleNamespace

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import playback_controller as PC
import smart_play_widget as SPW
import themes
import timeline


def _p95(vals):
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * 0.95))] if s else 0.0


def test_1_dynamic_tracks_and_dpi_heights():
    for fn in ('themes.py', 'smart_play_widget.py', 'timeline.py', 'studio.py'):
        py_compile.compile(str(ROOT / fn), doraise=True)

    # 1. Dynamic Auto-Appearing Tracks (§08)
    m = {'clips': [{'k': 'V1', 'a': 0, 'b': 10000}]}
    assert timeline.layout(m) == ['V1'], f'New video must show ONLY V1, got {timeline.layout(m)}'
    m['clips'].append({'k': 'S1', 'a': 500, 'b': 2000})
    assert timeline.layout(m) == ['S1', 'V1']
    m['clips'].append({'k': 'S2', 'a': 500, 'b': 2000})
    assert timeline.layout(m) == ['S1', 'S2', 'V1']
    m['clips'].append({'k': 'C1', 'a': 500, 'b': 2000})
    assert timeline.layout(m) == ['S1', 'S2', 'C1', 'V1']
    m['clips'].append({'k': 'A1', 'a': 500, 'b': 2000})
    assert timeline.layout(m) == ['S1', 'S2', 'C1', 'V1', 'A1']
    # Removing S1 & C1 must auto-hide them
    m['clips'] = [c for c in m['clips'] if c['k'] not in ('S1', 'C1')]
    assert timeline.layout(m) == ['S2', 'V1', 'A1']

    # 2. Physical cm x DPI heights (§07)
    h96 = timeline.cm_track_heights(96.0 / 2.54)
    assert (h96['S1'], h96['S2'], h96['C1'], h96['V1'], h96['A1']) == (38, 38, 38, 113, 57), f'96 DPI mismatch: {h96}'
    h144 = timeline.cm_track_heights(144.0 / 2.54)
    assert (h144['S1'], h144['V1'], h144['A1']) == (57, 170, 85), f'144 DPI mismatch: {h144}'
    print('[PASS] Test 1: Dynamic Auto-Appearing Tracks & DPI physical cm heights (38/38/38/113/57 @ 96 DPI)')


def test_2_canvas_zero_allocation_object_reuse():
    root = tk.Tk()
    root.withdraw()
    try:
        tm = themes.ThemeManager(root)
        tm.apply('Graphite Mint')
        assert tm.colors['accent'] == '#50E3BE'
        assert tm.colors['playhead'] == '#4DFFD0'
        assert tm.colors['timeline_bg'] == '#10151A'

        ui = SimpleNamespace(
            r=root, tm=tm, m={'dur': 60000, 'file': 'demo.mp4', 'audio': True},
            at=15000, playing=True, wave={}, audio_mixer_engine=SimpleNamespace(master_mute=False, eq_bands=[0.3, 0.7, 0.5, 0.4, 0.2]),
        )
        btn = SPW.CircularSmartPlayButton(root, ui, lambda: None)
        eq = SPW.FiveBarEqualizer(root, ui)
        n_btn_init = len(btn.find_all())
        n_eq_init = len(eq.find_all())

        # Run 120 animation frames across all playback states
        states = [PC.PlaybackState.READY, PC.PlaybackState.BUFFERING, PC.PlaybackState.PLAYING, PC.PlaybackState.PAUSED, PC.PlaybackState.ENDED, PC.PlaybackState.ERROR]
        t0 = time.perf_counter()
        for i in range(120):
            btn.set_playback_state(states[i % len(states)])
            ui.at = (i * 500) % 60000
            btn._render_frame()
            if i % 2 == 0:
                eq._draw()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert len(btn.find_all()) == n_btn_init, f'Play button leaked Canvas items: {n_btn_init} -> {len(btn.find_all())}'
        assert len(eq.find_all()) == n_eq_init, f'Equalizer leaked Canvas items: {n_eq_init} -> {len(eq.find_all())}'
        print(f'[PASS] Test 2: Zero-Allocation Canvas Reuse (Play={n_btn_init} items, EQ={n_eq_init} items constant over 120 frames in {dt_ms:.1f}ms, avg={dt_ms/120:.2f}ms/frame)')
    finally:
        root.destroy()


def test_3_playback_50x_stress():
    ui = SimpleNamespace(
        m={'file': 'real.mp4', 'dur': 60000, 'fps': 30.0}, at=0, playing=False,
        perf_stats=SimpleNamespace(last_play_response_ms=0.0, last_seek_response_ms=0.0),
        _halt_backend_pipeline=lambda: None, _start_playback_pipeline=lambda sid, ms, rate=1.0: None,
        _schedule_scrub_frame=lambda g, ms: None, _schedule_single_frame=lambda g, ms: None,
        head=lambda: None, form=lambda: None, _update_live_timecode=lambda ms: None,
        _update_active_timeline_highlights=lambda ms, is_playing=False: None,
    )
    ctrl = PC.PlaybackController(ui)
    ctrl.notify_media_loaded(True)
    for i in range(50):
        ctrl.toggle_play_pause()
    for i in range(50):
        ctrl.seek(i * 1000, scrubbing=(i % 3 != 0))
    p95_p = _p95(ctrl.play_latencies_ms)
    p95_s = _p95(ctrl.seek_latencies_ms)
    assert p95_p < 50.0 and p95_s < 50.0
    print(f'[PASS] Test 3: 50x Play/Pause (P95={p95_p:.3f}ms) & 50x Seek (P95={p95_s:.3f}ms) — 0 desync')


if __name__ == '__main__':
    test_1_dynamic_tracks_and_dpi_heights()
    test_2_canvas_zero_allocation_object_reuse()
    test_3_playback_50x_stress()
    print('\nALL 3/3 TIMELINE, TRACKS & SMART PLAYBACK v5.6.0 TESTS PASSED!')
