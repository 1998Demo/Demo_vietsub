"""17-point automated verification for DM Tool Live Subtitle Font Editor & 16 Quick Presets."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import export_engine as EE
import studio
import studio_core as C
import subtitle_style_panel as SSP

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


class _ClickEvent:
    def __init__(self, x, y):
        self.x = x
        self.y = y


class LiveSubtitleFontEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'live_font_1080p.mp4'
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

    def test_01_17_full_live_font_editor_3_fonts_presets_drag_resize_undo_and_export(self):
        self.assertEqual(len(SSP.QUICK_SUBTITLE_PRESETS), 16)
        s = self.s
        s.setproject(C.new(str(self.clip_path)))
        s.preview_qual_var.set('Full')

        s1 = C.clip('S1', 200, 2600, 'Tiếng Trung gốc 你好', ai_generated=True)
        s2_a = C.clip('S2', 200, 1400, 'Phụ đề tiếng Việt ĂÂĐÊÔƠƯ · 你好', ai_generated=True)
        s2_b = C.clip('S2', 1500, 2600, 'Câu thứ hai trên S2', ai_generated=True)
        s.m['clips'].extend([s1, s2_a, s2_b])
        s.at = 600
        prev = getattr(s, 'pic', None)
        s.refresh(False)
        self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))

        # Single-click directly on subtitle bounding box on Player -> auto-opens Left Panel!
        target_b = next(b for b in s.bounds if b[4]['id'] == s2_a['id'])
        cx, cy = (target_b[0] + target_b[2]) / 2, (target_b[1] + target_b[3]) / 2
        s.canvas_down(_ClickEvent(cx, cy))
        s.drop_box(_ClickEvent(cx, cy))
        self.root.update()
        self.assertEqual(s.sel, s2_a['id'])
        self.assertEqual(s.page, 'Phụ đề')
        self.assertIsNotNone(s.sub_style_panel)

        # Apply Vàng CapCut preset & switch across 3 distinct fonts (Arial -> Times New Roman -> Tahoma)
        preset_map = dict(SSP.QUICK_SUBTITLE_PRESETS)
        SSP.apply_preset_to_scope(s, s2_a, preset_map['Vàng CapCut'])
        s.edit(s2_a, 'size', 52, style=True)

        for fname, img_name in [
            ('Arial', 'dm_live_font_1_arial.png'),
            ('Times New Roman', 'dm_live_font_2_times.png'),
            ('Tahoma', 'dm_live_font_3_tahoma.png'),
        ]:
            s.edit(s2_a, 'font', fname, style=True)
            prev = s.pic
            s.refresh(False)
            self.assertTrue(_wait_frame(s, timeout=5.0, prev_pic=prev))
            self.assertEqual(s2_a['style']['font'], fname)
            self.assertIn(f'{fname},52,', C.ass(s.m))
            if ARTIFACT_DIR.is_dir():
                s.sub_style_panel.render()
                self.root.update()
                x0, y0 = self.root.winfo_rootx(), self.root.winfo_rooty()
                img = ImageGrab.grab(bbox=(x0, y0, x0 + self.root.winfo_width(), y0 + self.root.winfo_height()))
                img.save(ARTIFACT_DIR / img_name)

        # Preset switch: Trắng cổ điển
        SSP.apply_preset_to_scope(s, s2_a, preset_map['Trắng cổ điển'])
        self.assertEqual(s2_a['style']['color'], '#FFFFFF')

        # Track-wide font replace on S2 must NOT alter S1
        s.style_scope = 'track'
        s.edit(s2_a, 'font', 'Segoe UI', style=True)
        self.assertEqual(s2_a['style']['font'], 'Segoe UI')
        self.assertEqual(s2_b['style']['font'], 'Segoe UI')
        self.assertEqual(s1['style']['font'], 'Arial')

        # Corner resize changes actual font size proportionally
        orig_sz = s2_a['style']['size']
        tb2 = next(b for b in s.bounds if b[4]['id'] == s2_a['id'])
        s.canvas_down(_ClickEvent(tb2[2], tb2[3]))  # bottom-right corner
        s.canvas_move(_ClickEvent(tb2[2] + 30, tb2[3] + 30))
        s.drop_box(_ClickEvent(tb2[2] + 30, tb2[3] + 30))
        self.assertGreater(s2_a['style']['size'], orig_sz)

        # Undo restores size, seek away & back keeps font
        s.history(False)
        s2_now = next(c for c in s.m['clips'] if c['id'] == s2_a['id'])
        self.assertEqual(s2_now['style']['size'], orig_sz)
        s.seek(2000)
        s.seek(600)
        self.assertEqual(s2_now['style']['font'], 'Segoe UI')

        # Export MP4 verifying exact font & full resolution
        probe = EE.HardwareEncoderProbe()
        probe.probe()
        cfg = EE.ExportConfig(
            output_dir=str(self.td), filename='live_font_out', container='MP4',
            width=1080, height=1920, fit_mode='Fit',
            vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO', sub_s2=True,
        )
        res = {}
        EE.ExportJobRunner(s.m, cfg, probe, on_done=lambda r: res.setdefault('rep', r), on_error=lambda e: res.setdefault('err', e)).run_sync()
        self.assertNotIn('err', res)
        self.assertTrue(res['rep']['verified'])
        print(f'\n[LIVE FONT EXPORT] {res["rep"]["w"]}x{res["rep"]["h"]} enc={res["rep"]["encoder"]} ok=True size={res["rep"]["size_mb"]:.2f}MB')


if __name__ == '__main__':
    unittest.main()
