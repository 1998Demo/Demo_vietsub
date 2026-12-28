"""Comprehensive verification for TunVN v4.9.0 TTS Upgrade (KorvaTTS, VieNeu V3, Kokoro, Two-Tier Cache, Diagnostics)."""
from array import array
import math
from pathlib import Path
import queue
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import wave

import channels
import local_tts_hub as LTH
import studio_core as C
import tts_diagnostics as TD
import vn_tts_normalizer as VTN
import voice_studio as VS


def _write_test_wav(path: Path, dur_ms=1100, sr=24000, freq=320.0):
    n = int(sr * dur_ms / 1000)
    samples = array('h', [int(14000 * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)])
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


class TestTTSUpgradeV490(unittest.TestCase):
    def test_01_error_classification_and_non_retryable(self):
        cases = [
            ('Nội dung trống', 'EMPTY_TEXT'),
            ('Chưa cài môi trường korva', 'MODEL_NOT_FOUND'),
            ('CUDA out of memory', 'GPU_OUT_OF_MEMORY'),
            ('HTTP 429 rate limit exceeded', 'RATE_LIMIT'),
            ('Request timed out', 'NETWORK_TIMEOUT'),
            ('FFmpeg atempo failed', 'FFMPEG_ERROR'),
            ('Không phát hiện tín hiệu giọng', 'EMPTY_AUDIO'),
        ]
        for msg, expected in cases:
            code, _ = TD.classify_tts_error(msg)
            self.assertEqual(code, expected, f'{msg} -> {code}')
        self.assertIn('MODEL_NOT_FOUND', TD.NON_RETRYABLE_CODES)
        self.assertIn('GPU_OUT_OF_MEMORY', TD.NON_RETRYABLE_CODES)
        self.assertIn('RATE_LIMIT', TD.NON_RETRYABLE_CODES)

    def test_02_text_normalization_1000_cues_and_overlap_detection(self):
        self.assertIn('tỷ', VTN.normalize_vn_tts_text('5.000 tỷ').lower())
        self.assertIn('phần trăm', VTN.normalize_vn_tts_text('100%').lower())
        t0 = time.perf_counter()
        for i in range(1000):
            s = VTN.normalize_vn_tts_text(f'Câu {i}: giá 5.000 tỷ, đạt 100%, chạy 5 km!')
            self.assertTrue(len(s) > 0)
        norm_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(norm_ms, 800.0, f'1000-cue normalization too slow: {norm_ms:.1f}ms')

        # Overlap detection
        res = [
            {'cue': {'id': 'c1', 'a': 0, 'b': 1000}, 'dur_ms': 1400},
            {'cue': {'id': 'c2', 'a': 1100, 'b': 2200}, 'dur_ms': 900},
        ]
        ov = TD.detect_audio_overlaps(res)
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0][0], 'c1')

    def test_03_38_cues_partial_failure_exact_84_2_pct_retry_and_corrupt_cache(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            raw_dir = td_p / 'raw'
            timed_dir = td_p / 'timed'
            out_root = td_p / 'out'
            cues = [
                C.clip('S2', i * 2000, i * 2000 + 1600, f'Xin chào câu số {i + 1}, giá 5.000 tệ!', pair=f'p{i}', role='NV2' if i % 2 else 'NV1')
                for i in range(38)
            ]
            bad_ids = set(range(25, 33))  # 8 failing cues out of 38
            batch_calls = []

            def fake_generate(k, jobs, folder, log=None, cancel_ev=None):
                self.assertEqual(k, 'korva')
                batch_calls.append([j['id'] for j in jobs])
                errs = {}
                for j in jobs:
                    jid = int(j['id'])
                    if jid in bad_ids:
                        errs[str(jid)] = 'NETWORK_TIMEOUT: simulated transient failure'
                    else:
                        _write_test_wav(Path(folder) / f'{jid:04}.wav', dur_ms=1200)
                return errs

            ui = SimpleNamespace(
                m={'file': '', 'dur': 90000, 'clips': list(cues), 'locked': [], 'hidden': []},
                q=queue.Queue(),
                mark=lambda *a, **kw: None,
                draw=lambda: None,
                inspector=lambda: None,
                status=lambda _s: None,
                refresh=lambda *_a: None,
                peaks=lambda _p: None,
                playing=False,
                keys={},
            )
            cfg = {
                'src_track': 'S2', 'scope': 'Toàn bộ phụ đề',
                'provider': 'KorvaTTS (Local)', 'model': 'korvatts-vi-local',
                'dual_voice': True, 'voice_main': 'hoang_nam',
                'voice_male': 'hoang_nam', 'voice_female': 'khanh_vy',
                'speed': 1.0, 'pitch': 0.0, 'emotion': 'Bình thường',
                'auto_emotion': False, 'genre': 'Ngôn tình', 'threads': '1',
                'merge_track': True, 'vol_orig': 10, 'vol_dub': 100,
                'sync_mode': '', 'orig_audio_mode': VS.ORIG_AUDIO_MODES[0],
            }

            pct_at_32 = []
            done_rep = []

            def on_prog(_st, pct, _txt, st_dict):
                if st_dict.get('done') == 32:
                    pct_at_32.append(pct)

            with patch.object(TD, 'RAW_CACHE_DIR', raw_dir), \
                 patch.object(TD, 'TIMED_CACHE_DIR', timed_dir), \
                 patch.object(VS, 'TTS_OUT_ROOT', out_root), \
                 patch.object(channels, 'backend_status', return_value={'installed': True, 'status': 'Sẵn sàng', 'size_mb': 120.0, 'voices': channels.VOICES['korva']}), \
                 patch.object(channels, 'generate', side_effect=fake_generate):

                # Run 1: 38 cues, 8 fail -> 30 succeed, 32/38 reports exact 84.2% (NOT 77%!)
                runner1 = VS.VoiceStudioRunner(ui, cfg, cues, on_progress=on_prog, on_done=lambda r: done_rep.append(r), on_error=lambda e: self.fail(f'Runner1 err: {e}'))
                runner1._run()
                while not ui.q.empty():
                    ui.q.get_nowait()()
                self.assertTrue(pct_at_32 and abs(pct_at_32[0] - 84.2) < 0.2, f'Expected 84.2% at 32/38, got {pct_at_32}')
                self.assertEqual(len(batch_calls), 1, 'KorvaTTS MUST run 1 single batch worker, NOT 38 subprocesses!')
                self.assertEqual(done_rep[-1]['written'], 30)
                self.assertEqual(done_rep[-1]['failed'], 8)

                # Run 2: Retry all 38 with bad cleared -> 30 hit cache, ONLY 8 sent to worker!
                bad_ids.clear()
                runner2 = VS.VoiceStudioRunner(ui, cfg, cues, on_done=lambda r: done_rep.append(r))
                runner2._run()
                while not ui.q.empty():
                    ui.q.get_nowait()()
                self.assertEqual(len(batch_calls[-1]), 8, f'Expected only 8 uncached cues, got {len(batch_calls[-1])}')
                self.assertEqual(done_rep[-1]['written'], 38)
                self.assertEqual(done_rep[-1]['failed'], 0)
                self.assertEqual(done_rep[-1]['cached'], 30)

                # Run 3: Corrupt BOTH timed & raw cache for cue #1 -> auto-heals ONLY that 1 cue!
                c0 = cues[0]
                dub0 = VTN.normalize_vn_tts_text(c0['text'])
                rk0 = TD.build_raw_cache_key(dub0, cfg['provider'], cfg['model'], 'v1', 'hoang_nam', 'vi-VN', 1.0, 0.0, 'Bình thường', 'Ngôn tình')
                tk0 = TD.build_timed_cache_key(rk0, max(200, c0['b'] - c0['a']), '')
                (timed_dir / f'{tk0}.wav').write_bytes(b'')
                (raw_dir / f'{rk0}.wav').write_bytes(b'BAD')
                runner3 = VS.VoiceStudioRunner(ui, cfg, cues, on_done=lambda r: done_rep.append(r))
                runner3._run()
                while not ui.q.empty():
                    ui.q.get_nowait()()
                self.assertEqual(len(batch_calls), 3)
                self.assertEqual(len(batch_calls[-1]), 1, f'Expected 1 regenerated cue, got {len(batch_calls[-1])}')
                self.assertEqual(done_rep[-1]['written'], 38)
                self.assertEqual(done_rep[-1]['failed'], 0)

    def test_04_real_vieneu_offline_synthesis_benchmark(self):
        if not LTH.VIENEU_ENGINE.is_available():
            self.skipTest('VieNeu V3 not installed on this machine')
        with tempfile.TemporaryDirectory() as td:
            out_wav = Path(td) / 'vn3_bench.wav'
            t0 = time.perf_counter()
            VS.synthesize_one_cue(
                None, 'Chỉ 5.000 tệ đấy! Đạt 100% chất lượng.', 'VieNeu-TTS v3 (Local)',
                'pnnbao-ump/VieNeu-TTS-v3-Turbo (ONNX 48kHz)', 'Hải Đăng', out_wav,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            ok, dur_ms, err = TD.validate_wav_integrity(out_wav)
            self.assertTrue(ok, f'VieNeu output invalid: {err}')
            rtf = dt_ms / max(1.0, float(dur_ms))
            print(f'[REAL_VIENEU_BENCH] dur={dur_ms}ms | infer={dt_ms:.0f}ms | RTF={rtf:.2f}x')


if __name__ == '__main__':
    unittest.main()
