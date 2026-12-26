"""Comprehensive automated test suite for DM Tool Player Display Fix & 9:16 / 16:9 Canvas."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import export_dialog as ED
import export_engine as EE
import playback_engine as PE
import studio
import studio_core as C

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _gen_test_video(path, w, h, fps=25, dur=2.5):
    cmd = [
        'ffmpeg', '-y', '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', f'testsrc2=size={w}x{h}:rate={fps}:duration={dur}',
        '-f', 'lavfi', '-i', f'sine=frequency=440:sample_rate=48000:duration={dur}',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '128k', '-shortest', str(path),
    ]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _wait_frame(s, timeout=4.0, prev_pic=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s.r.update()
        cur = getattr(s, 'pic', None)
        if cur is not None and cur is not prev_pic and s.W > 0 and s.H > 0:
            s.r.update()
            return True
        time.sleep(0.03)
    return False


def _grab_window(r, out_path):
    r.update_idletasks()
    r.update()
    x0 = r.winfo_rootx()
    y0 = r.winfo_rooty()
    x1 = x0 + r.winfo_width()
    y1 = y0 + r.winfo_height()
    img = ImageGrab.grab(bbox=(x0, y0, x1, y1))
    img.save(out_path)
    return img.size


class PlayerViewportMathTest(unittest.TestCase):
    def test_01_fit_to_view_exact_9x16_1160x868(self):
        g = PE.compute_display_rect(1160, 868, 1080, 1920, 'fit')
        self.assertEqual(g['display_w'], 488)
        self.assertEqual(g['display_h'], 868)
        self.assertAlmostEqual(g['offset_x'], 336.0, places=1)
        self.assertAlmostEqual(g['offset_y'], 0.0, places=1)

    def test_02_fit_to_view_upscales_when_viewport_larger_than_canvas(self):
        # Never cap scale at 1.0 when viewport is larger than canvas
        g = PE.compute_display_rect(2560, 1440, 1280, 720, 'fit')
        self.assertEqual(g['display_w'], 2560)
        self.assertEqual(g['display_h'], 1440)
        self.assertAlmostEqual(g['scale'], 2.0, places=3)

    def test_03_preview_quality_decoupled_from_display_size(self):
        g = PE.compute_display_rect(1160, 868, 1080, 1920, 'fit')
        d_full = PE.compute_decode_size(g['display_w'], g['display_h'], 1080, 1920, 'Full', 'Tự động', False)
        d_half = PE.compute_decode_size(g['display_w'], g['display_h'], 1080, 1920, '1/2', 'Tự động', False)
        d_qtr = PE.compute_decode_size(g['display_w'], g['display_h'], 1080, 1920, '1/4', 'Tự động', False)
        self.assertEqual(d_full, (488, 868))
        self.assertEqual(d_half, (244, 434))
        self.assertEqual(d_qtr, (122, 216))
        # Display size remains 488x868 in all cases!
        self.assertEqual((g['display_w'], g['display_h']), (488, 868))

    def test_04_view_modes_100pct_and_custom_zoom_pan(self):
        g100 = PE.compute_display_rect(1160, 868, 1080, 1920, '100%', 1.0, 20, -30)
        self.assertEqual((g100['display_w'], g100['display_h']), (1080, 1920))
        gc = PE.compute_display_rect(1160, 868, 1080, 1920, 'custom', 2.0, 15, 25)
        self.assertEqual((gc['display_w'], gc['display_h']), (976, 1736))
        self.assertAlmostEqual(gc['offset_x'], (1160 - 976) / 2.0 + 15, places=1)
        # Clamp zoom bounds 25%..300%
        g_min = PE.compute_display_rect(1160, 868, 1080, 1920, 'custom', 0.05)
        g_max = PE.compute_display_rect(1160, 868, 1080, 1920, 'custom', 9.0)
        self.assertEqual(g_min['display_h'], round(868 * 0.25))
        self.assertEqual(g_max['display_h'], round(868 * 3.0))


class PlayerLiveEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.v_vert = cls.td / 'vertical_1080x1920_25fps.mp4'
        cls.v_land = cls.td / 'landscape_1920x1080_30fps.mp4'
        _gen_test_video(cls.v_vert, 1080, 1920, fps=25, dur=2.2)
        _gen_test_video(cls.v_land, 1920, 1080, fps=30, dur=2.0)

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+20+20')
        cls.s = studio.Studio(cls.root)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def test_01_vertical_9x16_fills_height_and_quality_preserves_display_size(self):
        s = self.s
        s.open(str(self.v_vert))
        self.assertEqual(s.m['canvas_aspect'], '9:16')
        self.assertEqual((s.m['canvas_w'], s.m['canvas_h']), (1080, 1920))

        # Add subtitle + text + blur to verify overlay alignment
        s.m['clips'].append(C.clip('S2', 0, 2000, 'Kiểm tra phụ đề 9:16'))
        s.m['clips'].append(C.clip('C1', 0, 2000, 'Blur', x=20, y=72, w=60, h=14, blur=True))
        s.preview_qual_var.set('Full')
        self.assertTrue(_wait_frame(s, timeout=5.0))

        vw, vh = s.view.winfo_width(), s.view.winfo_height()
        full_disp = (s.W, s.H)
        full_dec = s.last_decode_size
        # Must utilize full available Player height (within 2px rounding)
        self.assertGreaterEqual(s.H, vh - 2, f'Expected display H ~ {vh}, got {s.H}')
        self.assertAlmostEqual(s.W / s.H, 9 / 16, delta=0.015)

        if ARTIFACT_DIR.is_dir():
            _grab_window(self.root, ARTIFACT_DIR / 'dm_player_9x16_full.png')

        # Switch Full -> 1/2 -> 1/4: display size MUST stay IDENTICAL!
        prev = s.pic
        s.preview_qual_var.set('1/2')
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        half_disp = (s.W, s.H)
        half_dec = s.last_decode_size
        self.assertEqual(half_disp, full_disp, f'1/2 shrunk display! full={full_disp} half={half_disp}')
        self.assertLess(half_dec[1], full_dec[1], f'1/2 did not reduce decode res: {full_dec} -> {half_dec}')

        if ARTIFACT_DIR.is_dir():
            _grab_window(self.root, ARTIFACT_DIR / 'dm_player_9x16_half.png')

        prev = s.pic
        s.preview_qual_var.set('1/4')
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        qtr_disp = (s.W, s.H)
        qtr_dec = s.last_decode_size
        self.assertEqual(qtr_disp, full_disp, f'1/4 shrunk display! full={full_disp} qtr={qtr_disp}')
        self.assertLess(qtr_dec[1], half_dec[1], f'1/4 did not reduce decode res: {half_dec} -> {qtr_dec}')

        # Verify overlay bounds stay inside display rectangle
        self.assertTrue(len(s.bounds) >= 2)
        for bx0, by0, bx1, by1, _c in s.bounds:
            self.assertGreaterEqual(bx0, s.OX - 40)
            self.assertLessEqual(bx1, s.OX + s.W + 40)
            self.assertGreaterEqual(by0, s.OY - 40)
            self.assertLessEqual(by1, s.OY + s.H + 40)

        print(f'\n[9:16 CHECK] viewport={vw}x{vh} disp={full_disp} dec(Full)={full_dec} dec(1/2)={half_dec} dec(1/4)={qtr_dec}')

    def test_02_switch_9x16_to_16x9_with_blur_bg_and_preserve_playhead(self):
        s = self.s
        s.seek(700)
        self.assertTrue(_wait_frame(s, timeout=4.0))
        prev = s.pic
        s.set_canvas_aspect('16:9')
        self.assertEqual(s.m['canvas_aspect'], '16:9')
        self.assertEqual((s.m['canvas_w'], s.m['canvas_h']), (1920, 1080))
        self.assertEqual(s.at, 700)
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        self.assertAlmostEqual(s.W / s.H, 16 / 9, delta=0.015)

        # Switch to Blur Background for vertical-in-horizontal
        prev = s.pic
        s.view_mode_var.set('Nền Blur')
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        if ARTIFACT_DIR.is_dir():
            _grab_window(self.root, ARTIFACT_DIR / 'dm_player_16x9_blur_bg.png')

    def test_03_export_both_9x16_and_16x9_independent_of_quarter_preview(self):
        s = self.s
        # Keep Preview Quality at 1/4 to PROVE Export ignores Preview Quality!
        s.preview_qual_var.set('1/4')
        probe = EE.HardwareEncoderProbe()
        probe.probe()

        # 1) Export 9:16 (1080 x 1920)
        s.set_canvas_aspect('9:16')
        s.view_mode_var.set('Vừa khung')
        out_916 = self.td / 'export_9x16.mp4'
        cfg_916 = EE.ExportConfig(
            output_dir=str(self.td), filename='export_9x16', container='MP4',
            width=1080, height=1920, fit_mode='Fit',
            vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO',
            sub_s2=True, sub_t1=True,
        )
        res_916 = {}
        runner1 = EE.ExportJobRunner(
            s.m, cfg_916, probe,
            on_done=lambda rep: res_916.setdefault('rep', rep),
            on_error=lambda err: res_916.setdefault('err', err),
        )
        runner1.run_sync()
        self.assertNotIn('err', res_916, f'9:16 export failed: {res_916.get("err")}')
        rep1 = res_916['rep']
        self.assertTrue(rep1['verified'])
        self.assertEqual((rep1['w'], rep1['h']), (1080, 1920))
        self.assertTrue(out_916.is_file())

        # 2) Export 16:9 (1920 x 1080) with Blur Background
        s.set_canvas_aspect('16:9')
        s.view_mode_var.set('Nền Blur')
        out_169 = self.td / 'export_16x9.mp4'
        cfg_169 = EE.ExportConfig(
            output_dir=str(self.td), filename='export_16x9', container='MP4',
            width=1920, height=1080, fit_mode='Blur Background',
            vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO',
            sub_s2=True, sub_t1=True,
        )
        res_169 = {}
        runner2 = EE.ExportJobRunner(
            s.m, cfg_169, probe,
            on_done=lambda rep: res_169.setdefault('rep', rep),
            on_error=lambda err: res_169.setdefault('err', err),
        )
        runner2.run_sync()
        self.assertNotIn('err', res_169, f'16:9 export failed: {res_169.get("err")}')
        rep2 = res_169['rep']
        self.assertTrue(rep2['verified'])
        self.assertEqual((rep2['w'], rep2['h']), (1920, 1080))
        self.assertTrue(out_169.is_file())

        # Verify ExportDialog auto-reads active canvas aspect 16:9
        dlg = ED.SmartExportDialog(s)
        self.root.update()
        self.assertEqual((dlg.v_w.get(), dlg.v_h.get()), ('1920', '1080'))
        self.assertEqual(dlg.v_fit.get(), 'Blur Background')
        dlg.destroy()

        print(f'[EXPORT 9:16] {rep1["w"]}x{rep1["h"]} enc={rep1["encoder"]} ok={rep1["verified"]} size={rep1["size_mb"]:.2f}MB')
        print(f'[EXPORT 16:9] {rep2["w"]}x{rep2["h"]} enc={rep2["encoder"]} ok={rep2["verified"]} size={rep2["size_mb"]:.2f}MB')

    def test_04_landscape_16x9_and_playback_fps(self):
        s = self.s
        # Replace project directly to avoid confirmation popup
        s.setproject(C.new(str(self.v_land)))
        self.assertEqual(s.m['canvas_aspect'], '16:9')
        prev = s.pic
        s.preview_qual_var.set('Full')
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        self.assertAlmostEqual(s.W / s.H, 16 / 9, delta=0.015)

        if ARTIFACT_DIR.is_dir():
            _grab_window(self.root, ARTIFACT_DIR / 'dm_player_16x9_landscape.png')

        # Play for ~1.1s and verify smooth frames & FPS
        s.preview_qual_var.set('1/2')
        s.refresh(True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.1:
            self.root.update()
            time.sleep(0.015)
        fps = s.perf_stats.real_fps
        tot = s.perf_stats.total_frames
        drops = s.perf_stats.dropped_frames
        s.stop()
        self.assertGreater(tot, 8, f'Expected smooth playback frames, got {tot}')
        print(f'[PLAYBACK 16:9 @ 1/2] frames={tot} real_fps={fps:.1f} drops={drops} disp={s.W}x{s.H} dec={s.last_decode_size}')


if __name__ == '__main__':
    unittest.main()
