"""20-point automated acceptance suite for DM Tool Professional Tracks (V1 + Transparent RGBA Waveform)."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import export_engine as EE
import playback_engine as PE
import studio
import studio_core as C
import timeline

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _gen_vid(path, w, h, fps=25, dur=2.5, audio=True):
    cmd = [
        'ffmpeg', '-y', '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', f'testsrc2=size={w}x{h}:rate={fps}:duration={dur}',
    ]
    if audio:
        cmd += ['-f', 'lavfi', '-i', f'sine=frequency=330:sample_rate=48000:duration={dur}']
    cmd += ['-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p']
    if audio:
        cmd += ['-c:a', 'aac', '-b:a', '128k', '-shortest']
    else:
        cmd += ['-an']
    cmd += [str(path)]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


class ProfessionalTracksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.v_vert = cls.td / 'vert_9x16_audio.mp4'
        cls.v_land = cls.td / 'land_16x9_audio.mp4'
        cls.v_mute = cls.td / 'no_audio.mp4'
        _gen_vid(cls.v_vert, 1080, 1920, 25, 2.4, True)
        _gen_vid(cls.v_land, 1280, 720, 25, 2.2, True)
        _gen_vid(cls.v_mute, 640, 360, 25, 2.0, False)

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def test_01_02_integrated_v1_no_duplicate_a2(self):
        m = C.new(str(self.v_vert))
        v1s = [c for c in m['clips'] if c['k'] == 'V1']
        a2s = [c for c in m['clips'] if c['k'] == 'A2']
        self.assertEqual(len(v1s), 1)
        self.assertEqual(len(a2s), 0, 'Must NOT auto-create duplicate A2 clip on import!')
        self.assertTrue(v1s[0]['has_audio'])
        self.assertFalse(v1s[0]['audio_detached'])
        self.assertTrue(PE.can_fast_direct_audio(m))

    def test_03_04_transparent_rgba_waveform_pixel_alpha(self):
        # Synthetic real peak array with silence at start and loud signal in middle
        peaks = [0] * 120 + [52] * 240 + [0] * 120
        photo, img = timeline.render_transparent_waveform(
            peaks, 200, 36, 0, 0.25, offset_ms=0, speed=1.0,
            color='#a9b665', opacity=0.60, muted=False, vol=100,
        )
        self.assertIsNotNone(photo)
        self.assertEqual(img.mode, 'RGBA')
        # Pixel at top-left (outside waveform bars) MUST have alpha == 0 (100% transparent!)
        self.assertEqual(img.getpixel((4, 2))[3], 0, 'Background outside waveform MUST be alpha=0 transparent!')
        # Pixel at bottom-center (inside waveform bar) MUST have translucent alpha (0 < a < 255)
        mid_a = img.getpixel((100, 34))[3]
        self.assertGreater(mid_a, 80)
        self.assertLess(mid_a, 240)

    def test_05_06_v1_heights_resize_collapse_reset_and_live_screenshot(self):
        s = self.s
        s.setproject(C.new(str(self.v_vert)))
        # Add S2 subtitle to show full 3-track layout
        s.m['clips'].append(C.clip('S2', 150, 2100, 'Phụ đề dịch mẫu trên Track S2'))
        # Wait for async thumbnails & real waveform peaks to finish
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            s.r.update()
            if s.thumb_raw.get(s.m['file']) and s.wave.get(s.m['file']):
                break
            time.sleep(0.05)

        self.assertTrue(bool(s.thumb_raw.get(s.m['file'])), 'V1 thumbnails did not load')
        self.assertTrue(bool(s.wave.get(s.m['file'])), 'V1 real waveform peaks did not load')
        # Verify vertical thumbnail aspect ratio is preserved (width < height)
        th0 = s.thumb_raw[s.m['file']][0]
        self.assertLess(th0.size[0], th0.size[1], f'Vertical thumbnail stretched: {th0.size}')

        # Default V1 height is 108px
        self.assertEqual(timeline.track_height('V1', s.track_heights, False), 108)
        # Ensure tall timeline pane for clean screenshot
        s.draw()
        s.r.update()
        if ARTIFACT_DIR.is_dir():
            x0, y0 = s.r.winfo_rootx(), s.r.winfo_rooty()
            img = ImageGrab.grab(bbox=(x0, y0, x0 + s.r.winfo_width(), y0 + s.r.winfo_height()))
            img.save(ARTIFACT_DIR / 'dm_pro_tracks_v1.png')

        # Resize V1 across 48..240px bounds
        s.track_heights['V1'] = 240
        self.assertEqual(timeline.track_height('V1', s.track_heights, False), 240)
        s.track_heights['V1'] = 30  # below min -> clamped to 48
        self.assertEqual(timeline.track_height('V1', s.track_heights, False), 48)
        # Collapse & Reset
        s.toggle_collapse_tracks()
        self.assertEqual(timeline.track_height('V1', s.track_heights, s.tracks_collapsed), 26)
        s.reset_track_heights()
        self.assertEqual(timeline.track_height('V1', s.track_heights, s.tracks_collapsed), 108)

    def test_07_13_independent_v1_audio_detach_reattach_and_no_double_audio(self):
        s = self.s
        s.setproject(C.new(str(self.v_land)))
        v1 = next(c for c in s.m['clips'] if c['k'] == 'V1')
        s.choose(v1, True, False)

        # Edit embedded audio volume & fade directly on V1 without detaching
        v1['vol'] = 75
        v1['fadein'] = 200
        self.assertFalse(PE.can_fast_direct_audio(s.m))
        with tempfile.TemporaryDirectory() as td:
            mixed = C.mix(s.m, td, 0)
            self.assertIsNotNone(mixed)
            self.assertTrue(Path(mixed).is_file())

        # Mute embedded V1 audio -> C.mix returns None (silence)
        s.tl_actions.toggle_mute_clip(v1)
        self.assertTrue(v1['muted'])
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(C.mix(s.m, td, 0))
        s.tl_actions.toggle_mute_clip(v1)

        # Detach audio to A2 -> sets audio_detached=True on V1 so zero double playback
        a2 = s.tl_actions.detach_audio(v1)
        self.assertIsNotNone(a2)
        self.assertEqual(a2['k'], 'A2')
        self.assertTrue(v1['audio_detached'])
        self.assertTrue(v1['muted'])

        # Reattach back to V1
        self.assertTrue(s.tl_actions.reattach_audio(v1))
        self.assertFalse(v1['audio_detached'])
        self.assertFalse(v1['muted'])
        self.assertEqual(len([c for c in s.m['clips'] if c['k'] == 'A2']), 0)

    def test_18_no_audio_video_draws_no_fake_waveform(self):
        s = self.s
        s.setproject(C.new(str(self.v_mute)))
        s.draw()
        self.assertEqual(len(s._wave_refs), 0, 'Video without audio must NOT draw any fake waveform!')

    def test_19_20_export_9x16_and_16x9_with_embedded_v1_audio(self):
        s = self.s
        s.setproject(C.new(str(self.v_vert)))
        v1 = next(c for c in s.m['clips'] if c['k'] == 'V1')
        v1['vol'] = 85
        s.m['clips'].append(C.clip('S2', 100, 2000, 'Kiểm thử xuất âm gốc V1'))

        probe = EE.HardwareEncoderProbe()
        probe.probe()

        for asp, w, h, fname in [('9:16', 1080, 1920, 'pro_9x16'), ('16:9', 1920, 1080, 'pro_16x9')]:
            s.set_canvas_aspect(asp)
            cfg = EE.ExportConfig(
                output_dir=str(self.td), filename=fname, container='MP4',
                width=w, height=h, fit_mode='Fit',
                vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO',
                sub_s2=True,
            )
            res = {}
            runner = EE.ExportJobRunner(
                s.m, cfg, probe,
                on_done=lambda rep: res.setdefault('rep', rep),
                on_error=lambda err: res.setdefault('err', err),
            )
            runner.run_sync()
            self.assertNotIn('err', res, f'{asp} export error: {res.get("err")}')
            rep = res['rep']
            self.assertTrue(rep['verified'])
            self.assertEqual((rep['w'], rep['h']), (w, h))
            print(f'[PRO TRACKS EXPORT {asp}] {rep["w"]}x{rep["h"]} enc={rep["encoder"]} size={rep["size_mb"]:.2f}MB ok={rep["verified"]}')


if __name__ == '__main__':
    unittest.main()
