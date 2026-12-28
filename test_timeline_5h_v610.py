"""TunVN — Fixed Timeline 5 Hours & Independent Horizontal Zoom Acceptance Suite (§15)."""
import gc
import os
import statistics
import sys
import time
import tkinter as tk
import unittest
import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import timeline
from studio_core import clip


class TestFixedTimeline5Hours(unittest.TestCase):
    def test_01_durations_matrix_and_export_integrity(self):
        """Test 15s, 1m, 5m, 30m, 1h, 3h, 5h, and 6h (>5h auto-expand)."""
        vp = timeline.TimelineViewportController()
        vp.set_viewport_width(1200)
        for dur_ms in (15_000, 60_000, 300_000, 1_800_000, 3_600_000, 10_800_000, 18_000_000, 21_600_000):
            vp.set_project_duration(dur_ms)
            self.assertEqual(vp.project_duration_ms, float(dur_ms))
            expected_tl = max(18_000_000.0, float(dur_ms))
            self.assertEqual(vp.timeline_duration_ms, expected_tl)
            # Round-trip coordinate precision (< 0.01 ms) across zoom & scroll
            vp.scroll_to_ms(min(dur_ms * 0.5, 600_000.0))
            for z in (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0, 256.0):
                vp.set_zoom(z)
                x = vp.ms_to_x(dur_ms * 0.5)
                back = vp.x_to_ms(x)
                self.assertAlmostEqual(back, dur_ms * 0.5, places=2)

    def test_02_locked_viewport_left_examples_and_scrollbar_independence(self):
        """Verify §04 Examples 1 & 2: viewport_start_ms & thumb_ratio NEVER move on Zoom."""
        vp = timeline.TimelineViewportController()
        vp.set_viewport_width(1130)  # available_width = 1000
        vp.set_project_duration(120_000)  # 2-minute video -> at 100%, visible = 00:00:00..00:02:00
        vp.fit_video()
        self.assertAlmostEqual(vp.viewport_start_ms, 0.0, places=3)
        self.assertAlmostEqual(vp.viewport_end_ms, 120_000.0, places=1)

        # Example 1: Zoom 200%, 400%, 50% at 00:00:00
        for z, exp_end in ((2.0, 60_000.0), (4.0, 30_000.0), (0.5, 240_000.0)):
            vp.set_zoom(z)
            self.assertAlmostEqual(vp.viewport_start_ms, 0.0, places=3)
            self.assertAlmostEqual(vp.viewport_end_ms, exp_end, places=1)

        # Example 2: Scroll to minute 10 (600,000 ms), then Zoom 200%, 50%, 25600%
        vp.scroll_to_ms(600_000.0)
        ratio_before = vp.thumb_ratio()
        for z, exp_end in ((2.0, 660_000.0), (0.5, 840_000.0), (256.0, 600_000.0 + 120_000.0 / 256.0)):
            vp.set_zoom(z)
            self.assertAlmostEqual(vp.viewport_start_ms, 600_000.0, places=3)
            self.assertAlmostEqual(vp.viewport_end_ms, exp_end, places=1)
            self.assertAlmostEqual(vp.thumb_ratio(), ratio_before, places=8)

        # Also test at hour 2 (7,200,000 ms) and near 5h (17,700,000 ms)
        for anchor in (7_200_000.0, 17_700_000.0):
            vp.scroll_to_ms(anchor)
            r0 = vp.thumb_ratio()
            for mult in (1.25, 2.0, 0.5, 0.25, 4.0):
                vp.zoom_by(mult)
                self.assertAlmostEqual(vp.viewport_start_ms, anchor, places=3)
                self.assertAlmostEqual(vp.thumb_ratio(), r0, places=8)

    def test_03_studio_100x_zoom_live_invariants_and_benchmark(self):
        """Full Studio GUI test: 100x Zoom, fixed track heights, fixed Preview, fixed Playhead, P95 < 50ms."""
        import studio
        import workspace_reset

        proc = psutil.Process(os.getpid())
        root = tk.Tk()
        root.geometry('1360x820')
        root.withdraw()
        app = studio.Studio(root)
        try:
            # 1-minute video + 200 subtitles
            clips = [clip('V1', 0, 60_000, file='dummy.mp4', text='dummy.mp4')]
            for i in range(200):
                a = i * 280
                clips.append(clip('S1', a, a + 240, text=f'Câu gốc {i}', pair=f'p{i}'))
                clips.append(clip('S2', a, a + 240, text=f'Bản dịch {i}', pair=f'p{i}'))
            app.m['dur'] = 60_000
            app.m['clips'] = clips
            app.at = 25_000
            app.draw()
            root.update_idletasks()

            # Scroll to minute 10 (600,000 ms), verify scrollbar & track heights & preview & playhead stay invariant
            app._on_tl_hscroll(600_000.0 / app.tl_vp.timeline_duration_ms)
            app.draw()
            root.update_idletasks()

            vp_left_before = app.tl_vp.viewport_start_ms
            ratio_before = app.tl_hscroll._ratio
            heights_before = dict(app.track_heights)
            view_w_before = app.view.winfo_width()
            view_h_before = app.view.winfo_height()
            at_before = app.at
            dur_before = app.m['dur']

            gc.collect()
            ram_before = proc.memory_info().rss / (1024 * 1024)

            zoom_lat = []
            mults = [1.25, 1.25, 1.25, 1.25, 0.8, 0.8, 0.8, 0.8]
            for i in range(100):
                t0 = time.perf_counter()
                app.scale(mults[i % len(mults)])
                root.update_idletasks()
                zoom_lat.append((time.perf_counter() - t0) * 1000.0)

            gc.collect()
            ram_after = proc.memory_info().rss / (1024 * 1024)

            self.assertAlmostEqual(app.tl_vp.viewport_start_ms, vp_left_before, places=2)
            self.assertAlmostEqual(app.tl_hscroll._ratio, ratio_before, places=6)
            self.assertEqual(app.track_heights, heights_before)
            self.assertEqual(app.view.winfo_width(), view_w_before)
            self.assertEqual(app.view.winfo_height(), view_h_before)
            self.assertEqual(app.at, at_before)
            self.assertEqual(app.m['dur'], dur_before)
            self.assertLess(ram_after - ram_before, 20.0, f'RAM grew too much during 100x zoom: +{ram_after-ram_before:.1f} MB')

            p95 = sorted(zoom_lat)[94]
            print(f'\n[BENCH] 100x Fixed-5h Virtual Zoom: avg={statistics.mean(zoom_lat):.2f}ms | P95={p95:.2f}ms | max={max(zoom_lat):.2f}ms | RAM delta={ram_after-ram_before:+.2f}MB')
            self.assertLess(p95, 50.0, f'Zoom P95 {p95:.2f}ms exceeded 50ms target!')

            # Test [5 giờ] and [Đến đầu phát] and [Vừa khung]
            app.fit_5_hours()
            self.assertAlmostEqual(app.tl_vp.viewport_start_ms, 0.0, places=2)
            self.assertEqual(app.m['dur'], 60_000)  # Video duration MUST NOT change to 5h!

            app.center_head()
            self.assertEqual(app.at, 25_000)  # Playhead time MUST NOT change!

            # Test Workspace Reset clears viewport cleanly
            workspace_reset.reset_workspace(app, clear_media=False, show_toast=False)
            self.assertAlmostEqual(app.tl_vp.viewport_start_ms, 0.0, places=2)
            self.assertAlmostEqual(app.tl_vp.zoom_factor, 1.0, places=2)
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
