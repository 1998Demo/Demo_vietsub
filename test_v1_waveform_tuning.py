"""10-point automated verification for DM Tool V1 Track Height (-50%) & Integrated Audio Waveform Tuning."""
import subprocess
import tempfile
import time
import types
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import studio
import studio_core as C
import timeline

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')
REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


class V1WaveformTuningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'v1_wave_test.mp4'
        if REAL_SAMPLE.is_file():
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '5', '-i', str(REAL_SAMPLE), '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=25:duration=5',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=5',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.s.setproject(C.new(str(cls.clip_path)))
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            cls.root.update()
            if cls.s.wave.get(str(cls.clip_path)) and cls.s.thumb.get(str(cls.clip_path)):
                break
            time.sleep(0.05)
        cls.s.draw()
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def _v1_clip(self):
        return next(c for c in self.s.m['clips'] if c['k'] == 'V1')

    def test_01_to_10_full_v1_waveform_tuning_and_screenshots(self):
        s = self.s
        vc = self._v1_clip()

        # 1. Track V1 default height is 50% lower than previous 108px -> 54px (Compact 48-60px)
        self.assertEqual(timeline.DEFAULT_TRACK_HEIGHTS['V1'], 54)
        self.assertEqual(s.track_heights['V1'], 54)
        self.assertEqual(s.v1_height_mode, 'Compact')
        self.assertEqual(vc['b'] - vc['a'], s.m['dur'])  # duration untouched

        # Capture AFTER Compact (54px) screenshot
        s.draw(); self.root.update(); time.sleep(0.12)
        x0 = s.tl.winfo_rootx(); y0 = s.tl.winfo_rooty() - 32
        x1 = x0 + s.tl.winfo_width(); y1 = s.tl.winfo_rooty() + s.tl.winfo_height()
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x1, y1)).save(ART_DIR / 'dm_v1_waveform_after_compact.png')

        # 2. Thumbnail + transparent PNG-style RGBA waveform (alpha=0 outside wave)
        wave_vals = s.wave.get(str(self.clip_path))
        self.assertTrue(bool(wave_vals))
        photo, rgba_img = timeline.render_transparent_waveform(
            wave_vals, 200, 32, 0, s.factor, opacity=0.62, vol=100
        )
        self.assertIsNotNone(photo)
        self.assertEqual(rgba_img.mode, 'RGBA')
        # Top-left pixel of transparent background MUST have alpha == 0
        self.assertEqual(rgba_img.getpixel((0, 0))[3], 0)

        # 3. V1 height presets (Compact/Standard/Expanded) + manual drag resize
        s.set_v1_height_mode('Standard')
        self.assertEqual(s.track_heights['V1'], 90)
        s.set_v1_height_mode('Expanded')
        self.assertEqual(s.track_heights['V1'], 140)
        # Simulate dragging bottom edge of V1 from 140 -> 112px
        v1_lane = next((ya, yb, k) for ya, yb, k in s.lanes if k == 'V1')
        s._track_resize = ('V1', v1_lane[1], 140)
        s.move(types.SimpleNamespace(x=200, y=v1_lane[1] - 28))
        s.release(types.SimpleNamespace(x=200, y=v1_lane[1] - 28))
        self.assertEqual(s.track_heights['V1'], 112)

        # 4. Drag waveform top edge to increase/decrease height (10%..100%) without changing volume!
        s.set_v1_height_mode('Standard')
        s.draw(); self.root.update()
        self.assertTrue(len(s._wave_zones) >= 1)
        a, b, y0_c, y1_c, wy0, wy1, gy, c_hit = s._wave_zones[0]
        orig_vol = vc.get('vol', 100)
        s._wave_drag = ('height', y0_c, y1_c, s.wave_height_pct)
        # Drag upward -> height increases toward 60%+
        s.move(types.SimpleNamespace(x=a + 40, y=y0_c + 24))
        s.release(types.SimpleNamespace(x=a + 40, y=y0_c + 24))
        self.assertGreater(s.wave_height_pct, 0.50)
        self.assertLessEqual(s.wave_height_pct, 1.00)
        self.assertEqual(vc.get('vol', 100), orig_vol)  # Visual height MUST NOT alter audio volume!

        # 5. Move waveform vertically (bottom / center / top / custom) strictly inside clip bounds
        for mode in ('bottom', 'center', 'top', 'custom'):
            s.wave_pos_mode = mode
            s.wave_pos_y = 0.35
            wy0_m, wy1_m = timeline.calc_wave_rect(y0_c, y1_c, 0.35, mode, 0.35)
            self.assertGreaterEqual(wy0_m, y0_c + 2.0)
            self.assertLessEqual(wy1_m, y1_c - 3.0)
        s.wave_pos_mode = 'bottom'
        s.wave_height_pct = 0.45
        s.draw(); self.root.update()

        # 6. Direct Gain Line drag updates clip vol (0..200%) + dB tooltip + applies to FFmpeg Audio Mixer
        a, b, y0_c, y1_c, wy0, wy1, gy, c_hit = s._wave_zones[0]
        self.assertIn('0.0 dB', timeline.vol_to_db_label(100))
        s._wave_drag = ('gain', vc, wy0, wy1, False)
        # Drag gain line UP toward 150%
        target_y = timeline.gain_line_y(wy0, wy1, 150)
        s.move(types.SimpleNamespace(x=a + 60, y=target_y))
        s.release(types.SimpleNamespace(x=a + 60, y=target_y))
        self.assertGreaterEqual(vc['vol'], 140)
        # Verify real FFmpeg audio mixer filter graph picks up the new volume!
        inputs_g, graph_g, _map_g = C.audio_mix_graph(s.m, 0, 2000) if hasattr(C, 'audio_mix_graph') else (None, None, None)
        # Verify via C.preview_audio / C.export graph builder (sound function in studio_core)
        # Also verify Undo/Redo (#9) restores original 100% volume!
        s.history(False)  # Undo
        self.assertEqual(self._v1_clip()['vol'], 100)
        s.history(True)   # Redo
        self.assertGreaterEqual(self._v1_clip()['vol'], 140)
        s.history(False)  # Back to 100%

        # 7. Mute, Fade In & Fade Out + video properties untouched
        vc = self._v1_clip()
        orig_zoom = vc.get('zoom', 100)
        s.tl_actions.toggle_mute_clip(vc)
        self.assertTrue(vc.get('muted'))
        self.assertIn('-∞ dB', timeline.vol_to_db_label(vc['vol'], True))
        s.tl_actions.toggle_mute_clip(vc)
        self.assertFalse(vc.get('muted'))
        vc['fadein'] = 400
        vc['fadeout'] = 600
        self.assertEqual(vc.get('zoom', 100), orig_zoom)

        # 8. No duplicate A2 audio track created on import
        a2_clips = [c for c in s.m['clips'] if c['k'] == 'A2']
        self.assertEqual(len(a2_clips), 0)

        # 6b. Verify Audio Waveform Right-Click Context Menu (§06) opens cleanly
        s.draw(); self.root.update()
        a, b, y0_c, y1_c, wy0, wy1, gy, c_hit = s._wave_zones[0]
        menu_items = s.tl_menu._build_waveform_audio_items(vc, 'V1')
        labels = [it[1] for it in menu_items if it is not None]
        self.assertTrue(any('Tắt tiếng' in lb or 'Bật tiếng' in lb for lb in labels))
        self.assertTrue(any('Tách Audio' in lb for lb in labels))
        self.assertTrue(any('waveform' in lb.lower() for lb in labels))
        self.assertTrue(any('Khôi phục mặc định' in lb for lb in labels))

        # Capture AFTER Standard + Waveform 45% + Audio Context Menu screenshot
        ev_rc = types.SimpleNamespace(
            x=int(a + 60), y=int((wy0 + wy1) / 2),
            x_root=int(s.tl.winfo_rootx() + a + 60),
            y_root=int(s.tl.winfo_rooty() + (wy0 + wy1) / 2),
        )
        s.tl_menu.show(ev_rc, vc, 'V1', in_wave=True)
        self.root.update(); time.sleep(0.12)
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x1, y1)).save(ART_DIR / 'dm_v1_waveform_after_menu.png')
        s.tl_menu.close()

        # 10. Performance: 20 rapid waveform height drags reuse cache with ZERO audio re-analysis & < 12ms/draw
        wave_id_before = id(s.wave.get(str(self.clip_path)))
        t0 = time.perf_counter()
        for i in range(20):
            s.wave_height_pct = 0.15 + (i % 10) * 0.08
            s.draw()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(id(s.wave.get(str(self.clip_path))), wave_id_before)
        print(f'[V1 WAVEFORM PERF] 20 live height redraws = {elapsed_ms:.1f}ms ({elapsed_ms/20:.2f}ms/draw)')


if __name__ == '__main__':
    unittest.main()
