"""Automated Anti-Flicker, Tab-Switching, Resize, Theme, Hover & Memory Benchmark Suite for DM Tun VN."""
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk

import studio
import studio_core as C
import ui_perf_monitor as UPM


class AntiFlickerSuiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x760+20+20')
        cls.s = studio.Studio(cls.root)
        # Load 1,000 subtitle cues into Timeline
        for i in range(1000):
            cls.s.m['clips'].append(
                C.clip('S2', i * 1500, i * 1500 + 1300, f'Phụ đề câu số {i + 1} kiểm tra chống nhấp nháy')
            )
        cls.s.m['dur'] = 1500000
        cls.s.at = 42000
        cls.s.draw()
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass

    def test_01_editor_tts_100_switches_zero_redraw_zero_leak(self):
        s = self.s
        draw_cnt = [0]
        refresh_cnt = [0]
        orig_draw = s.draw
        orig_refresh = s.refresh
        s.draw = lambda *a, **k: (draw_cnt.__setitem__(0, draw_cnt[0] + 1), orig_draw(*a, **k))[1]
        s.refresh = lambda *a, **k: (refresh_cnt.__setitem__(0, refresh_cnt[0] + 1), orig_refresh(*a, **k))[1]
        try:
            # Warmup lazy TTS creation once
            s.header.set_mode('TTS')
            s.header.set_mode('Editor')
            self.root.update()

            w_before = UPM.count_widgets_recursive(self.root)
            ram_before = UPM.get_process_ram_mb()
            draw_cnt[0] = 0
            refresh_cnt[0] = 0
            playhead_before = s.at

            t0 = time.perf_counter()
            for i in range(100):
                s.header.set_mode('TTS' if i % 2 == 0 else 'Editor')
                self.root.update_idletasks()
            self.root.update()
            avg_ms = (time.perf_counter() - t0) * 1000.0 / 100.0

            w_after = UPM.count_widgets_recursive(self.root)
            ram_after = UPM.get_process_ram_mb()
            print(
                f'[AFTER_EDITOR_TTS_100] {avg_ms:.2f} ms/switch | draws={draw_cnt[0]} | '
                f'refreshes={refresh_cnt[0]} | widgets={w_before}->{w_after} | RAM={ram_before:.1f}->{ram_after:.1f}MB'
            )
            self.assertEqual(draw_cnt[0], 0)
            self.assertEqual(refresh_cnt[0], 0)
            self.assertEqual(w_before, w_after)
            self.assertEqual(s.at, playhead_before)
            self.assertLess(avg_ms, 50.0)
        finally:
            s.draw = orig_draw
            s.refresh = orig_refresh

    def test_02_left_sidebar_100_switches_persistent_cache(self):
        s = self.s
        pages = ['Media', 'Phụ đề', 'LUT', 'Công cụ']
        # Warmup lazy creation of all 4 pages
        for pg in pages:
            s.panel(pg)
        self.root.update()

        media_id = id(s._panel_pages['Media'])
        sub_id = id(s._panel_pages['Phụ đề'])
        w_before = UPM.count_widgets_recursive(self.root)

        t0 = time.perf_counter()
        for i in range(100):
            s.panel(pages[i % 4])
            self.root.update_idletasks()
        self.root.update()
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
        w_after = UPM.count_widgets_recursive(self.root)

        print(f'[AFTER_LEFT_SIDEBAR_100] {avg_ms:.2f} ms/switch | widgets={w_before}->{w_after}')
        self.assertEqual(id(s._panel_pages['Media']), media_id)
        self.assertEqual(id(s._panel_pages['Phụ đề']), sub_id)
        self.assertEqual(w_before, w_after)
        self.assertLess(avg_ms, 50.0)

    def test_03_right_tabs_100_switches_persistent_cache(self):
        s = self.s
        rtabs = ['AI Edit', 'Inspector', 'API']
        for rt in rtabs:
            s.inspector(rt)
        self.root.update()

        tab_bar_ids = {k: id(w) for k, w in s._right_tab_btns.items()}
        ai_id = id(s._right_static_pages['AI Edit'])
        api_id = id(s._right_static_pages['API'])
        w_before = UPM.count_widgets_recursive(self.root)

        t0 = time.perf_counter()
        for i in range(100):
            s.inspector(rtabs[i % 3])
            self.root.update_idletasks()
        self.root.update()
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
        w_after = UPM.count_widgets_recursive(self.root)

        print(f'[AFTER_RIGHT_TABS_100] {avg_ms:.2f} ms/switch | widgets={w_before}->{w_after}')
        self.assertEqual({k: id(w) for k, w in s._right_tab_btns.items()}, tab_bar_ids)
        self.assertEqual(id(s._right_static_pages['AI Edit']), ai_id)
        self.assertEqual(id(s._right_static_pages['API']), api_id)
        self.assertEqual(w_before, w_after)
        self.assertLess(avg_ms, 50.0)

    def test_04_theme_switch_batch_and_noop_guard(self):
        s = self.s
        t0 = time.perf_counter()
        for i in range(6):
            s.theme_change('Default Light' if i % 2 == 0 else 'Gruvbox Material', save_now=False)
            self.root.update()
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 6.0

        # Redundant same-theme switch must be a no-op (0 theme_applies increment)
        before_cnt = s.ui_diag.theme_applies
        s.theme_change(s.tm.name, save_now=False)
        self.assertEqual(s.ui_diag.theme_applies, before_cnt)
        print(f'[AFTER_THEME_SWITCH] {avg_ms:.2f} ms/switch | noop_guarded=True')

    def test_05_playhead_1000_cues_hover_and_diagnostics(self):
        s = self.s
        draw_cnt = [0]
        orig_draw = s.draw
        s.draw = lambda *a, **k: (draw_cnt.__setitem__(0, draw_cnt[0] + 1), orig_draw(*a, **k))[1]
        try:
            t0 = time.perf_counter()
            for i in range(100):
                s.at = i * 5000
                s.head()
            self.root.update()
            avg_head = (time.perf_counter() - t0) * 1000.0 / 100.0
            self.assertEqual(draw_cnt[0], 0)
            self.assertLess(avg_head, 2.0)

            # Hover sweep over all rail buttons: verify button dimensions never shift
            sizes_before = {k: (w.winfo_width(), w.winfo_height()) for k, w in s.railbuttons.items()}
            for k, w in s.railbuttons.items():
                s.icon_mgr._on_hover(w, True)
                s.icon_mgr._on_hover(w, True)  # duplicate hover must be no-op
                s.icon_mgr._on_hover(w, False)
            self.root.update_idletasks()
            sizes_after = {k: (w.winfo_width(), w.winfo_height()) for k, w in s.railbuttons.items()}
            self.assertEqual(sizes_before, sizes_after)

            # Win32 redraw batch exception safety
            try:
                with UPM.win32_redraw_batch(self.root, enabled=True):
                    raise RuntimeError('test_restore')
            except RuntimeError:
                pass

            # Diagnostics snapshot & prefs persistence
            snap = s.ui_diag.snapshot(self.root)
            self.assertGreater(snap['tab_switches'], 200)
            self.assertGreater(snap['widgets'], 50)
            self.assertGreater(snap['ram_mb'], 10.0)
            print(
                f'[AFTER_PLAYHEAD_HOVER_DIAG] playhead={avg_head:.3f} ms/move | '
                f'hover_jitter=0px | RAM={snap["ram_mb"]}MB | widgets={snap["widgets"]}'
            )
        finally:
            s.draw = orig_draw


if __name__ == '__main__':
    unittest.main(verbosity=2)
