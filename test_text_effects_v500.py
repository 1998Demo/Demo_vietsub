"""Comprehensive verification for TunVN v5.0.0 Professional Text Effects Engine."""
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest

import numpy as np
from PIL import Image

import studio_core as C
import subtitle_renderer as SR
import subtitle_style_panel as SSP
import text_effects_engine as TE


class TestTextEffectsV500(unittest.TestCase):
    def test_01_all_40_effects_render_thumbnails_and_ass(self):
        self.assertEqual(len(TE.EFFECT_CATALOG), 40)
        counts = {'Xuất hiện': 0, 'Nhấn chữ': 0, 'Biến mất': 0}
        c = C.clip('T1', 0, 3000, 'MÌNH ĐI THÔI NHÉ!')
        c['style'].update(font='Be Vietnam Pro', weight='Black', size=88, color='#FFFFFF', edge='#000000', outline=5)

        t0 = time.perf_counter()
        for item in TE.EFFECT_CATALOG:
            counts[item['group']] += 1
            eid = item['id']
            # 1. Thumbnail renders crisply
            th = TE.render_effect_thumbnail_pil(eid, w=134, h=64)
            self.assertEqual(th.size, (134, 64))
            # 2. Mid-clip frame renders non-empty Vietnamese RGBA
            c['style']['effect'] = eid
            rgba = SR.render_subtitles_rgba([c], 360, 640, 1080, 1920, t_ms=1500)
            arr = np.asarray(rgba)
            self.assertGreater(int((arr[:, :, 3] > 20).sum()), 300, f'Blank render for effect {eid}')
            # 3. ASS export tags generate cleanly
            pos, _wm = TE.build_ass_effect_tags(c['style'], 540, 1500, 3000)
            self.assertTrue(pos.startswith('\\pos(') or pos.startswith('\\move('))
        dt = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(counts, {'Xuất hiện': 12, 'Nhấn chữ': 18, 'Biến mất': 10})
        print(f'[40_EFFECTS_OK] Rendered 40 thumbnails + 40 RGBA frames + 40 ASS tags in {dt:.0f}ms')

    def test_02_8_presets_and_keyframe_interpolation(self):
        self.assertEqual(len(TE.STYLE_PRESETS), 8)
        for pr in TE.STYLE_PRESETS:
            c = C.clip('T1', 0, 2000, 'MÌNH ĐI THÔI NHÉ!')
            c['style'].update(pr['style'])
            rgba = SR.render_subtitles_rgba([c], 360, 640, 1080, 1920, t_ms=1000)
            self.assertGreater(int((np.asarray(rgba)[:, :, 3] > 20).sum()), 250)

        kfs = [{'t': 0, 'v': 50.0, 'ease': 'Linear'}, {'t': 1000, 'v': 150.0, 'ease': 'Ease Out'}]
        self.assertAlmostEqual(TE.eval_keyframes(kfs, 0, 100.0), 50.0, places=2)
        self.assertAlmostEqual(TE.eval_keyframes(kfs, 1000, 100.0), 150.0, places=2)
        mid = TE.eval_keyframes(kfs, 500, 100.0)
        self.assertGreater(mid, 100.0)  # Ease Out rises faster than Linear

    def test_03_1000_cues_batch_sync_and_500_wheel_steps_perf(self):
        clips = [C.clip('S2', i * 1500, i * 1500 + 1400, f'Câu thoại {i + 1}') for i in range(1000)]
        ui = SimpleNamespace(
            m={'clips': clips, 'locked': [], 'hidden': []},
            ids={clips[0]['id']}, style_scope='track', status=lambda _s: None,
        )
        t0 = time.perf_counter()
        n, _sk = SSP.sync_style_changes(ui, clips[0], {'effect': 'gold_pop', 'fx_intensity': 75, 'fx_speed': 1.2}, mark_undo=False)
        batch_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(n, 1000)
        self.assertLess(batch_ms, 80.0, f'1000-cue batch sync too slow: {batch_ms:.1f}ms')

        # 500 rapid parameter evaluations (simulating 500 mouse-wheel steps)
        times = []
        st = clips[0]['style']
        for i in range(500):
            ts = time.perf_counter()
            st['fx_speed'] = round(0.5 + (i % 45) * 0.1, 1)
            TE.eval_effect_state(st, 600, 1400)
            times.append((time.perf_counter() - ts) * 1000.0)
        times.sort()
        p95 = times[int(len(times) * 0.95)]
        self.assertLess(p95, 5.0)
        print(f'[PERF_OK] 1000_cue_sync={batch_ms:.2f}ms | 500_wheel_eval P95={p95:.4f}ms')

    def test_04_real_1080p_mp4_export_with_gold_pop_effect(self):
        with tempfile.TemporaryDirectory() as td:
            src_mp4 = Path(td) / 'src.mp4'
            out_mp4 = Path(td) / 'out_fx.mp4'
            out_png = Path(td) / 'frame.png'
            subprocess.run(
                ['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=#101317:s=1080x1920:d=1.2:r=25',
                 '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(src_mp4)],
                check=True,
            )
            m = {
                'file': str(src_mp4), 'dur': 1200, 'w': 1080, 'h': 1920, 'fps': 25.0, 'audio': False,
                'canvas_aspect': '9:16', 'canvas_w': 1080, 'canvas_h': 1920,
                'hidden': [], 'locked': [], 'clips': [C.clip('V1', 0, 1200, offset=0)],
            }
            c = C.clip('T1', 0, 1200, 'MÌNH ĐI\nTHÔI NHÉ!')
            c['style'].update(TE.STYLE_PRESETS[0]['style'])
            c['style']['size'] = 92
            m['clips'].append(c)

            args, g, W, H = C.video(m, td, start=0, size=None, fps=25.0, include_subtitles=True)
            subprocess.run(args + ['-filter_complex', g, '-map', '[v]', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(out_mp4)], cwd=td, check=True)
            subprocess.run(['ffmpeg', '-y', '-v', 'error', '-ss', '0.5', '-i', str(out_mp4), '-frames:v', '1', str(out_png)], check=True)
            arr = np.asarray(Image.open(out_png).convert('RGB'))
            gold_px = int(((arr[:, :, 0] > 190) & (arr[:, :, 1] > 160) & (arr[:, :, 2] < 90)).sum())
            self.assertGreater(gold_px, 3000, 'Exported 1080p MP4 must show gold_pop effect text')
            print(f'[EXPORT_FX_OK] 1080x1920 MP4 gold_pop pixels={gold_px}')


if __name__ == '__main__':
    unittest.main()
