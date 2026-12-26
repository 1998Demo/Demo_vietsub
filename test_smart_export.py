"""Comprehensive Smart Export Engine (5-Tier) Acceptance & Benchmark Suite (§20)."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import export_engine as EE
import export_dialog as ED
import studio_core as C
import themes
from studio import Studio


@unittest.skipUnless((os.environ.get('DISPLAY') or os.name == 'nt') and shutil.which('ffmpeg'), 'GUI & FFmpeg required')
class SmartExportEngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._d = tempfile.TemporaryDirectory()
        d = Path(cls._d.name)
        cls.probe = EE.HardwareEncoderProbe().probe()
        cls.v_1080p30 = str(d / 'src_1080p30.mp4')
        cls.v_vert = str(d / 'src_vert_24.mp4')
        cls.v_dub = str(d / 'dub.wav')
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=30:d=3', '-f', 'lavfi', '-i', 'sine=d=3', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_1080p30])
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=24:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', cls.v_vert])
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'sine=frequency=660:duration=2', cls.v_dub])

    @classmethod
    def tearDownClass(cls):
        cls._d.cleanup()

    def test_01_live_encoder_probe(self):
        self.assertIn('libx264', self.probe.verified_encoders)
        self.assertNotEqual(self.probe.ffmpeg_ver, 'N/A')
        print(f'\n[PROBE] GPU={self.probe.gpu_name} ({self.probe.vram_mb} MiB) Encoders={sorted(self.probe.verified_encoders)}')

    def test_02_5tier_plan_and_gpu_vs_cpu_benchmark(self):
        with tempfile.TemporaryDirectory() as out_d:
            # Tier 1: Stream Copy (unmodified video)
            m1 = C.new(self.v_1080p30)
            c1 = EE.ExportConfig(filename='tier1_copy', output_dir=out_d)
            p1 = EE.plan_render(m1, c1, self.probe)
            self.assertEqual(p1.tier, 1)
            r1 = EE.ExportJobRunner(m1, c1, self.probe).run_sync()
            self.assertTrue(r1 and r1['verified'])
            self.assertEqual(r1['tier'], 'Tier 1')

            # Tier 2: Video Copy + Audio Render (AI dubbing track added)
            m2 = C.new(self.v_1080p30)
            m2['clips'].append(C.clip('A1', 0, 2000, 'dub.wav', file=self.v_dub))
            c2 = EE.ExportConfig(filename='tier2_audio', output_dir=out_d)
            p2 = EE.plan_render(m2, c2, self.probe)
            self.assertEqual(p2.tier, 2)
            r2 = EE.ExportJobRunner(m2, c2, self.probe).run_sync()
            self.assertTrue(r2 and r2['verified'])
            self.assertEqual(r2['tier'], 'Tier 2')

            # Tier 5 (CPU libx264) vs Tier 4 (GPU NVENC) with burned Vietnamese subtitle + Blur
            m_edit = C.new(self.v_1080p30)
            m_edit['clips'].append(C.clip('S2', 200, 2600, 'Xin chào DM Tool Smart Export!'))
            m_edit['clips'].append(C.clip('C1', 0, 2800, 'Blur', x=10, y=75, w=80, h=15, blur=True))

            c_cpu = EE.ExportConfig(filename='tier5_cpu', output_dir=out_d, engine_choice='CPU Software')
            r_cpu = EE.ExportJobRunner(m_edit, c_cpu, self.probe).run_sync()
            self.assertTrue(r_cpu and r_cpu['verified'])
            self.assertEqual(r_cpu['tier'], 'Tier 5')

            c_gpu = EE.ExportConfig(filename='tier4_gpu', output_dir=out_d, engine_choice='AUTO')
            r_gpu = EE.ExportJobRunner(m_edit, c_gpu, self.probe).run_sync()
            self.assertTrue(r_gpu and r_gpu['verified'])
            print(
                f"\n[EXPORT BENCHMARK 1080p30 3s]\n"
                f"  Tier 1 (Stream Copy): {r1['total_s']:.2f}s ({r1['realtime_speed']:.1f}x)\n"
                f"  Tier 2 (VidCopy+Aud): {r2['total_s']:.2f}s ({r2['realtime_speed']:.1f}x)\n"
                f"  Tier 5 (CPU libx264): {r_cpu['total_s']:.2f}s (render {r_cpu['render_s']:.2f}s, {r_cpu['realtime_speed']:.1f}x)\n"
                f"  {r_gpu['tier']} ({r_gpu['encoder']}): {r_gpu['total_s']:.2f}s (render {r_gpu['render_s']:.2f}s, {r_gpu['realtime_speed']:.1f}x)"
            )

    def test_03_dry_run_unicode_inout_and_capcut_package(self):
        with tempfile.TemporaryDirectory() as out_d:
            uni_dir = Path(out_d) / 'Thư mục tiếng Việt có dấu'
            uni_dir.mkdir()
            m = C.new(self.v_vert)
            # Invalid filename rejected
            bad_cfg = EE.ExportConfig(filename='bad:name*?', output_dir=str(uni_dir))
            errs = [msg for lvl, msg in EE.dry_run_validate(m, bad_cfg, self.probe) if lvl == 'err']
            self.assertTrue(errs)
            # Corrupted API JSON subtitle rejected
            m_bad = C.new(self.v_vert)
            m_bad['clips'].append(C.clip('S2', 100, 1000, '{"items":[{"id":"1"}]}'))
            errs2 = [msg for lvl, msg in EE.dry_run_validate(m_bad, EE.ExportConfig(filename='ok_name', output_dir=str(uni_dir)), self.probe) if lvl == 'err']
            self.assertTrue(any('JSON' in e for e in errs2))
            # Unicode path + In/Out range export (0..1000ms)
            c_io = EE.ExportConfig(filename='Tập_01_Tiếng_Việt', output_dir=str(uni_dir), range_mode='Từ In đến Out', in_ms=0, out_ms=1000)
            rep = EE.ExportJobRunner(m, c_io, self.probe).run_sync()
            self.assertTrue(rep and rep['verified'])
            self.assertTrue(Path(rep['dest']).is_file())
            self.assertLess(abs(rep['dur_ms'] - 1000), 250)
            # CapCut Resource Package
            cc_dir = Path(out_d) / 'capcut_pkg'
            m['clips'].append(C.clip('S2', 100, 1500, 'Phụ đề tiếng Việt'))
            exported = EE.export_capcut_package(m, str(cc_dir))
            self.assertTrue((cc_dir / 'timeline_manifest.json').is_file())
            self.assertTrue((cc_dir / 'subtitles' / 'S2.srt').is_file())
            self.assertGreaterEqual(len(exported), 3)

    def test_04_export_dialog_5_tabs_and_theme_sync(self):
        with tempfile.TemporaryDirectory() as d, patch('themes.location', return_value=Path(d, 't.json')):
            r = tk.Tk()
            r.geometry('1440x860+40+40')
            s = Studio(r)
            try:
                s.open(self.v_1080p30)
                r.update()
                s.export()
                r.update()
                dlg = s.export_win
                self.assertTrue(dlg.winfo_exists())
                for tab in dlg.TABS:
                    dlg._switch_tab(tab)
                    r.update()
                    self.assertEqual(dlg.active_tab, tab)
                s.theme_change('Default Light', {}, save_now=False)
                r.update()
                self.assertEqual(dlg.cget('bg').lower(), themes.palette('Default Light')['modal_bg'].lower())
                dlg.destroy()
            finally:
                s.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
