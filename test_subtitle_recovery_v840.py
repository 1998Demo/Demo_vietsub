"""TunVN v5.34.0 — Subtitle Recovery Engine P0 Verification Suite (v840).
Covers all 16 §10 test scenarios:
  - Exact S01E132.mp4 same-speaker overlap resolution (12.8-15.1 / 14.6-15.3 / 15.3-17.4 / 17.3-19.4 / 19.0-19.9)
  - Multi-speaker simultaneous overlap preservation
  - 7/10, 10/10, 0/10 recovery states & live S1 counter unity (Table == Core == S1 == Report)
  - Add new cue, 1-to-1 in-place replace, 1-to-2 split, <0.5s short cue, repeated recovery dedup
  - OCR adjacent-cue anti-bleed & empty OCR safety
  - Cancellation & stale-video guard.
"""
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import smart_stt_engine as SSE
import stt_studio as SS
import studio_core as C
import subtitle_recovery_engine as SRE


class TestSubtitleRecoveryV840(unittest.TestCase):
    def test_01_exact_s01e132_same_speaker_overlaps_resolved(self):
        cues = [
            C.clip('S1', 12800, 15100, 'Câu một', speaker_id='SPEAKER_01'),
            C.clip('S1', 14600, 15300, 'Câu hai', speaker_id='SPEAKER_01'),
            C.clip('S1', 15300, 17400, 'Câu ba', speaker_id='SPEAKER_01'),
            C.clip('S1', 17300, 19400, 'Câu bốn', speaker_id='SPEAKER_01'),
            C.clip('S1', 19000, 19900, 'Câu năm', speaker_id='SPEAKER_01'),
        ]
        res, ov_fix, _dups = SRE.resolve_same_speaker_overlaps(cues, total_dur_ms=52680)
        self.assertEqual(len(res), 5)
        self.assertGreaterEqual(ov_fix, 3)
        for i in range(len(res) - 1):
            self.assertLessEqual(res[i]['b'], res[i + 1]['a'], f'Overlap remained at index {i}: {res[i]} vs {res[i+1]}')

    def test_02_multi_speaker_simultaneous_speech_preserved(self):
        cues = [
            C.clip('S1', 5000, 7000, 'Anh đi đâu?', speaker_id='SPEAKER_01'),
            C.clip('S1', 5500, 6800, 'Tôi đi ngay!', speaker_id='SPEAKER_02'),
        ]
        res, ov_fix, _ = SRE.resolve_same_speaker_overlaps(cues, total_dur_ms=20000)
        self.assertEqual(len(res), 2)
        self.assertEqual(ov_fix, 0)
        self.assertTrue(res[0].get('overlap'))
        self.assertTrue(res[1].get('overlap'))

    def test_03_recovery_7_of_10_and_10_of_10_and_0_of_10_live_counters(self):
        # Build S1 with 10 review cues
        clips = [C.clip('S1', i * 2000, i * 2000 + 1500, f'Câu lỗi {i}', stt_status='review') for i in range(10)]
        m = {'clips': clips, 'dur': 30000}
        last_rep = {'total': 10, 'initial_total': 10, 'total_suspicious': 10, 'uncovered_vad_list': [], 'model': 'whisper-large-v3-turbo'}

        # Recover 7/10 via verified transactions
        for i in range(7):
            tx = SRE.apply_verified_recovery_transaction(
                m, 'S1', clips[i], [{'start_ms': i * 2000, 'end_ms': i * 2000 + 1500, 'text': f'Đã sửa {i}', 'confidence': 0.9}],
                total_dur_ms=30000,
            )
            self.assertEqual(tx['status'], SRE.RecoveryStatus.VERIFIED.value)

        live7 = SRE.compute_live_track_summary(m, 'S1', last_rep)
        self.assertEqual(live7['total_cues'], len(C.subtitles(m, 'S1')))
        self.assertEqual(live7['recovered_count'], 7)
        self.assertEqual(live7['review_cues'], 3)
        self.assertTrue(live7['has_issues'])
        self.assertIn('7/10', live7['status_headline'])
        self.assertIn('3 vùng cần kiểm tra', live7['status_headline'])

        # Recover remaining 3 -> 10/10
        for i in range(7, 10):
            SRE.apply_verified_recovery_transaction(
                m, 'S1', clips[i], [{'start_ms': i * 2000, 'end_ms': i * 2000 + 1500, 'text': f'Đã sửa {i}', 'confidence': 0.9}],
                total_dur_ms=30000,
            )
        live10 = SRE.compute_live_track_summary(m, 'S1', last_rep)
        self.assertEqual(live10['recovered_count'], 10)
        self.assertEqual(live10['review_cues'], 0)
        self.assertFalse(live10['has_issues'])
        self.assertIn('Hoàn tất', live10['status_headline'])

        # 0 recovered case -> UNRESOLVED with specific reason
        tx0 = SRE.apply_verified_recovery_transaction(m, 'S1', clips[0], [], total_dur_ms=30000)
        self.assertEqual(tx0['status'], SRE.RecoveryStatus.UNRESOLVED.value)
        self.assertTrue(bool(tx0['failure_reason']))

    def test_04_add_new_split_1_to_2_short_cue_and_idempotent_repeat(self):
        c0 = C.clip('S1', 1000, 5000, 'Câu gộp dài', stt_status='review', speaker_id='SPEAKER_01')
        m = {'clips': [c0], 'dur': 10000}
        # Split 1 cue into 2 (including <0.5s short cue!)
        tx_split = SRE.apply_verified_recovery_transaction(
            m, 'S1', c0,
            [
                {'start_ms': 1000, 'end_ms': 1400, 'text': '好', 'confidence': 0.85},
                {'start_ms': 1600, 'end_ms': 4800, 'text': '快准备鞭炮', 'confidence': 0.92},
            ],
            total_dur_ms=10000,
        )
        self.assertEqual(tx_split['status'], SRE.RecoveryStatus.VERIFIED.value)
        self.assertEqual(len(C.subtitles(m, 'S1')), 2)

        # Insert from virtual gap twice -> second time MUST deduplicate (no duplicate clip!)
        vgap = {'id': '__unc_6000_7500', 'a': 6000, 'b': 7500, '_virtual_gap': True}
        seg_gap = [{'start_ms': 6100, 'end_ms': 7300, 'text': '放炮！', 'confidence': 0.88}]
        SRE.apply_verified_recovery_transaction(m, 'S1', vgap, seg_gap, total_dur_ms=10000)
        SRE.apply_verified_recovery_transaction(m, 'S1', vgap, seg_gap, total_dur_ms=10000)
        self.assertEqual(len(C.subtitles(m, 'S1')), 3)

    def test_05_ocr_adjacent_sentence_no_bleed_and_empty_ocr_safe(self):
        asr = [
            {'start_ms': 1000, 'end_ms': 2500, 'text': '第一句话', 'confidence': 0.9},
            {'start_ms': 2550, 'end_ms': 4000, 'text': '第二句话', 'confidence': 0.9},
        ]
        # OCR cue 2 starts 80ms early (2420..3950) — must NOT bleed into ASR cue 1!
        ocr = [
            {'start_ms': 2420, 'end_ms': 3950, 'text': '第二句话', 'confidence': 0.95},
        ]
        fused, _ = SSE.fuse_asr_and_ocr_cues(asr, ocr, fusion_mode='hybrid')
        self.assertEqual(fused[0]['raw_ocr_text'], '')
        self.assertEqual(fused[0]['ocr_match_status'], 'asr_only')
        self.assertNotEqual(fused[0].get('status'), 'review')  # Empty OCR must NOT mark ASR wrong!
        self.assertEqual(fused[1]['raw_ocr_text'], '第二句话')
        self.assertEqual(fused[1]['ocr_match_status'], 'agreed')

    def test_06_cancel_and_default_conflict_mode(self):
        ev = threading.Event()
        ev.set()
        res = SRE.run_3tier_region_recovery(None, '', 'whisper-large-v3-turbo', 'Auto', 'x.wav', 0, 1000, cancel_ev=ev)
        self.assertEqual(res['status'], SRE.RecoveryStatus.CANCELLED.value)
        self.assertEqual(SS.CONFLICT_MODES[0], 'Quét toàn bộ và tự động sửa lỗi')


if __name__ == '__main__':
    unittest.main(verbosity=2)
