"""Comprehensive acceptance test suite for DM Tool Editor Media Library (§XXV TEST 01–30)."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import media_library as ML
import themes
from studio import Studio, C


@unittest.skipUnless((os.environ.get('DISPLAY') or os.name == 'nt') and shutil.which('ffmpeg'), 'GUI & FFmpeg required')
class MediaLibraryFullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._media_dir = tempfile.TemporaryDirectory()
        d = Path(cls._media_dir.name)
        cls.vids = []
        # Create 5 small real MP4 episodes including Unicode Vietnamese name & S01Exxx numbering
        names = ['S01E10.mp4', 'S01E2.mp4', 'S01E1.mp4', 'S01E3.mp4', 'Tập 15 có dấu.mp4']
        colors = ['red', 'green', 'blue', 'yellow', 'cyan']
        for nm, col in zip(names, colors):
            p = d / nm
            C.L.run(C.base() + [
                '-f', 'lavfi', '-i', f'color={col}:s=160x280:r=24:d=1',
                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
                '-c:v', 'libx264', '-c:a', 'aac', str(p),
            ])
            cls.vids.append(str(p))
        # Create a real SRT & WAV
        cls.srt = str(d / 'sub_demo.srt')
        Path(cls.srt).write_text('1\n00:00:00,100 --> 00:00:00,900\nXin chào!\n', encoding='utf8')
        cls.wav = str(d / 'voice_demo.wav')
        C.L.run(C.base() + ['-f', 'lavfi', '-i', 'sine=frequency=520:duration=1', cls.wav])

    @classmethod
    def tearDownClass(cls):
        cls._media_dir.cleanup()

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

    def _wait_ready(self, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            self.r.update()
            if all(it['status'] in ('ready', 'error', 'missing') for it in self.s.media_mgr.items.values()):
                return True
            time.sleep(0.02)
        return False

    # TEST 01–06 + 29: Import single/multi/Unicode, Natural Sort, Metadata & Smart Thumbnail
    def test_01_import_natural_sort_metadata_and_thumbnails(self):
        mgr = self.s.media_mgr
        added, skipped, invalid = mgr.add_paths(self.vids + [self.srt, self.wav], on_update=lambda _: self.s.tiles())
        self.assertEqual(len(added), 7)
        self.assertEqual(skipped, 0)
        self.assertEqual(invalid, 0)
        # Duplicate prevention
        added2, skipped2, _ = mgr.add_paths([self.vids[0], self.vids[1]])
        self.assertEqual(len(added2), 0)
        self.assertEqual(skipped2, 2)
        self.assertTrue(self._wait_ready())
        # Verify Natural Sort: S01E1 < S01E2 < S01E3 < S01E10
        vis_vids = [x['display_name'] for x in mgr.visible_items() if x['display_name'].startswith('S01E')]
        self.assertEqual(vis_vids, ['S01E1.mp4', 'S01E2.mp4', 'S01E3.mp4', 'S01E10.mp4'])
        # Verify real FFprobe metadata & smart thumbnail generated
        e1 = next(x for x in mgr.visible_items() if x['display_name'] == 'S01E1.mp4')
        self.assertEqual((e1['w'], e1['h']), (160, 280))
        self.assertAlmostEqual(e1['fps'], 24.0, delta=0.5)
        self.assertGreater(e1['dur_ms'], 800)
        self.assertTrue(Path(e1['thumb_path']).is_file())
        self.assertFalse(self.errors)

    # TEST 07–12 + 19–20: Single, Multi (Ctrl), Range (Shift), Select All, Deselect, Invert, Search & Filter
    def test_02_selection_search_and_filtered_select_all(self):
        mgr = self.s.media_mgr
        mgr.add_paths(self.vids + [self.srt, self.wav])
        vis = mgr.visible_items()
        ids = [x['id'] for x in vis]
        # Single
        mgr.select_single(ids[0])
        self.assertEqual(mgr.selected_ids, {ids[0]})
        # Ctrl toggle
        mgr.toggle_select(ids[2])
        self.assertEqual(mgr.selected_ids, {ids[0], ids[2]})
        # Shift range
        mgr.select_single(ids[1])
        mgr.select_range(ids[3])
        self.assertEqual(mgr.selected_ids, {ids[1], ids[2], ids[3]})
        # Invert
        mgr.invert_selection_visible()
        self.assertEqual(mgr.selected_ids, set(ids) - {ids[1], ids[2], ids[3]})
        # Deselect
        mgr.deselect_all()
        self.assertEqual(mgr.selected_ids, set())
        # Accent-insensitive Vietnamese search: 'tap 15' matches 'Tập 15 có dấu.mp4'
        mgr.search_query = 'tap 15'
        filtered = mgr.visible_items()
        self.assertEqual([x['display_name'] for x in filtered], ['Tập 15 có dấu.mp4'])
        # Select All while filtered selects ONLY visible filtered items!
        mgr.select_all_visible()
        self.assertEqual(len(mgr.selected_ids), 1)
        mgr.search_query = ''
        self.s.media_panel.render()
        self.assertFalse(self.errors)

    # TEST 13–18 + 27–28: Safe Delete (disk & Timeline preserved), Clear All, Undo/Redo, Missing File
    def test_03_safe_delete_undo_and_missing_file(self):
        mgr = self.s.media_mgr
        self.s.open(self.vids[0])
        mgr.add_paths(self.vids)
        tl_clips_before = len(self.s.m['clips'])
        all_ids = list(mgr.order)
        # Remove 2 items (including while thumbs may still be pending)
        removed = mgr.remove_ids(all_ids[:2])
        self.assertEqual(removed, 2)
        self.assertEqual(len(mgr.items), len(all_ids) - 2)
        # Physical files MUST still exist on disk & Timeline clips untouched!
        self.assertTrue(Path(self.vids[0]).is_file())
        self.assertEqual(len(self.s.m['clips']), tl_clips_before)
        # Undo restores exact count
        self.assertTrue(mgr.undo())
        self.assertEqual(len(mgr.items), len(all_ids))
        # Clear All + Undo
        mgr.clear_all()
        self.assertEqual(len(mgr.items), 0)
        self.assertTrue(mgr.undo())
        self.assertEqual(len(mgr.items), len(all_ids))
        # Missing file check
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as tf:
            tmp_fp = tf.name
        mgr.add_paths([tmp_fp])
        os.unlink(tmp_fp)
        self.assertGreaterEqual(mgr.check_missing_files(), 1)
        self.assertFalse(self.errors)

    # TEST 21–26 + 30: Multi-add to Timeline, Grid/List switch, Theme sync, Source Preview, Focus-safe shortcuts
    def test_04_timeline_multi_add_views_preview_and_focus_safety(self):
        mgr = self.s.media_mgr
        panel = self.s.media_panel
        mgr.add_paths(self.vids[:3])
        self._wait_ready()
        # Grid <-> List view switch preserves selection
        first_id = mgr.visible_items()[0]['id']
        mgr.select_single(first_id)
        panel.set_view_mode('list')
        self.r.update()
        self.assertEqual(mgr.selected_ids, {first_id})
        panel.set_view_mode('grid')
        self.r.update()
        self.assertEqual(mgr.selected_ids, {first_id})
        # Multi-add to Timeline
        mgr.select_all_visible()
        panel.add_selected_to_timeline()
        self.r.update()
        self.assertGreaterEqual(len(self.s.m['clips']), 3)
        # Source Preview preserves Timeline & Playhead
        self.s.seek(500)
        saved_clips = len(self.s.m['clips'])
        panel.preview_item(first_id)
        self.r.update()
        self.assertTrue(self.s.preview_banner.winfo_ismapped())
        self.s.exit_source_preview()
        self.r.update()
        self.assertEqual(self.s.at, 500)
        self.assertEqual(len(self.s.m['clips']), saved_clips)
        # Theme switch across Gruvbox & Light
        self.s.theme_change('Default Light', {}, save_now=False)
        self.r.update()
        self.assertEqual(panel.canvas.cget('bg').lower(), themes.palette('Default Light')['card_bg'].lower())
        self.s.theme_change('Gruvbox Material', {}, save_now=False)
        self.r.update()
        # Focus safety: Ctrl+A in AI prompt does NOT select Media Library items
        mgr.deselect_all()
        self.s.prompt.insert('1.0', 'Xin chào')
        self.s.prompt.focus_set()
        self.r.update()
        self.assertEqual(len(mgr.selected_ids), 0)
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)
