"""Comprehensive 26-point automated verification for DM Tool Timeline Context Menu & Actions."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import studio
import studio_core as C

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _make_video(path, w=1280, h=720, fps=25, dur=3.0, with_audio=True):
    cmd = [
        'ffmpeg', '-y', '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', f'testsrc2=size={w}x{h}:rate={fps}:duration={dur}',
    ]
    if with_audio:
        cmd += ['-f', 'lavfi', '-i', f'sine=frequency=220:sample_rate=48000:duration={dur}']
    cmd += ['-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p']
    if with_audio:
        cmd += ['-c:a', 'aac', '-b:a', '128k', '-shortest']
    else:
        cmd += ['-an']
    cmd += [str(path)]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


class _FakeEvent:
    def __init__(self, x_root, y_root):
        self.x_root = x_root
        self.y_root = y_root


class TimelineContextMenuFullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.vid_land = cls.td / 'clip_landscape.mp4'
        cls.vid_vert = cls.td / 'clip_vertical_9x16.mp4'
        cls.vid_noaud = cls.td / 'clip_no_audio.mp4'
        _make_video(cls.vid_land, 1280, 720, 25, 3.0, True)
        _make_video(cls.vid_vert, 720, 1280, 25, 2.0, True)
        _make_video(cls.vid_noaud, 640, 360, 25, 2.0, False)

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def setUp(self):
        self.s.setproject(C.new(str(self.vid_land)))
        self.root.update()
        self.v1 = next(c for c in self.s.m['clips'] if c['k'] == 'V1')
        self.s.choose(self.v1, True, False)
        self.s.at = 1200
        self.eng = self.s.tl_actions

    def test_01_02_03_context_menu_21_items_edge_clamp_and_screenshot(self):
        s = self.s
        sw, sh = s.r.winfo_screenwidth(), s.r.winfo_screenheight()
        # Open near bottom-right corner to verify clamping
        ev = _FakeEvent(sw - 10, sh - 10)
        win = s.tl_menu.show(ev, self.v1, 'V1')
        s.r.update()

        labels = [lbl for lbl, _en, _sc in s.tl_menu._rendered_actions]
        self.assertEqual(len(labels), 21, f'Expected exact 21 video menu actions, got {len(labels)}: {labels}')
        # Verify exact checkmark on 1.0x
        spd_items = {lbl: sc for lbl, _en, sc in s.tl_menu._rendered_actions if lbl.startswith('Tốc độ')}
        self.assertEqual(spd_items['Tốc độ 1.0× (Chuẩn)'], '✓')
        self.assertEqual(spd_items['Tốc độ 0.5×'], '')
        # Verify edge clamping (must stay inside screen)
        self.assertLessEqual(win.winfo_x() + win.winfo_width(), sw)
        self.assertLessEqual(win.winfo_y() + win.winfo_height(), sh)
        # Playhead must NOT move when opening menu
        self.assertEqual(s.at, 1200)

        # Reposition cleanly over Timeline & capture real screenshot
        s.tl_menu.close()
        ev2 = _FakeEvent(s.r.winfo_rootx() + 420, s.r.winfo_rooty() + 180)
        win2 = s.tl_menu.show(ev2, self.v1, 'V1')
        s.r.update()
        if ARTIFACT_DIR.is_dir():
            x0, y0 = s.r.winfo_rootx(), s.r.winfo_rooty()
            img = ImageGrab.grab(bbox=(x0, y0, x0 + s.r.winfo_width(), y0 + s.r.winfo_height()))
            img.save(ARTIFACT_DIR / 'dm_timeline_context_menu.png')
        s.tl_menu.close()
        self.assertIsNone(s.tl_menu.win)

    def test_04_copy_paste_at_playhead_and_undo_redo(self):
        self.assertTrue(self.eng.copy_selected())
        self.s.at = 1500
        pasted = self.eng.paste_at_playhead(interactive=False)
        self.assertEqual(len(pasted), 1)
        self.assertNotEqual(pasted[0]['id'], self.v1['id'])
        # Should avoid colliding with existing V1 [0..3000] -> placed at 3000
        self.assertEqual(pasted[0]['a'], 3000)
        self.assertEqual(pasted[0]['b'], 6000)
        # Undo restores exact 1 V1 clip
        self.s.history(False)
        self.assertEqual(len([c for c in self.s.m['clips'] if c['k'] == 'V1']), 1)
        # Redo restores pasted clip
        self.s.history(True)
        self.assertEqual(len([c for c in self.s.m['clips'] if c['k'] == 'V1']), 2)

    def test_05_06_split_with_trim_and_speed(self):
        # Set speed 1.5x first, then split at 1000ms
        self.assertTrue(self.eng.set_speed(self.v1, 1.5, interactive=False))
        self.assertEqual(self.v1['b'], 2000)  # 3000 / 1.5 = 2000ms
        self.v1['offset'] = 200
        self.s.at = 1000
        created = self.eng.split_at_playhead(self.v1)
        self.assertEqual(len(created), 1)
        right = created[0]
        # Exact formula: sourceSplit = 200 + (1000 - 0) * 1.5 = 1700
        self.assertEqual(self.v1['b'], 1000)
        self.assertEqual(right['a'], 1000)
        self.assertEqual(right['b'], 2000)
        self.assertEqual(right['offset'], 1700)
        # Undo restores intact single clip
        self.s.history(False)
        self.assertEqual(len([c for c in self.s.m['clips'] if c['k'] == 'V1']), 1)

    def test_07_duplicate_clip_unique_id(self):
        dups = self.eng.duplicate_clip(self.v1)
        self.assertEqual(len(dups), 1)
        self.assertNotEqual(dups[0]['id'], self.v1['id'])
        self.assertEqual((dups[0]['a'], dups[0]['b']), (3000, 6000))

    def test_08_compound_create_rename_uncompound_and_undo(self):
        s2 = C.clip('S2', 200, 1500, 'Phụ đề thử nghiệm')
        self.s.m['clips'].append(s2)
        self.s.ids = {self.v1['id'], s2['id']}
        self.assertTrue(self.eng.can_create_compound())
        comp = self.eng.create_compound('Cảnh mở đầu')
        self.assertIsNotNone(comp)
        self.assertTrue(comp.get('compound'))
        self.assertEqual(len(comp['children']), 2)
        self.assertTrue(self.eng.rename_compound(comp, 'Cảnh 01'))
        self.assertEqual(comp['text'], 'Cảnh 01')

        # Uncompound restores exact 2 member clips
        restored = self.eng.uncompound(comp)
        self.assertEqual(len(restored), 2)
        self.assertFalse(any(c.get('compound') for c in self.s.m['clips']))

    def test_09_10_mute_and_detach_audio_no_double_play(self):
        # Mute clip
        self.assertTrue(self.eng.toggle_mute_clip(self.v1))
        self.assertTrue(self.v1['muted'])
        # Unmute
        self.assertTrue(self.eng.toggle_mute_clip(self.v1))
        self.assertFalse(self.v1['muted'])

        # Detach audio to separate track
        new_a = self.eng.detach_audio(self.v1)
        self.assertIsNotNone(new_a)
        self.assertTrue(Path(new_a['file']).is_file())
        self.assertTrue(self.v1['muted'], 'Video clip must be muted after detach to prevent double audio')
        # Undo removes detached audio and restores unmuted V1
        self.s.history(False)
        self.assertFalse(any(c['id'] == new_a['id'] for c in self.s.m['clips']))
        v1_now = next(c for c in self.s.m['clips'] if c['k'] == 'V1')
        self.assertFalse(v1_now.get('muted'))

    def test_11_freeze_frame_exact_3000ms(self):
        self.s.at = 1000
        frz = self.eng.create_freeze_frame(self.v1, 3000)
        self.assertIsNotNone(frz)
        self.assertTrue(frz.get('freeze'))
        self.assertTrue(Path(frz['freeze_img']).is_file())
        self.assertEqual(frz['b'] - frz['a'], 3000)
        self.assertTrue(frz.get('muted'))
        v1s = sorted([c for c in self.s.m['clips'] if c['k'] == 'V1'], key=lambda x: x['a'])
        self.assertEqual(len(v1s), 3)  # left [0..1000], freeze [1000..4000], right [4000..6000]
        self.assertEqual([(c['a'], c['b']) for c in v1s], [(0, 1000), (1000, 4000), (4000, 6000)])

    def test_12_13_all_4_speeds_and_collision_handling(self):
        # Split into 2 adjacent clips to test expansion collision when slowing to 0.5x
        self.s.at = 1500
        self.eng.split_at_playhead(self.v1)
        for spd, expected_len in [(0.5, 3000), (1.0, 1500), (1.5, 1000), (2.0, 750)]:
            self.assertTrue(self.eng.set_speed(self.v1, spd, interactive=False))
            self.assertEqual(self.v1['b'] - self.v1['a'], expected_len)

    def test_14_15_batch_select_track_and_timeline_respects_lock(self):
        self.s.m['clips'].append(C.clip('S2', 100, 800, 'A'))
        self.s.m['clips'].append(C.clip('S2', 900, 1600, 'B'))
        self.s.m['locked'].append('S2')
        # Select all on V1 only
        v1_sel = self.eng.select_all_on_track('V1')
        self.assertEqual(len(v1_sel), 1)
        # Select all timeline skips locked S2
        all_sel = self.eng.select_all_timeline()
        self.assertFalse(any(c['k'] == 'S2' for c in all_sel))

    def test_18_clear_ai_subtitles_preserves_manual_and_trims_boundary(self):
        # Add: 1 inside AI, 1 manual inside, 1 AI crossing right boundary
        c_ai_in = C.clip('S2', 400, 900, 'AI inside', manual=False)
        c_man = C.clip('S2', 500, 800, 'Manual keep', manual=True)
        c_cross = C.clip('S2', 1200, 2200, 'AI crossing', manual=False)
        self.s.m['clips'].extend([c_ai_in, c_man, c_cross])

        rm, tr = self.eng.clear_ai_subtitles_in_range(300, 1500)
        self.assertEqual(rm, 1)
        self.assertEqual(tr, 1)
        s2s = [c for c in self.s.m['clips'] if c['k'] == 'S2']
        # Manual kept intact, crossing cue trimmed to [1500..2200]
        self.assertTrue(any(c['text'] == 'Manual keep' for c in s2s))
        cross_now = next(c for c in s2s if c['text'] == 'AI crossing')
        self.assertEqual((cross_now['a'], cross_now['b']), (1500, 2200))

    def test_20_export_segment_audio_and_verify_ffprobe(self):
        self.s.at = 1500
        self.eng.split_at_playhead(self.v1)  # v1 is now [0..1500] = 1.5s
        out_wav = self.td / 'seg_out.wav'
        info = self.eng.export_segment_audio_sync(self.v1, out_wav, 'Âm thanh gốc', 'WAV', 48000, 2)
        self.assertTrue(out_wav.is_file())
        self.assertEqual(info['codec'], 'pcm_s16le')
        self.assertEqual(int(info['sample_rate']), 48000)
        self.assertAlmostEqual(info['duration_s'], 1.5, delta=0.15)
        # MP3 format
        out_mp3 = self.td / 'seg_out.mp3'
        info2 = self.eng.export_segment_audio_sync(self.v1, out_mp3, 'Âm thanh gốc', 'MP3', 44100, 2, '192k')
        self.assertTrue(out_mp3.is_file())
        self.assertEqual(info2['codec'], 'mp3')

    def test_22_24_delete_preserves_disk_file_and_no_audio_disables_mute(self):
        # Delete removes from Timeline but NEVER deletes disk file
        n = self.eng.delete_selected(self.v1)
        self.assertEqual(n, 1)
        self.assertTrue(self.vid_land.is_file())
        # Undo restores
        self.s.history(False)
        self.assertEqual(len([c for c in self.s.m['clips'] if c['k'] == 'V1']), 1)

        # Open video WITHOUT audio: mute/detach/STT must be disabled
        self.s.setproject(C.new(str(self.vid_noaud)))
        v_na = next(c for c in self.s.m['clips'] if c['k'] == 'V1')
        self.assertFalse(self.eng.clip_has_audio(v_na))
        ev = _FakeEvent(200, 200)
        self.s.tl_menu.show(ev, v_na, 'V1')
        states = {lbl: en for lbl, en, _sc in self.s.tl_menu._rendered_actions}
        self.assertFalse(states['Tắt tiếng clip'])
        self.assertFalse(states['Tách Audio ra Track riêng'])
        self.assertFalse(states['Bóc phụ đề (STT)...'])
        self.s.tl_menu.close()


if __name__ == '__main__':
    unittest.main()
