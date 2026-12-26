"""Comprehensive acceptance test suite for DM Tool Editor HeaderBar & TTSWorkspace (§XVIII)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import header
import themes
from studio import Studio, C


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name == 'nt', 'GUI required')
class HeaderSystemTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / 'theme.json'
        self._patcher = patch('themes.location', return_value=self.cfg_path)
        self._patcher.start()
        self.r = tk.Tk()
        self.r.geometry('1440x860+40+40')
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

    def test_01_header_geometry_single_row_and_brand(self):
        h = self.s.header
        self.assertEqual(h.winfo_height(), 46)
        self.assertEqual(h.cget('bg').upper(), '#202020')
        self.assertEqual(h.mode, 'Editor')
        self.assertEqual(h.project_lbl.cget('text'), 'Untitled Project')
        self.assertIn('1920×1080', h.meta_lbl.cget('text'))
        self.assertFalse(self.errors)

    def test_02_editor_tts_switch_preserves_state(self):
        self.s.m['file'] = 'demo.mp4'
        self.s.add('S2')
        self.s.seek(2400)
        clip_cnt = len(self.s.m['clips'])
        self.s.header.set_mode('TTS')
        self.r.update()
        self.assertEqual(self.s.header.mode, 'TTS')
        self.assertIsNotNone(self.s.tts_view)
        self.assertTrue(self.s.tts_view.winfo_ismapped())
        self.s.tts_view.load_from_s2()
        self.assertIn('Bản dịch', self.s.tts_view.text.get('1.0', 'end-1c'))
        # Switch back to Editor without losing playhead or clips
        self.s.header.set_mode('Editor')
        self.r.update()
        self.assertEqual(self.s.header.mode, 'Editor')
        self.assertEqual(self.s.at, 2400)
        self.assertEqual(len(self.s.m['clips']), clip_cnt)
        self.assertFalse(self.errors)

    def test_03_layout_presets_and_ai_toggle(self):
        self.s.apply_layout_preset('preview')
        self.r.update()
        self.assertTrue(self.s._media_hidden)
        self.assertTrue(self.s._ai_hidden)
        self.s.header.toggle_ai_assistant()
        self.r.update()
        self.assertFalse(self.s._ai_hidden)
        self.assertEqual(self.s.tab, 'AI Edit')
        self.s.apply_layout_preset('reset')
        self.r.update()
        self.assertFalse(self.s._media_hidden)
        self.assertFalse(self.s._ai_hidden)
        self.assertFalse(self.s._tl_hidden)
        self.assertFalse(self.errors)

    def test_04_project_info_and_canvas_and_connection(self):
        self.s.header.update_project_info('S01E485', 1080, 1920, 24.0)
        self.r.update()
        self.assertEqual(self.s.header.project_lbl.cget('text'), 'S01E485')
        self.assertEqual(self.s.header.meta_lbl.cget('text'), '1080×1920 · 24fps')
        # Connection badge reflects real provider key
        self.assertEqual(self.s.header.conn_lbl.cget('text'), 'Local')
        self.s.defaults['provider'] = 'Gemini'
        self.s.keys['Gemini'] = 'AIzaTestKey12345'
        self.s.header.update_connection_badge()
        self.assertEqual(self.s.header.conn_lbl.cget('text'), 'Gemini')
        self.assertFalse(self.errors)

    def test_05_theme_sync_across_header_and_responsive(self):
        for name in ('Gruvbox Material', 'Default Light', 'Catppuccin', 'Gruvbox Material'):
            self.s.theme_change(name, {}, save_now=False)
            self.r.update()
            p = themes.palette(name)
            self.assertEqual(self.s.header.cget('bg').lower(), p['header_bg'].lower())
            self.assertEqual(self.s.header.btn_export.cget('bg').lower(), p['accent'].lower())
            self.assertEqual(self.s.header.btn_editor.cget('bg').lower(), p['accent'].lower())
        # Responsive overflow at 1180px vs 1440px
        self.r.geometry('1180x720+40+40')
        self.r.update()
        self.s.header._apply_responsive(1180)
        self.r.update()
        self.assertTrue(self.s.header.overflow_btn.winfo_ismapped())
        self.r.geometry('1440x860+40+40')
        self.r.update()
        self.s.header._apply_responsive(1440)
        self.r.update()
        self.assertFalse(self.s.header.overflow_btn.winfo_ismapped())
        self.assertFalse(self.errors)

    def test_06_window_controls_maximize_restore(self):
        self.assertFalse(self.s.header.win.maximized)
        self.s.header._toggle_max()
        self.r.update()
        self.assertTrue(self.s.header.win.maximized)
        self.s.header._toggle_max()
        self.r.update()
        self.assertFalse(self.s.header.win.maximized)
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)
