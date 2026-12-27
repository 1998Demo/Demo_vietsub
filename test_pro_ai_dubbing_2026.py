"""Real End-to-End Verification Suite for DM Tun VN Professional AI Dubbing Engine (§28)."""
import tempfile
import time
import unittest
import wave
from pathlib import Path

import local_tts_hub as LTH
import vn_tts_normalizer as VTN
import voice_studio as VS


class TestProAIDubbing2026(unittest.TestCase):

    def test_01_vn_pronunciation_normalizer(self):
        self.assertIn('một nghìn chín trăm chín mươi tám', VTN.normalize_vn_tts_text('Năm 1998'))
        self.assertIn('mười triệu đồng', VTN.normalize_vn_tts_text('10 triệu đồng'))
        self.assertIn('hai mươi lăm ki-lô-mét', VTN.normalize_vn_tts_text('25 km'))
        self.assertIn('ba phẩy năm tỷ', VTN.normalize_vn_tts_text('3,5 tỷ'))
        self.assertEqual(VTN.normalize_vn_tts_text('{\\an8}<b>Xin chào</b> #FF0000 [laugh]'), 'Xin chào')
        ph = VTN.normalize_vn_tts_text('Gọi 0912345678 ngay')
        self.assertIn('không chín một hai', ph)

    def test_02_10_tunvn_brand_presets_and_inventory(self):
        self.assertEqual(len(LTH.TUNVN_VOICE_PRESETS), 10)
        inv = {x['id']: x for x in LTH.get_local_engines_inventory()}
        self.assertIn('vieneu', inv)
        self.assertIn('supertonic3', inv)
        self.assertIn('piper', inv)
        self.assertTrue(inv['vieneu']['ready'], f"VieNeu not ready: {inv['vieneu']}")
        self.assertTrue(inv['piper']['ready'], f"Piper not ready: {inv['piper']}")

    def test_03_anti_json_and_cache_isolation(self):
        ok_j, _, _ = VS.validate_tts_text('{"cueId":"1","translatedText":"abc"}')
        self.assertFalse(ok_j)
        ok_cjk, _, _ = VS.validate_tts_text('今天天气真好')
        self.assertFalse(ok_cjk)
        # Changing female voice does NOT change male cache key (TEST 06)
        k_m1 = VS.build_tts_cache_key('Anh đợi em', 'VieNeu-TTS v3 (Local)', 'v3', 'Xuân Vĩnh', 'Nam', 1.0, 0.0, 'Bình thường', 'Ngôn tình')
        k_m2 = VS.build_tts_cache_key('Anh đợi em', 'VieNeu-TTS v3 (Local)', 'v3', 'Xuân Vĩnh', 'Nam', 1.0, 0.0, 'Bình thường', 'Ngôn tình')
        k_f1 = VS.build_tts_cache_key('Em tới ngay', 'VieNeu-TTS v3 (Local)', 'v3', 'Trúc Ly', 'Nữ', 1.0, 0.0, 'Bình thường', 'Ngôn tình')
        k_f2 = VS.build_tts_cache_key('Em tới ngay', 'VieNeu-TTS v3 (Local)', 'v3', 'Ngọc Linh', 'Nữ', 1.0, 0.0, 'Bình thường', 'Ngôn tình')
        self.assertEqual(k_m1, k_m2)
        self.assertNotEqual(k_f1, k_f2)

    def test_04_real_offline_vieneu_v3_turbo_male_and_female_48khz(self):
        voices = LTH.VIENEU_ENGINE.scan_voices()
        self.assertGreaterEqual(len(voices), 14)
        with tempfile.TemporaryDirectory() as td:
            w_m = Path(td) / 'male.wav'
            w_f = Path(td) / 'female.wav'
            t0 = time.perf_counter()
            _, sr_m = LTH.VIENEU_ENGINE.synthesize_to_wav(
                VTN.normalize_vn_tts_text('Năm 1998, anh đã đi 25 km để gặp em.'),
                w_m, voice_id='Xuân Vĩnh',
            )
            t_m = time.perf_counter() - t0
            t1 = time.perf_counter()
            _, sr_f = LTH.VIENEU_ENGINE.synthesize_to_wav(
                VTN.normalize_vn_tts_text('Xin chào, mình là trợ lý giọng đọc của TunVN.'),
                w_f, voice_id='Trúc Ly',
            )
            t_f = time.perf_counter() - t1

            self.assertEqual(sr_m, 48000)
            self.assertEqual(sr_f, 48000)
            with wave.open(str(w_m), 'rb') as wf:
                dur_m = wf.getnframes() / float(wf.getframerate())
            with wave.open(str(w_f), 'rb') as wf:
                dur_f = wf.getnframes() / float(wf.getframerate())
            self.assertGreater(dur_m, 1.0)
            self.assertGreater(dur_f, 1.0)
            print(
                f'[VIENEU_V3_TURBO_PASS] voices={len(voices)} | sr=48000Hz | '
                f'init={LTH.VIENEU_ENGINE._init_elapsed_s:.2f}s | '
                f'male={dur_m:.2f}s in {t_m:.2f}s (RTF={t_m/dur_m:.2f}x) | '
                f'female={dur_f:.2f}s in {t_f:.2f}s (RTF={t_f/dur_f:.2f}x)'
            )

    def test_05_real_offline_piper_synthesis(self):
        with tempfile.TemporaryDirectory() as td:
            w = Path(td) / 'piper.wav'
            t0 = time.perf_counter()
            LTH.PIPER_ENGINE.synthesize_to_wav('Xin chào DM Tun VN.', w, voice_id='ngoc-huyen')
            el = time.perf_counter() - t0
            self.assertTrue(w.is_file() and w.stat().st_size > 2000)
            print(f'[PIPER_OFFLINE_PASS] size={w.stat().st_size}B | elapsed={el*1000:.0f}ms')


if __name__ == '__main__':
    unittest.main()
