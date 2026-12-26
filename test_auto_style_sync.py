"""15-point automated verification for DM Tool Auto Subtitle Style Sync (§11)."""
import random
import subprocess
import tempfile
import time
import types
import unittest
from pathlib import Path
import tkinter as tk

import export_engine as EE
import studio
import studio_core as C
import subtitle_style_panel as SSP

REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


class AutoSubtitleStyleSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'sync_100cues.mp4'
        if REAL_SAMPLE.is_file():
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '3', '-i', str(REAL_SAMPLE), '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=25:duration=3',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=3',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        # Isolate scope prefs file so tests never touch user's saved preference
        cls._orig_pref = SSP.STYLE_SYNC_PREFS_PATH
        SSP.STYLE_SYNC_PREFS_PATH = cls.td / 'style_sync_prefs.json'

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.s.setproject(C.new(str(cls.clip_path)))
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        SSP.STYLE_SYNC_PREFS_PATH = cls._orig_pref
        cls.tmp.cleanup()

    def _ordered_s2(self):
        return sorted((c for c in self.s.m['clips'] if c['k'] == 'S2'), key=lambda x: (x['a'], x['b']))

    def test_01_to_15_auto_style_sync_100_cues_undo_lock_and_export(self):
        s = self.s
        # Default scope MUST be 'from_current' (§02)
        self.assertEqual(s.style_scope, 'from_current')

        # 1. Create 100 cues on S2 (shuffled in array to prove timestamp ordering!) + 5 cues on S1
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] not in ('S1', 'S2', 'T1')]
        s.m['dur'] = 120000
        s2_cues = []
        for i in range(1, 101):
            a = (i - 1) * 1000
            b = a + 900
            c = C.clip('S2', a, b, f'Câu thoại số {i:03d}')
            c['style']['font'] = 'Arial'
            c['style']['size'] = 44
            c['style']['color'] = '#FFE344'
            # Give cue #50 a custom outline to prove changing font does NOT clobber unrelated style props (§03)
            if i == 50:
                c['style']['outline'] = 9
            s2_cues.append(c)
        rng = random.Random(42)
        rng.shuffle(s2_cues)
        s.m['clips'].extend(s2_cues)

        s1_cues = [C.clip('S1', i * 1000, i * 1000 + 800, f'原文 {i}') for i in range(5)]
        for x in s1_cues:
            x['style']['font'] = 'Arial'
        s.m['clips'].extend(s1_cues)

        # 2. Select cue #32 (1-based -> index 31 in timestamp order)
        ordered = self._ordered_s2()
        cue32 = ordered[31]
        self.assertEqual(cue32['text'], 'Câu thoại số 032')
        s.choose(cue32, True, False)

        # 3 & 4 & 5. Change font Arial -> Tahoma (default scope = from_current)
        t0 = time.perf_counter()
        s.edit(cue32, 'font', 'Tahoma', style=True)
        sync_ms = (time.perf_counter() - t0) * 1000.0
        ordered = self._ordered_s2()
        for idx, c in enumerate(ordered):
            if idx < 31:
                self.assertEqual(c['style']['font'], 'Arial', f'Cue {idx+1} should stay Arial')
            else:
                self.assertEqual(c['style']['font'], 'Tahoma', f'Cue {idx+1} should be Tahoma')
        # Verify cue #50 kept its custom outline=9 (partial property sync §03)
        self.assertEqual(ordered[49]['style']['outline'], 9)
        self.assertIn('69 câu phụ đề', s.last_style_sync_msg)
        print(f'[AUTO STYLE SYNC] 69 cues batch font sync = {sync_ms:.2f}ms | msg={s.last_style_sync_msg}')

        # 6. Change size & color on cue #32 -> cues 32..100 update, 1..31 stay unchanged
        s.edit(cue32, 'size', 58, style=True)
        s.edit(cue32, 'color', '#00E5FF', style=True)
        ordered = self._ordered_s2()
        self.assertEqual(ordered[30]['style']['size'], 44)
        self.assertEqual(ordered[30]['style']['color'], '#FFE344')
        self.assertEqual(ordered[31]['style']['size'], 58)
        self.assertEqual(ordered[99]['style']['size'], 58)
        self.assertEqual(ordered[99]['style']['color'], '#00E5FF')

        # 7 & 8. Direct Player Drag (X/Y) & Corner Resize -> syncs to cues 32..100 + single Undo!
        s.W, s.H, s.OX, s.OY = 360, 640, 120, 20
        cue32 = self._ordered_s2()[31]
        old_x, old_y = cue32['style']['x'], cue32['style']['y']
        s.boxdrag = (cue32, 200, 500, dict(cue32['style']), None)
        s.canvas_move(types.SimpleNamespace(x=236, y=436))
        s.drop_box(types.SimpleNamespace(x=236, y=436))
        ordered = self._ordered_s2()
        new_x, new_y = ordered[31]['style']['x'], ordered[31]['style']['y']
        self.assertNotEqual((new_x, new_y), (old_x, old_y))
        self.assertEqual((ordered[49]['style']['x'], ordered[49]['style']['y']), (new_x, new_y))
        self.assertEqual((ordered[84]['style']['x'], ordered[84]['style']['y']), (new_x, new_y))
        self.assertEqual((ordered[10]['style']['x'], ordered[10]['style']['y']), (old_x, old_y))

        # 9. Protect subtitle text content & timestamps (§04)
        cue32 = self._ordered_s2()[31]
        s.edit(cue32, 'text', 'Chào anh (đã sửa nội dung riêng)')
        ordered = self._ordered_s2()
        self.assertEqual(ordered[31]['text'], 'Chào anh (đã sửa nội dung riêng)')
        self.assertEqual(ordered[32]['text'], 'Câu thoại số 033')
        self.assertEqual(ordered[99]['text'], 'Câu thoại số 100')
        self.assertEqual(ordered[32]['a'], 32000)

        # 10. Verify S1 track cues remained 100% untouched (§06)
        for x in (c for c in s.m['clips'] if c['k'] == 'S1'):
            self.assertEqual(x['style']['font'], 'Arial')

        # 11. Test 'track' (Toàn bộ Track) mode + Quick Preset (§07)
        s.set_style_scope('track')
        self.assertEqual(SSP.load_style_scope(), 'track')  # persisted!
        cue32 = self._ordered_s2()[31]
        SSP.apply_preset_to_scope(s, cue32, SSP.QUICK_SUBTITLE_PRESETS[3][1])  # Neon TikTok
        ordered = self._ordered_s2()
        self.assertEqual(ordered[0]['style']['color'], '#00F2EA')
        self.assertEqual(ordered[99]['style']['color'], '#00F2EA')
        self.assertIn('100 câu phụ đề', s.last_style_sync_msg)

        # 13. Batch Undo / Redo (§09) — ONE Undo reverts ALL 100 cues!
        s.history(False)
        ordered = self._ordered_s2()
        self.assertEqual(ordered[0]['style']['color'], '#FFE344')
        self.assertEqual(ordered[99]['style']['color'], '#00E5FF')
        s.history(True)
        ordered = self._ordered_s2()
        self.assertEqual(ordered[0]['style']['color'], '#00F2EA')
        self.assertEqual(ordered[99]['style']['color'], '#00F2EA')

        # 12. Test 'current' (Chỉ câu hiện tại) mode
        s.set_style_scope('current')
        cue32 = self._ordered_s2()[31]
        s.edit(cue32, 'font', 'Times New Roman', style=True)
        ordered = self._ordered_s2()
        self.assertEqual(ordered[31]['style']['font'], 'Times New Roman')
        self.assertEqual(ordered[32]['style']['font'], 'Arial')  # Neon TikTok preset font

        # 14. Locked cue & locked track respect (§06)
        s.set_style_scope('from_current')
        ordered = self._ordered_s2()
        ordered[40]['locked'] = True
        ordered[41]['locked'] = True
        cue32 = ordered[31]
        s.edit(cue32, 'font', 'Segoe UI', style=True)
        ordered = self._ordered_s2()
        self.assertEqual(ordered[31]['style']['font'], 'Segoe UI')
        self.assertEqual(ordered[40]['style']['font'], 'Arial')  # skipped due to lock!
        self.assertEqual(ordered[41]['style']['font'], 'Arial')  # skipped due to lock!
        self.assertEqual(ordered[42]['style']['font'], 'Segoe UI')
        self.assertIn('bỏ qua 2 câu khóa', s.last_style_sync_msg)
        # Lock entire track S2 -> blocked cleanly
        s.m['locked'].append('S2')
        s.edit(cue32, 'font', 'Verdana', style=True)
        self.assertEqual(self._ordered_s2()[31]['style']['font'], 'Segoe UI')
        s.m['locked'].remove('S2')

        # 15. Export MP4 and verify exported subtitle style uses exact synced style
        s.m['dur'] = 3000
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] != 'S2'] + self._ordered_s2()[:3]
        probe = EE.HardwareEncoderProbe()
        probe.probe()
        cfg = EE.ExportConfig(
            output_dir=str(self.td), filename='synced_export', container='MP4',
            width=1080, height=1920, fit_mode='Fit',
            vcodec='H.264 / AVC', quality='Khuyến nghị', engine_choice='AUTO', sub_s2=True,
        )
        res = {}
        EE.ExportJobRunner(
            s.m, cfg, probe,
            on_done=lambda r: res.setdefault('rep', r),
            on_error=lambda e: res.setdefault('err', e),
        ).run_sync()
        self.assertNotIn('err', res)
        self.assertTrue(res['rep']['verified'])
        print(f"[AUTO STYLE SYNC EXPORT] ok=True size={res['rep']['size_mb']:.2f}MB enc={res['rep']['encoder']}", flush=True)


if __name__ == '__main__':
    unittest.main()
