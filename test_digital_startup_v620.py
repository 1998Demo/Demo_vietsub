"""TunVN Digital Startup — Automated Visual, Functional & 20-Cycle Stress Suite (§14)."""
import gc
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import digital_startup as DS


class TestTunVNDigitalStartup(unittest.TestCase):
    def test_01_led_formula_and_settings_roundtrip(self):
        self.assertEqual(DS.compute_led_count(0, 0.0), 0)
        self.assertEqual(DS.compute_led_count(1, 0.0), 10)
        self.assertEqual(DS.compute_led_count(3, 0.5), 35)
        self.assertEqual(DS.compute_led_count(6, 0.0), 60)

        orig = DS.load_startup_settings()
        try:
            DS.save_startup_settings({**orig, 'reduce_motion': True, 'show_tech_info': True})
            reloaded = DS.load_startup_settings()
            self.assertTrue(reloaded['reduce_motion'])
            self.assertTrue(reloaded['show_tech_info'])
        finally:
            DS.save_startup_settings(orig)

    def test_02_60_led_zero_allocation_esc_error_and_20_cycles(self):
        proc = psutil.Process(os.getpid())
        root = tk.Tk()
        root.withdraw()
        try:
            # 1. Verify 60 LEDs + Zero-Allocation Canvas Reuse + Completion State
            sp = DS.TunVNDigitalSplash(root, settings={'show_splash': True, 'reduce_motion': True})
            self.assertEqual(len(sp._led_ids), 60)
            self.assertEqual(sp.W, 820)
            self.assertEqual(sp.H, 410)
            base_items = len(sp.canvas.find_all())
            for step in range(1, 7):
                sp.set_step(step, 0.5)
                sp._render_leds(time.perf_counter())
            self.assertEqual(len(sp.canvas.find_all()), base_items, 'LED animation must NOT allocate new canvas items!')
            sp.set_complete()
            self.assertTrue(all(c == DS.BRAND_RED for c in sp._last_led_colors))
            self.assertEqual(sp._last_glow_idx, -1)

            # 2. Verify Smart Error Overlay & Esc hide
            sp.show_error(3, 'Test missing font fallback', log_path='')
            self.assertIsNotNone(sp._error_frame)
            sp.hide_for_background()
            self.assertTrue(sp._hidden_by_esc)
            sp.close_safe(fade_out=False)
            self.assertIsNone(sp._anim_id)
            self.assertIsNone(sp._fade_id)

            # 3. Verify --no-splash skips UI cleanly
            sp_off = DS.TunVNDigitalSplash(root, no_splash=True)
            self.assertTrue(sp_off._disabled)
            sp_off.close_safe(fade_out=False)

            # 4. 20 consecutive open/step/close cycles (§14)
            gc.collect()
            ram_before = proc.memory_info().rss / (1024 * 1024)
            open_ms = []
            for _ in range(20):
                t0 = time.perf_counter()
                s = DS.TunVNDigitalSplash(root, settings={'show_splash': True, 'reduce_motion': True})
                open_ms.append((time.perf_counter() - t0) * 1000.0)
                s.set_step(3, 0.5)
                s.set_complete()
                s.close_safe(fade_out=False)
                self.assertIsNone(s._anim_id)
            gc.collect()
            ram_after = proc.memory_info().rss / (1024 * 1024)
            print(f'\n[BENCH] 20x Splash open/close: avg={statistics.mean(open_ms):.1f}ms | max={max(open_ms):.1f}ms | RAM delta={ram_after-ram_before:+.2f}MB')
            self.assertLess(statistics.mean(open_ms), 300.0)
            self.assertLess(ram_after - ram_before, 15.0)
        finally:
            root.destroy()

    def test_03_real_app_smoke_startup(self):
        """Launch real app.py --smoke-check end-to-end and measure real startup time."""
        with tempfile.TemporaryDirectory() as td:
            out_f = Path(td) / 'smoke.txt'
            t0 = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, str(Path(ROOT) / 'app.py'), '--smoke-check', '--smoke-out', str(out_f)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            dt = time.perf_counter() - t0
            self.assertEqual(proc.returncode, 0, f'app.py failed: {proc.stderr}')
            self.assertTrue(out_f.is_file())
            txt = out_f.read_text(encoding='utf-8').strip()
            self.assertIn('TUNVN_SMOKE_OK', txt)
            self.assertIn('mods=ok', txt)
            print(f'[BENCH] Real app.py cold startup + smoke-check: {dt:.2f}s | {txt}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
