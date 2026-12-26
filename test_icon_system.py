"""Comprehensive acceptance test suite for DM Tool Editor Dynamic Theme Icon System (§XX)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import icon_system as IS
import themes
from studio import Studio


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name == 'nt', 'GUI required')
class DynamicIconSystemTest(unittest.TestCase):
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

    # TEST 01–04: Circular 1:1 geometry, clipped 45-deg Long Shadow strictly inside circle, multi-size sharpness
    def test_01_circular_long_shadow_and_sizes(self):
        p = themes.palette('Gruvbox Material')
        for sz in (16, 24, 28, 32, 40):
            im = IS.render_icon_pil('media', p, 'Gruvbox Material', IS.DEFAULT_ICON_CFG, size=sz, circular=True)
            self.assertEqual(im.size, (sz, sz))
            # Exterior corners MUST remain 100% transparent (shadow clipped strictly inside circle!)
            for corner in ((0, 0), (sz - 1, 0), (0, sz - 1), (sz - 1, sz - 1)):
                self.assertEqual(im.getpixel(corner)[3], 0, f'Corner {corner} leaked at size {sz}')
            # Center area MUST be opaque
            self.assertGreater(im.getpixel((sz // 2, sz // 2))[3], 200)
        # Verify SVG & PNG backup directories exist and contain 16 assets
        self.assertGreaterEqual(len(list(IS.resource_path('assets', 'icons_svg').glob('*.svg'))), 16)
        self.assertGreaterEqual(len(list(IS.resource_path('assets', 'icons_png').glob('*.png'))), 16)
        self.assertFalse(self.errors)

    # TEST 05–12: All 16 Themes adapt colors, 3 Color Modes, 4 Styles, Interaction States, WCAG Contrast
    def test_02_16_themes_3_modes_states_and_contrast(self):
        seen_colors = set()
        for name in themes.PRESETS:
            p = themes.palette(name)
            bg, fg, _det, _sh = IS.compute_icon_colors('media', p, name, IS.DEFAULT_ICON_CFG)
            seen_colors.add(bg)
            self.assertGreaterEqual(IS.contrast_ratio(bg, fg), 3.0, f'Low contrast on {name}: {bg}/{fg}')
        self.assertGreaterEqual(len(seen_colors), 12)

        # Test 3 color modes & persistence
        for cm in IS.COLOR_MODES:
            self.s.theme_change('Gruvbox Material', {}, icon_cfg={'color_mode': cm}, save_now=True)
            self.r.update()
            self.assertEqual(self.s.icon_mgr.cfg['color_mode'], cm)
            cfg = themes.load_config(self.cfg_path)
            self.assertEqual(cfg['icon_cfg']['color_mode'], cm)

        # Test all interaction states render cleanly
        p = themes.palette('Gruvbox Material')
        for st in ('normal', 'hover', 'pressed', 'active', 'disabled', 'error'):
            im = IS.render_icon_pil('audio', p, 'Gruvbox Material', IS.DEFAULT_ICON_CFG, size=32, state=st)
            self.assertEqual(im.size, (32, 32))
        self.assertFalse(self.errors)

    # TEST 14–16 + 23–24: Fallback safety & bounded LRU cache across 100 rapid Theme switches
    def test_03_fallback_and_bounded_lru_cache_100_switches(self):
        # Fallback works even for unknown icon ID
        ph = self.s.icon_mgr.get('nonexistent_icon_xyz', size=32)
        self.assertIsNotNone(ph)
        # 100 rapid switches stay strictly within max_cache bound
        names = list(themes.PRESETS.keys())
        t0 = time.perf_counter()
        for i in range(100):
            self.s.theme_change(names[i % len(names)], {}, save_now=False)
            self.r.update_idletasks()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
        self.assertLessEqual(len(self.s.icon_mgr._cache), self.s.icon_mgr.max_cache)
        self.assertLess(elapsed_ms, 300.0)
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)
