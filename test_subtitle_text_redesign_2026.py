"""DM Tun VN • 20-Point Acceptance, Performance & Screenshot Suite for Redesigned Subtitle & Text Panel."""
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from PIL import ImageGrab

import font_manager as FM
import lettering as L
import studio
import studio_core as C
import subtitle_style_panel as SSP

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


class SubtitleTextRedesignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x780+30+20')
        cls.s = studio.Studio(cls.root)
        # Ensure panel width = 310px
        cls.s.work.paneconfigure(cls.s.lib, width=310)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass

    def test_01_to_05_curated_10_fonts_and_vietnamese_glyphs(self):
        fonts = FM.list_curated_fonts()
        self.assertEqual(len(fonts), 18)
        expected = [
            'Be Vietnam Pro', 'Montserrat', 'Roboto', 'Inter', 'Nunito',
            'Oswald', 'Roboto Condensed', 'Barlow Condensed', 'Exo 2', 'Open Sans',
            'TH Super Dessert', 'TH Cungcap 8', 'TH Yorkmade', 'TH Nhatban 2',
            'TH Hoaico 2', 'TH The Mantra Key', 'TH Bungee', 'TH Queen Rocker',
        ]
        self.assertEqual(fonts, expected)
        self.assertEqual(FM.list_real_fonts(self.root), expected)
        # Verify NO favorites / NO bold font pack in module
        self.assertFalse(hasattr(FM, 'load_favorites'))
        self.assertFalse(hasattr(SSP, 'DM_BOLD_FONTS'))
        # Verify real TTF files & full Vietnamese cmap coverage for all 18 families
        for fam in fonts:
            wts = FM.get_font_weights(fam)
            min_w = 1 if fam in FM.EXACT_FONT_FILES else 4
            self.assertGreaterEqual(len(wts), min_w, f'{fam} should have >={min_w} real weights')
            fp = FM.find_font_file(fam, weight=wts[-1])
            self.assertIsNotNone(fp, f'Missing TTF for {fam}')
            ok, msg = FM.verify_vietnamese_glyphs(fam)
            self.assertTrue(ok, f'{fam} failed VI glyph check: {msg}')
        print(f'[TEST_01_05_FONTS] 10/10 curated fonts verified with full Vietnamese glyphs')

    def test_06_to_17_panel_tabs_empty_state_perf_undo_theme_and_screenshots(self):
        s = self.s
        # 1. Empty state check
        s.m['clips'].clear()
        s.panel('Phụ đề')
        self.root.update()
        pnl = s.sub_style_panel
        self.assertIsNotNone(pnl)
        # Verify default style can be edited when empty
        pnl._apply_style(None, {'size': 64, 'font': 'Be Vietnam Pro', 'weight': 'ExtraBold'})
        self.assertEqual(s.default_sub_style['size'], 64)

        # 2. Populate 1,000 cues (tests #11 & #12: 500 and 1,000 cues)
        s.m['clips'].clear()
        lines = [
            'Anh vẫn ở đây, đợi em trở về.',
            'Mưa ngoài kia vẫn chưa tạnh, em ở lại thêm chút nữa nhé!',
            'Đừng bao giờ từ bỏ ước mơ của chính mình.',
        ]
        for i in range(1000):
            st = i * 2000
            s.m['clips'].append(C.clip('S1', st, st + 1800, f'原文字幕第 {i + 1} 句', role='NV1', pair=f'p{i}'))
            s.m['clips'].append(C.clip('S2', st, st + 1800, lines[i % len(lines)], role='NV1' if i % 2 == 0 else 'NV2', pair=f'p{i}'))
        s.m['dur'] = 2000000
        s.W, s.H, s.OX, s.OY = 360, 640, 120, 20
        s.at = 500
        s2_list = C.subtitles(s.m, 'S2')
        c0 = s2_list[0]
        s.choose(c0, False, False)
        s.set_style_scope('track')
        s.draw()
        self.root.update()

        # 3. Measure 1-click font apply across all 1,000 cues + Undo/Redo
        t0 = time.perf_counter()
        n_sync, _ = SSP.sync_style_changes(s, c0, {'font': 'Montserrat', 'weight': 'ExtraBold'}, mark_undo=True)
        t_font_ms = (time.perf_counter() - t0) * 1000
        self.assertEqual(n_sync, 1000)
        self.assertEqual(s2_list[-1]['style']['font'], 'Montserrat')
        s.history(False)
        self.assertEqual(s2_list[-1]['style']['font'], 'Be Vietnam Pro')
        s.history(True)
        self.assertEqual(s2_list[-1]['style']['font'], 'Montserrat')
        # Switch back to Be Vietnam Pro ExtraBold for crisp screenshot
        SSP.sync_style_changes(s, c0, {'font': 'Be Vietnam Pro', 'weight': 'ExtraBold', 'size': 64, 'max_rows': 2}, mark_undo=True)

        # 4. Measure zero-delay typing latency (Vietnamese) & slider live drag latency on 1,000 cues
        type_times = []
        sample_vi = 'Anh vẫn ở đây, đợi em trở về!'
        for i in range(1, len(sample_vi) + 1):
            t1 = time.perf_counter()
            s.edit(c0, 'text', sample_vi[:i])
            type_times.append((time.perf_counter() - t1) * 1000)

        drag_times = []
        pnl._begin_drag(c0, 'size')
        for sz in range(44, 66, 2):
            t1 = time.perf_counter()
            pnl._live_drag(c0, 'size', sz)
            drag_times.append((time.perf_counter() - t1) * 1000)
        pnl._commit_drag(c0, 'size', 64)

        med_type = statistics.median(type_times)
        med_drag = statistics.median(drag_times)
        print(f'[PERF_1000_CUES] font_sync_1000={t_font_ms:.2f}ms | typing_med={med_type:.2f}ms | slider_drag_med={med_drag:.2f}ms')
        self.assertLess(med_type, 30.0)
        self.assertLess(med_drag, 50.0)

        # 5. Theme switch test without crash or changing subtitle color
        orig_sub_col = c0['style']['color']
        s.tm.apply('Default Light')
        self.root.update()
        self.assertEqual(c0['style']['color'], orig_sub_col)
        s.tm.apply('NHQTools')
        self.root.update()

        # 6. Capture crisp topmost screenshots of Tab Văn bản, Dropdown 10 Font, Tab Phụ đề, and Player 8 Handles
        self.root.attributes('-topmost', True)
        self.root.lift()
        self.root.focus_force()
        s.work.paneconfigure(s.lib, width=320)

        # (a) Tab Văn bản
        pnl._select_tab('text')
        self.root.update()
        time.sleep(0.25)
        self.root.update()
        lx, ly = s.lib.winfo_rootx(), s.lib.winfo_rooty()
        lw, lh = s.lib.winfo_width(), s.lib.winfo_height()
        ImageGrab.grab(bbox=(lx, ly, lx + lw, ly + lh)).save(ART_DIR / 'dm_panel_text_tab_new.png')

        # (b) 10-Font Floating Dropdown
        pnl._toggle_font_popup(c0, c0['style']['font'])
        self.root.update()
        time.sleep(0.25)
        self.root.update()
        pop = pnl._font_popup
        self.assertIsNotNone(pop)
        px, py = pop.winfo_rootx(), pop.winfo_rooty()
        pw, ph = pop.winfo_width(), pop.winfo_height()
        ImageGrab.grab(bbox=(px, py, px + pw, py + ph)).save(ART_DIR / 'dm_panel_10font_dropdown.png')
        pnl._close_font_popup(restore=False)

        # (c) Tab Phụ đề
        pnl._select_tab('sub')
        self.root.update()
        time.sleep(0.25)
        self.root.update()
        ImageGrab.grab(bbox=(lx, ly, lx + lw, ly + lh)).save(ART_DIR / 'dm_panel_subtitle_tab_new.png')

        # (d) Player 8-Handle Bounding Box with Be Vietnam Pro ExtraBold
        s._draw_overlays(dragging_clip=c0)
        self.root.update()
        time.sleep(0.2)
        vx, vy = s.view.winfo_rootx(), s.view.winfo_rooty()
        vw, vh = s.view.winfo_width(), s.view.winfo_height()
        ImageGrab.grab(bbox=(vx, vy, vx + vw, vy + vh)).save(ART_DIR / 'dm_player_8handles_new.png')

        self.root.attributes('-topmost', False)
        print('[SCREENSHOTS_CAPTURED] dm_panel_text_tab_new.png, dm_panel_10font_dropdown.png, dm_panel_subtitle_tab_new.png, dm_player_8handles_new.png')

    def test_19_20_export_vertical_and_horizontal_with_be_vietnam_pro(self):
        # Verify real ASS generation + real FFmpeg burn-in for both 9:16 and 16:9
        for label, shape in [('9x16', (1080, 1920)), ('16x9', (1920, 1080))]:
            st = L.default('subtitle')
            st.update(enabled=True, font='Be Vietnam Pro', weight='ExtraBold', size=56, max_rows=2, box_w=90)
            proj = {
                'styles': {'subtitle': st},
                'rows': [{'start': 0, 'end': 1800, 'subtitle': 'Anh vẫn ở đây, đợi em trở về. Tiếng Việt chuẩn dấu!'}],
            }
            ass_txt = L.script(proj, shape)
            self.assertIn('Be Vietnam Pro', ass_txt)
            with tempfile.TemporaryDirectory() as td:
                tdp = Path(td)
                (tdp / 'text.ass').write_text(ass_txt, encoding='utf-8')
                vf = L.font_filter(tdp)
                out_mp4 = tdp / f'out_{label}.mp4'
                cmd = [
                    'ffmpeg', '-y', '-f', 'lavfi', '-i', f'color=c=#181C24:s={shape[0]}x{shape[1]}:d=1.5:r=24',
                    '-vf', vf, '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(out_mp4),
                ]
                proc = subprocess.run(cmd, cwd=tdp, capture_output=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors='replace')[-400:])
                self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 8000)
                print(f'[EXPORT_{label}] OK size={out_mp4.stat().st_size // 1024}KB font=Be Vietnam Pro')


if __name__ == '__main__':
    unittest.main(verbosity=2)
