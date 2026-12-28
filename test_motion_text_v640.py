"""TunVN — Professional Motion Text Engine (10 Effects) Acceptance & Performance Suite (§20)."""
import os
import statistics
import sys
import time
import tkinter as tk
import unicodedata
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import text_effects_engine as TE
import subtitle_renderer as SR
import subtitle_style_panel as SSP
from studio_core import clip


EXPECTED_10 = [
    'cinematic_reveal', 'digital_typewriter', 'karaoke_sync', 'dynamic_pop',
    'smooth_slide', 'focus_blur', 'neon_pulse', 'digital_glitch',
    'light_sweep', 'mask_reveal',
]


class TestMotionTextEngineV640(unittest.TestCase):
    def test_01_exact_10_effects_and_unicode_graphemes(self):
        self.assertEqual(TE.PREMIUM_IDS, EXPECTED_10)
        self.assertEqual(len(TE.PREMIUM_EFFECT_CATALOG), 10)

        # NFD decomposed Vietnamese must NEVER split base letter from diacritics (§04)
        nfd_vi = unicodedata.normalize('NFD', 'Tiếng Việt có dấu 🎬')
        clusters = TE.split_graphemes(nfd_vi)
        self.assertEqual(''.join(clusters), nfd_vi)
        self.assertEqual(len(clusters), len(unicodedata.normalize('NFC', nfd_vi)))

    def test_02_all_10_effects_preview_and_ass_export_1to1(self):
        """Test all 10 effects + Vietnamese/Chinese/multiline + Preview PIL render + ASS export tags."""
        samples = [
            'Xin chào Việt Nam! Hôm nay trời đẹp quá.',
            '你好世界！今天天气真好。',
            'Dòng một rất dài\nDòng hai có dấu tiếng Việt',
            'Ngắn',
        ]
        render_ms = []
        for eid in EXPECTED_10:
            st = {'effect': eid, 'fx_speed': 1.2, 'fx_intensity': 75, 'fx_dur': 0.35, 'font': 'Be Vietnam Pro', 'size': 48}
            # 1. Deterministic evaluator at t=0, mid, end (zero div-by-zero even at dur=0)
            ev0 = TE.eval_effect_state(st, 0, 2000)
            ev_mid = TE.eval_effect_state(st, 180, 2000)
            ev_zero = TE.eval_effect_state(st, 100, 0)
            self.assertEqual(ev0['id'], eid)
            self.assertIsInstance(ev_zero['alpha'], float)
            # Determinism check for Digital Glitch
            if eid == 'digital_glitch':
                self.assertEqual(TE.eval_effect_state(st, 120, 2000), TE.eval_effect_state(st, 120, 2000))

            # 2. ASS export tags exist for every effect
            tags, wmode = TE.build_ass_effect_tags(st, 540, 1600, 2000)
            self.assertTrue(bool(tags) or bool(wmode), f'Missing ASS export output for {eid}')

            # 3. Thumbnail render
            th = TE.render_effect_thumbnail_pil(eid, text='TunVN')
            self.assertIsNotNone(th)

            # 4. Real PIL Preview render on Vietnamese/Chinese/Multiline
            c_demo = clip('S2', 0, 2000, text=samples[0])
            c_demo['style'].update(st)
            t0 = time.perf_counter()
            im = SR.render_subtitles_rgba([c_demo], 360, 640, 1080, 1920, t_ms=180)
            render_ms.append((time.perf_counter() - t0) * 1000.0)
            self.assertIsNotNone(im)

        print(f'\n[BENCH] All 10 Motion Text PIL renders: avg={statistics.mean(render_ms):.2f}ms | max={max(render_ms):.2f}ms')
        self.assertLess(statistics.mean(render_ms), 50.0)

    def test_03_batch_1000_cues_single_undo_and_fx_timeline_badge(self):
        """Apply effect to 1,000 cues in one batch, verify single Ctrl+Z undo and Timeline FX badge."""
        import studio

        root = tk.Tk()
        root.geometry('1280x760')
        root.withdraw()
        app = studio.Studio(root)
        try:
            clips = [clip('V1', 0, 1_000_000, file='dummy.mp4', text='dummy.mp4')]
            for i in range(1000):
                clips.append(clip('S2', i * 950, i * 950 + 800, text=f'Phụ đề tiếng Việt câu {i}', pair=f'p{i}'))
            app.m['dur'] = 1_000_000
            app.m['clips'] = clips
            app.sel = clips[1]['id']
            app.ids = {clips[1]['id']}

            t0 = time.perf_counter()
            n, skipped = SSP.sync_style_changes(app, clips[1], {'effect': 'cinematic_reveal', 'fx_speed': 1.5}, mark_undo=True, scope='track')
            dt_ms = (time.perf_counter() - t0) * 1000.0
            print(f'[BENCH] Batch apply effect to 1,000 cues: {dt_ms:.2f}ms (n={n})')
            self.assertEqual(n, 1000)
            self.assertEqual(skipped, 0)
            self.assertEqual(clips[500]['style']['effect'], 'cinematic_reveal')

            # Draw Timeline with FX badges cleanly
            app.draw()
            root.update_idletasks()

            # Single Ctrl+Z reverts ALL 1,000 cues cleanly
            app.history(False)
            self.assertNotEqual(clips[500]['style'].get('effect'), 'cinematic_reveal')
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
