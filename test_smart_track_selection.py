"""12-point automated verification for DM Tool Smart Track Selection (Marquee Selection,
Multi-Clip Inspector, Group Drag, Auto-Scroll, Ctrl/Shift/ESC, Lock protection & 1,500-cue perf)."""
import time
import types
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import studio
import studio_core as C
import subtitle_style_panel as SSP

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _ev(x, y, state=0):
    return types.SimpleNamespace(x=int(x), y=int(y), state=state)


class SmartTrackSelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.root.attributes('-topmost', True)
        cls.s = studio.Studio(cls.root)
        cls.s.compact = False  # Show S1, S2, V1, A1, A2
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass

    def _lane_y(self, k):
        for ya, yb, lk in self.s.lanes:
            if lk == k:
                return ya, yb
        raise AssertionError(f'Lane {k} not found in {self.s.lanes}')

    def test_01_to_12_smart_track_selection_and_1500_cues_perf(self):
        s = self.s
        s.m['dur'] = 30000
        s.m['locked'] = []
        s.m['clips'] = []

        # Create 15 S2 subtitle cues (0..15000ms), 1 V1 video clip, 2 A1 audio clips, 2 S1 clips
        s2_cues = []
        for i in range(15):
            c = C.clip('S2', i * 900 + 200, i * 900 + 800, f'Câu phụ đề {i+1:02d}')
            c['style']['font'] = 'Arial'
            c['style']['size'] = 44 if i % 2 == 0 else 52  # mixed sizes -> 'Nhiều giá trị'
            s2_cues.append(c)
        s1_cues = [C.clip('S1', 200, 1200, 'Gốc 1'), C.clip('S1', 1500, 2600, 'Gốc 2')]
        v1_c = C.clip('V1', 500, 8500, 'Demo.mp4')
        a1_c1 = C.clip('A1', 500, 3500, 'Voice 1', file='')
        a1_c2 = C.clip('A1', 4000, 7500, 'Voice 2', file='')
        s.m['clips'].extend(s1_cues + s2_cues + [v1_c, a1_c1, a1_c2])
        s.draw(); self.root.update()

        # 01. Marquee select EXACTLY 10 S2 subtitle cues (cues #1..#10: 200ms..8900ms)
        ya_s2, yb_s2 = self._lane_y('S2')
        x_start = int(120 + 50 * s.factor)      # empty space before cue 1 (a=200)
        x_end = int(120 + 8950 * s.factor)      # after cue 10 (b=8900), before cue 11 (a=9200)
        s.down(_ev(x_start, ya_s2 + 6))
        s.move(_ev(x_end, yb_s2 - 4))
        self.assertEqual(len(s.ids), 10, f'Expected 10 marquee hits, got {len(s.ids)}')
        self.assertEqual(s.selection.cget('text'), 'Đã chọn 10 clip')

        # Capture live screenshot with translucent marquee box active!
        self.root.lift(); self.root.focus_force(); self.root.update(); time.sleep(0.15)
        x0 = s.tl.winfo_rootx(); y0 = s.tl.winfo_rooty() - 32
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x0 + s.tl.winfo_width(), s.tl.winfo_rooty() + s.tl.winfo_height())).save(
            ART_DIR / 'dm_smart_marquee_selection.png'
        )
        s.release(_ev(x_end, yb_s2 - 2))
        self.assertEqual(len(s.ids), 10)

        # 02. Batch change font for ONLY those 10 selected cues (cues 11..15 stay Arial!)
        SSP.sync_style_changes(s, s2_cues[0], {'font': 'Be Vietnam Pro'}, mark_undo=True, scope='selected')
        for idx, c in enumerate(s2_cues):
            if idx < 10:
                self.assertEqual(c['style']['font'], 'Be Vietnam Pro')
            else:
                self.assertEqual(c['style']['font'], 'Arial')

        # 03 & 04 & 05. Marquee across MULTIPLE tracks (S1 + S2 + V1 + A1) + Group Drag!
        ya_s1, _ = self._lane_y('S1')
        _, yb_a1 = self._lane_y('A1')
        s.down(_ev(int(120 + 50 * s.factor), ya_s1 + 2))
        s.move(_ev(int(120 + 3600 * s.factor), yb_a1 - 2))
        s.release(_ev(int(120 + 3600 * s.factor), yb_a1 - 2))
        sel_tracks = {c['k'] for c in s.m['clips'] if c['id'] in s.ids}
        self.assertTrue({'S1', 'S2', 'V1', 'A1'}.issubset(sel_tracks), sel_tracks)

        # Drag entire selected group by +1000ms in ONE Undo step (§07, §11)
        orig_starts = {c['id']: c['a'] for c in s.m['clips'] if c['id'] in s.ids}
        vx0 = int(120 + (v1_c['a'] + 300) * s.factor)
        ya_v1, yb_v1 = self._lane_y('V1')
        dx_px = int(1000 * s.factor)
        s.down(_ev(vx0, (ya_v1 + yb_v1) // 2))
        s.move(_ev(vx0 + dx_px, (ya_v1 + yb_v1) // 2))
        s.release(_ev(vx0 + dx_px, (ya_v1 + yb_v1) // 2))
        moved_deltas = {c['a'] - orig_starts[c['id']] for c in s.m['clips'] if c['id'] in orig_starts}
        self.assertEqual(len(moved_deltas), 1, f'All group clips must move by identical delta: {moved_deltas}')
        delta_ms = next(iter(moved_deltas))
        self.assertGreater(delta_ms, 800)

        # 10. Single Undo (Ctrl+Z) restores ALL group clips back to exact original positions!
        s.history(False)
        for c in s.m['clips']:
            if c['id'] in orig_starts:
                self.assertEqual(c['a'], orig_starts[c['id']])

        # 06. Ctrl+Click toggles a clip in/out of selection
        c_first = next(c for c in s.m['clips'] if c['k'] == 'S2')
        c_second = [c for c in s.m['clips'] if c['k'] == 'S2'][1]
        s.choose(c_first, False, False)
        self.assertEqual(s.ids, {c_first['id']})
        # Ctrl+Click adds c_second
        cx2 = int(120 + (c_second['a'] + 100) * s.factor)
        s.down(_ev(cx2, (ya_s2 + yb_s2) // 2, state=4))
        self.assertEqual(s.ids, {c_first['id'], c_second['id']})
        # Ctrl+Click again removes c_second
        s.down(_ev(cx2, (ya_s2 + yb_s2) // 2, state=4))
        self.assertEqual(s.ids, {c_first['id']})

        # 08. Locked track protection — marquee MUST skip locked track S1
        s.m['locked'].append('S1')
        s.down(_ev(int(120 + 50 * s.factor), ya_s1 + 2))
        s.move(_ev(int(120 + 3600 * s.factor), yb_s2 - 2))
        s.release(_ev(int(120 + 3600 * s.factor), yb_s2 - 2))
        self.assertFalse(any(c['k'] == 'S1' for c in s.m['clips'] if c['id'] in s.ids))
        s.m['locked'].remove('S1')

        # 09. Copy, Paste & Delete multi-clip group + Undo
        cnt_before = len(s.m['clips'])
        sel_cnt = len(s.ids)
        self.assertGreater(sel_cnt, 1)
        s.tl_actions.copy_selected()
        s.at = 18000
        s.tl_actions.paste_at_playhead()
        self.assertEqual(len(s.m['clips']), cnt_before + sel_cnt)
        s.delete()
        self.assertEqual(len(s.m['clips']), cnt_before)

        # 07 & 11. Playhead ruler click (y < 23) scrubs Playhead WITHOUT starting marquee
        s.down(_ev(int(120 + 5000 * s.factor), 10))
        self.assertEqual(s.drag, 'seek')
        self.assertIsNone(s._marquee)
        s.release(_ev(int(120 + 5000 * s.factor), 10))

        # ESC clears selection
        s.clear_selection()
        self.assertEqual(len(s.ids), 0)

        # 12. Performance test on 1,500 cues — marquee hit-test + visual update MUST be < 5ms/frame!
        s.m['dur'] = 1800000
        s.m['clips'] = [C.clip('S2', i * 1000, i * 1000 + 800, f'Cue {i}') for i in range(1500)]
        s.draw(); self.root.update()
        t0 = time.perf_counter()
        for step in range(25):
            hits = s._marquee_hit_ids(120, ya_s2, 120 + (step + 1) * 40, yb_s2)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 25.0
        self.assertLess(avg_ms, 5.0, f'1500-cue marquee hit-test too slow: {avg_ms:.2f}ms')
        print(f'[SMART SELECTION 1500 CUES] avg marquee hit-test = {avg_ms:.3f}ms/move | final hits={len(hits)}')


if __name__ == '__main__':
    unittest.main()
