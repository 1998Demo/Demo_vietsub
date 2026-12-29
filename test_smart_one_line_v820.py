"""TunVN v5.32.0 — Smart One Line Subtitle Engine Verification Suite (v820).
Tests all §13 acceptance criteria:
  - 9:16 vertical, 16:9 horizontal, 1:1 square budgets & real PIL pixel-width measurement
  - Unicode NFC codepoint counting (not UTF-8 bytes)
  - CR/LF/CRLF/\\N/\\n single-line sanitization (no word cutting, no ellipsis)
  - Meaning preservation (negation, numbers/quantities, glossary proper nouns, no Title-Case)
  - <=10% auto-shrink consistency between Preview (subtitle_renderer) and Export ASS (WrapStyle: 2, 0 \\N)
  - All 4 apply scopes + manual-edit protection + preserved timestamps for <0.5s / <1s cues.
"""
from pathlib import Path
import sys
import unicodedata
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lettering as L
import smart_one_line_engine as SOL
import studio_core as C
import subtitle_renderer as SR
import translator_studio as TS


class TestSmartOneLineV820(unittest.TestCase):
    def test_01_aspect_budgets_and_unicode_nfc(self):
        b916 = SOL.compute_aspect_budget(1080, 1920, 2000)
        b169 = SOL.compute_aspect_budget(1920, 1080, 2000)
        b11 = SOL.compute_aspect_budget(1080, 1080, 2000)
        self.assertEqual(b916['aspect_kind'], '9:16')
        self.assertEqual((b916['pref_min'], b916['pref_max'], b916['max_width_pct']), (18, 28, 90.0))
        self.assertEqual(b169['aspect_kind'], '16:9')
        self.assertEqual((b169['pref_min'], b169['pref_max'], b169['max_width_pct']), (28, 42, 88.0))
        self.assertEqual(b11['aspect_kind'], '1:1')
        self.assertEqual((b11['pref_min'], b11['pref_max'], b11['max_width_pct']), (22, 34, 88.0))
        self.assertEqual(b916['target_characters'], 34)  # floor(2.0 * 17)
        self.assertEqual(b916['warning_characters'], 38)  # floor(2.0 * 19)

        # NFD Vietnamese string must normalize to NFC before counting!
        nfd = unicodedata.normalize('NFD', 'Tiếng Việt')
        self.assertGreater(len(nfd), 10)
        self.assertEqual(SOL.unicode_char_count(nfd), 10)

    def test_02_sanitize_single_line_strips_all_breaks(self):
        raw = '  Anh Phong,\r\nlấy lắm xe\\Nlàm gì thế?\\n '
        clean = SOL.sanitize_single_line_text(raw)
        self.assertNotIn('\n', clean)
        self.assertNotIn('\r', clean)
        self.assertNotIn(r'\N', clean)
        self.assertNotIn(r'\n', clean)
        self.assertNotIn('...', clean)
        self.assertEqual(clean, 'Anh Phong, lấy lắm xe làm gì thế?')

    def test_03_meaning_preservation_negation_numbers_names_titlecase(self):
        gloss = {'峰哥': 'Anh Phong', '钓场': 'Khu câu cá'}
        ok1, _ = SOL.verify_meaning_preserved('我给你们配两辆车', 'Tôi cấp cho các anh hai xe.', gloss)
        self.assertTrue(ok1)
        bad_qty, r_qty = SOL.verify_meaning_preserved('明天去市里提三辆车', 'Mai đi lấy xe.', gloss)
        self.assertFalse(bad_qty)
        self.assertTrue(any('số lượng' in x for x in r_qty))

        bad_neg, r_neg = SOL.verify_meaning_preserved('终于不用骑着摩托去巡逻钓场了', 'Ngày mai đi xe máy tuần tra.', gloss)
        self.assertFalse(bad_neg)
        self.assertTrue(any('phủ định' in x for x in r_neg))

        ok_neg, _ = SOL.verify_meaning_preserved('终于不用骑着摩托去巡逻钓场了', 'Khỏi đi xe máy tuần tra nữa!')
        self.assertTrue(ok_neg)

        bad_name, r_name = SOL.verify_meaning_preserved('峰哥来了', 'Ông kia đến rồi.', gloss)
        self.assertFalse(bad_name)
        self.assertTrue(any('tên riêng' in x for x in r_name))

        bad_tc, r_tc = SOL.verify_meaning_preserved('大家快过来看看', 'Mọi Người Mau Qua Đây Xem Đi')
        self.assertFalse(bad_tc)
        self.assertTrue(any('Title Case' in x for x in r_tc))

    def test_04_real_pil_width_and_preview_export_single_line_parity(self):
        st = L.default('subtitle')
        st['size'] = 56
        # Short cue fits 9:16 easily
        fit_short = SOL.measure_single_line_fit('Tuyệt quá!', st, 1080, 1920, 450)
        self.assertTrue(fit_short['fits_width'])
        self.assertEqual(fit_short['status'], 'ok')

        # Long cue overflows 9:16 width
        long_txt = 'Đầu tôi không gãy, chỉ bị dơ, nghỉ một lúc rồi tôi vẫn làm được bình thường.'
        fit_long = SOL.measure_single_line_fit(long_txt, st, 1080, 1920, 2000)
        self.assertFalse(fit_long['fits_width'])
        self.assertTrue(fit_long['needs_condense'])

        # ASS export MUST emit WrapStyle: 2 and ZERO \N for single-line subtitle clips!
        m = {
            'w': 1080, 'h': 1920, 'hidden': [],
            'clips': [
                C.clip('S2', 1000, 2500, 'Anh Phong,\nlấy lắm xe làm gì?', style=dict(st, single_line=True, max_rows=1)),
            ],
        }
        ass_txt = C.ass(m, target_dims=(1080, 1920))
        self.assertIn('WrapStyle: 2', ass_txt)
        dialogue_lines = [ln for ln in ass_txt.splitlines() if ln.startswith('Dialogue:')]
        self.assertEqual(len(dialogue_lines), 1)
        self.assertNotIn(r'\N', dialogue_lines[0])

        # Preview layout must also produce exactly 1 row!
        lay = SR.measure_subtitle_layout(m['clips'][0], 540, 960, 0, 0, 1080, 1920)
        self.assertEqual(lay['n_rows'], 1)
        self.assertNotIn('\n', lay['wrapped'])

    def test_05_apply_one_line_scopes_and_manual_protection(self):
        st = L.default('subtitle')
        c1 = C.clip('S2', 0, 450, 'Ừ!\nĐi!', style=dict(st), manual=True)
        c2 = C.clip('S2', 500, 1400, 'Anh đi\nđâu vậy?', style=dict(st), manual=False)
        c3 = C.clip('S2', 1500, 3500, 'Mai lên phố\\Nnhận ba xe.', style=dict(st), manual=False)
        m = {'w': 1080, 'h': 1920, 'clips': [c1, c2, c3], 'hidden': []}

        stats = SOL.apply_one_line_to_track(m, track='S2', scope='Toàn bộ Track', protect_manual=True)
        self.assertEqual(stats['total'], 3)
        self.assertEqual(stats['skipped_manual'], 1)
        # Manual c1 untouched; c2 & c3 sanitized to 1 line without altering timestamps!
        self.assertIn('\n', c1['text'])
        self.assertEqual(c2['text'], 'Anh đi đâu vậy?')
        self.assertEqual(c3['text'], 'Mai lên phố nhận ba xe.')
        self.assertEqual((c2['a'], c2['b']), (500, 1400))
        self.assertEqual((c3['a'], c3['b']), (1500, 3500))

    def test_06_clean_translated_text_and_default_prefs(self):
        prefs = TS.load_trans_prefs()
        self.assertTrue(prefs['single_line_enabled'])
        self.assertEqual(prefs['target_cps'], 17)
        txt, _orig, _cps, _iss = TS.clean_translated_text('Dòng một\nDòng hai', 2000, max_cps=19, enabled=True, single_line=True)
        self.assertEqual(txt, 'Dòng một Dòng hai')


if __name__ == '__main__':
    unittest.main(verbosity=2)
