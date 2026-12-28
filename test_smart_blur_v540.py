"""Real Verification & Benchmark for TunVN Smart Blur – Smart Subtitle Cover (v5.4.0)."""
import os
from pathlib import Path
import py_compile
import sys
import tempfile
import time

import cv2
import numpy as np

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blur_engine as BE


def test_1_compile_and_7_modes_benchmark():
    py_compile.compile(str(ROOT / 'blur_engine.py'), doraise=True)
    py_compile.compile(str(ROOT / 'blur_panel.py'), doraise=True)

    # 1080p frame with bright colorful background + white-outlined subtitle at bottom
    f1080 = np.zeros((1080, 1920, 3), dtype=np.uint8)
    f1080[:, :, 0] = 60
    f1080[:, :, 1] = 140
    f1080[:, :, 2] = 210
    cv2.putText(f1080, 'CHINESE SUBTITLE WHITE OUTLINE', (380, 950), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (0, 0, 0), 9, cv2.LINE_AA)
    cv2.putText(f1080, 'CHINESE SUBTITLE WHITE OUTLINE', (380, 950), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (255, 255, 255), 3, cv2.LINE_AA)

    f4k_v = cv2.resize(f1080, (2160, 3840), interpolation=cv2.INTER_LINEAR)

    for mk, ml in BE.SMART_COVER_METHODS:
        c = dict(BE.default_blur_params(), k='C1', a=0, b=5000, x=15.0, y=80.0, w=70.0, h=14.0, method=mk, mode='blur')
        t0 = time.perf_counter()
        out_drag = BE.apply_blur_clips_to_rgb(f1080, [c], 1000, dragging=True, preview_quality='Auto')
        dt_drag = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        out_full = BE.apply_blur_clips_to_rgb(f1080, [c], 1000, dragging=False, preview_quality='Chất lượng đầy đủ')
        dt_full = (time.perf_counter() - t1) * 1000.0
        # Verify pixels strictly outside ROI remain 100% bit-exact untouched!
        assert np.array_equal(f1080[:400, :], out_full[:400, :]), f'{mk} modified pixels outside ROI!'
        # Verify Glass Blur preserves background color (not black opaque bar!)
        if mk == 'glass':
            mean_g = float(out_full[900:1000, 600:1200, 1].mean())
            assert mean_g > 90.0, f'Glass Blur darkened background too much: mean_g={mean_g:.1f}'
        assert dt_drag < 50.0, f'{mk} drag latency too slow: {dt_drag:.2f}ms'
        print(f'  [OK] {ml:20s}: 1080p drag={dt_drag:5.2f}ms | full={dt_full:6.2f}ms')

    # 4K vertical drag latency check
    c4 = dict(BE.default_blur_params(), k='C1', a=0, b=5000, x=7.0, y=78.0, w=86.0, h=12.0, method='smart_ai', mode='blur')
    t0 = time.perf_counter()
    _ = BE.apply_blur_clips_to_rgb(f4k_v, [c4], 1000, dragging=True, preview_quality='Auto')
    dt_4k = (time.perf_counter() - t0) * 1000.0
    assert dt_4k < 50.0, f'4K drag latency > 50ms: {dt_4k:.2f}ms'
    print(f'[PASS] Test 1: All 7 Smart Cover modes verified & 4K vertical drag={dt_4k:.2f}ms (<50ms)')


def test_2_ai_auto_track_scanner_skips_clean_segments():
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, 'mixed_sub_and_clean.mp4')
        vw = cv2.VideoWriter(str(vp), cv2.VideoWriter_fourcc(*'mp4v'), 20.0, (720, 1280))
        for i in range(60):  # 3.0 seconds: 0-1s white sub, 1-2s CLEAN (no sub), 2-3s yellow sub
            bg = np.full((1280, 720, 3), (80, 120, 160), dtype=np.uint8)
            if i < 20:
                cv2.putText(bg, 'WHITE SUBTITLE LINE 1', (90, 1080), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 7, cv2.LINE_AA)
                cv2.putText(bg, 'WHITE SUBTITLE LINE 1', (90, 1080), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2, cv2.LINE_AA)
            elif i >= 40:
                cv2.putText(bg, 'YELLOW SUBTITLE LINE 2', (85, 1080), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 7, cv2.LINE_AA)
                cv2.putText(bg, 'YELLOW SUBTITLE LINE 2', (85, 1080), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 235, 255), 2, cv2.LINE_AA)
            vw.write(bg)
        vw.release()

        segs = BE.scan_video_subtitles_for_blur(str(vp), zone='Phía dưới video', sensitivity=75, expand_px=6, stabilize=85, scan_fps=4.0)
        assert len(segs) >= 2, f'Expected >=2 separate subtitle segments (skipping clean middle), got {segs}'
        # Confirm middle clean gap around 1500ms is NOT covered!
        covered_mid = any(s['a'] <= 1500 <= s['b'] for s in segs)
        assert not covered_mid, f'Clean segment at 1500ms should NOT be blurred! segs={segs}'
        BE.clear_blur_caches()
        print(f'[PASS] Test 2: AI Auto Track detected {len(segs)} subtitle segments and skipped clean gap cleanly')


def test_3_ui_panel_4_tabs():
    import tkinter as tk
    from types import SimpleNamespace
    import themes as TM
    import blur_panel as BP

    root = tk.Tk()
    root.withdraw()
    try:
        tm = TM.ThemeManager(root)
        c1 = dict(BE.default_blur_params(), id='c1_test', k='C1', a=0, b=5000, text='Vùng che 01', x=7.0, y=78.0, w=86.0, h=12.0)
        ui = SimpleNamespace(
            r=root, tm=tm, m={'file': '', 'dur': 5000, 'hidden': [], 'clips': [c1]},
            at=1000, _last_frame=None, _current_canvas_dims=lambda: (1080, 1920),
            current=lambda: c1, mark=lambda *a: None, draw=lambda: None,
            draw_blur=lambda: None, status=lambda *a: None, choose=lambda *a: None,
            _render_blur_live=lambda **kw: None, set_blur_split_compare=lambda f: None,
        )
        panel = BP.SmartBlurPanel(root, ui)
        for tk_key, _lbl in BE.COVER_TABS:
            panel._select_panel_tab(tk_key)
            panel.update_idletasks()
        panel.destroy()
    finally:
        root.destroy()
    print('[PASS] Test 3: SmartBlurPanel 4-tab UI ([Tự động] [Thủ công] [Phục hồi] [Nâng cao]) OK')


if __name__ == '__main__':
    test_1_compile_and_7_modes_benchmark()
    test_2_ai_auto_track_scanner_skips_clean_segments()
    test_3_ui_panel_4_tabs()
    print('\nALL 3/3 SMART BLUR – SMART SUBTITLE COVER TESTS PASSED!')
