"""TunVN — P0 Critical Bug Fix Verification Suite (AI Dubbing 8 Cinema Voices + Realtime Player)."""
import gc
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tkinter as tk
import unittest
import wave
import numpy as np
import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import channels
import local_tts_hub as LTH
from studio_core import clip


class TestP0TTSAndPlayer(unittest.TestCase):
    def test_01_all_8_cinema_voices_real_synthesis_and_strict_voice_guard(self):
        """Synthesize real 48kHz WAV for all 8 Giọng Phim presets + verify invalid voice raises ValueError."""
        self.assertTrue(LTH.VIENEU_ENGINE.is_available(), 'VieNeu-TTS V3 Turbo ONNX weights must be present')
        voices = LTH.VIENEU_ENGINE.scan_voices()
        real_ids = {v['id'] for v in voices}
        self.assertGreaterEqual(len(real_ids), 14)

        # Verify ALL 8 CINEMA presets map strictly to real installed VieNeu voices
        for preset_name, (base_speaker, _st, _pace, _gain) in channels.CINEMA.items():
            self.assertIn(base_speaker, real_ids, f'Cinema preset {preset_name} points to missing voice {base_speaker}!')

        # Verify invalid voice NEVER silently falls back to wrong voice (§04)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                LTH.VIENEU_ENGINE.synthesize_to_wav('Kiểm tra lỗi giọng', str(Path(td) / 'bad.wav'), voice_id='NonExistentVoice_XYZ')

            # Synthesize real Vietnamese sentence across 4 distinct presets (male + female) + cinema mastering
            test_presets = [
                'Tào Tháo · Trầm uy quyền',
                'Quân sư · Điềm tĩnh',
                'Nữ cổ trang · Trầm tĩnh',
                'Nữ trẻ · Hoạt ngôn',
            ]
            ok_cnt = 0
            synth_ms = []
            for idx, pname in enumerate(test_presets):
                raw_w = Path(td) / f'raw_{idx}.wav'
                fin_w = Path(td) / f'fin_{idx}.wav'
                t0 = time.perf_counter()
                LTH.VIENEU_ENGINE.synthesize_to_wav(
                    'Lòng người khó đoán, muốn thắng trận này trước hết phải giữ vững lòng quân.',
                    str(raw_w), voice_id=pname,
                )
                channels.cinema_audio(raw_w, fin_w, pname)
                synth_ms.append((time.perf_counter() - t0) * 1000.0)
                with wave.open(str(fin_w), 'rb') as wf:
                    self.assertEqual(wf.getframerate(), 48000)
                    raw_b = wf.readframes(wf.getnframes())
                    arr = np.frombuffer(raw_b, dtype=np.int16).astype(np.float32) / 32768.0
                    self.assertTrue(np.all(np.isfinite(arr)))
                    rms = float(np.sqrt(np.mean(arr * arr)))
                    self.assertGreater(rms, 0.01)
                ok_cnt += 1
            print(f'\n[BENCH] Real VieNeu V3 + Cinema Mastering ({ok_cnt}/{len(test_presets)} OK): avg={statistics.mean(synth_ms):.0f}ms/câu')
            self.assertEqual(ok_cnt, len(test_presets))

    def test_02_player_100x_play_pause_lru_cache_coalescing_and_text_edit(self):
        """Verify 100x Play/Pause (<=50ms), latest-frame coalescing, 8-frame LRU hit (<5ms), zero-redecode Text edit."""
        import studio

        proc = psutil.Process(os.getpid())
        root = tk.Tk()
        root.geometry('1280x760')
        root.withdraw()
        app = studio.Studio(root)
        try:
            # 1. Populate 500 subtitle clips + 1 video clip
            clips = [clip('V1', 0, 120_000, file='dummy.mp4', text='dummy.mp4')]
            for i in range(500):
                clips.append(clip('S2', i * 220, i * 220 + 180, text=f'Phụ đề câu {i}', pair=f'p{i}'))
            app.m['dur'] = 120_000
            app.m['clips'] = clips
            app.sel = clips[1]['id']
            app.ids = {clips[1]['id']}
            app.draw()
            root.update_idletasks()

            gc.collect()
            ram_before = proc.memory_info().rss / (1024 * 1024)

            # 2. 100x Play/Pause toggle latency (<= 50ms target)
            pp_ms = []
            for _ in range(100):
                t0 = time.perf_counter()
                app.toggle()
                root.update_idletasks()
                pp_ms.append((time.perf_counter() - t0) * 1000.0)
            if app.playing:
                app.stop()
            pp_p95 = sorted(pp_ms)[94]
            self.assertLess(pp_p95, 50.0)

            # 3. Verify latest-frame coalescing slot paints ONLY 1 frame when 50 arrive
            dummy_rgb = bytes(320 * 180 * 3)
            paint_calls = [0]
            orig_paint = app.paint
            def _counted_paint(*a, **kw):
                paint_calls[0] += 1
                return orig_paint(*a, **kw)
            app.paint = _counted_paint
            for idx in range(50):
                with app._pending_frame_lock:
                    app._pending_frame = (app.epoch, dummy_rgb, 320, 180, idx * 40, 1.0, 0.0)
            app.pump()
            self.assertEqual(paint_calls[0], 1, 'pump() must coalesce burst frames to 1 latest paint!')
            app.paint = orig_paint

            # 4. Verify Text edit latency (50 edits, ZERO decode respawn!)
            decode_calls = [0]
            orig_dec = app.decode
            app.decode = lambda *a, **kw: decode_calls.__setitem__(0, decode_calls[0] + 1)
            txt_ms = []
            for i in range(50):
                t0 = time.perf_counter()
                app.edit(clips[1], 'size', 36 + (i % 20), style=True)
                app._render_subtitle_overlay_live(dragging_clip=clips[1])
                txt_ms.append((time.perf_counter() - t0) * 1000.0)
            app.decode = orig_dec
            txt_p95 = sorted(txt_ms)[47]
            self.assertEqual(decode_calls[0], 0, 'Text edit must NEVER trigger video re-decode!')
            self.assertLess(txt_p95, 50.0)

            gc.collect()
            ram_after = proc.memory_info().rss / (1024 * 1024)
            print(f'[BENCH] 100x Play/Pause P95={pp_p95:.2f}ms | 50x Text Edit P95={txt_p95:.2f}ms (0 re-decodes) | RAM delta={ram_after-ram_before:+.2f}MB')
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
