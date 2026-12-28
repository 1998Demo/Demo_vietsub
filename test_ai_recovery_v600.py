"""TunVN — AI Error Recovery & Quality Control Acceptance Suite (§20, Cases 1–8 + UI + Perf)."""
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import tkinter as tk
import unittest
import wave

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import ai_recovery_engine as ARE


def _write_test_wav(path: str, dur_s: float = 1.0, freq: float = 440.0, amp: float = 0.25,
                    sr: int = 16000, speech_window=None):
    """Generate a real PCM 16-bit WAV file (silence or modulated speech-like tone)."""
    n = int(sr * dur_s)
    frames = bytearray()
    for i in range(n):
        t = i / sr
        active = True
        if speech_window is not None:
            active = (speech_window[0] <= t <= speech_window[1])
        if active and amp > 0:
            v = amp * (0.6 * math.sin(2 * math.pi * freq * t) + 0.4 * math.sin(2 * math.pi * (freq * 1.7) * t))
        else:
            v = 0.0
        s = max(-32767, min(32767, int(v * 32767)))
        frames.extend(struct.pack('<h', s))
    with wave.open(path, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


class TestAIRecoveryAcceptance(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / 'test_ckpt.db'
        self.validator = ARE.AIResultValidator()
        self.retry_mgr = ARE.AIRetryManager()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_case_1_translation_100_src_95_ok_retry_only_5(self):
        """Case 1: 100 source lines, model returns 95 -> detect exact 5 missing IDs, retry ONLY 5."""
        src = [{'id': f's_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1800, 'text': f'你好世界第{i}句'} for i in range(100)]
        missing_set = {7, 23, 51, 78, 99}
        dst = [
            {'id': f'd_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1800, 'text': f'Xin chào thế giới câu {i}'}
            for i in range(100) if i not in missing_set
        ]
        errs = self.validator.validate_translation(src, dst)
        failed_ids = [e.subtitle_id for e in errs if e.status == ARE.ItemStatus.FAILED.value]
        self.assertEqual(set(failed_ids), {f's_{i}' for i in missing_set})

        called_ids = []
        def mock_translate(batch, ctx):
            for c in batch:
                called_ids.append(c['id'])
            return {c['id']: f'Đã khôi phục {c["id"]}' for c in batch}

        res = self.retry_mgr.retry_failed_translations(src, failed_ids, mock_translate, sleep_fn=lambda _: None)
        self.assertEqual(len(res['succeeded']), 5)
        self.assertEqual(len(res['failed']), 0)
        self.assertEqual(set(called_ids), {f's_{i}' for i in missing_set})  # NEVER re-translated 95 valid lines!

    def test_case_2_tts_38_lines_8_failed_retry_only_8(self):
        """Case 2: 38 dub lines, 30 valid WAVs, 8 failed (missing/0-byte/silent) -> detect exact 8."""
        src = [{'id': f's_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1500, 'text': f'Câu thoại tiếng Việt số {i}'} for i in range(38)]
        aud = []
        valid_wav = os.path.join(self.tmpdir.name, 'ok.wav')
        zero_wav = os.path.join(self.tmpdir.name, 'zero.wav')
        silent_wav = os.path.join(self.tmpdir.name, 'silent.wav')
        _write_test_wav(valid_wav, dur_s=1.2, amp=0.25)
        Path(zero_wav).write_bytes(b'')
        _write_test_wav(silent_wav, dur_s=1.2, amp=0.0)

        for i in range(38):
            if i in (0, 1, 2):
                continue  # 3 missing clips (TTS_018)
            elif i in (3, 4):
                aud.append({'id': f'a_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1200, 'file': zero_wav})  # TTS_002
            elif i in (5, 6):
                aud.append({'id': f'a_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1200, 'file': silent_wav})  # TTS_005
            elif i == 7:
                aud.append({'id': f'a_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1200, 'file': os.path.join(self.tmpdir.name, 'missing.wav')})  # TTS_001
            else:
                aud.append({'id': f'a_{i}', 'pair': f'p_{i}', 'a': i * 2000, 'b': i * 2000 + 1200, 'file': valid_wav})

        errs = self.validator.validate_tts(src, aud)
        failed = [e for e in errs if e.status == ARE.ItemStatus.FAILED.value]
        self.assertEqual(len(failed), 8)
        self.assertEqual({e.subtitle_id for e in failed}, {f's_{i}' for i in range(8)})

    def test_case_3_stt_vad_missed_speech_gap(self):
        """Case 3: STT misses speech region (4s..8s) -> real WAV VAD flags exact gap STT_010."""
        wav = os.path.join(self.tmpdir.name, 'speech_gap.wav')
        _write_test_wav(wav, dur_s=10.0, amp=0.30, speech_window=(4.0, 8.0))
        stt_clips = [{'id': 'stt_1', 'a': 500, 'b': 2500, 'text': 'Câu mở đầu'}]
        errs = self.validator.validate_stt(stt_clips, duration_ms=10000, audio_wav=wav)
        codes = [e.error_code for e in errs]
        self.assertIn('STT_010', codes)
        gap_err = next(e for e in errs if e.error_code == 'STT_010')
        self.assertGreaterEqual(gap_err.start_ms, 3800)
        self.assertLessEqual(gap_err.end_ms, 8300)

    def test_case_4_ollama_down_no_infinite_retry(self):
        """Case 4: Ollama not running -> non-retryable, stops immediately after 1 attempt."""
        calls = [0]
        def fail_ollama(_attempt):
            calls[0] += 1
            raise ConnectionError('Ollama chưa hoạt động tại 127.0.0.1:11434 (connection refused)')

        ok, exc, attempts = self.retry_mgr.run_with_retry(
            fail_ollama, error_code_fn=lambda _e: 'TRANS_017', sleep_fn=lambda _: None
        )
        self.assertFalse(ok)
        self.assertEqual(calls[0], 1)  # Must NOT loop or retry infinitely!

    def test_case_5_checkpoint_crash_recovery(self):
        """Case 5: App exits mid-job -> SQLite checkpoint recovers completed & failed items."""
        ckpt = ARE.AICheckpointManager(db_path=self.db_path)
        summary = ARE.AIJobSummary(
            job_id='tr_crash1', module='translate', video_id='vid_abc', video_name='ep01.mp4',
            track_id='S2', model='qwen3:8b', total_items=10, processed_items=7,
            success_count=6, failed_count=1, status=ARE.ItemStatus.PROCESSING.value,
        )
        ckpt.save_job(summary, config_sig='qwen3:8b|vi')
        ckpt.save_item('tr_crash1', 's_1', 'S2', 0, 1000, 'v1', ARE.ItemStatus.SUCCESS.value, {'text': 'Chào bạn'})
        ckpt.save_item('tr_crash1', 's_7', 'S2', 6000, 7000, 'v7', ARE.ItemStatus.FAILED.value, None, 'TRANS_008', 'JSON lỗi', 1)

        # Simulate fresh restart reading same DB
        ckpt2 = ARE.AICheckpointManager(db_path=self.db_path)
        resumable = ckpt2.find_resumable_jobs(video_id='vid_abc', module='translate')
        self.assertEqual(len(resumable), 1)
        items = ckpt2.load_job_items('tr_crash1')
        self.assertEqual(items['s_1']['result']['text'], 'Chào bạn')
        self.assertEqual(items['s_7']['status'], ARE.ItemStatus.FAILED.value)

    def test_case_6_manual_edit_conflict_protection(self):
        """Case 6: User edits translation during retry -> conflict detected, manual edit NOT overwritten."""
        src = [{'id': 's_1', 'pair': 'p_1', 'a': 0, 'b': 1500, 'text': '你好'}]
        expected_v = {'s_1': ARE.compute_text_version('Bản cũ', 0, 1500)}
        # User edited clip text to 'Bản người dùng tự sửa' while retry was running!
        cur_v_fn = lambda cid: ARE.compute_text_version('Bản người dùng tự sửa', 0, 1500)

        res = self.retry_mgr.retry_failed_translations(
            src, ['s_1'],
            translate_batch_fn=lambda b, _c: {'s_1': 'Bản AI mới'},
            current_version_fn=cur_v_fn, expected_versions=expected_v,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res['conflicts'], ['s_1'])
        self.assertNotIn('s_1', res['succeeded'])

    def test_case_7_workspace_reset_no_cross_video_leak(self):
        """Case 7: Delete video A & load video B -> zero old errors or checkpoints leak."""
        mgr = ARE.AIJobManager(ui=None, db_path=self.db_path)
        va = os.path.join(self.tmpdir.name, 'video_A.mp4')
        Path(va).write_bytes(b'AAA')
        vid_a = ARE.compute_video_fingerprint(va)
        mgr.checkpoints.save_job(ARE.AIJobSummary(job_id='j_a', module='translate', video_id=vid_a, status='FAILED'))
        mgr.errors.replace_module_errors('translate', [ARE.AIErrorRecord(job_id='j_a', video_id=vid_a, module='translate', error_code='TRANS_001')])
        self.assertEqual(len(mgr.errors.records), 1)

        mgr.reset_for_workspace(va)
        self.assertEqual(len(mgr.errors.records), 0)
        self.assertEqual(len(mgr.checkpoints.find_resumable_jobs(video_id=vid_a)), 0)

    def test_case_8_gpu_oom_adaptive_fallback(self):
        """Case 8: GPU OOM triggers adaptive batch shrink & succeeds cleanly without crashing."""
        batch_sz = [15]
        def on_oom():
            batch_sz[0] = max(1, batch_sz[0] // 3)

        def flaky_gpu(attempt):
            if attempt == 0:
                raise RuntimeError('CUDA out of memory while allocating 1.2 GiB')
            return f'ok_batch_{batch_sz[0]}'

        ok, res, attempts = self.retry_mgr.run_with_retry(
            flaky_gpu, error_code_fn=lambda _e: 'TRANS_021', on_oom=on_oom, sleep_fn=lambda _: None
        )
        self.assertTrue(ok)
        self.assertEqual(batch_sz[0], 5)
        self.assertEqual(res, 'ok_batch_5')

    def test_security_secret_redaction_and_1000_cue_perf(self):
        """Verify API key redaction + O(N) validation speed on 1,000 cues (< 50 ms)."""
        fake_g = 'AIza' + 'Sy' + 'AbCdEfGhIjKlMnOpQrStUvWxYz12345'
        fake_o = 'sk-' + 'proj' + '1234567890abcdef'
        raw = f'Error with {fake_g} and {fake_o}'
        clean = ARE.sanitize_log_text(raw)
        self.assertNotIn('AIzaSy', clean)
        self.assertNotIn('sk-proj', clean)

        src = [{'id': f's_{i}', 'pair': f'p_{i}', 'a': i * 1000, 'b': i * 1000 + 900, 'text': f'第{i}句台词'} for i in range(1000)]
        dst = [{'id': f'd_{i}', 'pair': f'p_{i}', 'a': i * 1000, 'b': i * 1000 + 900, 'text': f'Câu thoại số {i}'} for i in range(1000)]
        t0 = time.perf_counter()
        errs = self.validator.validate_translation(src, dst)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(len(errs), 0)
        self.assertLess(dt_ms, 50.0, f'1000-cue validation took {dt_ms:.2f}ms (>50ms)')

    def test_ui_recovery_dialog_and_timeline_markers(self):
        """Verify Studio + AIRecoveryDialog + Timeline markers + CSV/JSON export."""
        import studio
        from studio_core import clip

        root = tk.Tk()
        root.geometry('1280x760')
        root.withdraw()
        app = studio.Studio(root)
        try:
            app.m['dur'] = 20000
            app.m['clips'] = [
                clip('V1', 0, 20000, file='dummy.mp4', text='dummy.mp4'),
                clip('S1', 0, 2000, text='你好世界', pair='p1'),
                clip('S1', 3000, 5000, text='再见朋友', pair='p2'),
                clip('S2', 0, 2000, text='Xin chào thế giới', pair='p1'),
                # p2 intentionally missing -> TRANS_001
            ]
            sm = app.ai_recovery.audit_after_task('translate', total_items=2, model='qwen3:8b', open_dialog=False)
            self.assertEqual(sm.failed_count, 1)
            self.assertEqual(sm.success_count, 1)

            dlg = app.open_ai_recovery(module='translate')
            root.update_idletasks()
            self.assertEqual(len(dlg.tree.get_children()), 1)

            csv_p = os.path.join(self.tmpdir.name, 'rep.csv')
            json_p = os.path.join(self.tmpdir.name, 'rep.json')
            app.ai_recovery.errors.export_csv(csv_p)
            app.ai_recovery.errors.export_json(json_p)
            self.assertTrue(Path(csv_p).is_file() and Path(csv_p).stat().st_size > 20)
            self.assertTrue(Path(json_p).is_file() and Path(json_p).stat().st_size > 20)
            dlg._on_close()
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
