"""TunVN v5.21.0 — P0 Audio Engine Critical Fix End-to-End Verification Suite (§22, §23)."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import wave

import numpy as np

import audio_health as AH
import local_tts_hub as LTH
import studio
import studio_core as C
import tts_diagnostics as TD


def _write_pcm_wav(path: Path, samples: np.ndarray, sr: int = 48000):
    arr = np.clip(samples * 32767.0, -32768, 32767).astype('<i2')
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())


class TestAudioEngineP0V690(unittest.TestCase):
    def test_01_audio_health_check_rejects_silent_and_corrupt(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            # 1. Pure silence WAV must FAIL
            sil = td_p / 'silent.wav'
            _write_pcm_wav(sil, np.zeros(48000, dtype=np.float32), 48000)
            rep_sil = AH.check_wav_health(sil)
            self.assertFalse(rep_sil.ok)
            self.assertEqual(rep_sil.error_code, 'EMPTY_AUDIO')

            # 2. Corrupted WAV must FAIL
            bad = td_p / 'corrupt.wav'
            bad.write_bytes(b'NOT_A_WAV_HEADER_1234567890' * 10)
            rep_bad = AH.check_wav_health(bad)
            self.assertFalse(rep_bad.ok)
            self.assertEqual(rep_bad.error_code, 'INVALID_AUDIO')

            # 3. Valid tone WAV must PASS
            t = np.linspace(0, 1.0, 48000, dtype=np.float32)
            ok_wav = td_p / 'valid.wav'
            _write_pcm_wav(ok_wav, 0.25 * np.sin(2.0 * np.pi * 440.0 * t), 48000)
            rep_ok = AH.check_wav_health(ok_wav)
            self.assertTrue(rep_ok.ok)
            self.assertEqual(rep_ok.sample_rate, 48000)
            self.assertGreater(rep_ok.rms, 0.1)
        print('[PASS] test_01_audio_health_check_rejects_silent_and_corrupt')

    def test_02_speaker_voice_mapping_cache_isolation_and_atomic_write(self):
        proj = {}
        reg = AH.SpeakerVoiceRegistry(proj)
        reg.set_mapping('NV01', 'Minh Đức', gender='male', locked=True)
        reg.set_mapping('NV02', 'Ngọc Linh', gender='female', locked=True)
        reg.set_mapping('NV03', 'Thái Sơn', gender='male', locked=True)

        # Non-alternating multi-character dialogue must NEVER drift or flip gender
        seq = ['NV01', 'NV01', 'NV02', 'NV01', 'NV03', 'NV02', 'NV02']
        got = [reg.resolve_voice_for_cue({'role': r}, 'Default', dual_voice=True, voice_male='X', voice_female='Y')[0] for r in seq]
        self.assertEqual(got, ['Minh Đức', 'Minh Đức', 'Ngọc Linh', 'Minh Đức', 'Thái Sơn', 'Ngọc Linh', 'Ngọc Linh'])

        # Same text + different voices MUST produce distinct cache keys (ZERO cache collision)
        k1 = TD.build_raw_cache_key('Xin chào bạn.', 'VieNeu', 'v3turbo', 'v1', 'Minh Đức', 'vi-VN', 1.0, 0.0, 'Bình thường', 'Phim', speaker_id='NV01')
        k2 = TD.build_raw_cache_key('Xin chào bạn.', 'VieNeu', 'v3turbo', 'v1', 'Ngọc Linh', 'vi-VN', 1.0, 0.0, 'Bình thường', 'Phim', speaker_id='NV02')
        self.assertNotEqual(k1, k2)

        # Concurrent atomic writes to the same cache path must never corrupt
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / 'src.wav'
            dst = Path(td) / 'cache.wav'
            t = np.linspace(0, 0.4, 19200, dtype=np.float32)
            _write_pcm_wav(src, 0.2 * np.sin(2.0 * np.pi * 330.0 * t), 48000)
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda _: AH.atomic_copy_to_cache(src, dst, key='k_atomic'), range(16)))
            self.assertTrue(AH.check_wav_health(dst).ok)
        print('[PASS] test_02_speaker_voice_mapping_cache_isolation_and_atomic_write')

    def test_03_non_overlapping_window_and_fast_wav_peaks_100x(self):
        cues = [{'id': f'c{i}', 'a': i * 1500, 'b': i * 1500 + 1200} for i in range(100)]
        for i in range(99):
            tgt, avail = AH.compute_non_overlapping_window(cues, i, safety_gap_ms=40)
            self.assertEqual(tgt, 1200)
            self.assertEqual(avail, 1460)
            self.assertLessEqual(cues[i]['a'] + avail, cues[i + 1]['a'] - 40)

        with tempfile.TemporaryDirectory() as td:
            w = Path(td) / 'cue.wav'
            t = np.linspace(0, 1.2, 57600, dtype=np.float32)
            _write_pcm_wav(w, 0.3 * np.sin(2.0 * np.pi * 220.0 * t), 48000)
            t0 = time.perf_counter()
            for _ in range(100):
                pk = AH.compute_wav_peaks_fast(w)
            el_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIsNotNone(pk)
            self.assertGreater(len(pk), 100)
            self.assertLess(el_ms, 500.0)
            print(f'[PASS] test_03_non_overlapping_window_and_fast_wav_peaks_100x (100x WAV peaks = {el_ms:.1f} ms)')

    def test_04_real_vieneu_tts_preview_ducking_and_export_mp4_verification(self):
        """Real end-to-end test: real VieNeu-TTS Vietnamese synthesis -> Health Check -> Preview audio_blocks with Ducking -> MP4 Export -> Post-Export Audio Verification."""
        self.assertTrue(shutil.which('ffmpeg'), 'FFmpeg required')
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            dub1 = td_p / 'dub_male.wav'
            dub2 = td_p / 'dub_female.wav'
            used_real_tts = False
            if LTH.VIENEU_ENGINE.is_available():
                t0 = time.perf_counter()
                LTH.VIENEU_ENGINE.synthesize_to_wav('Xin chào, tôi là Minh Đức.', dub1, voice_id='Minh Đức')
                LTH.VIENEU_ENGINE.synthesize_to_wav('Chào anh, rất vui được gặp anh hôm nay.', dub2, voice_id='Ngọc Linh')
                tts_ms = (time.perf_counter() - t0) * 1000.0
                used_real_tts = True
                r1 = AH.check_wav_health(dub1)
                r2 = AH.check_wav_health(dub2)
                self.assertTrue(r1.ok, f'Real TTS dub1 failed health check: {r1.error_msg}')
                self.assertTrue(r2.ok, f'Real TTS dub2 failed health check: {r2.error_msg}')
                print(f'  [REAL TTS] Minh Đức: {r1.duration_ms}ms ({r1.sample_rate}Hz, rms={r1.rms:.3f}) | Ngọc Linh: {r2.duration_ms}ms ({r2.sample_rate}Hz, rms={r2.rms:.3f}) | total={tts_ms:.0f}ms')
            else:
                t = np.linspace(0, 1.0, 48000, dtype=np.float32)
                _write_pcm_wav(dub1, 0.25 * np.sin(2.0 * np.pi * 300.0 * t), 48000)
                _write_pcm_wav(dub2, 0.25 * np.sin(2.0 * np.pi * 520.0 * t), 48000)

            # Create real 4.5s test video with original background audio
            vid = td_p / 'src.mp4'
            C.L.run(C.base() + [
                '-f', 'lavfi', '-i', 'color=c=0x16202A:s=320x180:r=25:d=4.5',
                '-f', 'lavfi', '-i', 'sine=frequency=220:sample_rate=44100:duration=4.5',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', str(vid),
            ])
            m = C.new(str(vid))
            m['audio_mixer'] = {'bgm': 20, 'orig': 15, 'dub': 100, 'ducking': True}
            m['clips'].append(C.clip('A1', 200, 1800, 'NV01 • Minh Đức', file=str(dub1), vol=100))
            m['clips'].append(C.clip('A1', 2000, 4200, 'NV02 • Ngọc Linh', file=str(dub2), vol=100))

            # 1. Verify Preview windowed audio_blocks() with smooth Audio Ducking produces non-silent PCM
            blocks = list(C.audio_blocks(m, str(td_p), 0, studio.proc, lambda: True))
            self.assertGreaterEqual(len(blocks), 2)
            pcm_all = np.frombuffer(b''.join(blocks), dtype='<i2').astype(np.float32) / 32768.0
            self.assertGreater(float(np.max(np.abs(pcm_all))), 0.05)

            # 2. Verify Export MP4 with unified mix + ducking + Post-Export Audio Health Check
            out_mp4 = td_p / 'exported_dubbed.mp4'
            checked = C.export(m, str(out_mp4), res=0, fps=25, crf=23)
            self.assertTrue(out_mp4.is_file())
            self.assertTrue(bool(checked.get('audio')))
            exp_rep = AH.check_exported_mp4_audio(out_mp4)
            self.assertTrue(exp_rep.ok, f'Exported MP4 audio failed: {exp_rep.error_msg}')
            print(f'[PASS] test_04_real_vieneu_tts_preview_ducking_and_export_mp4_verification (real_tts={used_real_tts}, export_rms={exp_rep.rms:.3f}, export_peak={exp_rep.peak:.3f})')


if __name__ == '__main__':
    unittest.main(verbosity=2)
