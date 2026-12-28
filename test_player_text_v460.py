"""Comprehensive verification for TunVN v4.6.0 Player Direct Text & Subtitle Editor.
Tests 9:16 & 16:9 true 1:1 scaling, Preview Full/1/2/1/4 invariance, Vietnamese diacritics,
tight BBox, real TTF switching, scope sync, and real FFmpeg MP4 Export vs Preview parity."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw

import lettering as L
import studio_core as C
import subtitle_renderer as SR
import subtitle_style_panel as SSP


class TestPlayerTextV460(unittest.TestCase):
    def test_true_source_canvas_scaling_no_double_scale(self):
        c = C.clip('T1', 0, 4000, 'Chỉ 5.000 tệ đấy!')
        c['style'].update(font='Be Vietnam Pro', weight='Black', size=96, color='#FFFF00', edge='#000000', outline=4, x=50, y=82)

        # 9:16 (1080x1920) on 360x640 Preview display -> exact 1/3 scale -> 32.0px
        lay_916 = SR.measure_subtitle_layout(c, 360, 640, 0, 0, 1080, 1920)
        self.assertAlmostEqual(lay_916['disp_font_px'], 32.0, places=2)
        self.assertEqual(c['style']['size'], 96)

        # 16:9 (1920x1080) on 960x540 Preview display -> exact 1/2 scale -> 48.0px
        lay_169 = SR.measure_subtitle_layout(c, 960, 540, 0, 0, 1920, 1080)
        self.assertAlmostEqual(lay_169['disp_font_px'], 48.0, places=2)

        # Zoom 200% (720x1280 display for 1080x1920) -> 64.0px visual, source size stays 96
        lay_zoom = SR.measure_subtitle_layout(c, 720, 1280, 0, 0, 1080, 1920)
        self.assertAlmostEqual(lay_zoom['disp_font_px'], 64.0, places=2)
        self.assertEqual(c['style']['size'], 96)

    def test_vietnamese_diacritics_tight_bbox_and_real_fonts(self):
        for fam, wt, expected_stem in [
            ('Be Vietnam Pro', 'Black', 'BeVietnamPro-Black'),
            ('Montserrat', 'Black', 'Montserrat-Black'),
            ('Oswald', 'Bold', 'Oswald-Bold'),
        ]:
            fp = SR.resolve_font_path(fam, weight=wt, bold=True)
            self.assertIsNotNone(fp)
            self.assertIn(expected_stem, Path(fp).stem)

        # Single-line & Multi-line Vietnamese diacritics tight bounding box encloses ALL ink pixels
        for txt in ('Chỉ 5.000 tệ đấy!', 'Anh vẫn ở đây,\nđợi em trở về.'):
            c = C.clip('T1', 0, 4000, txt)
            c['style'].update(
                font='Be Vietnam Pro', weight='Black', size=96, color='#FFFF00',
                edge='#000000', outline=4, outline_enabled=True, shadow_enabled=False,
                x=50, y=82, max_rows=0, box_w=90,
            )
            lay = SR.measure_subtitle_layout(c, 540, 960, 0, 0, 1080, 1920)
            rgba = SR.render_subtitles_rgba([c], 540, 960, 1080, 1920)
            arr = np.asarray(rgba)
            ys, xs = np.where(arr[:, :, 3] > 20)
            self.assertGreater(len(xs), 200, 'Rendered text must have visible pixels')
            x0, y0, x1, y1 = lay['rect']
            self.assertLessEqual(x0, float(xs.min()) + 1.0)
            self.assertGreaterEqual(x1, float(xs.max()) - 1.0)
            self.assertLessEqual(y0, float(ys.min()) + 1.0)
            self.assertGreaterEqual(y1, float(ys.max()) - 1.0)

    def test_scope_from_current_and_multi_selection_preserves_content(self):
        clips = [
            C.clip('S2', i * 2000, i * 2000 + 1800, f'Câu thoại {i + 1}', dub=f'dub_{i}.wav')
            for i in range(5)
        ]
        ui = SimpleNamespace(
            m={'clips': clips, 'locked': [], 'hidden': []},
            ids={clips[1]['id']},
            style_scope='from_current',
            status=lambda _s: None,
        )
        # 1. Default from_current: cue #2..#5 updated, cue #1 untouched
        n, _sk = SSP.sync_style_changes(ui, clips[1], {'size': 96, 'font': 'Montserrat', 'color': '#FFFF00'}, mark_undo=False)
        self.assertEqual(n, 4)
        self.assertNotEqual(clips[0]['style']['size'], 96)
        for idx in range(1, 5):
            self.assertEqual(clips[idx]['style']['size'], 96)
            self.assertEqual(clips[idx]['text'], f'Câu thoại {idx + 1}')
            self.assertEqual(clips[idx]['a'], idx * 2000)
            self.assertEqual(clips[idx]['dub'], f'dub_{idx}.wav')

        # 2. Multi-selection: ONLY selected cues {1, 2} updated
        ui.ids = {clips[1]['id'], clips[2]['id']}
        n2, _sk2 = SSP.sync_style_changes(ui, clips[1], {'size': 72}, mark_undo=False)
        self.assertEqual(n2, 2)
        self.assertEqual(clips[1]['style']['size'], 72)
        self.assertEqual(clips[2]['style']['size'], 72)
        self.assertEqual(clips[3]['style']['size'], 96)  # Unchanged outside selection!

    def test_ass_export_1to1_and_real_ffmpeg_mp4_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_mp4 = Path(tmp) / 'src_916.mp4'
            out_mp4 = Path(tmp) / 'out_916.mp4'
            out_png = Path(tmp) / 'out_frame.png'

            # Generate a 1.5s real 1080x1920 9:16 dark test video
            subprocess.run(
                ['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=#1E293B:s=1080x1920:d=1.5:r=25',
                 '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(src_mp4)],
                check=True,
            )

            m = {
                'file': str(src_mp4), 'dur': 1500, 'w': 1080, 'h': 1920, 'fps': 25.0, 'audio': False,
                'canvas_aspect': '9:16', 'canvas_w': 1080, 'canvas_h': 1920,
                'hidden': [], 'locked': [],
                'clips': [C.clip('V1', 0, 1500, offset=0)],
            }
            c = C.clip('T1', 0, 1500, 'Chỉ 5.000 tệ đấy!')
            c['style'].update(
                font='Be Vietnam Pro', weight='Black', size=96, color='#FFFF00',
                edge='#000000', outline=4, outline_enabled=True, shadow=2, shadow_enabled=True,
                x=50, y=82, anchor=5, v_anchor='bottom', box_w=90, max_rows=1,
            )
            m['clips'].append(c)

            # 1. Verify ASS uses TRUE 1080x1920 PlayRes (not 720x1280!) and metric-calibrated Fontsize
            ass_txt = C.ass(m)
            self.assertIn('PlayResX: 1080', ass_txt)
            self.assertIn('PlayResY: 1920', ass_txt)
            exp_ass_sz = round(96 * SR.get_ass_fontsize_multiplier('Be Vietnam Pro', 'Black', True, False))
            self.assertIn(f',Be Vietnam Pro,{exp_ass_sz},', ass_txt)

            # 2. Export real MP4 using studio_core.video(..., include_subtitles=True)
            args, g, W, H = C.video(m, tmp, start=0, size=None, fps=25.0, include_subtitles=True)
            self.assertEqual((W, H), (1080, 1920))
            cmd = args + ['-filter_complex', g, '-map', '[v]', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(out_mp4)]
            subprocess.run(cmd, cwd=tmp, check=True)
            self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 5000)

            # 3. Extract frame from exported MP4 at t=0.5s & verify yellow subtitle pixels + ZERO cyan UI artifacts!
            subprocess.run(
                ['ffmpeg', '-y', '-v', 'error', '-ss', '0.5', '-i', str(out_mp4), '-frames:v', '1', str(out_png)],
                check=True,
            )
            exp_img = Image.open(out_png).convert('RGB')
            arr = np.asarray(exp_img)
            # Yellow text pixels (#FFFF00 -> high R, high G, low B) in bottom zone (y in 70%..90%)
            yellow_mask = (arr[:, :, 0] > 200) & (arr[:, :, 1] > 200) & (arr[:, :, 2] < 80)
            y_ys, y_xs = np.where(yellow_mask)
            self.assertGreater(len(y_xs), 2000, 'Exported MP4 must contain crisp yellow 96px subtitle text')
            self.assertGreater(float(y_ys.mean()) / 1920.0, 0.72)
            self.assertLess(float(y_ys.mean()) / 1920.0, 0.88)

            # ZERO cyan selection box (#00E5FF -> low R, high G, high B) in exported video!
            cyan_mask = (arr[:, :, 0] < 40) & (arr[:, :, 1] > 200) & (arr[:, :, 2] > 220)
            self.assertEqual(int(cyan_mask.sum()), 0, 'Exported video MUST NOT contain cyan selection box or handles!')

            # 4. Save side-by-side Preview (with cyan UI) vs Real Export frame for visual QA
            prev_bg = Image.new('RGBA', (540, 960), (30, 41, 59, 255))
            sub_rgba = SR.render_subtitles_rgba([c], 540, 960, 1080, 1920)
            prev_comp = Image.alpha_composite(prev_bg, sub_rgba).convert('RGB')
            dr = ImageDraw.Draw(prev_comp)
            lay = SR.measure_subtitle_layout(c, 540, 960, 0, 0, 1080, 1920)
            x0, y0, x1, y1 = lay['rect']
            dr.rectangle([x0, y0, x1, y1], outline=(0, 229, 255), width=2)
            for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                dr.rectangle([hx - 4, hy - 4, hx + 4, hy + 4], fill=(255, 255, 255), outline=(0, 229, 255), width=2)
            exp_half = exp_img.resize((540, 960), Image.LANCZOS)
            side = Image.new('RGB', (1100, 960), (15, 23, 42))
            side.paste(prev_comp, (0, 0))
            side.paste(exp_half, (560, 0))
            qa_path = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045\tunvn_player_vs_export_v460.png')
            side.save(qa_path)

            # Quantitative 1:1 parity check: Preview vs Exported MP4 text width & height within ±8%!
            p_arr = np.asarray(prev_comp)
            e_arr = np.asarray(exp_half)
            py, px = np.where((p_arr[:, :, 0] > 200) & (p_arr[:, :, 1] > 200) & (p_arr[:, :, 2] < 80))
            ey, ex = np.where((e_arr[:, :, 0] > 200) & (e_arr[:, :, 1] > 200) & (e_arr[:, :, 2] < 80))
            pw, ph = float(px.max() - px.min()), float(py.max() - py.min())
            ew, eh = float(ex.max() - ex.min()), float(ey.max() - ey.min())
            self.assertLess(abs(pw - ew) / pw, 0.08, f'Width mismatch: Preview={pw} vs Export={ew}')
            self.assertLess(abs(ph - eh) / ph, 0.08, f'Height mismatch: Preview={ph} vs Export={eh}')


if __name__ == '__main__':
    unittest.main()
