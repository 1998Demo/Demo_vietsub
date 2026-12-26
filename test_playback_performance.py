"""Comprehensive Playback Performance & Smoothness Acceptance Suite (§15)."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import playback_engine as PE
import studio_core as C
from studio import Studio


@unittest.skipUnless((os.environ.get('DISPLAY') or os.name == 'nt') and shutil.which('ffmpeg'), 'GUI & FFmpeg required')
class PlaybackPerformanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._d = tempfile.TemporaryDirectory()
        d = Path(cls._d.name)
        cls.v_1080p30 = str(d / 'v_1080p30.mp4')
        cls.v_1080p60 = str(d / 'v_1080p60.mp4')
        cls.v_vert = str(d / 'v_vert_1080x1920.mp4')
        cls.v_hevc = str(d / 'v_hevc.mp4')
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=30:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_1080p30])
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=60:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_1080p60])
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=24:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_vert])
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx265', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_hevc])

    @classmethod
    def tearDownClass(cls):
        cls._d.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.perf_path = Path(self._tmp.name) / 'perf.json'
        self._p1 = patch('playback_engine.PERF_CFG_PATH', self.perf_path)
        self._p2 = patch('themes.location', return_value=Path(self._tmp.name) / 'theme.json')
        self._p1.start(); self._p2.start()
        self.r = tk.Tk()
        self.r.geometry('1440x860+40+40')
        self.s = Studio(self.r)
        self.errors = []
        self.r.report_callback_exception = lambda t, v, b: self.errors.append(str(v))
        self.r.update()

    def tearDown(self):
        try:
            self.s.close()
        except Exception:
            pass
        self._p1.stop(); self._p2.stop()
        self._tmp.cleanup()

    def _until(self, fn, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            self.r.update()
            if fn():
                return True
            time.sleep(0.01)
        return False

    def test_01_hw_detection_and_fallback(self):
        self.s.hw_accel.probe()
        opts = self.s.hw_accel.available_options()
        self.assertIn('Tự động', opts)
        self.assertIn('CPU', opts)
        # Fallback marks failed hw cleanly without crashing
        self.s.hw_accel.mark_failed('cuda', 'simulated')
        args, lbl = self.s.hw_accel.select_hwaccel_args({'gpu_accel': True, 'hw_decode': True, 'decoder': 'NVIDIA'})
        self.assertEqual(args, [])
        self.assertIn('CPU', lbl)
        self.s.hw_accel.failed_hw.discard('cuda')
        self.assertFalse(self.errors)

    def test_02_native_fps_30_60_hevc_vertical_and_play_pause_latency(self):
        for label, vid, expected_fps in [
            ('1080p30', self.v_1080p30, 30.0),
            ('1080p60', self.v_1080p60, 60.0),
            ('Vert24', self.v_vert, 24.0),
            ('HEVC30', self.v_hevc, 30.0),
        ]:
            with patch('studio.mb.askyesno', return_value=True):
                self.s.open(vid)
            self.assertTrue(self._until(lambda: hasattr(self.s, 'W')))
            self.assertTrue(PE.can_fast_direct_audio(self.s.m))
            t0 = time.perf_counter()
            self.s.toggle()
            play_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(play_ms, 100.0, f'{label} Play response too slow: {play_ms:.1f}ms')
            # Let real playback run for 1.1s
            self._until(lambda: self.s.perf_stats.total_frames >= 15, timeout=5.0)
            self.assertAlmostEqual(self.s.perf_stats.src_fps, expected_fps, delta=0.5)
            t1 = time.perf_counter()
            self.s.toggle()  # Pause
            pause_ms = (time.perf_counter() - t1) * 1000.0
            self.assertLess(pause_ms, 100.0)
            print(f'[{label}] src_fps={self.s.perf_stats.src_fps:.1f} real_fps={self.s.perf_stats.real_fps:.1f} drop={self.s.perf_stats.dropped_frames}/{self.s.perf_stats.total_frames} dec={self.s.perf_stats.avg_decode_ms:.1f}ms ren={self.s.perf_stats.avg_render_ms:.1f}ms play_btn={play_ms:.1f}ms dec_backend={self.s.perf_stats.decoder_label}')
        self.assertFalse(self.errors)

    def test_03_1000_subtitles_timeline_culling_and_scrub(self):
        self.s.open(self.v_1080p30)
        self.assertTrue(self._until(lambda: hasattr(self.s, 'W')))
        # Inject 1,000 subtitle clips
        for i in range(1000):
            a = i * 2
            self.s.m['clips'].append(C.clip('S2', a, a + 2, f'Câu phụ đề {i + 1}'))
        self.s.scale(10.0)
        t0 = time.perf_counter()
        self.s.draw()
        draw_ms = (time.perf_counter() - t0) * 1000.0
        # Binary search cue lookup
        t1 = time.perf_counter()
        for t_ms in range(0, 2000, 20):
            c = self.s._active_cue('S2', t_ms)
            self.assertIsNotNone(c)
        lookup_ms = (time.perf_counter() - t1) * 1000.0
        # Rapid scrubbing 30 positions
        t2 = time.perf_counter()
        for ms in range(0, 1800, 60):
            self.s.seek(ms, scrub=True)
        scrub_avg_ms = (time.perf_counter() - t2) * 1000.0 / 30.0
        print(f'[1000 SUBS] draw={draw_ms:.1f}ms 100x_bisect={lookup_ms:.2f}ms scrub_avg={scrub_avg_ms:.2f}ms')
        self.assertLess(scrub_avg_ms, 50.0)
        self.assertFalse(self.errors)

    def test_04_proxy_preview_and_hud_and_full_res_export(self):
        self.s.open(self.v_1080p30)
        self.assertTrue(self._until(lambda: hasattr(self.s, 'W')))
        done_flag = [False]
        self.s.proxy_mgr.build_proxy(self.v_1080p30, '360p', on_done=lambda p: done_flag.__setitem__(0, bool(p)))
        self.assertTrue(self._until(lambda: done_flag[0], timeout=12.0))
        proxy_file = self.s.proxy_mgr.get_proxy(self.v_1080p30, '360p')
        self.assertTrue(proxy_file and Path(proxy_file).is_file())
        # Enable HUD and render frame
        self.s.apply_perf_cfg({'show_hud': True, 'preview_quality': '1/2'})
        self.assertTrue(self._until(lambda: self.s.perf_stats.total_frames >= 1, timeout=6.0))
        # Export MUST still use original 1920x1080 source (NOT 360p Proxy!)
        out_mp4 = str(Path(self._tmp.name) / 'full_export.mp4')
        info = C.export(self.s.m, out_mp4)
        self.assertEqual((info['w'], info['h']), (1920, 1080))
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)
