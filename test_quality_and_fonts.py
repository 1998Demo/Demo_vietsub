"""20-point automated verification for DM Tool Player Sharpness & Unlocked Subtitle Font Manager."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import export_engine as EE
import font_manager
import lettering as L
import playback_engine as PE
import studio
import studio_core as C

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')
REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


def _wait_frame(s, timeout=5.0, prev_pic=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s.r.update()
        cur = getattr(s, 'pic', None)
        if cur is not None and cur is not prev_pic and s.W > 0 and s.H > 0:
            s.r.update()
            return True
        time.sleep(0.03)
    return False


def _grab(widget, out_path):
    widget.update_idletasks()
    widget.update()
    x0, y0 = widget.winfo_rootx(), widget.winfo_rooty()
    img = ImageGrab.grab(bbox=(x0, y0, x0 + widget.winfo_width(), y0 + widget.winfo_height()))
    img.save(out_path)


class QualityAndFontManagerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'sharp_1080p.mp4'
        if REAL_SAMPLE.is_file():
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '3', '-i', str(REAL_SAMPLE), '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=25:duration=3',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=3',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def test_01_font_manager_real_os_fonts_and_unicode_validation(self):
        fonts = font_manager.list_real_fonts(self.root)
        self.assertGreater(len(fonts), 15)
        self.assertFalse(any(f.startswith('@') for f in fonts), 'Must filter out vertical @ fonts')
        self.assertNotIn('Wingdings', fonts)
        ok_ar, _, _ = font_manager.check_vietnamese_support('Arial', self.root)
        self.assertTrue(ok_ar)
        ok_wg, msg_wg, fb_wg = font_manager.check_vietnamese_support('Wingdings', self.root)
        self.assertFalse(ok_wg)
        self.assertEqual(fb_wg, 'Arial')

    def test_02_sharp_full_and_auto_decode_with_lanczos(self):
        # Verify compute_decode_size gives 100% crisp resolution in Full and Auto (quality_priority=True)
        d_auto = PE.compute_decode_size(488, 868, 1080, 1920, 'Auto', 'Tự động', playing=True, quality_priority=True)
        d_full = PE.compute_decode_size(488, 868, 1080, 1920, 'Full', 'Tự động', playing=True, quality_priority=True)
        self.assertEqual(d_auto, (488, 868))
        self.assertEqual(d_full, (488, 868))
        # Verify studio_core filtergraph uses flags=lanczos
        m = C.new(str(self.clip_path))
        with tempfile.TemporaryDirectory() as td:
            _args, g, _w, _h = C.video(m, td, 0, (488, 868))
            self.assertIn('flags=lanczos', g)

    def test_03_unlocked_subtitle_editing_fonts_scope_copy_paste_lock_undo_and_export(self):
        s = self.s
        s.setproject(C.new(str(self.clip_path)))
        s.preview_qual_var.set('Full')

        # Add unlocked AI-generated S1 and S2 clips
        s1_a = C.clip('S1', 200, 1400, 'Phụ đề gốc S1 · Tiếng Việt có dấu ĂÂĐÊÔƠƯ', ai_generated=True)
        s1_b = C.clip('S1', 1500, 2600, 'Câu thứ hai trên S1', ai_generated=True)
        s2_a = C.clip('S2', 200, 1400, 'Bản dịch S2 · Sắc nét chuẩn font', ai_generated=True)
        s.m['clips'].extend([s1_a, s1_b, s2_a])
        if 'S1' in s.m['hidden']:
            s.m['hidden'].remove('S1')

        # Select s2_a -> edit font, size, color, outline, bg_enabled, angle
        s.style_scope = 'current'
        s.choose(s2_a, True, False)
        s.edit(s2_a, 'font', 'Times New Roman', style=True)
        s.edit(s2_a, 'size', 48, style=True)
        s.edit(s2_a, 'color', '#FFE344', style=True)
        s.edit(s2_a, 'outline', 4, style=True)
        s.edit(s2_a, 'bg_enabled', True, style=True)
        s.edit(s2_a, 'angle', -3, style=True)

        # Verify S1 was NOT affected by editing S2
        self.assertEqual(s2_a['style']['font'], 'Times New Roman')
        self.assertEqual(s2_a['style']['size'], 48)
        self.assertEqual(s1_a['style']['font'], 'Arial')

        # Verify Track scope changes BOTH s1_a and s1_b without touching s2_a
        s.style_scope = 'track'
        s.choose(s1_a, True, False)
        s.edit(s1_a, 'font', 'Segoe UI', style=True)
        self.assertEqual(s1_a['style']['font'], 'Segoe UI')
        self.assertEqual(s1_b['style']['font'], 'Segoe UI')
        self.assertEqual(s2_a['style']['font'], 'Times New Roman')

        # Verify ASS output carries exact fonts & BorderStyle=3
        ass_txt = C.ass(s.m)
        self.assertIn('Times New Roman,48,', ass_txt)
        self.assertIn('Segoe UI,40,', ass_txt)
        self.assertIn(',-3,3,4,', ass_txt)  # angle=-3, BorderStyle=3, outline=4

        # Wait for crisp Full Preview frame and capture screenshot
        s.style_scope = 'current'
        s.choose(s2_a, True, False)
        prev = getattr(s, 'pic', None)
        s.refresh(False)
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
        self.assertEqual(s.last_decode_size[1], s.H if s.H % 2 == 0 else s.H - 1)
        if ARTIFACT_DIR.is_dir():
            _grab(self.root, ARTIFACT_DIR / 'dm_sharp_player_and_font_edit.png')

        # Open Font Manager dialog and capture screenshot
        fm_win = font_manager.open_font_picker(s, s2_a['style']['font'], lambda fn: s.edit(s2_a, 'font', fn, True))
        self.root.update()
        if ARTIFACT_DIR.is_dir():
            _grab(fm_win, ARTIFACT_DIR / 'dm_font_manager_dialog.png')
        fm_win.destroy()

        # Verify Manual Lock blocks edit, Unlock restores edit
        s.m['locked'].append('S2')
        s.edit(s2_a, 'size', 99, style=True)
        self.assertEqual(s2_a['style']['size'], 48)
        s.m['locked'].remove('S2')
        s.edit(s2_a, 'size', 52, style=True)
        self.assertEqual(s2_a['style']['size'], 52)

        # Verify Undo reverts 52 -> 48
        s.history(False)
        s2_now = next(c for c in s.m['clips'] if c['id'] == s2_a['id'])
        self.assertEqual(s2_now['style']['size'], 48)

        # Verify real Export MP4 with exact font & full source resolution
        probe = EE.HardwareEncoderProbe()
        probe.probe()
        cfg = EE.ExportConfig(
            output_dir=str(self.td), filename='font_export_check', container='MP4',
            width=1080, height=1920, fit_mode='Fit',
            vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO',
            sub_s1=True, sub_s2=True,
        )
        res = {}
        EE.ExportJobRunner(
            s.m, cfg, probe,
            on_done=lambda rep: res.setdefault('rep', rep),
            on_error=lambda err: res.setdefault('err', err),
        ).run_sync()
        self.assertNotIn('err', res, f'Export error: {res.get("err")}')
        rep = res['rep']
        self.assertTrue(rep['verified'])
        self.assertEqual((rep['w'], rep['h']), (1080, 1920))
        print(f'\n[SHARP & FONT EXPORT] {rep["w"]}x{rep["h"]} enc={rep["encoder"]} size={rep["size_mb"]:.2f}MB ok={rep["verified"]}')


if __name__ == '__main__':
    unittest.main()
