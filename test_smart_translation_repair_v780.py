"""TunVN • Smart Translation Repair & Inline Notification 18-Point Acceptance Suite (v7.80).
Covers TEST 01 through TEST 18 from the specification."""
from copy import deepcopy
import queue
import time
import tkinter as tk
import unittest

import studio_core as C
import themes
import translation_repair_engine as TRE


class _MockUI:
    """Lightweight real-Tk Studio harness for deterministic, fast verification of all 18 tests."""

    def __init__(self, root: tk.Tk):
        self.r = root
        self.tm = themes.ThemeManager(root)
        self.q = queue.Queue()
        self.m = {'file': 'video_A.mp4', 'dur': 120000, 'clips': [], 'hidden': [], 'locked': []}
        self.undo_stack = []
        self.redo_stack = []
        self.playing = False
        self.at = 12345
        self.stop_calls = 0
        self.ai_recovery_dialog_opened = False
        self.inline_toast = TRE.InlineToastNotification(self)
        self.trans_repair = TRE.SmartTranslationRepairController(self)

    def pump(self, max_wait_s=2.0):
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            while not self.q.empty():
                fn = self.q.get_nowait()
                fn()
            self.r.update()
            if not self.trans_repair.is_running and self.q.empty():
                break
            time.sleep(0.01)

    def mark(self):
        self.undo_stack.append(deepcopy(self.m['clips']))
        self.redo_stack.clear()

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append(deepcopy(self.m['clips']))
        self.m['clips'] = self.undo_stack.pop()

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append(deepcopy(self.m['clips']))
        self.m['clips'] = self.redo_stack.pop()

    def commit_ai_batch(self, tracks_changed=None, preserve_playhead=True, keep_player_running=True):
        if not keep_player_running:
            self.stop_calls += 1

    def draw(self):
        pass

    def open_ai_recovery(self, *_a, **_kw):
        self.ai_recovery_dialog_opened = True


def _make_pair(idx, a, b, s1_txt, s2_txt, manual=False, role='SPEAKER_01'):
    pid = f'pair_{idx:05d}'
    c1 = C.clip('S1', a, b, s1_txt, pair=pid, role=role, speaker_id=role)
    c2 = C.clip('S2', a, b, s2_txt, pair=pid, role=role, speaker_id=role, manual=manual) if s2_txt is not None else None
    return c1, c2


class TestSmartTranslationRepair18Points(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('640x420+20+20')
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except Exception:
            pass

    def _new_ui(self):
        return _MockUI(self.root)

    def test_01_50_clean_cues_no_ai_result_dialog(self):
        ui = self._new_ui()
        for i in range(50):
            c1, c2 = _make_pair(i, i * 2000, i * 2000 + 1800, '你好啊', 'Chào bạn.')
            ui.m['clips'].extend([c1, c2])
        ui.trans_repair.on_translation_completed({'written': 50, 'requested': 50})
        ui.pump(0.5)
        self.assertFalse(ui.ai_recovery_dialog_opened, 'Must NEVER auto-open AI result dialog!')
        self.assertEqual(len(ui.trans_repair.issues), 0)
        self.assertIsNotNone(ui.inline_toast._frame)

    def test_02_to_05_badge_5_errors_partial_3_of_5_and_all_5_fixed(self):
        ui = self._new_ui()
        btn = TRE.SmartRepairButton(self.root, ui, ui.trans_repair)
        for i in range(50):
            bad = (i < 5)
            s2 = '' if bad else 'Chào bạn.'
            c1, c2 = _make_pair(i, i * 2000, i * 2000 + 1800, '你好吗', s2)
            ui.m['clips'].extend([c1, c2])

        # TEST 02: Detect exactly 5 errors -> badge shows 5
        found = ui.trans_repair.scan_project(notify_toast=False)
        self.assertEqual(len(found), 5)
        self.assertEqual(btn._snap['error_count'], 5)

        # TEST 03 & 04: Click repair -> ONLY 5 errored cues sent; fix 3/5 -> badge updates to 2
        called_ids = []
        def _fix_3(payload):
            cid = payload['target']['id']
            called_ids.append(cid)
            if len(called_ids) <= 3:
                return {'id': cid, 'translated_text': 'Bạn khỏe không?', 'needs_review': False}
            return None  # 2 fail on pass 1

        ui.trans_repair._custom_repair_fn = _fix_3
        self.assertTrue(ui.trans_repair.repair_errors(max_rounds=1))
        ui.pump(2.0)
        self.assertEqual(len(called_ids), 5, 'Must repair ONLY the 5 errored cues, NOT all 50!')
        self.assertEqual(len(ui.trans_repair.issues), 2)
        self.assertEqual(btn._snap['error_count'], 2)
        self.assertEqual(btn._snap['state'], 'remaining_errors')

        # TEST 05: Repair remaining 2 -> 0 errors -> green check success state, NO popup!
        ui.trans_repair._custom_repair_fn = lambda p: {'id': p['target']['id'], 'translated_text': 'Bạn khỏe không?', 'needs_review': False}
        self.assertTrue(ui.trans_repair.repair_errors(max_rounds=1))
        ui.pump(2.0)
        self.assertEqual(len(ui.trans_repair.issues), 0)
        self.assertEqual(btn._snap['state'], 'success')
        self.assertFalse(ui.ai_recovery_dialog_opened)
        btn.destroy()

    def test_06_07_08_repair_selected_single_multi_and_manual_protection(self):
        ui = self._new_ui()
        c1a, c2a = _make_pair(1, 0, 1500, '赶紧走', 'Hãy đi chậm thôi')
        c1b, c2b = _make_pair(2, 2000, 3500, '你疯了吗', 'Bạn bình tĩnh à')
        c1c, c2c = _make_pair(3, 4000, 5500, '我没有骗你', 'Bản dịch tự sửa tay', manual=True)
        ui.m['clips'].extend([c1a, c2a, c1b, c2b, c1c, c2c])

        called = []
        def _rep(p):
            called.append(p['target']['source_text'])
            mp = {'赶紧走': 'Đi mau!', '你疯了吗': 'Anh điên à?', '我没有骗你': 'Tôi không lừa anh.'}
            return {'id': p['target']['id'], 'translated_text': mp[p['target']['source_text']], 'needs_review': False}

        ui.trans_repair._custom_repair_fn = _rep
        # TEST 06: Single cue
        ui.trans_repair.repair_selected([c2a])
        ui.pump(1.5)
        self.assertEqual(c2a['text'], 'Đi mau!')
        self.assertEqual(called, ['赶紧走'])

        # TEST 07 & 08: Multi-select including manual cue -> manual cue PROTECTED!
        called.clear()
        ui.trans_repair.repair_selected([c2b, c2c], allow_overwrite_manual=False)
        ui.pump(1.5)
        self.assertEqual(c2b['text'], 'Anh điên à?')
        self.assertEqual(c2c['text'], 'Bản dịch tự sửa tay', 'Manual edit MUST be protected!')
        self.assertEqual(called, ['你疯了吗'])

    def test_09_10_overlong_and_exact_gutou_meiduan_case(self):
        ui = self._new_ui()
        bad_tr = 'Đầu tôi không gãy, chỉ bị dơ, nghỉ một lúc rồi tôi vẫn làm được, nếu gãy chân thì tôi phải chịu.'
        c1, c2 = _make_pair(10, 10000, 11200, '骨头没断', bad_tr)
        ui.m['clips'].extend([c1, c2])
        issues = ui.trans_repair.scan_project(notify_toast=False)
        self.assertEqual(len(issues), 1)
        self.assertTrue(any(code in issues[0].codes for code in ('TRANS_004', 'TRANS_005', 'TRANS_009')))

        ui.trans_repair._custom_repair_fn = lambda p: {'id': p['target']['id'], 'translated_text': 'Xương không gãy.', 'needs_review': False}
        ui.trans_repair.repair_errors(max_rounds=1)
        ui.pump(1.5)
        self.assertEqual(c2['text'], 'Xương không gãy.')
        self.assertEqual(len(ui.trans_repair.issues), 0)

    def test_11_12_13_playing_tts_bgm_preserved_and_ollama_disconnect_safe(self):
        ui = self._new_ui()
        ui.playing = True
        c1, c2 = _make_pair(1, 0, 1500, '骨头没断', '')
        a1 = C.clip('A1', 0, 1500, 'voice.wav', pair=c1['pair'], file='voice.wav')
        a3 = C.clip('A3', 0, 10000, 'bgm.wav', file='bgm.wav')
        ui.m['clips'].extend([c1, c2, a1, a3])
        ui.trans_repair.scan_project(notify_toast=False)

        # TEST 11 & 12: Repair while playing + after dubbing -> Player NOT stopped, A1/A3 NOT deleted, A1 marked stale!
        ui.trans_repair._custom_repair_fn = lambda p: {'id': p['target']['id'], 'translated_text': 'Xương không gãy.', 'needs_review': False}
        ui.trans_repair.repair_errors(max_rounds=1)
        ui.pump(1.5)
        self.assertEqual(ui.stop_calls, 0, 'Must NEVER stop active Player!')
        self.assertEqual(ui.at, 12345, 'Must NEVER reset Playhead!')
        self.assertIn(a1, ui.m['clips'], 'Must NOT delete TTS voice clip!')
        self.assertIn(a3, ui.m['clips'], 'Must NOT delete BGM clip!')
        self.assertTrue(a1.get('tts_stale'), 'Paired A1 should be marked stale when S2 text changed')

        # TEST 13: Ollama disconnect mid-repair preserves existing translation safely
        c2['text'] = 'Bản cũ cần giữ'
        c2['a'] = 0; c2['b'] = 400  # triggers CPS warning
        ui.trans_repair.scan_project(notify_toast=False)
        def _boom(_p):
            raise ConnectionRefusedError('Ollama offline')
        ui.trans_repair._custom_repair_fn = _boom
        ui.trans_repair.repair_errors(max_rounds=1)
        ui.pump(1.5)
        self.assertEqual(c2['text'], 'Bản cũ cần giữ', 'Disconnect must preserve existing data!')
        self.assertEqual(ui.trans_repair.snapshot()['state'], 'model_error')

    def test_14_15_16_20x_click_dedup_stale_video_guard_and_undo_redo(self):
        ui = self._new_ui()
        c1, c2 = _make_pair(1, 0, 1500, '骨头没断', '')
        ui.m['clips'].extend([c1, c2])
        ui.trans_repair.scan_project(notify_toast=False)

        calls = [0]
        def _slow(p):
            calls[0] += 1
            time.sleep(0.15)
            return {'id': p['target']['id'], 'translated_text': 'Xương không gãy.', 'needs_review': False}

        ui.trans_repair._custom_repair_fn = _slow
        # TEST 14: Click 20 times rapidly -> ONLY 1 job starts!
        started = sum(1 for _ in range(20) if ui.trans_repair.repair_errors(max_rounds=1))
        self.assertEqual(started, 1)
        ui.pump(2.0)
        self.assertEqual(calls[0], 1)
        self.assertEqual(c2['text'], 'Xương không gãy.')

        # TEST 16: Single atomic Undo/Redo preserves Playhead!
        ui.undo()
        c2_after_undo = next(x for x in ui.m['clips'] if x['k'] == 'S2')
        self.assertEqual(c2_after_undo['text'], '')
        ui.redo()
        c2_after_redo = next(x for x in ui.m['clips'] if x['k'] == 'S2')
        self.assertEqual(c2_after_redo['text'], 'Xương không gãy.')
        self.assertEqual(ui.at, 12345)

        # TEST 15: Switch video mid-flight -> stale worker MUST NOT overwrite new video!
        c2_after_redo['text'] = ''
        ui.trans_repair.scan_project(notify_toast=False)
        ui.trans_repair.repair_errors(max_rounds=1)
        ui.m['file'] = 'video_B.mp4'
        ui.m['clips'] = [C.clip('S2', 0, 1500, 'Phụ đề video B')]
        ui.pump(2.0)
        self.assertEqual(ui.m['clips'][0]['text'], 'Phụ đề video B')

    def test_17_18_scale_1000_and_10000_cues_and_theme_sync(self):
        v = TRE.TranslationQualityValidator()
        # 1,000 cues
        m1k = {'clips': []}
        for i in range(1000):
            c1, c2 = _make_pair(i, i * 1500, i * 1500 + 1300, '你好', 'Chào bạn.')
            m1k['clips'].extend([c1, c2])
        t0 = time.perf_counter()
        res1k = v.validate_project(m1k)
        ms1k = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(len(res1k), 0)
        self.assertLess(ms1k, 250.0, f'1,000-cue validation too slow: {ms1k:.1f}ms')

        # 10,000 cues
        m10k = {'clips': []}
        for i in range(10000):
            c1, c2 = _make_pair(i, i * 1500, i * 1500 + 1300, '你好', 'Chào bạn.')
            m10k['clips'].extend([c1, c2])
        t1 = time.perf_counter()
        res10k = v.validate_project(m10k)
        ms10k = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(len(res10k), 0)
        self.assertLess(ms10k, 1800.0, f'10,000-cue validation too slow: {ms10k:.1f}ms')

        # TEST 18: Theme switch on SmartRepairButton
        ui = self._new_ui()
        btn = TRE.SmartRepairButton(self.root, ui, ui.trans_repair)
        avail = getattr(themes, 'PRESETS', getattr(themes, 'PALETTES', {}))
        for tname in ('Graphite Mint', 'Default Light', 'Midnight Navy'):
            if tname in avail and hasattr(ui.tm, 'set_theme'):
                ui.tm.set_theme(tname)
                self.root.update()
        btn.destroy()
        print(f'\n[SCALE BENCH] 1,000 cues={ms1k:.1f}ms | 10,000 cues={ms10k:.1f}ms')


if __name__ == '__main__':
    unittest.main()
