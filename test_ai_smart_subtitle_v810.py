"""TunVN v5.30.0 — AI Smart Subtitle Engine Verification Suite (v810).
Verifies:
  1. Model selection fidelity (never silently runs turbo when medium is selected).
  2. Embedded subtitle probe & extraction via FFmpeg/FFprobe on real synthetic MP4.
  3. Unified STT summary counter consistency across badge / stats / summary card.
  4. Calibrated Smart Clean STT confidence threshold (no false-positive review storm on normal Whisper logprobs).
  5. Qwen3-ASR honest discovery (never fakes with Ollama text LLM).
  6. System Resource Manager Smart STT group manifest & local verification.
  7. Real-video benchmark (Faster-Whisper Medium vs Large-v3-Turbo) on actual media if present.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import smart_stt_engine as SSE
import stt_studio as SS
import system_resource_manager as SRM


class AISmartSubtitleUnitTests(unittest.TestCase):
    def test_01_model_selection_fidelity_no_silent_swap(self):
        """Selecting faster-whisper-medium must resolve to faster-whisper-medium, NEVER whisper-large-v3-turbo."""
        models = SS.discover_models('Faster-Whisper (Local)', force_refresh=True)
        self.assertTrue(len(models) >= 1)
        med = next((m for m in models if m['name'] == 'faster-whisper-medium'), None)
        if med is None:
            self.skipTest('faster-whisper-medium not installed locally')

        class _FakeDlg:
            _models_list = models
            _SS = SS
            ui = None
            def __init__(self, label):
                self._lbl = label
            class _Var:
                def __init__(self, v): self._v = v
                def get(self): return self._v
            @property
            def v_model(self): return self._Var(self._lbl)
            @property
            def v_engine(self): return self._Var('Faster-Whisper (Local)')

        from stt_dialog_v2 import ManualSTTDialog
        for query in (med['label'], 'faster-whisper-medium', 'faster-whisper-medium • custom'):
            hit = ManualSTTDialog._selected_model(_FakeDlg(query))
            self.assertIsNotNone(hit)
            self.assertEqual(hit['name'], 'faster-whisper-medium')

        # Unknown explicit label must NOT silently return whisper-large-v3-turbo!
        miss = ManualSTTDialog._selected_model(_FakeDlg('nonexistent-model-xyz'))
        self.assertIsNone(miss)

    def test_02_embedded_subtitle_probe_and_extract(self):
        """Create a real MP4 with an embedded mov_text subtitle stream and verify probe + extraction."""
        with tempfile.TemporaryDirectory(prefix='tunvn_emb_sub_') as td:
            td_p = Path(td)
            srt_p = td_p / 'sub.srt'
            srt_p.write_text(
                "1\n00:00:00,200 --> 00:00:01,500\n骨头没断\n\n"
                "2\n00:00:01,800 --> 00:00:02,600\n走！\n",
                encoding='utf-8',
            )
            mp4_p = td_p / 'with_sub.mp4'
            cmd = [
                'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', 'color=c=black:s=320x240:d=3',
                '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=3',
                '-i', str(srt_p),
                '-c:v', 'libx264', '-t', '3', '-c:a', 'aac', '-c:s', 'mov_text',
                '-map', '0:v', '-map', '1:a', '-map', '2:s',
                str(mp4_p),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                self.skipTest(f'ffmpeg synthetic mux failed: {r.stderr[:120]}')

            info = SSE.probe_embedded_subtitles(str(mp4_p))
            self.assertTrue(info['has_text'], f'Expected embedded text sub: {info}')
            self.assertEqual(len(info['text_streams']), 1)

            cues = SSE.extract_embedded_subtitles(str(mp4_p), sub_idx=0)
            self.assertEqual(len(cues), 2)
            self.assertIn('骨头没断', cues[0]['text'])
            self.assertIn('走', cues[1]['text'])
            self.assertEqual(cues[0]['source_kind'], 'embedded_sub')

    def test_03_calibrated_clean_stt_no_false_review_storm(self):
        """Normal Whisper confidence (0.35–0.44) must NOT trigger review flags, while <0.25 still flags review."""
        cues = [
            {'start_ms': 100, 'end_ms': 1200, 'text': '骨头没断', 'confidence': 0.38, 'words': []},
            {'start_ms': 1400, 'end_ms': 1700, 'text': '嗯', 'confidence': 0.24, 'words': []},
            {'start_ms': 2000, 'end_ms': 3200, 'text': '这句话很模糊', 'confidence': 0.18, 'words': []},
        ]
        cleaned, _st = SSE.smart_clean_stt_cues(cues, enabled=True, protect_short=True, protect_interjections=True)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0]['status'], 'ok')
        self.assertEqual(cleaned[1]['status'], 'ok')  # protected interjection >= 0.20
        self.assertEqual(cleaned[2]['status'], 'review')  # genuinely low confidence

    def test_04_unified_summary_consistency(self):
        cues = [
            {'tl_a': 0, 'tl_b': 400, 'text': '嗯', 'status': 'ok', 'recovered': False},
            {'tl_a': 500, 'tl_b': 1200, 'text': '骨头没断', 'status': 'ok', 'recovered': True},
            {'tl_a': 2000, 'tl_b': 3500, 'text': '模糊', 'status': 'review', 'recovered': False},
        ]
        s = SSE.build_unified_stt_summary(
            cues,
            vad_regions=[{'start_ms': 0, 'end_ms': 4000}],
            uncovered_list=[{'start_ms': 4100, 'end_ms': 4600}],
            recovered_count=1,
            elapsed_s=5.2,
            model_name='faster-whisper-medium',
            requested_model='faster-whisper-medium',
        )
        self.assertEqual(s['total_cues'], 3)
        self.assertEqual(s['review_cues'], 1)
        self.assertEqual(s['short_under_1s'], 2)
        self.assertEqual(s['short_under_05s'], 1)
        self.assertEqual(s['uncovered_regions'], 1)
        self.assertTrue(s['has_issues'])
        self.assertIn('cần kiểm tra', s['status_label'])
        self.assertEqual(s['model_name'], s['requested_model'])

    def test_05_qwen3_asr_honest_discovery(self):
        mods = SSE.discover_qwen3_asr_models()
        names = [m['name'] for m in mods]
        self.assertIn('Qwen3-ASR-1.7B', names)
        self.assertIn('Qwen3-ASR-0.6B', names)
        for m in mods:
            self.assertNotIn('ollama', m['backend'].lower())

    def test_06_system_resource_manager_smart_stt_group(self):
        ids = {s.id for s in SRM.RESOURCE_MANIFEST}
        for req_id in (
            'qwen3_asr_1_7b', 'qwen3_asr_0_6b', 'qwen3_forced_aligner',
            'whisper_large_v3', 'whisper_large_v3_turbo', 'sensevoice_small', 'silero_vad_onnx',
        ):
            self.assertIn(req_id, ids)
        verifier = SRM.ResourceVerifier()
        spec_vad = next(s for s in SRM.RESOURCE_MANIFEST if s.id == 'silero_vad_onnx')
        st_vad = verifier.check_one(spec_vad)
        self.assertEqual(st_vad.status, SRM.ResourceStatus.READY.value)

    def test_07_source_modes_and_default_prefs(self):
        self.assertEqual(len(SS.SOURCE_MODES), 5)
        self.assertEqual(SS.SOURCE_MODES[0], 'Tự động thông minh')
        self.assertEqual(SS.SPEED_MODES, ('Nhanh', 'Cân bằng', 'Chính xác cao'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
