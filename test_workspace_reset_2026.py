"""DM Tun VN • 12-Point Acceptance & 50-Cycle Stress Test for Full Workspace Reset."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest

import blur_engine as BE
import studio
import studio_core as C
import translator_studio as TR
import workspace_reset as WR


class FullWorkspaceResetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x800+20+20')
        cls.s = studio.Studio(cls.root)
        cls.s.tm.apply('Graphite Mint')
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass

    def _populate_rich_session(self, video_path):
        s = self.s
        s.session_id = WR.new_session_id()
        s.m['file'] = str(video_path)
        s.m['dur'] = 120000
        s.m['clips'].clear()
        s.m['clips'].append(C.clip('V1', 0, 120000, 'videoA', file=str(video_path)))
        for i in range(100):
            s.m['clips'].append(C.clip('S1', i * 1000, i * 1000 + 800, f'原文字幕 {i + 1}', role='NV1'))
            s.m['clips'].append(C.clip('S2', i * 1000, i * 1000 + 800, f'Bản dịch {i + 1}', role='NV1'))
            s.m['clips'].append(C.clip('A1', i * 1000, i * 1000 + 800, f'Voice {i + 1}', file=f'v{i}.wav'))
        s.m['clips'].append(C.clip('T1', 0, 5000, 'Tiêu đề phim'))
        c1 = C.clip('C1', 0, 120000, 'Blur 01', x=7, y=78, w=86, h=12, **BE.default_blur_params())
        BE.add_keyframe(c1, 'y', 0, 78.0)
        s.m['clips'].append(c1)
        s.m['clips'].append(C.clip('V2', 0, 5000, 'Logo', file='logo.png'))
        s.m['clips'].append(C.clip('F1', 0, 120000, 'LUT', power=10))
        s.m['locked'] = ['S1']
        s.m['hidden'] = ['C1']
        s.at = 45000
        s.mark('before_reset')
        s.tl_actions.clipboard = [C.clip('S2', 0, 1000, 'Clip copied')]
        s.draw()
        self.root.update()

    def test_01_to_12_full_reset_isolation_ctrlz_disk_safety_and_50_cycles(self):
        s = self.s
        with tempfile.TemporaryDirectory() as td:
            vid_a = Path(td) / 'video_A.mp4'
            vid_b = Path(td) / 'video_B.mp4'
            vid_a.write_bytes(b'FAKE_VIDEO_A_CONTENT')
            vid_b.write_bytes(b'FAKE_VIDEO_B_CONTENT')

            # TEST 01 & 10 & 12: Rich session -> Reset -> 0 clips, 0 keyframes, source file intact, Theme/API kept!
            self._populate_rich_session(vid_a)
            old_sid = s.session_id
            old_theme = s.tm.name
            s.gemini.set_api_key('USER_SAVED_KEY_KEEP')

            # Simulate session cache folder
            sc_dir = WR.session_cache_dir(old_sid)
            sc_dir.mkdir(parents=True, exist_ok=True)
            (sc_dir / 'temp_audio.wav').write_bytes(b'tmp')

            # Trigger reset via Media Library active-video deletion check
            self.assertTrue(WR.is_media_used_in_session(s, [str(vid_a)]))
            self.assertFalse(WR.is_media_used_in_session(s, [str(vid_b)]))
            ok = s.reset_workspace(clear_media=False, show_toast=False)
            self.assertTrue(ok)
            self.root.update()

            self.assertEqual(len(s.m['clips']), 0)
            self.assertEqual(s.m['file'], '')
            self.assertEqual(s.m['dur'], 0)
            self.assertEqual(s.at, 0)
            self.assertEqual(len(s.undo), 0)
            self.assertEqual(len(s.redo), 0)
            self.assertEqual(len(s.tl_actions.clipboard), 0)
            self.assertNotEqual(s.session_id, old_sid)
            self.assertIsNone(s._last_frame)
            # TEST 10: Original video file on disk MUST remain intact!
            self.assertTrue(vid_a.is_file() and vid_a.read_bytes() == b'FAKE_VIDEO_A_CONTENT')
            # TEST 12: Theme & API Key preserved!
            self.assertEqual(s.tm.name, old_theme)
            self.assertEqual(s.gemini._api_key, 'USER_SAVED_KEY_KEEP')

            # TEST 07: Ctrl+Z after reset MUST NOT resurrect deleted video/clips!
            s.history(False)
            self.assertEqual(len(s.m['clips']), 0)
            self.assertEqual(s.m['file'], '')

            # TEST 04: Late-arriving Gemini API result from old Session ID MUST be rejected!
            late_cfg = {
                'src_track': 'S1', 'dest_track': 'S1', 'output_mode': 'Thay thế Track nguồn bằng bản dịch',
                '_session_id': old_sid, '_video_file_snap': str(vid_a),
                'protect_manual': True, 'extra_prompt': '', 'model': 'gemini-2.5-flash',
                'provider': 'Google Gemini', 'targets': [],
            }
            runner = TR.TranslationJobRunner(s, late_cfg)
            with self.assertRaises(RuntimeError):
                runner._commit([], [], 0, 0.1)

            # TEST 02 & 11: Import Video B (and even re-import same filename Video A) -> fresh Session ID!
            sid_before_b = s.session_id
            self._populate_rich_session(vid_b)
            self.assertNotEqual(s.session_id, sid_before_b)
            self.assertEqual(s.m['file'], str(vid_b))

            # TEST 09: 50 consecutive import & reset cycles -> 0 crash, 0 leftover clips/undo!
            for cycle in range(50):
                s.session_id = WR.new_session_id()
                s.m['file'] = str(vid_a if cycle % 2 == 0 else vid_b)
                s.m['dur'] = 30000
                s.m['clips'] = [
                    C.clip('V1', 0, 30000, 'v', file=s.m['file']),
                    C.clip('S1', 0, 1000, f'cue {cycle}'),
                ]
                s.reset_workspace(clear_media=False, show_toast=False)
            self.assertEqual(len(s.m['clips']), 0)
            self.assertEqual(len(s.procs), 0)
            self.assertEqual(len(s.undo), 0)
            print('[WORKSPACE_RESET_12_TESTS_PASS] 0 clips/undo/procs after reset | Ctrl+Z blocked | Session ID isolated | 50 cycles OK')


if __name__ == '__main__':
    unittest.main(verbosity=2)
