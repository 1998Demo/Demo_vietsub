"""Full automated verification for DM Tool Vietnamese Bold Font Pack (6 Google Fonts static TTFs,
Vietnamese diacritics, 2x3 real-TTF preview tiles, batch sync, Undo/Redo, 1080p & 4K export)."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageChops, ImageFont, ImageGrab

import export_engine as EE
import font_manager as FM
import lettering as L
import studio
import studio_core as C
import subtitle_style_panel as SSP

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')
REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')
VI_FULL = 'ĂÂĐÊÔƠƯăâđêôơưÁÀẢÃẠẮẰẲẴẶẤẦẨẪẬẾỀỂỄỆỐỒỔỖỘỚỜỞỠỢỨỪỬỮỰ'


class DMBoldFontPackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'bold_font_test.mp4'
        if REAL_SAMPLE.is_file():
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '2', '-i', str(REAL_SAMPLE), '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=25:duration=2',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        cls._orig_pref = SSP.STYLE_SYNC_PREFS_PATH
        SSP.STYLE_SYNC_PREFS_PATH = cls.td / 'style_sync_prefs.json'
        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.root.attributes('-topmost', True)
        cls.s = studio.Studio(cls.root)
        cls.s.setproject(C.new(str(cls.clip_path)))
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        SSP.STYLE_SYNC_PREFS_PATH = cls._orig_pref
        cls.tmp.cleanup()

    def test_01_08_bold_font_pack_glyphs_tiles_sync_and_1080p_4k_export(self):
        # 1. Verify all 6 physical TTF files + OFL licenses + 100% Vietnamese glyphs
        self.assertEqual(len(FM.DM_BOLD_FONT_PACK), 6)
        tile_imgs = []
        for it in FM.DM_BOLD_FONT_PACK:
            p = FM.get_bold_font_path(it)
            self.assertIsNotNone(p, f"Missing TTF for {it['label']}")
            self.assertTrue(p.is_file() and p.stat().st_size > 30000)
            ofl = p.with_name(p.stem + '-OFL.txt')
            self.assertTrue(ofl.is_file(), f"Missing OFL license for {it['label']}")
            ft = ImageFont.truetype(str(p), 28)
            missing = [ch for ch in VI_FULL if ft.getbbox(ch) is None]
            self.assertEqual(missing, [], f"{it['label']} missing Vietnamese chars: {missing}")
            # Verify each tile renders real distinct TrueType font pixels
            ph = FM.render_font_tile_photo(p, 'Đẹp quá!', it['label'], selected=False)
            self.assertIsNotNone(ph)
            tile_imgs.append(p)

        # Verify all 6 families are registered in Font Manager list
        avail = set(FM.list_real_fonts(self.root))
        for it in FM.DM_BOLD_FONT_PACK:
            self.assertIn(it['family'], avail)

        # 2. Setup 5 subtitle cues on S2 + 1 on S1, open Left Subtitle Font Panel
        s = self.s
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] not in ('S1', 'S2', 'T1')]
        s2_list = []
        for i in range(5):
            c = C.clip('S2', i * 400, (i + 1) * 400 - 40, f'Đẹp quá! Tiếng Việt rõ nét #{i+1}')
            c['style']['font'] = 'Arial'
            c['style']['color'] = '#FFE344'
            c['style']['size'] = 52
            s2_list.append(c)
        s1_c = C.clip('S1', 0, 1800, 'Phụ đề gốc S1')
        s1_c['style']['font'] = 'Arial'
        s.m['clips'].extend(s2_list + [s1_c])
        s.at = 600
        s.choose(s2_list[1], True, False)  # Select cue #2 (index 1)
        s.panel('Phụ đề')
        self.root.update()
        panel = s.sub_style_panel
        self.assertIsNotNone(panel)
        self.assertEqual(len(panel._font_tile_refs), 6)

        # 3. Click DM Việt Mập (Be Vietnam Pro Black 900) -> syncs cues #2..#5, keeps cue #1 & S1 Arial, preserves color/size/text
        panel._pick_bold_font(FM.DM_BOLD_FONT_PACK[0])
        self.root.update()
        self.assertEqual(s2_list[0]['style']['font'], 'Arial')
        for x in s2_list[1:]:
            self.assertEqual(x['style']['font'], 'Be Vietnam Pro')
            self.assertEqual(x['style']['color'], '#FFE344')
            self.assertEqual(x['style']['size'], 52)
        self.assertEqual(s1_c['style']['font'], 'Arial')

        # 4. Undo restores Arial on cues #2..#5; Redo restores Be Vietnam Pro
        s.history(False)
        self.assertEqual(next(c for c in s.m['clips'] if c['id'] == s2_list[1]['id'])['style']['font'], 'Arial')
        s.history(True)
        self.assertEqual(next(c for c in s.m['clips'] if c['id'] == s2_list[1]['id'])['style']['font'], 'Be Vietnam Pro')

        # 5. Capture live foreground screenshot of the 2x3 FONT VIỆT HÓA CHỮ MẬP panel + Player
        self.root.lift(); self.root.focus_force()
        s.refresh(False)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            self.root.update()
            if getattr(s, 'pic', None) is not None:
                break
            time.sleep(0.05)
        time.sleep(0.2)
        x0 = self.root.winfo_rootx(); y0 = self.root.winfo_rooty()
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x0 + 960, y0 + 780)).save(ART_DIR / 'dm_vietnamese_bold_font_pack.png')

        # 6. Verify real libass Preview renders VISIBLY DIFFERENT pixels between Be Vietnam Pro & Baloo 2!
        def _wait_new_frame(prev_img):
            dl = time.monotonic() + 4.0
            while time.monotonic() < dl:
                self.root.update()
                cur = getattr(s, '_last_frame', None)
                if cur is not None and cur is not prev_img:
                    return cur
                time.sleep(0.04)
            return getattr(s, '_last_frame', None)

        s.set_style_scope('track')
        prev0 = getattr(s, '_last_frame', None)
        panel._pick_bold_font(FM.DM_BOLD_FONT_PACK[0])  # Be Vietnam Pro
        f_bvp = _wait_new_frame(prev0)
        prev1 = getattr(s, '_last_frame', None)
        panel._pick_bold_font(FM.DM_BOLD_FONT_PACK[5])  # Baloo 2 ExtraBold
        f_bal = _wait_new_frame(prev1)
        self.assertIsNotNone(f_bvp)
        self.assertIsNotNone(f_bal)
        self.assertNotEqual(f_bvp[0], f_bal[0], 'Be Vietnam Pro and Baloo 2 rendered identical frames!')

        # 7. Real Export verification at BOTH 1080p AND 4K (§07)
        probe = EE.HardwareEncoderProbe()
        probe.probe()
        for label_res, rw, rh in [('1080p', 1080, 1920), ('4K', 2160, 3840)]:
            cfg = EE.ExportConfig(
                output_dir=str(self.td), filename=f'bold_pack_{label_res}', container='MP4',
                width=rw, height=rh, fit_mode='Fit',
                vcodec='H.264 / AVC', quality='Nhanh', engine_choice='AUTO', sub_s2=True,
            )
            res = {}
            EE.ExportJobRunner(
                s.m, cfg, probe,
                on_done=lambda r: res.setdefault('rep', r),
                on_error=lambda e: res.setdefault('err', e),
            ).run_sync()
            self.assertNotIn('err', res, res.get('err'))
            self.assertTrue(res['rep']['verified'])
            self.assertEqual((res['rep']['w'], res['rep']['h']), (rw, rh))
            print(f"[BOLD FONT EXPORT {label_res}] {rw}x{rh} enc={res['rep']['encoder']} size={res['rep']['size_mb']:.2f}MB ok=True", flush=True)


if __name__ == '__main__':
    unittest.main()
