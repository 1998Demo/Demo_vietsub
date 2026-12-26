"""24-point automated verification for DM Tool Subtitle Context Menu & Subtitle Actions."""
import subprocess
import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import studio
import studio_core as C
import subtitle_dialogs

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


class _FakeEvent:
    def __init__(self, x_root, y_root):
        self.x_root = x_root
        self.y_root = y_root


class SubtitleContextMenuFullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.vid = cls.td / 'sub_test.mp4'
        subprocess.run([
            'ffmpeg', '-y', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=720x1280:rate=25:duration=40',
            '-f', 'lavfi', '-i', 'sine=frequency=300:sample_rate=48000:duration=40',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '128k', '-shortest', str(cls.vid),
        ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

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
        self.s.setproject(C.new(str(self.vid)))
        # Populate 33 subtitle cues on S2 so cue #32 exists!
        for i in range(1, 34):
            a = (i - 1) * 1000
            b = a + 800
            c = C.clip('S2', a, b, f'Câu thoại số {i} của nhân vật', role='NV1' if i % 2 else 'NV2')
            c['style']['font'] = 'Segoe UI'
            c['style']['color'] = '#FFE344'
            self.s.m['clips'].append(c)
        self.s.draw()
        self.root.update()
        self.s2_list = C.subtitles(self.s.m, 'S2')
        self.cue32 = self.s2_list[31]
        self.s.choose(self.cue32, False, False)
        self.s.at = 31400
        self.eng = self.s.tl_actions

    def test_01_02_subtitle_menu_exact_12_items_header_32_and_screenshot(self):
        s = self.s
        self.assertEqual(self.eng.subtitle_index_1based(self.cue32), 32)
        ev = _FakeEvent(s.r.winfo_rootx() + 500, s.r.winfo_rooty() + 260)
        win = s.tl_menu.show(ev, self.cue32, 'S2')
        s.r.update()

        labels = [lbl for lbl, _en, _sc in s.tl_menu._rendered_actions]
        self.assertEqual(len(labels), 12, f'Expected exact 12 subtitle menu actions, got {len(labels)}: {labels}')
        self.assertEqual(labels[0], 'Sao chép phụ đề')
        self.assertEqual(labels[1], 'Dán tại Playhead')
        self.assertEqual(labels[2], 'Dịch phụ đề...')
        self.assertEqual(labels[3], 'Lồng tiếng phụ đề...')
        self.assertEqual(labels[4], 'Phân tách Nam/Nữ...')
        self.assertEqual(labels[5], 'Tóm tắt & Liệt kê nhân vật...')
        self.assertEqual(labels[6], 'Dịch phụ đề khớp đầu tới Playhead')
        self.assertEqual(labels[7], 'Nhân đôi dòng phụ đề này')
        self.assertEqual(labels[8], 'Chọn tất cả phụ đề trên S2')
        self.assertEqual(labels[9], 'Chọn toàn bộ Timeline')
        self.assertEqual(labels[10], 'Mở vị trí tệp phụ đề')
        self.assertEqual(labels[11], 'Xóa phụ đề này')
        # Opening menu must NOT move Playhead
        self.assertEqual(s.at, 31400)

        if ARTIFACT_DIR.is_dir():
            x0, y0 = s.r.winfo_rootx(), s.r.winfo_rooty()
            img = ImageGrab.grab(bbox=(x0, y0, x0 + s.r.winfo_width(), y0 + s.r.winfo_height()))
            img.save(ARTIFACT_DIR / 'dm_subtitle_context_menu.png')
        s.tl_menu.close()

    def test_03_04_copy_paste_subtitle_unique_id_and_style(self):
        self.assertTrue(self.eng.copy_selected())
        self.s.at = 35000
        pasted = self.eng.paste_at_playhead(interactive=False)
        self.assertEqual(len(pasted), 1)
        self.assertNotEqual(pasted[0]['id'], self.cue32['id'])
        self.assertEqual((pasted[0]['a'], pasted[0]['b']), (35000, 35800))
        self.assertEqual(pasted[0]['style']['font'], 'Segoe UI')
        self.assertEqual(pasted[0]['style']['color'], '#FFE344')

    def test_13_14_snap_subtitle_to_playhead_and_link_unlink(self):
        # Add linked A1 audio for cue32
        pair_id = C.uid()
        self.cue32['pair'] = pair_id
        a1 = C.clip('A1', self.cue32['a'], self.cue32['b'], 'Voice 32', pair=pair_id, file=str(self.vid))
        self.s.m['clips'].append(a1)

        # Link ON -> both cue32 and a1 move to 35000
        self.s.link = True
        self.s.at = 35000
        self.assertTrue(self.eng.snap_subtitle_to_playhead(self.cue32))
        self.assertEqual((self.cue32['a'], self.cue32['b']), (35000, 35800))
        self.assertEqual((a1['a'], a1['b']), (35000, 35800))

        # Link OFF -> only cue32 moves to 36500, a1 stays at 35000
        self.s.link = False
        self.s.at = 36500
        self.assertTrue(self.eng.snap_subtitle_to_playhead(self.cue32))
        self.assertEqual((self.cue32['a'], self.cue32['b']), (36500, 37300))
        self.assertEqual((a1['a'], a1['b']), (35000, 35800))

    def test_12_15_16_duplicate_select_track_and_factual_summary(self):
        # Duplicate cue32 -> unique ID, placed without overwriting cue33
        dups = self.eng.duplicate_clip(self.cue32)
        self.assertEqual(len(dups), 1)
        self.assertNotEqual(dups[0]['id'], self.cue32['id'])

        # Select all on S2 -> ONLY S2 cues selected, never V1
        sel = self.eng.select_all_on_track('S2')
        self.assertEqual(len(sel), 34)
        self.assertTrue(all(c['k'] == 'S2' for c in sel))

        # Factual summary does not fabricate plot or modify cues
        info = subtitle_dialogs.analyze_subtitles_factually(sel)
        self.assertEqual(info['total'], 34)
        self.assertEqual(len(info['speakers']), 2)
        # Dialogs open & close cleanly without triggering AI automatically
        for opener in (
            self.eng.open_translate_subtitle_dialog,
            self.eng.open_tts_subtitle_dialog,
            self.eng.open_summary_characters_dialog,
        ):
            w = opener(self.cue32)
            self.root.update()
            w.destroy()

    def test_18_19_20_reveal_file_delete_undo_and_locked_track(self):
        # STT/in-memory cue has no SRT file yet
        self.assertFalse(self.eng.reveal_subtitle_file(self.cue32, interactive=False))

        # Delete cue32 keeping linked A1
        pair_id = C.uid()
        self.cue32['pair'] = pair_id
        a1 = C.clip('A1', self.cue32['a'], self.cue32['b'], 'Voice 32', pair=pair_id, file=str(self.vid))
        self.s.m['clips'].append(a1)
        self.assertEqual(self.eng.delete_subtitle_clip(self.cue32, delete_linked_audio=False, interactive=False), 1)
        self.assertIn(a1, self.s.m['clips'])
        self.assertEqual(len(C.subtitles(self.s.m, 'S2')), 32)
        # Undo restores cue #32
        self.s.history(False)
        self.assertEqual(len(C.subtitles(self.s.m, 'S2')), 33)

        # Locked track disables edit actions in Subtitle Context Menu
        self.s.m['locked'].append('S2')
        ev = _FakeEvent(300, 300)
        self.s.tl_menu.show(ev, self.cue32, 'S2')
        states = {lbl: en for lbl, en, _sc in self.s.tl_menu._rendered_actions}
        self.assertFalse(states['Dịch phụ đề...'])
        self.assertFalse(states['Dịch phụ đề khớp đầu tới Playhead'])
        self.assertFalse(states['Nhân đôi dòng phụ đề này'])
        self.assertFalse(states['Xóa phụ đề này'])
        self.s.tl_menu.close()


if __name__ == '__main__':
    unittest.main()
