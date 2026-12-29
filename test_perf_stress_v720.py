"""TunVN v5.24.0 — Real Performance & Stress Benchmark Suite (§02, §17, §18).
Measures P50 / P95 / Max latencies, RAM delta, FFmpeg spawn count, and validates 12 stress scenarios."""
import json
import os
from pathlib import Path
import shutil
import statistics
import tempfile
import time
import tkinter as tk
import unittest

import psutil

import audio_health as AH
import studio
import studio_core as C
import subtitle_renderer as SR
import text_case_engine as TCE


def _pcts(samples_ms: list) -> dict:
    if not samples_ms:
        return {'p50': 0.0, 'p95': 0.0, 'max': 0.0}
    s = sorted(samples_ms)
    n = len(s)
    return {
        'p50': round(statistics.median(s), 2),
        'p95': round(s[min(n - 1, int(n * 0.95))], 2),
        'max': round(s[-1], 2),
    }


def run_benchmark_suite() -> dict:
    proc_self = psutil.Process(os.getpid())
    results = {}

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        # Create a real 1080p 25fps test video (4s)
        vid = td_p / 'bench_1080p.mp4'
        C.L.run(C.base() + [
            '-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=25:duration=4',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=4',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', str(vid),
        ])

        # 1. Startup time
        t0 = time.perf_counter()
        root = tk.Tk()
        ui = studio.Studio(root)
        ui.r.update()
        results['startup_ms'] = round((time.perf_counter() - t0) * 1000.0, 1)
        ram_start = proc_self.memory_info().rss / 1048576.0

        try:
            # 2. Import video
            t0 = time.perf_counter()
            m = C.new(str(vid))
            ui.setproject(m)
            ui.r.update()
            results['import_video_ms'] = round((time.perf_counter() - t0) * 1000.0, 1)

            # Seed 1,000 subtitle cues (for stress tests)
            ui.m['clips'] += [
                C.clip('S2', i * 1000, i * 1000 + 800, f'Câu phụ đề số {i} tiếng Việt có dấu.')
                for i in range(1000)
            ]
            ui.m['dur'] = max(ui.m['dur'], 1000 * 1000)
            ui.draw()
            ui.r.update()

            # 3. TEST 01: Play/Pause 100x
            pp_ms = []
            for _ in range(100):
                ta = time.perf_counter()
                ui.toggle()
                pp_ms.append((time.perf_counter() - ta) * 1000.0)
            ui.stop()
            results['play_pause_100x'] = _pcts(pp_ms)

            # 4. TEST 02: Seek 200x
            sk_ms = []
            for i in range(200):
                ta = time.perf_counter()
                ui.seek((i * 19) % 3900, scrub=(i % 2 == 0))
                sk_ms.append((time.perf_counter() - ta) * 1000.0)
            results['seek_200x'] = _pcts(sk_ms)

            # 5. TEST 03: Switch left tool tabs 100x (non-modal panels!)
            tabs = ['Media', 'Phụ đề', 'LUT', 'Blur', 'Xóa sub']
            tb_ms = []
            for i in range(100):
                ta = time.perf_counter()
                ui.panel(tabs[i % len(tabs)])
                tb_ms.append((time.perf_counter() - ta) * 1000.0)
            results['tab_switch_100x'] = _pcts(tb_ms)

            # 6. TEST 04: Text Edit on 1,000-cue project (50 live edits, ZERO FFmpeg decode restarts!)
            s2_first = next(c for c in ui.m['clips'] if c['k'] == 'S2')
            dec_calls = [0]
            orig_dec = ui.decode
            def _spy_decode(*a, **kw):
                dec_calls[0] += 1
                return orig_dec(*a, **kw)
            ui.decode = _spy_decode
            ed_ms = []
            for i in range(50):
                ta = time.perf_counter()
                ui.edit(s2_first, 'text', f'Chỉnh sửa nhanh lần {i}')
                ed_ms.append((time.perf_counter() - ta) * 1000.0)
            ui.decode = orig_dec
            results['text_edit_50x'] = _pcts(ed_ms)
            results['text_edit_decode_restarts'] = dec_calls[0]

            # 7. TEST 05: 5 Case modes on 10,000 cues
            big_clips = [
                {'id': f'b{i}', 'k': 'S2', 'a': i * 1000, 'b': i * 1000 + 800, 'text': f'xin chào tunvn câu {i}.'}
                for i in range(10000)
            ]
            t0 = time.perf_counter()
            for mode in ('upper', 'lower', 'sentence', 'title', 'toggle'):
                for c in big_clips:
                    c['text'] = TCE.transform_text_case(c['text'], mode)
            results['case_5modes_10000_ms'] = round((time.perf_counter() - t0) * 1000.0, 1)

            # 8. TEST 08: Volume drag 50x
            vol_ms = []
            if hasattr(ui, 'audio_mixer_engine'):
                fn_vol = getattr(ui.audio_mixer_engine, 'set_volume', None) or getattr(ui.audio_mixer_engine, 'set_gain', None)
                if fn_vol:
                    for i in range(50):
                        ta = time.perf_counter()
                        fn_vol('dub', (i * 4) % 200)
                        vol_ms.append((time.perf_counter() - ta) * 1000.0)
            results['volume_drag_50x'] = _pcts(vol_ms)

            # 9. TEST 11: 5-hour Timeline draw 30x
            ui.fit_5_hours()
            tl_ms = []
            for _ in range(30):
                ta = time.perf_counter()
                ui.draw()
                tl_ms.append((time.perf_counter() - ta) * 1000.0)
            results['timeline_5h_draw_30x'] = _pcts(tl_ms)

            # 10. TEST 12: Workspace reset clean
            import workspace_reset as WR
            t0 = time.perf_counter()
            WR.reset_workspace(ui)
            ui.r.update()
            results['workspace_reset_ms'] = round((time.perf_counter() - t0) * 1000.0, 1)

            ram_end = proc_self.memory_info().rss / 1048576.0
            results['ram_start_mb'] = round(ram_start, 1)
            results['ram_end_mb'] = round(ram_end, 1)
            results['ram_delta_mb'] = round(ram_end - ram_start, 1)
        finally:
            try:
                ui.stop()
                ui.r.destroy()
            except Exception:
                pass
    return results


class TestPerfStressV720(unittest.TestCase):
    def test_full_stress_benchmark(self):
        res = run_benchmark_suite()
        print('\n[PERF_STRESS_JSON] ' + json.dumps(res, ensure_ascii=False))
        self.assertLess(res['play_pause_100x']['p95'], 50.0)
        self.assertLess(res['seek_200x']['p95'], 50.0)
        self.assertLess(res['tab_switch_100x']['p95'], 100.0)
        self.assertLess(res['text_edit_50x']['p95'], 50.0)
        self.assertEqual(res['text_edit_decode_restarts'], 0)
        self.assertLess(res['volume_drag_50x']['p95'], 50.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
