"""DM Tun VN • DM Smart Blur Acceptance, Benchmark (1080p & 4K), UI Screenshot & Real FFmpeg Export Test."""
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import tkinter as tk
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageGrab

import blur_engine as BE
import studio
import studio_core as C

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _make_test_frame(w, h):
    """Create a realistic synthetic RGB frame with gradient sky + sharp simulated original subtitle."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.clip(45 + (yy / h) * 95, 0, 255).astype(np.uint8)
    g = np.clip(40 + (yy / h) * 60, 0, 255).astype(np.uint8)
    b = np.clip(85 + (1.0 - yy / h) * 70, 0, 255).astype(np.uint8)
    arr = np.stack([r, g, b], axis=2)
    img = Image.fromarray(arr, 'RGB')
    dr = ImageDraw.Draw(img)
    # Simulated burned-in original subtitle at bottom 80%
    y_sub = int(h * 0.80)
    dr.rectangle([int(w * 0.14), y_sub, int(w * 0.86), y_sub + int(h * 0.06)], fill=(245, 245, 245))
    return np.array(img)


class SmartBlurFullTest(unittest.TestCase):
    def test_01_all_methods_shapes_edge_safety_and_1080p_4k_benchmarks(self):
        frame_1080 = _make_test_frame(1080, 1920)
        frame_4k = _make_test_frame(2160, 3840)

        # 1. Verify all 6 blur methods + 3 cover modes work cleanly
        for mode, method in [
            ('blur', 'gaussian'), ('blur', 'box'), ('blur', 'directional'),
            ('blur', 'gradient'), ('blur', 'smart'), ('blur', 'background'),
            ('mosaic', 'gaussian'), ('solid', 'gaussian'), ('inpaint', 'gaussian'),
        ]:
            c = BE.ensure_blur_defaults({
                'k': 'C1', 'a': 0, 'b': 5000, 'x': 7.0, 'y': 78.0, 'w': 86.0, 'h': 12.0,
                'mode': mode, 'method': method, 'sigma': 32.0, 'feather': 12.0, 'radius': 8.0,
            })
            out = BE.apply_blur_clips_to_rgb(frame_1080, [c], 1000)
            self.assertEqual(out.shape, frame_1080.shape)
            # Confirm ROI was actually modified
            self.assertGreater(float(np.abs(out.astype(np.int16) - frame_1080.astype(np.int16)).mean()), 0.1)

        # 2. Edge-touching & tiny region & 4-edge independent feather & 4 shapes
        for shp in ('rounded_rect', 'rect', 'ellipse', 'circle'):
            c_edge = BE.ensure_blur_defaults({
                'k': 'C1', 'a': 0, 'b': 5000, 'x': 0.0, 'y': 0.0, 'w': 12.0, 'h': 6.0,
                'shape': shp, 'feather_linked': False,
                'feather_top': 4, 'feather_bottom': 18, 'feather_left': 0, 'feather_right': 12,
            })
            out_e = BE.apply_blur_clips_to_rgb(frame_1080, [c_edge], 1000)
            self.assertEqual(out_e.shape, frame_1080.shape)

        # 3. Benchmark 1080p & 4K ROI Gaussian Blur (drag & full quality)
        c_bench = BE.ensure_blur_defaults({'k': 'C1', 'a': 0, 'b': 5000, 'x': 7.0, 'y': 78.0, 'w': 86.0, 'h': 12.0})
        # Warm mask cache
        BE.apply_blur_clips_to_rgb(frame_1080, [c_bench], 1000, dragging=True)
        BE.apply_blur_clips_to_rgb(frame_4k, [c_bench], 1000, dragging=True)

        t_1080_drag = []
        t_1080_full = []
        t_4k_drag = []
        for _ in range(12):
            t0 = time.perf_counter()
            BE.apply_blur_clips_to_rgb(frame_1080, [c_bench], 1000, dragging=True, in_place=True)
            t_1080_drag.append((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            BE.apply_blur_clips_to_rgb(frame_1080, [c_bench], 1000, dragging=False, in_place=True)
            t_1080_full.append((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            BE.apply_blur_clips_to_rgb(frame_4k, [c_bench], 1000, dragging=True, in_place=True)
            t_4k_drag.append((time.perf_counter() - t0) * 1000)

        m_1080_d = statistics.median(t_1080_drag)
        m_1080_f = statistics.median(t_1080_full)
        m_4k_d = statistics.median(t_4k_drag)
        print(f'[BLUR_BENCHMARK] 1080p_drag={m_1080_d:.2f}ms | 1080p_full={m_1080_f:.2f}ms | 4K_drag={m_4k_d:.2f}ms')
        self.assertLess(m_1080_d, 50.0)
        self.assertLess(m_4k_d, 50.0)

    def test_02_keyframes_easing_and_presets(self):
        c = BE.ensure_blur_defaults({'k': 'C1', 'a': 0, 'b': 4000, 'x': 10.0, 'y': 80.0, 'sigma': 20.0})
        BE.add_keyframe(c, 'y', 0, 80.0, 'Linear')
        BE.add_keyframe(c, 'y', 2000, 60.0, 'Linear')
        BE.add_keyframe(c, 'sigma', 0, 20.0, 'Ease In Out')
        BE.add_keyframe(c, 'sigma', 2000, 60.0, 'Ease In Out')
        mid = BE.eval_blur_clip_at(c, 1000)
        self.assertAlmostEqual(mid['y'], 70.0, places=1)
        self.assertAlmostEqual(mid['sigma'], 40.0, places=1)
        self.assertEqual(len(BE.SMART_PRESETS), 10)
        print(f'[KEYFRAMES_OK] t=1000ms y={mid["y"]:.1f}% sigma={mid["sigma"]:.1f}px | presets=10')

    def test_03_live_ui_panel_8handles_zero_stop_and_screenshots(self):
        root = tk.Tk()
        root.geometry('1280x820+30+20')
        s = studio.Studio(root)
        s.work.paneconfigure(s.lib, width=320)
        s.tm.apply('NHQTools')

        # Seed cached clean 540x960 frame + S2 Vietnamese subtitle + C1 Smart Blur
        arr = _make_test_frame(540, 960)
        s._last_frame = (arr.tobytes(), 540, 960, 1000)
        s.m['dur'] = 20000
        s.m['clips'].append(C.clip('S2', 0, 10000, 'Anh vẫn đợi em.', role='NV1'))
        s.panel('Blur')
        c1 = s.blur_panel._add_region()
        root.update()

        # Paint frame + verify live drag does NOT stop Player or restart FFmpeg
        stop_calls = [0]
        orig_stop = s.stop
        s.stop = lambda *a, **kw: (stop_calls.__setitem__(0, stop_calls[0] + 1), orig_stop(*a, **kw))
        s.paint(arr.tobytes(), 540, 960, 1000)
        s.choose(c1, False, False)
        s.blur_panel.render()
        root.update()
        stop_calls[0] = 0

        t_drag = []
        s.blur_panel._begin_drag(c1, 'sigma')
        for val in range(16, 48, 4):
            t0 = time.perf_counter()
            s.blur_panel._live_drag(c1, 'sigma', val)
            t_drag.append((time.perf_counter() - t0) * 1000)
        s.blur_panel._commit_drag(c1, 'sigma', 32)
        self.assertEqual(stop_calls[0], 0, 'Dragging blur must NEVER call stop()!')
        print(f'[LIVE_UI_BLUR_DRAG] med={statistics.median(t_drag):.2f}ms | player_stops={stop_calls[0]}')

        # Capture crisp topmost screenshots of Blur Panel & Player with 8-handle Blur Box
        root.attributes('-topmost', True)
        root.lift()
        root.focus_force()
        s.blur_panel.render()
        s._render_blur_live(dragging=False)
        root.update()
        time.sleep(0.3)
        root.update()

        lx, ly = s.lib.winfo_rootx(), s.lib.winfo_rooty()
        lw, lh = s.lib.winfo_width(), s.lib.winfo_height()
        ImageGrab.grab(bbox=(lx, ly, lx + lw, ly + lh)).save(ART_DIR / 'dm_smart_blur_panel_new.png')

        vx, vy = s.view.winfo_rootx(), s.view.winfo_rooty()
        vw, vh = s.view.winfo_width(), s.view.winfo_height()
        ImageGrab.grab(bbox=(vx, vy, vx + vw, vy + vh)).save(ART_DIR / 'dm_smart_blur_player_8handles.png')

        root.attributes('-topmost', False)
        s.close()

    def test_04_synced_ffmpeg_export_blur_before_vietnamese_subtitle(self):
        # Prove FFmpeg export applies C1 Gaussian+Feather mask BEFORE S2 Vietnamese subtitle!
        out_mp4 = ART_DIR / 'dm_smart_blur_export_test.mp4'
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            src_mp4 = tdp / 'src_9x16.mp4'
            # Generate 2s 720x1280 source clip with white bar simulating original subtitle
            subprocess.run([
                'ffmpeg', '-y', '-f', 'lavfi', '-i', 'color=c=#22283A:s=720x1280:d=2.0:r=24',
                '-vf', 'drawbox=x=100:y=1020:w=520:h=70:color=white@1.0:t=fill',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(src_mp4),
            ], check=True, capture_output=True, timeout=25)

            m = dict(
                file=str(src_mp4), audio='', w=720, h=1280, fps=24, dur=2000,
                hidden=[], locked=[], canvas_aspect='9:16', canvas_fit='fit',
                clips=[
                    C.clip('V1', 0, 2000, 'src', file=str(src_mp4)),
                    C.clip('C1', 0, 2000, 'Vùng che 01', x=7.0, y=78.0, w=86.0, h=12.0, **BE.default_blur_params()),
                    C.clip('S2', 0, 2000, 'Anh vẫn đợi em.', role='NV1'),
                ],
            )
            args, graph, W, H = C.video(m, tdp, fps=24)
            # Verify blur filter appears strictly BEFORE ass=text.ass in filter graph (§16)
            self.assertIn('alphamerge', graph)
            self.assertIn('ass=text.ass', graph)
            self.assertLess(graph.index('alphamerge'), graph.index('ass=text.ass'))

            cmd = [args[0], '-y'] + args[1:] + ['-filter_complex', graph, '-map', '[v]', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(out_mp4)]
            proc = subprocess.run(cmd, cwd=tdp, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors='replace')[-400:])
            sz = out_mp4.stat().st_size if out_mp4.is_file() else 0
            print(f'[BLUR_EXPORT_DEBUG] exists={out_mp4.is_file()} size={sz}B')
            self.assertTrue(out_mp4.is_file() and sz > 500, f'Expected MP4 > 500B, got {sz}B; stderr={proc.stderr.decode(errors="replace")[-400:]}')
            print(f'[BLUR_EXPORT_OK] {out_mp4.name} ({out_mp4.stat().st_size // 1024}KB) | C1_blur BEFORE S2_ass VERIFIED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
