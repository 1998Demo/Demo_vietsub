"""TunVN v5.23.0 — Modern Text Editor: 5 Compact Case Icons, Vietnamese Unicode, 10,000-Cue Single Undo & 9:16/16:9/4K Tests."""
import time
import unittest
from unittest.mock import MagicMock

import studio_core as C
import subtitle_renderer as SR
import text_case_engine as TCE


class TestModernTextCaseV710(unittest.TestCase):
    def test_01_all_five_case_modes_vietnamese_and_tag_protection(self):
        # 1. AA (UPPER)
        self.assertEqual(
            TCE.transform_text_case('Hôm nay chúng ta đi đâu?', 'upper'),
            'HÔM NAY CHÚNG TA ĐI ĐÂU?',
        )
        # 2. aa (LOWER)
        self.assertEqual(
            TCE.transform_text_case('HÔM NAY CHÚNG TA ĐI ĐÂU?', 'lower'),
            'hôm nay chúng ta đi đâu?',
        )
        # 3. Aa. (SENTENCE) — multiline, punctuation, decimals, quotes, protected terms
        src_s = 'hôm nay trời đẹp. chúng ta đi chơi nhé!\nbạn có muốn đi không? giá 3.14 và 5.000đ cùng tunvn ai.'
        out_s = TCE.transform_text_case(src_s, 'sentence')
        self.assertEqual(
            out_s,
            'Hôm nay trời đẹp. Chúng ta đi chơi nhé!\nBạn có muốn đi không? Giá 3.14 và 5.000đ cùng TunVN AI.',
        )
        # 4. Aa Aa (TITLE)
        self.assertEqual(
            TCE.transform_text_case('hôm nay chúng ta đi chơi', 'title'),
            'Hôm Nay Chúng Ta Đi Chơi',
        )
        # 5. aA (TOGGLE)
        self.assertEqual(
            TCE.transform_text_case('Xin Chào TunVN', 'toggle'),
            'xIN cHÀO tUNvn',
        )
        # Tag, URL, Email, Hex color protection
        tagged = r'{\pos(540,900)}<b>xin chào</b> https://tunvn.vn test@tunvn.vn #FFE344'
        out_u = TCE.transform_text_case(tagged, 'upper')
        self.assertIn(r'{\pos(540,900)}', out_u)
        self.assertIn('<b>', out_u)
        self.assertIn('</b>', out_u)
        self.assertIn('https://tunvn.vn', out_u)
        self.assertIn('test@tunvn.vn', out_u)
        self.assertIn('#FFE344', out_u)
        self.assertIn('XIN CHÀO', out_u)
        # Chinese + English mixed
        self.assertEqual(TCE.transform_text_case('你好 world', 'upper'), '你好 WORLD')
        print('[PASS] test_01_all_five_case_modes_vietnamese_and_tag_protection')

    def test_02_scope_isolation_locked_tracks_and_a1_tts_protection(self):
        clips = [
            {'id': 's1_0', 'k': 'S1', 'a': 0, 'b': 1000, 'text': '你好世界'},
            {'id': 's2_0', 'k': 'S2', 'a': 0, 'b': 1000, 'text': 'chào bạn', 'dub': 'Chào bạn thân mến', 'pair': 'p0'},
            {'id': 's2_1', 'k': 'S2', 'a': 1000, 'b': 2000, 'text': 'đi thôi nhé', 'dub': 'Đi thôi nhé', 'pair': 'p1'},
            {'id': 'a1_0', 'k': 'A1', 'a': 0, 'b': 950, 'text': 'NV1', 'file': 'voice0.wav', 'pair': 'p0'},
        ]
        ui = MagicMock()
        ui.m = {'clips': clips, 'locked': []}
        ui.ids = {'s2_0'}

        # Apply 'upper' to S2 track -> ONLY S2 changes; S1, A1, dub, timestamps untouched!
        n, skip = TCE.apply_case_batch(ui, clips[1], 'upper', scope='track')
        self.assertEqual((n, skip), (2, 0))
        self.assertEqual(clips[0]['text'], '你好世界')
        self.assertEqual(clips[1]['text'], 'CHÀO BẠN')
        self.assertEqual(clips[2]['text'], 'ĐI THÔI NHÉ')
        self.assertEqual(clips[1]['dub'], 'Chào bạn thân mến')
        self.assertEqual(clips[3]['file'], 'voice0.wav')
        self.assertEqual((clips[1]['a'], clips[1]['b']), (0, 1000))

        # Locked track -> 0 updated, 2 skipped
        ui.m['locked'] = ['S2']
        n2, skip2 = TCE.apply_case_batch(ui, clips[1], 'lower', scope='track')
        self.assertEqual((n2, skip2), (0, 2))
        self.assertEqual(clips[1]['text'], 'CHÀO BẠN')
        print('[PASS] test_02_scope_isolation_locked_tracks_and_a1_tts_protection')

    def test_03_scale_10000_cues_single_delta_undo_benchmark(self):
        clips = [
            {'id': f's2_{i}', 'k': 'S2', 'a': i * 1000, 'b': (i + 1) * 1000, 'text': f'hôm nay trời đẹp câu {i}.'}
            for i in range(10000)
        ]
        undo_stack = []
        ui = MagicMock()
        ui.m = {'clips': clips, 'locked': []}
        ui.ids = {'s2_0'}
        ui.mark_delta = lambda entries, group=None: undo_stack.append((group, entries))

        t0 = time.perf_counter()
        n, _sk = TCE.apply_case_batch(ui, clips[0], 'upper', scope='track')
        el_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(n, 10000)
        # MUST be stored as ONE single Undo operation (not 10,000!)
        self.assertEqual(len(undo_stack), 1)
        self.assertEqual(len(undo_stack[0][1]), 10000)
        self.assertEqual(clips[9999]['text'], 'HÔM NAY TRỜI ĐẸP CÂU 9999.')
        self.assertLess(el_ms, 800.0, f'10,000-cue batch too slow: {el_ms:.1f} ms')
        print(f'[PASS] test_03_scale_10000_cues_single_delta_undo_benchmark (10,000 cues = {el_ms:.1f} ms, 1 Undo entry)')

    def test_04_preview_and_ass_export_9_16_16_9_4k(self):
        for cw, ch, dw, dh in ((1080, 1920, 360, 640), (1920, 1080, 640, 360), (3840, 2160, 640, 360)):
            c = C.clip('S2', 0, 2000, TCE.transform_text_case('mình đi thôi nhé!', 'upper'))
            c['style'].update(font='Be Vietnam Pro', size=72, color='#FFE344', outline=4)
            img = SR.render_subtitles_rgba([c], dw, dh, cw, ch, t_ms=500)
            self.assertIsNotNone(img)
            self.assertGreater(img.getbbox()[2], 0)
            ass_txt = C.ass({'w': cw, 'h': ch, 'hidden': [], 'clips': [c]})
            self.assertIn('MÌNH ĐI THÔI NHÉ!', ass_txt.replace(r'\N', ' '))
        print('[PASS] test_04_preview_and_ass_export_9_16_16_9_4k')


if __name__ == '__main__':
    unittest.main(verbosity=2)
