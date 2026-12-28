"""TunVN v5.19.0 — Live Animated Effect Cards, Unified Text Effects Engine, Word Timestamps, 9:16 & 16:9 Verification."""
import hashlib
import time
import unittest
from unittest.mock import MagicMock

import subtitle_renderer as SR
import subtitle_style_panel as SSP
import text_effects_engine as TE


class TestTextEffectsCardsV670(unittest.TestCase):
    def test_01_all_hero_thumbnails_distinct_and_real(self):
        """Every effect card must render a unique characteristic hero frame through the real engine (ZERO duplicate static cards)."""
        hashes = {}
        ids = ['none'] + [e['id'] for e in TE.PREMIUM_EFFECT_CATALOG]
        for eid in ids:
            im = TE.render_effect_thumbnail_pil(eid, w=134, h=52, bg_hex='#1C222A', text='TunVN', accent_hex='#50E3BE')
            self.assertEqual(im.size, (134, 52))
            h = hashlib.sha256(im.tobytes()).hexdigest()
            hashes[eid] = h
        # All 11 hero cards must be visually distinct!
        self.assertEqual(len(set(hashes.values())), len(ids), f'Duplicate thumbnails detected: {hashes}')
        print(f'[PASS] test_01_all_hero_thumbnails_distinct_and_real ({len(ids)}/11 unique real hero frames)')

    def test_02_hover_loop_animation_and_cache_speed(self):
        """Hover preview frames must visibly animate over 1.5s and hit LRU cache in <1ms on loop repeat."""
        for eid in ('cinematic_reveal', 'digital_typewriter', 'karaoke_sync', 'dynamic_pop',
                    'smooth_slide', 'focus_blur', 'neon_pulse', 'digital_glitch', 'light_sweep', 'mask_reveal'):
            frames = [
                hashlib.sha256(
                    TE.render_effect_preview_frame_pil(eid, local_ms=ms, clip_dur_ms=1500, w=134, h=52).tobytes()
                ).hexdigest()
                for ms in (50, 200, 450, 800, 1200)
            ]
            self.assertGreaterEqual(len(set(frames)), 2, f'Effect {eid} did not animate across 1.5s loop')

        # Repeat loop must hit LRU cache fast
        t0 = time.perf_counter()
        for _ in range(30):
            TE.render_effect_preview_frame_pil('karaoke_sync', local_ms=450, clip_dur_ms=1500, w=134, h=52)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 30.0
        self.assertLess(avg_ms, 1.0, f'LRU cache hit too slow: {avg_ms:.3f} ms')
        print(f'[PASS] test_02_hover_loop_animation_and_cache_speed (LRU avg={avg_ms:.4f} ms)')

    def test_03_vietnamese_multiline_9_16_and_16_9_plus_word_timestamps_and_ass(self):
        """Verify Vietnamese diacritics, multiline text, 9:16 & 16:9 aspect ratios, word timestamps, and ASS export tags."""
        words = [
            {'w': 'Xin', 'a': 1000, 'b': 1400},
            {'w': 'chào', 'a': 1400, 'b': 1900},
            {'w': 'Việt', 'a': 1900, 'b': 2400},
            {'w': 'Nam!', 'a': 2400, 'b': 3000},
        ]
        # Verify word-timestamp driven karaoke progress
        st_k = TE.eval_effect_state({'effect': 'karaoke_sync', 'fx_speed': 1.0}, 500, 2000, words=words)
        self.assertGreater(st_k['word_frac'], 0.20)
        self.assertLess(st_k['word_frac'], 0.50)
        self.assertEqual(st_k['active_word_idx'], 1)

        for cw, ch, dw, dh in ((1080, 1920, 360, 640), (1920, 1080, 640, 360)):
            for eid in [e['id'] for e in TE.PREMIUM_EFFECT_CATALOG] + ['none']:
                clip = {
                    'id': f'c_{eid}_{cw}', 'k': 'S2', 'a': 1000, 'b': 3000,
                    'text': 'Xin chào Việt Nam!\nThử nghiệm tiếng Việt có dấu.',
                    'words': words,
                    'style': {
                        'font': 'Be Vietnam Pro', 'weight': 'Bold', 'bold': True,
                        'size': 64, 'color': '#FFFFFF', 'accent_color': '#50E3BE',
                        'edge': '#000000', 'outline': 4, 'outline_enabled': True,
                        'alpha': 100, 'x': 50, 'y': 82, 'anchor': 5, 'v_anchor': 'bottom',
                        'box_w': 88, 'max_rows': 2, 'effect': eid, 'fx_speed': 1.0,
                        'fx_intensity': 75, 'fx_dur': 0.45, 'fx_angle': 90,
                    },
                }
                img = SR.render_subtitles_rgba([clip], dw, dh, cw, ch, t_ms=1350)
                self.assertIsNotNone(img)
                self.assertEqual(img.size, (dw, dh))
                self.assertGreater(img.getbbox()[2], 0)
                # Verify ASS export tags exist for Export parity
                ass_tags, _wmode = TE.build_ass_effect_tags(clip['style'], cw // 2, int(ch * 0.82), 2000)
                self.assertTrue(bool(ass_tags))
        print('[PASS] test_03_vietnamese_multiline_9_16_and_16_9_plus_word_timestamps_and_ass')

    def test_04_scope_sync_multiselect_and_preserve_text_timecode(self):
        """Applying effect updates current+subsequent (from_current), respects multi-select, keeps text & timecodes intact."""
        clips = [
            {'id': f's{i}', 'k': 'S2', 'a': i * 1000, 'b': (i + 1) * 1000, 'text': f'Câu {i}', 'style': {'effect': 'none'}}
            for i in range(5)
        ]
        ui = MagicMock()
        ui.m = {'clips': clips, 'locked': []}
        ui.style_scope = 'from_current'
        ui.ids = {'s2'}

        # 1. Default from_current on s2 -> updates s2, s3, s4 only!
        n, skipped = SSP.sync_style_changes(ui, clips[2], {'effect': 'smooth_slide', 'fx_angle': 90}, mark_undo=True)
        self.assertEqual((n, skipped), (3, 0))
        self.assertEqual([c['style']['effect'] for c in clips], ['none', 'none', 'smooth_slide', 'smooth_slide', 'smooth_slide'])

        # 2. Multi-selected group {s0, s1} -> updates ONLY s0, s1!
        ui.ids = {'s0', 's1'}
        n2, _ = SSP.sync_style_changes(ui, clips[0], {'effect': 'digital_glitch'}, mark_undo=True)
        self.assertEqual(n2, 2)
        self.assertEqual([c['style']['effect'] for c in clips], ['digital_glitch', 'digital_glitch', 'smooth_slide', 'smooth_slide', 'smooth_slide'])

        # 3. Verify text & timecodes completely untouched
        for i, c in enumerate(clips):
            self.assertEqual(c['text'], f'Câu {i}')
            self.assertEqual((c['a'], c['b']), (i * 1000, (i + 1) * 1000))
        print('[PASS] test_04_scope_sync_multiselect_and_preserve_text_timecode')


if __name__ == '__main__':
    unittest.main(verbosity=2)
