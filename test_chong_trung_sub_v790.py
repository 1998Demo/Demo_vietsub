"""TunVN • Anti-Duplicate Subtitle Layer Parity & Anti-Calque Test Suite (v7.90)."""
from copy import deepcopy
import unittest

import studio_core as C
import translation_repair_engine as TRE


class TestChongTrungSubV790(unittest.TestCase):
    def setUp(self):
        self.original = C.clip('S1', 0, 1000, 'Còn Lại Đa Là Thương Mã', pair='1')
        self.translation = C.clip('S2', 0, 1000, 'Còn lại đa là\nthương mã.', pair='1')
        self.m = dict(clips=[self.original, self.translation], hidden=[], w=640, h=360)

    def test_01_duplicate_s1_suppressed_in_ass_without_deleting_data(self):
        before = deepcopy(self.m)
        sup = C.duplicate_sources(self.m)
        self.assertEqual(sup, {self.original['id']})
        self.assertEqual(C.ass(self.m).count('Dialogue:'), 1)
        self.assertEqual(self.m, before)
        # Hiding S2 restores S1 cleanly
        self.m['hidden'] = ['S2']
        self.assertIn('Còn Lại', C.ass(self.m))

    def test_02_different_times_and_t1_title_preserved_and_show_translation(self):
        self.original['b'] = 900
        self.m['clips'].append(C.clip('T1', 0, 1000, 'Tiêu đề'))
        self.assertEqual(C.ass(self.m).count('Dialogue:'), 3)
        self.m['hidden'] = ['A2', 'S2']
        self.assertTrue(C.show_translation(self.m))
        self.assertEqual(self.m['hidden'], ['A2', 'S1'])
        self.assertEqual(C.ass(self.m).count('Dialogue:'), 2)

    def test_03_empty_s2_does_not_hide_s1(self):
        self.translation['text'] = ''
        self.assertFalse(C.show_translation(self.m))
        self.assertEqual(self.m['hidden'], [])

    def test_04_bilingual_kept_and_horse_calque_flagged(self):
        self.original['text'] = '剩下的多是伤马'
        self.assertEqual(C.ass(self.m).count('Dialogue:'), 2)
        v = TRE.TranslationQualityValidator()
        iss = v.validate_single(self.original, self.translation, index_no=1)
        self.assertIsNotNone(iss)
        self.assertIn('TRANS_010', iss.codes)
        self.translation.update(text='Số còn lại phần lớn là ngựa bị thương.', b=3000)
        self.assertIsNone(v.validate_single(self.original, self.translation, index_no=1))


if __name__ == '__main__':
    unittest.main()
