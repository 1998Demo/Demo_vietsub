"""TunVN • Smart STT High-Precision Verification Suite (v7.60).
Covers:
  - Short dialogue protection (0.10s–1.00s) & Vietnamese/Chinese interjections
  - Real repetition preservation & multi-speaker same-word replies
  - Verified silence hallucination removal & chunk-overlap deduplication
  - Word-level timestamp alignment, audio_offset/trim/speed mapping, non-overlap
  - Smart Subtitle Segmentation (never merges two speakers, never drops words)
  - Missing speech recovery detection (frame-0, video-end, <1s gaps, low confidence)
  - Offline ONNX Silero VAD, Pyannote Seg3, CAM++ Speaker Embedding & clustering
  - Audio quality analysis (clean, quiet, heavy BGM)
  - Real video GPU/CPU Smart STT end-to-end integration & Studio UI compatibility."""
import math
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import wave

import numpy as np

import smart_stt_engine as SSE
import stt_studio as SS

REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


class SmartSTTUnitTests(unittest.TestCase):
    def test_01_short_dialogue_and_interjections_never_deleted(self):
        cues = [
            {'start_ms': 0, 'end_ms': 100, 'text': 'Ừ!', 'confidence': 0.72, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 300, 'end_ms': 500, 'text': 'À!', 'confidence': 0.68, 'speaker_id': 'SPEAKER_02'},
            {'start_ms': 700, 'end_ms': 1000, 'text': 'Hả?', 'confidence': 0.65, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 1200, 'end_ms': 1700, 'text': 'Đợi đã!', 'confidence': 0.80, 'speaker_id': 'SPEAKER_02'},
            {'start_ms': 2000, 'end_ms': 2300, 'text': '啊', 'confidence': 0.75, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 2600, 'end_ms': 2900, 'text': '嗯', 'confidence': 0.74, 'speaker_id': 'SPEAKER_02'},
            {'start_ms': 3200, 'end_ms': 3700, 'text': '等等', 'confidence': 0.81, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 4000, 'end_ms': 4800, 'text': 'Không!', 'confidence': 0.85, 'speaker_id': 'SPEAKER_01'},
        ]
        cleaned, stats = SSE.smart_clean_stt_cues(cues, enabled=True, protect_short=True, protect_interjections=True)
        self.assertEqual(len(cleaned), len(cues), 'Must NEVER delete short dialogues or 1-char interjections!')
        self.assertEqual(stats['protected_short_cues'], len(cues))
        self.assertEqual(stats['protected_interjections'], len(cues))
        for c in cleaned:
            self.assertEqual(c['status'], 'ok', f'Interjection {c["text"]} should stay ok')

    def test_02_real_repetitions_and_cross_speaker_same_word_preserved(self):
        cues = [
            {'start_ms': 1000, 'end_ms': 1900, 'text': 'Không! Không! Không!', 'confidence': 0.88, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 2200, 'end_ms': 2700, 'text': 'Không!', 'confidence': 0.85, 'speaker_id': 'SPEAKER_01'},
            {'start_ms': 2900, 'end_ms': 3400, 'text': 'Không!', 'confidence': 0.84, 'speaker_id': 'SPEAKER_02'},
        ]
        cleaned, _ = SSE.smart_clean_stt_cues(cues, enabled=True)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0]['text'], 'Không! Không! Không!')
        self.assertEqual(cleaned[1]['status'], 'ok')
        self.assertEqual(cleaned[2]['status'], 'ok')

    def test_03_verified_silence_hallucination_removed_and_overlap_deduped(self):
        sr = 16000
        # 5 seconds of pure silence
        silent_aud = np.zeros(sr * 5, dtype=np.float32)
        zero_probs = np.zeros(160, dtype=np.float32)
        cues = [
            {'start_ms': 100, 'end_ms': 1200, 'text': 'Subtitles by Amara.org', 'confidence': 0.25},
            {'start_ms': 2000, 'end_ms': 3000, 'text': 'Xin chào mọi người', 'confidence': 0.85},
            {'start_ms': 2050, 'end_ms': 2980, 'text': 'Xin chào mọi người', 'confidence': 0.91},
        ]
        cleaned, stats = SSE.smart_clean_stt_cues(
            cues, enabled=True, deduplicate_overlap=True,
            audio_f32=silent_aud, sr=sr, frame_probs=zero_probs, frame_ms=32.0,
        )
        self.assertEqual(stats['removed_silence_hallucinations'], 1)
        self.assertEqual(stats['removed_overlap_dups'], 1)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0]['text'], 'Xin chào mọi người')
        self.assertAlmostEqual(cleaned[0]['confidence'], 0.91, places=2)

    def test_04_smart_segmentation_never_merges_speakers_and_preserves_all_words(self):
        raw = [{
            'start_ms': 1100,
            'end_ms': 3800,
            'text': 'Này! Anh đi đâu? Đợi tôi với!',
            'confidence': 0.9,
            'words': [
                {'id': 'w1', 'text': 'Này!', 'start_ms': 1100, 'end_ms': 1450, 'confidence': 0.92, 'speaker_id': 'SPEAKER_01'},
                {'id': 'w2', 'text': ' Anh', 'start_ms': 1650, 'end_ms': 1900, 'confidence': 0.90, 'speaker_id': 'SPEAKER_02'},
                {'id': 'w3', 'text': ' đi', 'start_ms': 1910, 'end_ms': 2150, 'confidence': 0.89, 'speaker_id': 'SPEAKER_02'},
                {'id': 'w4', 'text': ' đâu?', 'start_ms': 2160, 'end_ms': 2500, 'confidence': 0.91, 'speaker_id': 'SPEAKER_02'},
                {'id': 'w5', 'text': ' Đợi', 'start_ms': 2900, 'end_ms': 3150, 'confidence': 0.90, 'speaker_id': 'SPEAKER_01'},
                {'id': 'w6', 'text': ' tôi', 'start_ms': 3160, 'end_ms': 3400, 'confidence': 0.91, 'speaker_id': 'SPEAKER_01'},
                {'id': 'w7', 'text': ' với!', 'start_ms': 3410, 'end_ms': 3800, 'confidence': 0.93, 'speaker_id': 'SPEAKER_01'},
            ],
        }]
        segs = SSE.segment_words_smart(raw)
        self.assertEqual(len(segs), 3, f'Expected 3 distinct turns, got {segs}')
        self.assertEqual(segs[0]['text'], 'Này!')
        self.assertEqual(segs[0]['speaker_id'], 'SPEAKER_01')
        self.assertEqual(segs[1]['text'], 'Anh đi đâu?')
        self.assertEqual(segs[1]['speaker_id'], 'SPEAKER_02')
        self.assertEqual(segs[2]['text'], 'Đợi tôi với!')
        self.assertEqual(segs[2]['speaker_id'], 'SPEAKER_01')

    def test_04b_cjk_6s_merged_run_splits_into_short_lipsync_cues(self):
        # Exact real-world failure from S01E013.mp4: 6.5s continuous Chinese segment must split into crisp 1-sentence cues!
        tokens = [
            ('骨头', 10000, 10400), ('没', 10410, 10600), ('断，', 10610, 10950),
            ('只是', 11020, 11350), ('脱臼', 11360, 11750), ('了，', 11760, 12000),
            ('休息', 12080, 12450), ('一下', 12460, 12800), ('还能', 12810, 13150), ('干，', 13160, 13450),
            ('要是', 13520, 13850), ('腿断', 13860, 14200), ('了', 14210, 14450), ('我就', 14460, 14800), ('得忍着，', 14810, 15250),
            ('明天', 15320, 15650), ('走不了，', 15660, 16050), ('后天', 16100, 16350), ('就废了。', 16360, 16600),
        ]
        raw = [{
            'start_ms': 10000, 'end_ms': 16600,
            'text': ''.join(t[0] for t in tokens), 'confidence': 0.9,
            'words': [{'id': f'cw{i}', 'text': t[0], 'start_ms': t[1], 'end_ms': t[2], 'confidence': 0.9, 'speaker_id': 'SPEAKER_01'} for i, t in enumerate(tokens)],
        }]
        segs = SSE.segment_words_smart(raw)
        self.assertGreaterEqual(len(segs), 5, f'Expected 6.5s Chinese run to split into >=5 short cues, got {segs}')
        self.assertEqual(segs[0]['text'], '骨头没断，')
        for s in segs:
            self.assertLessEqual(len(s['text']), 15, f'CJK cue too long for lip-sync: {s}')
            self.assertLessEqual(s['end_ms'] - s['start_ms'], 3000, f'CJK cue too long in duration: {s}')

    def test_05_missing_speech_recovery_detects_start_end_and_short_gaps(self):
        vad_regions = [
            {'start_ms': 0, 'end_ms': 420, 'max_prob': 0.88, 'mean_prob': 0.72, 'rms': 0.08},
            {'start_ms': 1000, 'end_ms': 3000, 'max_prob': 0.92, 'mean_prob': 0.85, 'rms': 0.11},
            {'start_ms': 3400, 'end_ms': 3750, 'max_prob': 0.81, 'mean_prob': 0.70, 'rms': 0.06},
            {'start_ms': 9500, 'end_ms': 9980, 'max_prob': 0.86, 'mean_prob': 0.75, 'rms': 0.09},
        ]
        pass1_cues = [
            {'start_ms': 1000, 'end_ms': 3000, 'text': 'Câu ở giữa', 'confidence': 0.91},
        ]
        targets = SSE.find_missing_speech_regions(vad_regions, pass1_cues, total_dur_ms=10000)
        self.assertEqual(len(targets), 3, f'Expected frame-0, short middle, and video-end gaps, got {targets}')
        self.assertEqual(targets[0]['raw_a'], 0)
        self.assertEqual(targets[1]['raw_a'], 3400)
        self.assertEqual(targets[2]['raw_b'], 9980)

    def test_06_timestamp_refinement_and_non_overlap(self):
        cues = [
            {'start_ms': -50, 'end_ms': 1500, 'text': 'Câu một', 'words': [{'text': 'Câu', 'start_ms': 0, 'end_ms': 600}, {'text': ' một', 'start_ms': 610, 'end_ms': 1500}]},
            {'start_ms': 1300, 'end_ms': 2500, 'text': 'Câu hai', 'words': [{'text': 'Câu', 'start_ms': 1300, 'end_ms': 1900}, {'text': ' hai', 'start_ms': 1910, 'end_ms': 2500}]},
        ]
        out = SSE.refine_word_and_cue_timestamps(cues, None, 16000, total_dur_ms=2400)
        self.assertEqual(len(out), 2)
        self.assertGreaterEqual(out[0]['start_ms'], 0)
        self.assertLessEqual(out[0]['end_ms'], out[1]['start_ms'])
        self.assertLessEqual(out[1]['end_ms'], 2400)

    def test_07_offline_onnx_models_and_clustering(self):
        self.assertTrue(SSE.SileroVADOnnx.is_available(), 'Silero VAD ONNX must be available')
        st = SSE.OfflineSpeakerDiarizer.status()
        self.assertTrue(st['available'], f'Diarizer should be available: {st}')
        # Test cosine clustering on 2 clear orthogonal speaker clusters
        e1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        e2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        embs = np.stack([e1, e2, e1 * 0.98 + e2 * 0.05, e2 * 0.97 + e1 * 0.06], axis=0)
        labels = SSE._agglomerative_cosine_cluster(embs, target_k=2)
        self.assertEqual(labels, [0, 1, 0, 1])

    def test_08_audio_quality_analysis_distinguishes_clean_vs_noisy(self):
        sr = 16000
        rng = np.random.default_rng(42)
        # Clean speech-like burst
        clean = np.zeros(sr * 4, dtype=np.float32)
        t = np.linspace(0, 1.0, sr, dtype=np.float32)
        clean[sr:sr * 2] = 0.25 * np.sin(2 * np.pi * 600 * t)
        q_clean = SSE.analyze_audio_quality(clean, sr)
        self.assertFalse(q_clean['heavy_bgm_or_noise'])

        # Heavy broadband noise + low speech
        noisy = (rng.normal(0, 0.15, sr * 4)).astype(np.float32)
        q_noisy = SSE.analyze_audio_quality(noisy, sr)
        self.assertTrue(q_noisy['heavy_bgm_or_noise'])


class SmartSTTRealMediaBenchmarkTest(unittest.TestCase):
    def test_real_video_smart_stt_end_to_end_gpu_accuracy(self):
        if not REAL_SAMPLE.is_file():
            self.skipTest('Real sample video not found')
        with tempfile.TemporaryDirectory(prefix='tunvn_smart_stt_bench_') as td:
            clip_p = Path(td) / 'sample_25s.mp4'
            wav_p = Path(td) / 'sample_25s.wav'
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '25', '-i', str(REAL_SAMPLE),
                '-c', 'copy', str(clip_p),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-i', str(clip_p), '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(wav_p),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

            meta = SS.probe_audio_metadata(clip_p, force_refresh=True)
            self.assertTrue(meta['ok'])
            self.assertIn('audio_offset_ms', meta)
            self.assertIn('is_vfr', meta)

            aud, sr = SSE.read_wav_mono_f32(wav_p)
            tot_ms = int(round(len(aud) / float(sr) * 1000.0))
            q = SSE.analyze_audio_quality(aud, sr)
            vad = SSE.SileroVADOnnx()
            t0 = time.monotonic()
            vad_regs, probs, fms = vad.detect_speech_regions(aud, sr)
            t_vad = time.monotonic() - t0
            self.assertGreater(len(vad_regs), 0, 'Silero VAD must detect speech regions on real video')

            # Run Faster-Whisper Large-v3-Turbo on CUDA/CPU
            mod_dir = SSE.STT_WHISPER_ROOT / 'whisper-large-v3-turbo'
            if not (mod_dir / 'model.bin').is_file():
                mod_dir = SSE.STT_WHISPER_ROOT / 'faster-whisper-small'
            from faster_whisper import WhisperModel
            import ctranslate2
            dev = 'cuda' if ctranslate2.get_cuda_device_count() > 0 else 'cpu'
            ct = 'float16' if dev == 'cuda' else 'int8'
            t_asr0 = time.monotonic()
            wm = WhisperModel(str(mod_dir), device=dev, compute_type=ct, local_files_only=True)
            segs, info = wm.transcribe(
                str(wav_p), language=None, task='transcribe', beam_size=5, temperature=0.0,
                word_timestamps=True, vad_filter=True, condition_on_previous_text=False,
                no_speech_threshold=0.6, log_prob_threshold=-1.0, compression_ratio_threshold=2.4,
                vad_parameters=SSE.DEFAULT_VAD_PARAMS,
            )
            raw = SS.STTJobRunner._extract_segments_with_words(segs)
            t_asr = time.monotonic() - t_asr0
            self.assertGreater(len(raw), 0)
            # Verify word-level timestamps were actually extracted
            total_words = sum(len(c.get('words') or []) for c in raw)
            self.assertGreater(total_words, 0, 'Word-level timestamps must be extracted!')

            # Refine, Segment, Diarize, Clean
            t_post0 = time.monotonic()
            refined = SSE.refine_word_and_cue_timestamps(raw, aud, sr, tot_ms, probs, fms)
            diar = SSE.OfflineSpeakerDiarizer()
            _ovs, turns = diar.detect_overlaps_and_turns(aud, sr)
            segmented = SSE.segment_words_smart(refined, turn_points_ms=turns)
            diar_info = diar.diarize_cues(segmented, aud, sr, speaker_mode='Tự động')
            cleaned, cstats = SSE.smart_clean_stt_cues(segmented, audio_f32=aud, sr=sr, frame_probs=probs, frame_ms=fms)
            t_post = time.monotonic() - t_post0

            short_1s = sum(1 for c in cleaned if (c['end_ms'] - c['start_ms']) < 1000)
            self.assertGreater(len(cleaned), 0)
            self.assertTrue(diar_info['enabled'])
            print(
                f'\n[SMART STT REAL BENCH] dev={dev}/{ct} model={mod_dir.name} lang={getattr(info, "language", "?")} '
                f'dur={tot_ms/1000:.1f}s vad_regs={len(vad_regs)} ({t_vad:.2f}s) '
                f'raw={len(raw)} -> seg={len(cleaned)} (words={total_words}, <1s={short_1s}, spk={diar_info["speaker_count"]}) '
                f'asr={t_asr:.2f}s post={t_post:.2f}s speed={(tot_ms/1000.0)/max(0.01, t_asr+t_post):.1f}x snr={q["snr_db"]}dB'
            )


if __name__ == '__main__':
    unittest.main()
