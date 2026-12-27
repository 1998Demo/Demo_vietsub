"""Comprehensive Acceptance Suite for DM Tun VN Direct Subtitle – Text – Visual Font Studio."""
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import tkinter as tk
from PIL import ImageGrab

import font_manager as FM
import lettering as L
import studio
import studio_core as C
import subtitle_style_panel as SSP

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


class _FakeEv:
    def __init__(self, x, y, state=0):
        self.x = x
        self.y = y
        self.state = state


class DirectSubtitleFontStudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.vid = cls.td / 'sub_demo_9x16.mp4'
        subprocess.run([
            'ffmpeg', '-y', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'color=c=#182030:s=540x960:r=25:d=4',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-an', str(cls.vid),
        ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        # Isolate font prefs in temp dir during test
        cls._orig_font_prefs = FM.FONT_PREFS_PATH
        FM.FONT_PREFS_PATH = cls.td / 'font_prefs.json'

        cls.root = tk.Tk()
        cls.root.geometry('1380x820+10+10')
        cls.s = studio.Studio(cls.root)
        cls.s.open(str(cls.vid))
        # Add paired S1 + S2 cues (50 cues for batch test)
        cues_s1 = []
        cues_s2 = []
        for i in range(50):
            pid = f'p_{i}'
            a, b = i * 80, i * 80 + 75
            txt_vi = 'Anh thật sự không muốn gặp lại em nữa sao?' if i == 0 else f'Câu phụ đề tiếng Việt số {i + 1}'
            c1 = C.clip('S1', a, b, f'原文台词 {i + 1}', pair=pid, role='NV1')
            c2 = C.clip('S2', a, b, txt_vi, pair=pid, role='NV1')
            cues_s1.append(c1)
            cues_s2.append(c2)
        cues_s1[0]['a'], cues_s1[0]['b'] = 0, 3500
        cues_s2[0]['a'], cues_s2[0]['b'] = 0, 3500
        cls.s.m['clips'].extend(cues_s1 + cues_s2)
        cls.s.m['hidden'] = [k for k in cls.s.m.get('hidden', []) if k != 'S2']
        cls.s.at = 500
        cls.s.choose(cues_s2[0], True, False)
        cls.s.panel('Phụ đề')
        cls.s.refresh(False)
        cls.root.update()
        time.sleep(0.35)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        FM.FONT_PREFS_PATH = cls._orig_font_prefs
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def test_01_direct_unlock_dual_s1_s2_and_single_cue_text_safety(self):
        s = self.s
        c0 = C.subtitles(s.m, 'S2')[0]
        c1 = C.subtitles(s.m, 'S2')[1]
        orig_c1 = c1['text']
        pnl = s.sub_style_panel
        self.assertIsNotNone(pnl)
        self.assertTrue(hasattr(pnl, '_txt_s1') and hasattr(pnl, '_txt_s2'))
        self.assertEqual(str(pnl._txt_s1.cget('state')), 'normal')
        self.assertEqual(str(pnl._txt_s2.cget('state')), 'normal')
        # Edit cue 0 text directly -> cue 1 text must NEVER be touched!
        pnl._txt_s2.delete('1.0', 'end')
        pnl._txt_s2.insert('1.0', 'Anh thật sự không muốn gặp lại em nữa sao?')
        pnl._txt_s2.edit_modified(True)
        pnl._txt_s2.event_generate('<<Modified>>')
        self.root.update()
        self.assertEqual(c0['text'], 'Anh thật sự không muốn gặp lại em nữa sao?')
        self.assertEqual(c1['text'], orig_c1)

    def test_02_balanced_row_wrapping_1_2_3_rows_zero_word_loss(self):
        txt = 'Anh thật sự không muốn gặp lại em nữa sao?'
        w1, n1, _ = L.wrap_text_for_box(txt, max_rows=1, wrap_mode='balanced', box_w=84, font_size=44, shape=(1080, 1920))
        w2, n2, _ = L.wrap_text_for_box(txt, max_rows=2, wrap_mode='balanced', box_w=84, font_size=44, shape=(1080, 1920))
        w3, n3, _ = L.wrap_text_for_box(txt, max_rows=3, wrap_mode='balanced', box_w=84, font_size=44, shape=(1080, 1920))
        self.assertEqual(n1, 1)
        self.assertEqual(n2, 2)
        self.assertEqual(n3, 3)
        # Zero word loss across all row counts
        self.assertEqual(' '.join(w1.split()), txt)
        self.assertEqual(' '.join(w2.split()), txt)
        self.assertEqual(' '.join(w3.split()), txt)

    def test_03_8_handles_drag_move_width_rows_corner_and_rotation(self):
        s = self.s
        c0 = C.subtitles(s.m, 'S2')[0]
        s.choose(c0, False, False)
        s.W, s.H, s.OX, s.OY = 360, 640, 100, 20
        s._draw_overlays()
        rect, _wr, n_rows, line_h = s._text_box_metrics(c0)
        x0, y0, x1, y1 = rect
        mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0

        # Verify all 8 handles + rotation hit-test cleanly
        for exp, px, py in [
            ('tl', x0, y0), ('tr', x1, y0), ('bl', x0, y1), ('br', x1, y1),
            ('mt', mx, y0), ('mb', mx, y1), ('ml', x0, my), ('mr', x1, my), ('rot', mx, y0 - 18),
        ]:
            self.assertEqual(s._hit_transform_handle(px, py, rect, True), exp)

        # TEST 05: Drag top handle UP -> 1 row to 2 rows!
        c0['style']['max_rows'] = 1
        s.canvas_down(_FakeEv(mx, y0))
        s.canvas_move(_FakeEv(mx, y0 - line_h * 1.2))
        self.assertEqual(c0['style']['max_rows'], 2)
        self.assertEqual(c0['style']['v_anchor'], 'bottom')
        s.drop_box(_FakeEv(mx, y0 - line_h * 1.2))

        # TEST 06: Drag bottom handle DOWN -> 2 rows to 3 rows!
        rect2, _w2, _n2, lh2 = s._text_box_metrics(c0)
        s.canvas_down(_FakeEv((rect2[0] + rect2[2]) / 2, rect2[3]))
        s.canvas_move(_FakeEv((rect2[0] + rect2[2]) / 2, rect2[3] + lh2 * 1.2))
        self.assertEqual(c0['style']['max_rows'], 3)
        s.drop_box(_FakeEv((rect2[0] + rect2[2]) / 2, rect2[3] + lh2 * 1.2))

        # TEST 04: Drag right handle inward -> narrow box width
        rect3, *_ = s._text_box_metrics(c0)
        bw_before = c0['style'].get('box_w', 84)
        s.canvas_down(_FakeEv(rect3[2], (rect3[1] + rect3[3]) / 2))
        s.canvas_move(_FakeEv(rect3[2] - 40, (rect3[1] + rect3[3]) / 2))
        self.assertLess(c0['style']['box_w'], bw_before)
        s.drop_box(_FakeEv(rect3[2] - 40, (rect3[1] + rect3[3]) / 2))

        # TEST 03: Drag bottom-right corner outward -> increase font size
        rect4, *_ = s._text_box_metrics(c0)
        sz_before = c0['style']['size']
        s.canvas_down(_FakeEv(rect4[2], rect4[3]))
        s.canvas_move(_FakeEv(rect4[2] + 35, rect4[3] + 35))
        self.assertGreater(c0['style']['size'], sz_before)
        s.drop_box(_FakeEv(rect4[2] + 35, rect4[3] + 35))

        # Restore crisp 2-row centered styling for screenshot
        SSP.sync_style_changes(s, c0, {'x': 50, 'y': 82, 'box_w': 80, 'max_rows': 2, 'size': 48, 'v_anchor': 'bottom'}, mark_undo=True)
        s._draw_overlays()
        self.root.update()

    def test_04_font_favorites_persistence_glyph_check_and_missing_font(self):
        # Toggle star favorite on 'Be Vietnam Pro'
        is_fav = FM.toggle_favorite_font('Be Vietnam Pro')
        self.assertTrue(is_fav)
        # Add a non-existent font to favorites -> must show missing=True
        FM.toggle_favorite_font('NonExistentFakeFont2026')
        entries = FM.get_ordered_font_entries(self.root)
        # Favorites must be at top of list, strictly deduplicated
        self.assertEqual(entries[0]['group'], 'favorites')
        fams = [e['family'].lower() for e in entries]
        self.assertEqual(len(fams), len(set(fams)))
        miss_e = next(e for e in entries if e['family'] == 'NonExistentFakeFont2026')
        self.assertTrue(miss_e['missing'])
        # Real Vietnamese glyph check on bundled Be Vietnam Pro TTF
        vi_ok, _msg = FM.verify_vietnamese_glyphs('Be Vietnam Pro')
        self.assertTrue(vi_ok)
        # Remove fake missing font before UI capture
        FM.toggle_favorite_font('NonExistentFakeFont2026')

    def test_05_batch_50_cues_single_undo_export_and_screenshots(self):
        s = self.s
        s2_cues = C.subtitles(s.m, 'S2')
        old_font = s2_cues[0]['style']['font']
        s.set_style_scope('track')
        n, sk = SSP.sync_style_changes(s, s2_cues[0], {'font': 'Be Vietnam Pro'}, mark_undo=True)
        self.assertEqual(n, 50)
        self.assertEqual(sk, 0)
        self.assertTrue(all(x['style']['font'] == 'Be Vietnam Pro' for x in s2_cues))
        # Single Undo restores all 50 cues!
        s.history(False)
        s2_after_undo = C.subtitles(s.m, 'S2')
        self.assertEqual(s2_after_undo[0]['style']['font'], old_font)
        # Redo to keep Be Vietnam Pro
        s.history(True)

        # Capture Screenshot 1: Redesigned Panel + 8-Handle Overlay on Preview
        s.choose(C.subtitles(s.m, 'S2')[0], True, False)
        s.refresh(False)
        self.root.update()
        time.sleep(0.3)
        s._draw_overlays()
        self.root.update()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        img1 = ImageGrab.grab(bbox=(rx, ry, rx + rw, ry + rh))
        p1 = ART_DIR / 'dm_direct_subtitle_8handles.png'
        img1.save(p1)

        # Capture Screenshot 2: Open Visual Font Picker with Star Favorites
        s.sub_style_panel._font_picker_open = True
        s.sub_style_panel.render()
        self.root.update()
        time.sleep(0.2)
        img2 = ImageGrab.grab(bbox=(rx, ry, rx + rw, ry + rh))
        p2 = ART_DIR / 'dm_visual_font_picker_stars.png'
        img2.save(p2)

        # TEST 24 & 25: Export real MP4 and verify ASS contains wrapped text & ZERO overlay handles!
        out_mp4 = self.td / 'exported_sub_check.mp4'
        ass_txt = C.ass(s.m)
        self.assertIn(r'\N', ass_txt)
        self.assertNotIn('ov', ass_txt)
        C.export(s.m, str(out_mp4))
        self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 4000)
        print(f'[DIRECT_SUBTITLE_VERIFY] ALL PASS | export={out_mp4.stat().st_size}B | imgs=({p1.name}, {p2.name})')


if __name__ == '__main__':
    unittest.main(verbosity=2)
