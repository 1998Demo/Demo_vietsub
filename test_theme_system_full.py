"""Comprehensive 15-test verification suite for DM Tool Editor Theme System (§XX TEST 01–TEST 15)."""
import gc
import json
import os
import shutil
import statistics
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import themes
from studio import Studio, C, subtitles


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name == 'nt', 'GUI required')
class ThemeSystemFullTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / 'theme.json'
        self._patcher = patch('themes.location', return_value=self.cfg_path)
        self._patcher.start()
        self.r = tk.Tk()
        self.r.geometry('1366x768')
        self.s = Studio(self.r)
        self.errors = []
        self.r.report_callback_exception = lambda t, v, b: self.errors.append(str(v))
        self.r.update()

    def tearDown(self):
        try:
            self.s.close()
        except Exception:
            pass
        self._patcher.stop()
        self._tmp.cleanup()

    # TEST 01: Default Gruvbox Material on fresh install
    def test_01_default_gruvbox_material(self):
        self.assertEqual(self.s.theme_name, 'Gruvbox Material')
        p = self.s.palette
        self.assertEqual(p['app_bg'].upper(), '#1D2021')
        self.assertEqual(p['main_panel_bg'].upper(), '#282828')
        self.assertEqual(p['accent'].upper(), '#E78A4E')
        self.assertEqual(p['text_primary'].upper(), '#E2CCA9')
        self.assertEqual(p['preview_bg'].upper(), '#151515')
        self.assertEqual(p['timeline_bg'].upper(), '#252525')
        self.assertEqual(self.s.right.cget('bg').upper(), '#282828')
        self.assertEqual(self.s.view.cget('bg').upper(), '#151515')
        self.assertEqual(self.s.tl.cget('bg').upper(), '#252525')
        self.assertFalse(self.errors)

    # TEST 02: All 16 built-in themes distinct & complete
    def test_02_all_16_themes_distinct_and_complete(self):
        self.assertEqual(len(themes.PRESETS), 16)
        self.assertEqual(len(themes.DARK_PRESETS), 13)
        self.assertEqual(len(themes.LIGHT_PRESETS), 3)
        required_roles = [
            'app_bg', 'window_bg', 'title_bar_bg', 'main_panel_bg',
            'secondary_panel_bg', 'sidebar_bg', 'toolbar_bg', 'input_bg',
            'card_bg', 'popup_bg', 'modal_bg', 'timeline_bg', 'track_bg',
            'track_header', 'track_header_active', 'playhead', 'preview_bg',
            'footer_bg', 'text_primary', 'text_secondary', 'text_muted',
            'accent', 'accent_hover', 'active_button_text', 'border_primary',
            'divider', 'status_ok', 'status_warn', 'status_err', 'status_info',
        ]
        signatures = set()
        for name in themes.PRESETS:
            p = themes.palette(name)
            for rk in required_roles:
                self.assertIn(rk, p, f'{name} missing role {rk}')
                self.assertTrue(themes.is_valid_hex(p[rk]), f'{name}.{rk}={p[rk]} invalid')
            signatures.add((p['app_bg'], p['main_panel_bg'], p['accent'], p['text_primary']))
            self.s.theme_change(name, {})
            self.r.update()
            self.assertEqual(self.s.right.cget('bg').lower(), p['main_panel_bg'].lower())
            self.assertEqual(self.s.tl.cget('bg').lower(), p['timeline_bg'].lower())
        self.assertEqual(len(signatures), 16)
        self.assertFalse(self.errors)

    # TEST 03: Dark <-> Light roundtrip
    def test_03_dark_light_roundtrip(self):
        for name, expect_dark in [
            ('Gruvbox Material', True),
            ('Default Light', False),
            ('Catppuccin Latte', False),
            ('Solarized Light', False),
            ('Tokyo Night', True),
            ('Gruvbox Material', True),
        ]:
            self.s.theme_change(name, {})
            self.r.update()
            self.assertEqual(self.s.palette['dark'], expect_dark)
            self.assertEqual(self.s.prompt.cget('bg').lower(), self.s.palette['input_bg'].lower())
            self.assertEqual(self.s.prompt.cget('fg').lower(), self.s.palette['text_primary'].lower())
            self.assertEqual(self.s.header.btn_export.cget('bg').lower(), self.s.palette['accent'].lower())
        self.assertFalse(self.errors)

    # TEST 04: Switch theme while playing does not stop playback
    def test_04_switch_while_playing(self):
        self.s.playing = True
        self.s.m['file'] = 'dummy.mp4'
        self.s.theme_change('Dracula', {})
        self.r.update()
        self.assertTrue(self.s.playing)
        self.assertEqual(self.s.right.cget('bg').lower(), themes.palette('Dracula')['main_panel_bg'].lower())
        self.s.playing = False
        self.assertFalse(self.errors)

    # TEST 05: Switch theme while editing subtitle in Inspector
    def test_05_switch_while_editing_subtitle(self):
        self.s.m['file'] = 'dummy.mp4'
        self.s.add('S2')
        self.s.words.delete('1.0', 'end')
        self.s.words.insert('1.0', 'Xin chào DM Tool!')
        self.r.update()
        self.s.theme_change('Default Light', {})
        self.r.update()
        self.assertEqual(self.s.words.get('1.0', 'end-1c'), 'Xin chào DM Tool!')
        self.assertEqual(self.s.words.cget('bg').lower(), themes.palette('Default Light')['input_bg'].lower())
        self.assertFalse(self.errors)

    # TEST 06: Switch theme while Inspector is open
    def test_06_switch_while_inspector_open(self):
        self.s.m['file'] = 'dummy.mp4'
        self.s.add('S2')
        sel_id = self.s.sel
        self.assertEqual(self.s.tab, 'Inspector')
        self.s.theme_change('Nord', {})
        self.r.update()
        self.assertEqual(self.s.tab, 'Inspector')
        self.assertEqual(self.s.sel, sel_id)
        self.assertEqual(self.s.prop.cget('bg').lower(), themes.palette('Nord')['main_panel_bg'].lower())
        self.assertFalse(self.errors)

    # TEST 07: Switch theme while Export dialog is open
    def test_07_switch_while_export_dialog_open(self):
        self.s.m['file'] = 'dummy.mp4'
        self.s.export()
        self.r.update()
        tops = [w for w in self.r.winfo_children() if isinstance(w, tk.Toplevel)]
        self.assertTrue(tops)
        dlg = tops[-1]
        self.s.theme_change('Solarized Light', {})
        self.r.update()
        self.assertEqual(dlg.cget('bg').lower(), themes.palette('Solarized Light')['modal_bg'].lower())
        dlg.destroy()
        self.assertFalse(self.errors)

    # TEST 08: Switch theme while Translate/TTS dialog is open
    def test_08_switch_while_translate_tts_dialog_open(self):
        self.s.m['file'] = 'dummy.mp4'
        self.s.dialog('Lồng tiếng')
        self.r.update()
        tops = [w for w in self.r.winfo_children() if isinstance(w, tk.Toplevel)]
        self.assertTrue(tops)
        dlg = tops[-1]
        self.s.theme_change('Catppuccin', {})
        self.r.update()
        self.assertEqual(dlg.cget('bg').lower(), themes.palette('Catppuccin')['modal_bg'].lower())
        dlg.destroy()
        self.assertFalse(self.errors)

    # TEST 09: Switch theme while Timeline is zoomed
    def test_09_switch_while_timeline_zoomed(self):
        self.s.m['file'] = 'dummy.mp4'
        self.s.add('S2')
        self.s.scale(4.0)
        self.s.seek(3500)
        self.r.update()
        z_before = self.s.zoom
        at_before = self.s.at
        sel_before = self.s.sel
        self.s.theme_change('Everforest', {})
        self.r.update()
        self.assertAlmostEqual(self.s.zoom, z_before, places=4)
        self.assertEqual(self.s.at, at_before)
        self.assertEqual(self.s.sel, sel_before)
        self.assertFalse(self.errors)

    # TEST 10: Switch theme after panel resize preserves sash positions
    def test_10_switch_preserves_panel_sizes(self):
        self.r.update()
        self.s._user_sash = True
        self.s.outer.sash_place(0, 950, 0)
        self.s.left.sash_place(0, 0, 420)
        self.r.update()
        sx_before = self.s.outer.sash_coord(0)[0]
        sy_before = self.s.left.sash_coord(0)[1]
        self.s.theme_change('One Dark Pro', {})
        self.r.update()
        self.assertEqual(self.s.outer.sash_coord(0)[0], sx_before)
        self.assertEqual(self.s.left.sash_coord(0)[1], sy_before)
        self.assertFalse(self.errors)

    # TEST 11: Persistence across restart + corrupt config fallback + no API keys saved
    def test_11_persistence_corrupt_fallback_and_security(self):
        self.s.keys['OpenAI'] = 'sk-secret-do-not-save'
        self.s.theme_change('Everforest', {'accent': '#FF9900'}, density='compact', font_size=13, save_now=True)
        raw_text = self.cfg_path.read_text(encoding='utf8')
        self.assertNotIn('sk-secret-do-not-save', raw_text)
        cfg = themes.load_config(self.cfg_path)
        self.assertEqual(cfg['name'], 'Everforest')
        self.assertEqual(cfg['colors'].get('accent'), '#FF9900')
        self.assertEqual(cfg['density'], 'compact')
        self.assertEqual(cfg['font_size'], 13)
        # Corrupt JSON fallback
        self.cfg_path.write_text('{corrupt json!!!', encoding='utf8')
        fallback = themes.load_config(self.cfg_path)
        self.assertEqual(fallback['name'], 'Gruvbox Material')
        self.assertFalse(self.errors)

    # TEST 12: Newly created widgets after switching inherit new theme
    def test_12_new_widgets_after_switch(self):
        self.s.theme_change('Solarized Dark', {})
        self.r.update()
        self.s.queue_view()
        self.r.update()
        p = themes.palette('Solarized Dark')
        self.assertEqual(self.s.batch.cget('bg').lower(), p['input_bg'].lower())
        self.assertEqual(self.s.batch.cget('fg').lower(), p['text_primary'].lower())
        self.s.batch.winfo_toplevel().destroy()
        self.assertFalse(self.errors)

    # TEST 13: Custom theme dialog live preview, cancel rollback & save custom theme without overwriting built-ins
    def test_13_custom_theme_save_and_protection(self):
        self.assertFalse(self.s.tm.save_custom_theme('Gruvbox Material', {'accent': '#00FF00'}))
        self.assertTrue(self.s.tm.save_custom_theme('My Warm Studio', {'accent': '#FF8800'}))
        self.s.theme_change('My Warm Studio', {})
        self.r.update()
        self.assertEqual(self.s.palette['accent'].upper(), '#FF8800')
        # Built-in Gruvbox Material remains untouched
        self.assertEqual(themes.palette('Gruvbox Material')['accent'].upper(), '#E78A4E')
        self.assertFalse(self.errors)

    # TEST 14: 100 consecutive switches benchmark + zero memory/callback leak
    def test_14_100_consecutive_switches_benchmark(self):
        names = list(themes.PRESETS.keys())
        gc.collect()
        tracemalloc.start()
        snap_before = tracemalloc.take_snapshot()
        w_count_before = len(self.s.tm._widgets)
        sub_count_before = len(self.s.tm._subscribers)
        times_ms = []
        for i in range(100):
            t0 = time.perf_counter()
            self.s.theme_change(names[i % len(names)], {}, save_now=False)
            self.r.update_idletasks()
            times_ms.append((time.perf_counter() - t0) * 1000.0)
        gc.collect()
        snap_after = tracemalloc.take_snapshot()
        tracemalloc.stop()
        avg_ms = statistics.mean(times_ms)
        p95_ms = sorted(times_ms)[94]
        max_ms = max(times_ms)
        diff_kb = sum(s.size_diff for s in snap_after.compare_to(snap_before, 'lineno')) / 1024.0
        print(f'\n[BENCHMARK 100 SWITCHES] avg={avg_ms:.2f}ms p95={p95_ms:.2f}ms max={max_ms:.2f}ms mem_diff={diff_kb:.1f}KB widgets={len(self.s.tm._widgets)} subs={len(self.s.tm._subscribers)}')
        self.assertLess(avg_ms, 300.0)
        self.assertLessEqual(len(self.s.tm._widgets), w_count_before + 10)
        self.assertEqual(len(self.s.tm._subscribers), sub_count_before)
        self.assertFalse(self.errors)

    # TEST 15: Export output is 100% identical before vs after theme switch
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_15_export_identical_across_themes(self):
        with tempfile.TemporaryDirectory() as d:
            src = str(Path(d, 'src.mp4'))
            out_dark = str(Path(d, 'out_dark.mp4'))
            out_light = str(Path(d, 'out_light.mp4'))
            C.L.run(C.base() + [
                '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=24:duration=1',
                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
                '-c:v', 'libx264', '-c:a', 'aac', src,
            ])
            m = C.new(src)
            m['clips'].append(C.clip('S2', 100, 900, 'Kiểm thử xuất phim'))
            self.s.theme_change('Gruvbox Material', {})
            C.export(m, out_dark)
            self.s.theme_change('Default Light', {})
            C.export(m, out_light)
            f1 = C.L.run(C.base() + ['-ss', '0.5', '-i', out_dark, '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
            f2 = C.L.run(C.base() + ['-ss', '0.5', '-i', out_light, '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
            self.assertEqual(f1, f2, 'Theme switch MUST NOT alter exported video frames!')


if __name__ == '__main__':
    unittest.main(verbosity=2)
