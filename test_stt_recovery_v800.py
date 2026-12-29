"""TunVN • Smart STT Detection & Automatic Recovery Verification Suite (v8.00).
Reproduces and verifies the 25-second 1-char bug (00:18 -> 00:43 '优'), VAD masking prevention,
windowed recovery, short speech protection (<500ms & 1-char), internal silence detection,
cache anomaly rejection, and real-video hybrid OCR bottom-band probe."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

import smart_stt_engine as SSE
import stt_studio as SS
import studio_core as C

REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


class TestSTTRecoveryV800(unittest.TestCase):
    def test_01_reproduce_25s_single_char_bug_and_unmask_vad(self):
        # Exact bug from user report: 00:18.000 -> 00:43.000 '优' (25s single char!)
        cues = [
            {'start_ms': 1000, 'end_ms': 2800, 'text': '前面有一句话', 'confidence': 0.91},
            {'start_ms': 18000, 'end_ms': 43000, 'text': '优', 'confidence': 0.60},
            {'start_ms': 44000, 'end_ms': 46000, 'text': '后面还有一句话', 'confidence': 0.90},
        ]
        anoms = SSE.SubtitleQualityValidator.validate_cues(cues)
        self.assertEqual(len(anoms), 1, f'Expected exactly 1 anomaly, got {anoms}')
        a = anoms[0]
        self.assertEqual(a['cue_index'], 1)
        self.assertIn('STT_ABNORMAL_DURATION', a['codes'])
        self.assertIn('STT_LOW_TEXT_DENSITY', a['codes'])
        self.assertIn('STT_POSSIBLE_MISSING_SPEECH', a['codes'])
        self.assertTrue(a['severe'])

        # Verify find_missing_speech_regions does NOT let the 25s '优' clip mask VAD speech AND splits into 8-9s windows!
        vad_regions = [
            {'start_ms': 1000, 'end_ms': 2800, 'max_prob': 0.9, 'mean_prob': 0.8, 'rms': 0.08},
            {'start_ms': 19000, 'end_ms': 24000, 'max_prob': 0.92, 'mean_prob': 0.82, 'rms': 0.09},
            {'start_ms': 27000, 'end_ms': 35000, 'max_prob': 0.88, 'mean_prob': 0.78, 'rms': 0.08},
            {'start_ms': 37000, 'end_ms': 42000, 'max_prob': 0.91, 'mean_prob': 0.80, 'rms': 0.09},
            {'start_ms': 44000, 'end_ms': 46000, 'max_prob': 0.9, 'mean_prob': 0.8, 'rms': 0.08},
        ]
        targets = SSE.find_missing_speech_regions(vad_regions, cues, total_dur_ms=50000)
        abn_targets = [t for t in targets if t['kind'] == 'abnormal_cue']
        self.assertEqual(len(abn_targets), 1)
        wins = abn_targets[0]['windows']
        self.assertGreaterEqual(len(wins), 3, f'25s abnormal clip must split into >=3 overlapping windows, got {wins}')
        for w in wins:
            self.assertLessEqual(w['absolute_end_ms'] - w['absolute_start_ms'], 9000)
            self.assertGreaterEqual(w['decode_start_ms'], 0)
            self.assertLessEqual(w['decode_end_ms'], 50000)

    def test_02_03_short_speech_under_500ms_and_single_char_not_flagged_or_deleted(self):
        cues = [
            {'start_ms': 0, 'end_ms': 150, 'text': '啊', 'confidence': 0.78},
            {'start_ms': 400, 'end_ms': 700, 'text': '嗯', 'confidence': 0.80},
            {'start_ms': 1100, 'end_ms': 1550, 'text': '走!', 'confidence': 0.85},
            {'start_ms': 2000, 'end_ms': 2300, 'text': 'Ừ!', 'confidence': 0.82},
            {'start_ms': 2600, 'end_ms': 3000, 'text': 'Hả?', 'confidence': 0.79},
        ]
        self.assertEqual(SSE.SubtitleQualityValidator.validate_cues(cues), [])
        cleaned, _ = SSE.smart_clean_stt_cues(cues, enabled=True, protect_short=True, protect_interjections=True)
        self.assertEqual(len(cleaned), 5)

    def test_04_internal_silence_detected_inside_long_cue(self):
        # 5s cue with 2s of speech, 1.8s of silence, then 1.2s of speech
        probs = np.zeros(200, dtype=np.float32)  # 32ms per frame -> 6.4s
        probs[0:60] = 0.85      # 0..1.92s speech
        probs[60:120] = 0.05    # 1.92..3.84s silence (1.92s!)
        probs[120:160] = 0.85   # 3.84..5.12s speech
        cue = {'start_ms': 0, 'end_ms': 5120, 'text': 'Đây là một câu dài có khoảng im lặng ở giữa'}
        a = SSE.SubtitleQualityValidator.check_cue(cue, index=0, frame_probs=probs, frame_ms=32.0)
        self.assertIsNotNone(a)
        self.assertIn('STT_INTERNAL_SILENCE', a['codes'])

    def test_05_result_cache_refuses_abnormal_cues_and_supports_bypass(self):
        with tempfile.TemporaryDirectory() as td:
            cache = SSE.STTResultCache(Path(td))
            key = cache.make_key('video.mp4', 0, 0, 50000, 'whisper-large-v3-turbo', 'zh', SSE.DEFAULT_VAD_PARAMS)
            bad_cues = [{'start_ms': 18000, 'end_ms': 43000, 'text': '优'}]
            self.assertFalse(cache.put(key, bad_cues, 'zh'), 'Cache MUST reject abnormal 25s 1-char results!')
            good_cues = [{'start_ms': 1000, 'end_ms': 2500, 'text': '骨头没断'}]
            self.assertTrue(cache.put(key, good_cues, 'zh'))
            self.assertIsNotNone(cache.get(key, bypass=False))
            self.assertIsNone(cache.get(key, bypass=True), 'bypass=True must skip cached result!')

    def test_06_scan_track_anomalies_marks_s1_clips_for_recovery(self):
        m = {'clips': [
            C.clip('S1', 0, 1500, '你好'),
            C.clip('S1', 18000, 43000, '优'),
        ]}
        anoms = SS.scan_track_anomalies(m, track='S1')
        self.assertEqual(len(anoms), 1)
        self.assertEqual(m['clips'][1]['stt_status'], 'review')
        self.assertIn('Thời lượng', m['clips'][1]['stt_reason'])

    def test_07_real_video_hybrid_ocr_bottom_band_probe(self):
        if not REAL_SAMPLE.is_file():
            self.skipTest('Real sample video not found')
        res = SSE.probe_hardsub_changes_in_region(str(REAL_SAMPLE), 0, 10000, sample_fps=1.5)
        self.assertTrue(res['available'])
        self.assertGreaterEqual(res['changes'], 0)


if __name__ == '__main__':
    unittest.main()
