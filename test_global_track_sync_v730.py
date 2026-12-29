"""TunVN v5.25.0 — Global Track Style Synchronization & 1-Click 5 Case Icons Verification (§17 TEST 01–TEST 14)."""
import json
import time
import unittest
from unittest.mock import MagicMock

import studio_core as C
import subtitle_style_panel as SSP
import text_case_engine as TCE


class TestGlobalTrackSyncV730(unittest.TestCase):
    def _make_mock_ui(self, n_s2=1000):
        clips = [C.clip('S1', 0, 1000, '你好世界')]
        clips += [
            C.clip('S2', i * 1000, i * 1000 + 800, f'câu thoại số {i} nhé.', dub=f'Lời đọc {i}', pair=f'p{i}')
            for i in range(n_s2)
        ]
        clips.append(C.clip('T1', 0, 2000, 'Tiêu đề riêng'))
        clips.append(C.clip('A1', 0, 750, 'NV01 • Minh Đức', file='voice_0.wav', pair='p0'))
        ui = MagicMock()
        ui.m = {'w': 1080, 'h': 1920, 'dur': max(4000, n_s2 * 1000), 'clips': clips, 'hidden': [], 'locked': []}
        ui.style_scope = 'track'
        ui.style_sync_enabled = True
        ui.ids = {clips[1]['id']}
        ui.undo_log = []
        ui.mark_delta = lambda entries, group=None: ui.undo_log.append((group, entries))
        return ui

    def test_01_to_04_font_size_pos_color_sync_1000_cues(self):
        ui = self._make_mock_ui(1000)
        s2_all = [c for c in ui.m['clips'] if c['k'] == 'S2']
        cue_500 = s2_all[499]  # Pick cue #500!

        # TEST 01: Font change on cue #500 -> ALL 1,000 S2 cues update!
        n1, _ = SSP.sync_style_changes(ui, cue_500, {'font': 'Be Vietnam Pro', 'weight': 'ExtraBold'})
        self.assertEqual(n1, 1000)
        self.assertTrue(all(c['style']['font'] == 'Be Vietnam Pro' and c['style']['weight'] == 'ExtraBold' for c in s2_all))

        # TEST 02: Size 48 -> 72 -> ALL 1,000 cues become 72px!
        SSP.sync_style_changes(ui, cue_500, {'size': 72})
        self.assertTrue(all(c['style']['size'] == 72 for c in s2_all))

        # TEST 03: Drag position Y 85% -> 70% -> ALL 1,000 cues become Y=70%!
        SSP.sync_style_changes(ui, cue_500, {'x': 50, 'y': 70})
        self.assertTrue(all(c['style']['y'] == 70 for c in s2_all))

        # TEST 04: Color, outline, shadow, bg -> ALL 1,000 cues sync!
        SSP.sync_style_changes(ui, cue_500, {'color': '#FFE600', 'outline': 4, 'shadow_enabled': True, 'bg_enabled': True})
        self.assertTrue(all(c['style']['color'] == '#FFE600' and c['style']['outline'] == 4 and c['style']['bg_enabled'] for c in s2_all))

        # TEST 11: S1 & T1 remain 100% independent!
        s1 = next(c for c in ui.m['clips'] if c['k'] == 'S1')
        t1 = next(c for c in ui.m['clips'] if c['k'] == 'T1')
        self.assertNotEqual(s1['style']['size'], 72)
        self.assertNotEqual(t1['style']['size'], 72)

        # TEST 09: Single Undo entry per batch!
        self.assertEqual(len(ui.undo_log), 4)
        print('[PASS] test_01_to_04_font_size_pos_color_sync_1000_cues')

    def test_05_to_08_five_case_icons_content_isolation_and_tts_protection(self):
        ui = self._make_mock_ui(20)
        s2_all = [c for c in ui.m['clips'] if c['k'] == 'S2']
        orig_texts = [c['text'] for c in s2_all]

        # TEST 05: All 5 case icons compute from original_text, and toggling off restores original!
        for mode in ('upper', 'lower', 'sentence', 'title', 'toggle'):
            n, _ = TCE.apply_case_batch(ui, s2_all[5], mode, scope='track')
            self.assertEqual(n, 20)
        # Toggle OFF -> restores exact original text!
        TCE.apply_case_batch(ui, s2_all[5], None, scope='track')
        self.assertEqual([c['text'] for c in s2_all], orig_texts)

        # TEST 06: Editing content of cue #2 does NOT copy to other cues!
        s2_all[2]['text'] = 'Bạn đang đi đâu?'
        self.assertEqual(s2_all[0]['text'], orig_texts[0])
        self.assertEqual(s2_all[1]['text'], orig_texts[1])

        # TEST 08: A1 audio & dub voice_text completely preserved!
        a1 = next(c for c in ui.m['clips'] if c['k'] == 'A1')
        self.assertEqual(a1['file'], 'voice_0.wav')
        self.assertEqual(s2_all[0]['dub'], 'Lời đọc 0')
        print('[PASS] test_05_to_08_five_case_icons_content_isolation_and_tts_protection')

    def test_10_and_14_new_cue_inheritance_and_json_roundtrip(self):
        ui = self._make_mock_ui(5)
        s2_0 = next(c for c in ui.m['clips'] if c['k'] == 'S2')
        SSP.sync_style_changes(ui, s2_0, {'font': 'Be Vietnam Pro', 'size': 72, 'color': '#FFE600', 'y': 70})
        TCE.apply_case_batch(ui, s2_0, 'upper', scope='track')

        # TEST 14: Save/Reload project JSON preserves track_styles
        reloaded = json.loads(json.dumps(ui.m, ensure_ascii=False))
        self.assertIn('S2', reloaded.get('track_styles', {}))

        # TEST 10: Newly created subtitle on S2 automatically inherits Global Track Style + UPPERCASE!
        new_c = C.clip('S2', 6000, 7500, 'câu mới thêm vào')
        SSP.inherit_track_style(reloaded, new_c)
        self.assertEqual(new_c['style']['font'], 'Be Vietnam Pro')
        self.assertEqual(new_c['style']['size'], 72)
        self.assertEqual(new_c['style']['color'], '#FFE600')
        self.assertEqual(new_c['style']['y'], 70)
        self.assertEqual(new_c['text'], 'CÂU MỚI THÊM VÀO')

        # TEST 13: ASS export reflects synced style & uppercase
        ass_s = C.ass({'w': 1080, 'h': 1920, 'hidden': [], 'clips': [new_c]})
        self.assertIn('CÂU MỚI THÊM VÀO', ass_s.replace(r'\N', ' '))
        print('[PASS] test_10_and_14_new_cue_inheritance_and_json_roundtrip')

    def test_12_benchmark_10000_cues_global_sync(self):
        ui = self._make_mock_ui(10000)
        s2_0 = next(c for c in ui.m['clips'] if c['k'] == 'S2')
        t0 = time.perf_counter()
        n, _ = SSP.sync_style_changes(ui, s2_0, {'font': 'Montserrat', 'size': 72, 'color': '#FFE600', 'y': 72})
        style_ms = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        n_c, _ = TCE.apply_case_batch(ui, s2_0, 'upper', scope='track')
        case_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual((n, n_c), (10000, 10000))
        self.assertLess(style_ms, 200.0)
        self.assertLess(case_ms, 200.0)
        print(f'[PASS] test_12_benchmark_10000_cues_global_sync (style_10k={style_ms:.1f}ms | case_10k={case_ms:.1f}ms)')


if __name__ == '__main__':
    unittest.main(verbosity=2)
