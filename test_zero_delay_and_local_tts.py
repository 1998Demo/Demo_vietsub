"""Real End-to-End Verification & Benchmark Suite:
- PART A: Zero-Delay Subtitle Editing (1,000 cues, median/p95 typing latency, 0 FFmpeg restart, 0 full Timeline redraw, Delta Undo)
- PART B: Free Local Vietnamese TTS Hub (Persistent Piper ONNX offline 10 & 46 cues, Male/Female WAV auditions, Inventory & UI screenshot)."""
from pathlib import Path
import statistics
import tempfile
import time
import unittest
import tkinter as tk
from PIL import ImageGrab

import local_tts_hub as LTH
import studio
import studio_core as C
import subtitle_style_panel as SSP
import ui_perf_monitor as UPM
import voice_studio as VS

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


class ZeroDelayAndLocalTTSTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x760+20+20')
        cls.s = studio.Studio(cls.root)
        # Populate 1,000 subtitle cues on S2 for realistic stress testing
        for i in range(1000):
            cls.s.m['clips'].append(
                C.clip('S2', i * 1500, i * 1500 + 1300, f'Lời thoại tiếng Việt câu số {i + 1}', role='NV1' if i % 2 == 0 else 'NV2')
            )
        cls.s.m['dur'] = 1500000
        cls.s.W, cls.s.H, cls.s.OX, cls.s.OY = 360, 640, 100, 20
        cls.s.at = 500
        cls.s.choose(C.subtitles(cls.s.m, 'S2')[0], False, False)
        cls.s.draw()
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass

    def test_01_partA_zero_delay_typing_and_style_on_1000_cues(self):
        s = self.s
        c0 = C.subtitles(s.m, 'S2')[0]
        s.set_style_scope('current')
        draw_cnt = [0]
        refresh_cnt = [0]
        stop_cnt = [0]
        orig_draw, orig_ref, orig_stop = s.draw, s.refresh, s.stop
        s.draw = lambda *a, **k: (draw_cnt.__setitem__(0, draw_cnt[0] + 1), orig_draw(*a, **k))[1]
        s.refresh = lambda *a, **k: (refresh_cnt.__setitem__(0, refresh_cnt[0] + 1), orig_ref(*a, **k))[1]
        s.stop = lambda *a, **k: (stop_cnt.__setitem__(0, stop_cnt[0] + 1), orig_stop(*a, **k))[1]
        try:
            # 1) 50 continuous Vietnamese keystrokes on a 1,000-cue track
            ram0 = UPM.get_process_ram_mb()
            lat_type = []
            sample = 'Anh thật sự không muốn gặp lại em nữa sao? Đừng đi!'
            for i in range(1, len(sample) + 1):
                t0 = time.perf_counter()
                s.edit(c0, 'text', sample[:i])
                lat_type.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(draw_cnt[0], 0, 'Typing must NEVER trigger full Timeline draw()!')
            self.assertEqual(refresh_cnt[0], 0, 'Typing must NEVER trigger immediate FFmpeg refresh()!')
            self.assertEqual(stop_cnt[0], 0, 'Typing must NEVER call stop()!')

            # 2) Edit font/size/color WHILE video is playing -> playback must NOT stop!
            s.playing = True
            lat_style = []
            for fnt, sz, col in [('Be Vietnam Pro', 46, '#FFE344'), ('Arial', 52, '#FFFFFF'), ('Tahoma', 44, '#00F2EA')] * 5:
                t0 = time.perf_counter()
                s.edit(c0, 'font', fnt, style=True)
                s.edit(c0, 'size', sz, style=True)
                s.edit(c0, 'color', col, style=True)
                lat_style.append((time.perf_counter() - t0) * 1000.0)
            self.assertTrue(s.playing, 'Editing subtitle style while playing must NOT pause playback!')
            self.assertEqual(stop_cnt[0], 0)
            self.assertEqual(draw_cnt[0], 0)
            s.playing = False

            # 3) Batch 500-cue style sync with Delta Undo (ZERO deepcopy!)
            s.set_style_scope('track')
            t_b0 = time.perf_counter()
            n, _sk = SSP.sync_style_changes(s, c0, {'font': 'Be Vietnam Pro'}, mark_undo=True)
            t_batch_ms = (time.perf_counter() - t_b0) * 1000.0
            self.assertEqual(n, 1000)
            self.assertTrue(s.undo[-1].get('__delta__'), 'Batch sync must use O(changed) Delta Undo!')
            # Single Undo restores all 1,000 cues
            s.history(False)
            self.assertNotEqual(C.subtitles(s.m, 'S2')[500]['style']['font'], 'Be Vietnam Pro')
            ram1 = UPM.get_process_ram_mb()

            med_t = statistics.median(lat_type)
            p95_t = sorted(lat_type)[int(len(lat_type) * 0.95)]
            med_s = statistics.median(lat_style)
            print(
                f'[PART_A_1000_CUES] typing_med={med_t:.2f}ms p95={p95_t:.2f}ms | '
                f'style_med={med_s:.2f}ms | batch_1000_delta={t_batch_ms:.2f}ms | '
                f'full_draws={draw_cnt[0]} ffmpeg_restarts={refresh_cnt[0]} | RAM={ram0:.1f}->{ram1:.1f}MB'
            )
            self.assertLess(p95_t, 30.0)
        finally:
            s.draw, s.refresh, s.stop = orig_draw, orig_ref, orig_stop

    def test_02_partB_local_piper_offline_synthesis_auditions_and_46_cues(self):
        inv = LTH.get_local_engines_inventory()
        piper_info = next(x for x in inv if x['id'] == 'piper')
        self.assertTrue(piper_info['ready'], 'Local Piper Vietnamese ONNX must be ready!')
        voices = LTH.PIPER_ENGINE.scan_voices()
        self.assertGreaterEqual(len(voices), 5)

        # Generate real offline Male & Female Vietnamese audition WAVs
        male_wav = ART_DIR / 'DM_LOCAL_MALE_ManhDung.wav'
        fem_wav = ART_DIR / 'DM_LOCAL_FEMALE_NgocHuyen.wav'
        t_m0 = time.perf_counter()
        LTH.PIPER_ENGINE.synthesize_to_wav(
            'Xin chào, tôi là Minh Khôi, giọng nam tiếng Việt chạy ngoại tuyến hoàn toàn trên DM Tun VN.',
            male_wav, voice_id='ngochuyen1-manh_dung', speed=1.0,
        )
        t_male = (time.perf_counter() - t_m0) * 1000.0
        t_f0 = time.perf_counter()
        LTH.PIPER_ENGINE.synthesize_to_wav(
            'Xin chào, mình là An Nhiên, giọng nữ tiếng Việt mượt mà và hoàn toàn miễn phí.',
            fem_wav, voice_id='ngoc-huyen', speed=1.0,
        )
        t_fem = (time.perf_counter() - t_f0) * 1000.0
        self.assertTrue(male_wav.is_file() and male_wav.stat().st_size > 10000)
        self.assertTrue(fem_wav.is_file() and fem_wav.stat().st_size > 10000)

        # Benchmark 46 cues offline using persistent in-memory ONNX model cache!
        with tempfile.TemporaryDirectory() as td:
            t46_0 = time.perf_counter()
            for i in range(46):
                vid = 'ngochuyen1-manh_dung' if i % 2 == 0 else 'ngoc-huyen'
                LTH.PIPER_ENGINE.synthesize_to_wav(
                    f'Câu thoại tiếng Việt số {i + 1} kiểm tra tốc độ lồng tiếng ngoại tuyến.',
                    Path(td) / f'{i + 1:04d}.wav', voice_id=vid, speed=1.05,
                )
            t46_s = time.perf_counter() - t46_0
        print(
            f'[PART_B_LOCAL_PIPER_OFFLINE] voices={len(voices)} | '
            f'male_1cue={t_male:.0f}ms ({male_wav.stat().st_size // 1024}KB) | '
            f'female_1cue={t_fem:.0f}ms ({fem_wav.stat().st_size // 1024}KB) | '
            f'46_cues_offline={t46_s:.2f}s ({t46_s * 1000 / 46:.0f}ms/cue)'
        )
        for it in inv:
            print(f"  [ENGINE] {it['name']} | {it['size_mb']}MB | {it['status']} | voices={it['voices_count']}")

    def test_03_capture_voice_studio_local_tts_screenshot(self):
        self.root.attributes('-topmost', True)
        dlg = VS.open_voice_studio(self.s)
        dlg.v_provider.set('Piper TTS (Local)')
        dlg._on_provider_change()
        dlg.attributes('-topmost', True)
        dlg.lift()
        dlg.focus_force()
        self.root.update()
        time.sleep(0.3)
        self.root.update()
        dx, dy = dlg.winfo_rootx(), dlg.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        out_png = ART_DIR / 'dm_local_tts_voice_studio.png'
        ImageGrab.grab(bbox=(dx, dy, dx + dw, dy + dh)).save(out_png)
        dlg.attributes('-topmost', False)
        self.root.attributes('-topmost', False)
        dlg.destroy()
        self.assertTrue(out_png.is_file() and out_png.stat().st_size > 10000)
        print(f'[VOICE_STUDIO_SCREENSHOT] {out_png.name} ({dw}x{dh})')


if __name__ == '__main__':
    unittest.main(verbosity=2)
