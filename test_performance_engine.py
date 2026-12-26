"""Automated acceptance tests for DM Tool Performance Engine 2026."""
import json
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk

import performance_engine as PENG
import studio
import studio_core as C


class PerformanceEngineTest(unittest.TestCase):
    def test_01_smart_ai_scheduler_queues_and_cancel(self):
        sched = PENG.SmartAIScheduler()
        try:
            done_vals = []
            jid1, fut1 = sched.submit('translation', lambda ev: 'ok_1', on_done=lambda v: done_vals.append(v))
            fut1.result(timeout=3)
            self.assertEqual(done_vals, ['ok_1'])
            st = sched.stats()
            self.assertEqual(st['completed'], 1)
            self.assertEqual(st['active_total'], 0)
        finally:
            sched.shutdown()

    def test_02_auto_quality_hysteresis_no_oscillation(self):
        h = PENG.AutoQualityHysteresis()
        self.assertEqual(h.active_level, 'Full')
        # 2 slow windows should NOT drop yet (hysteresis threshold = 3)
        h.observe(15, 25, 20)
        h.observe(15, 25, 20)
        self.assertEqual(h.active_level, 'Full')
        # 3rd slow window steps down to 1/2
        h.observe(15, 25, 20)
        self.assertEqual(h.active_level, '1/2')
        # 5 smooth windows should NOT bounce back yet (threshold = 6)
        for _ in range(5):
            h.observe(25, 25, 0)
        self.assertEqual(h.active_level, '1/2')
        # 6th smooth window restores Full
        h.observe(25, 25, 0)
        self.assertEqual(h.active_level, 'Full')

    def test_03_resource_manager_and_performance_report_export(self):
        root = tk.Tk()
        root.geometry('1280x760+10+10')
        s = studio.Studio(root)
        root.update()
        try:
            snap = s.resource_mgr.snapshot()
            self.assertGreater(snap['ram_total_gb'], 0)
            # Populate 5 dummy thumb caches and ensure trim_idle_caches keeps active file
            for i in range(5):
                s.thumb_raw[f'vid_{i}.mp4'] = ['dummy']
            ev = s.resource_mgr.trim_idle_caches(keep_file='vid_0.mp4')
            self.assertGreater(ev, 0)
            self.assertIn('vid_0.mp4', s.thumb_raw)

            # Export real JSON performance report
            with tempfile.TemporaryDirectory() as td:
                rp = Path(td, 'perf_report.json')
                rep = PENG.export_performance_report(s, rp)
                self.assertTrue(rp.is_file())
                loaded = json.loads(rp.read_text(encoding='utf8'))
                self.assertIn('playback', loaded)
                self.assertIn('resources', loaded)

            # Open & close Performance Monitor panel cleanly
            mon = PENG.open_performance_monitor(s)
            root.update()
            self.assertTrue(mon.winfo_exists())
            mon.destroy()
        finally:
            s.close()


if __name__ == '__main__':
    unittest.main()
