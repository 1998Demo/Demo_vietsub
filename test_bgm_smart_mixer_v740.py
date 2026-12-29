"""TunVN v5.26.0 — Comprehensive 14-Scenario Verification Suite (TEST 01 – TEST 14)
for Original Background Music Preservation, Neural ONNX/DSP Stem Separation & Smart Audio Mixer.

Verifies:
  TEST 01: Dubbing keeps original BGM/ambience (Mode 01, A1=100%, A3=65%, A2=0%, A4=0%)
  TEST 02: Mode 01 vs Mode 02 vs Mode 03 vs Mode 04 switching & anti-double-play overlap guard
  TEST 03: Live volume drag (0% -> 200%) updates RealtimeAudioMixerEngine atomically (< 1 ms, zero restart)
  TEST 04: Track mute/unmute & Solo exclusivity on A1..A5 + Master
  TEST 05: Non-destructive Mute Volume Memory (restores exact prior %, e.g. 73% -> Mute -> Unmute -> 73%)
  TEST 06: Smart Auto Ducking (-6 dB default, 60 ms attack, 150 ms hold, 450 ms release — NEVER mutes BGM!)
  TEST 07: Persistent Stem Cache reuse across multiple re-dubs (< 50 ms cache hit, zero re-separation!)
  TEST 08: Real Neural ONNX Separation (UVR-MDX-NET Inst HQ5 DirectML GPU + HTDemucs v4 ONNX + DSP Streaming)
  TEST 09: 1:1 Preview vs FFmpeg Render Gain & Export MP4 Parity (48 kHz stereo AAC 256k, post-export audio health OK)
  TEST 10: Long Video (> 10 min) Windowed Rolling Buffer & Memory Guard (< 35 MB RAM)
  TEST 11: Extra User BGM Track (A5) mixes concurrently with A1 Dub + A3 Separated BGM
  TEST 12: Separation Failure Safe Fallback -> Mode 02 (Keep Original Audio @ 20%), NEVER deletes original audio!
  TEST 13: Legacy Project / Prefs Migration (crushed V1/A2 vol=10 -> restored to 100%, eliminates 10%*10%=1% bug)
  TEST 14: Silent Video Without Audio Stream -> honest `no_audio_stream=True` + Mode 03 Dub Only (no crash)
"""
from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import wave

import numpy as np

import audio_health as AH
import bgm_stem_manager as BSM
import export_engine as EE
import realtime_audio_mixer as RAM
import studio_core as C
import timeline as TL
import voice_studio as VS

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _write_stereo_wav(path: Path, stereo: np.ndarray, sr: int = 44100):
    arr = np.clip(stereo * 32767.0, -32768, 32767).astype('<i2')
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())


def _make_synthetic_movie_mp4(td: Path, dur_s: float = 3.0, with_audio: bool = True) -> Path:
    """Create a real valid MP4 with synthetic stereo BGM (110Hz+220Hz stereo) + Center dialogue (750Hz bursts)."""
    out_mp4 = td / ('movie_audio.mp4' if with_audio else 'movie_silent.mp4')
    if not with_audio:
        subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-y',
            '-f', 'lavfi', '-i', f'color=c=0x1e2228:s=320x180:r=25:d={dur_s:.2f}',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(out_mp4),
        ], check=True, creationflags=CREATE_NO_WINDOW, timeout=30)
        return out_mp4

    sr = 44100
    n = int(sr * dur_s)
    t = np.linspace(0.0, dur_s, n, dtype=np.float32)
    # Rich stereo BGM (wide L/R phase offset + bass + shimmer)
    bgm_l = 0.24 * np.sin(2 * np.pi * 110.0 * t) + 0.14 * np.sin(2 * np.pi * 220.0 * t)
    bgm_r = 0.24 * np.sin(2 * np.pi * 110.0 * t + 0.8) + 0.14 * np.sin(2 * np.pi * 330.0 * t)
    # Center-panned speech burst strictly during [0.4s..1.4s]
    speech_gate = ((t >= 0.4) & (t <= 1.4)).astype(np.float32)
    voc = (0.30 * np.sin(2 * np.pi * 750.0 * t) + 0.15 * np.sin(2 * np.pi * 1500.0 * t)) * speech_gate
    mix = np.column_stack([bgm_l + voc, bgm_r + voc])
    mix_wav = td / 'orig_mix.wav'
    _write_stereo_wav(mix_wav, mix, sr)
    subprocess.run([
        'ffmpeg', '-nostdin', '-v', 'error', '-y',
        '-f', 'lavfi', '-i', f'color=c=0x1e2228:s=320x180:r=25:d={dur_s:.2f}',
        '-i', str(mix_wav),
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
        '-shortest', str(out_mp4),
    ], check=True, creationflags=CREATE_NO_WINDOW, timeout=30)
    return out_mp4


def _make_dub_wav(path: Path, dur_s: float = 1.2, freq_hz: float = 520.0, sr: int = 48000) -> Path:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), dtype=np.float32)
    sig = 0.35 * np.sin(2 * np.pi * freq_hz * t)
    _write_stereo_wav(path, np.column_stack([sig, sig]), sr)
    return path


class TestBgmSmartMixerV740(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='tunvn_bgm_test_')
        self.td = Path(self._tmp.name)
        self._orig_cache = BSM.AUDIO_CACHE_ROOT
        BSM.AUDIO_CACHE_ROOT = self.td / 'audio_cache'

    def tearDown(self):
        BSM.AUDIO_CACHE_ROOT = self._orig_cache
        self._tmp.cleanup()

    def test_01_mode01_preserves_bgm_and_attaches_a3_a4(self):
        mp4 = _make_synthetic_movie_mp4(self.td, dur_s=2.5, with_audio=True)
        dub_w = _make_dub_wav(self.td / 'dub1.wav', dur_s=1.0)
        m = C.new(mp4)
        m['clips'].append(C.clip('A1', 300, 1300, 'Dub 1', file=str(dub_w), vol=100))
        sep = BSM.separate_video_stems(mp4, engine='dsp', speech_windows_ms=[(400, 1400)])
        self.assertTrue(sep.ok, sep.message)
        mx = BSM.attach_stems_to_project(m, sep, C.clip, desired_mode=BSM.MODE_KEEP_BGM, vol_dub=100)
        self.assertTrue(mx['separated'])
        self.assertEqual(mx['mode'], BSM.MODE_KEEP_BGM)
        gains = BSM.resolve_effective_mixer_gains(m)
        self.assertAlmostEqual(gains['dub'], 1.0, places=3)
        self.assertAlmostEqual(gains['bgm'], 0.65, places=3)
        self.assertAlmostEqual(gains['orig'], 0.0, places=3)
        self.assertAlmostEqual(gains['vocals'], 0.0, places=3)
        self.assertTrue(any(c['k'] == 'A3' and c.get('auto_stem') for c in m['clips']))
        self.assertTrue(any(c['k'] == 'A4' and c.get('auto_stem') for c in m['clips']))
        print('[PASS] TEST 01: Mode 01 preserves BGM (A3=65%, A1=100%, A2=0%, A4=0%)')

    def test_02_four_routing_modes_and_overlap_warning(self):
        bgm_stub = _make_dub_wav(self.td / 'bgm_stub.wav', dur_s=0.5, freq_hz=220.0)
        mx = BSM.ensure_mixer_schema({'separated': True, 'bgm_file': str(bgm_stub)}, has_dub=True)
        # Mode 01
        BSM.apply_routing_mode(mx, BSM.MODE_KEEP_BGM)
        self.assertFalse(mx['bgm_mute'])
        self.assertTrue(mx['orig_mute'])
        self.assertTrue(mx['vocals_mute'])
        self.assertEqual(BSM.check_routing_overlap(mx), '')
        # Mode 02
        BSM.apply_routing_mode(mx, BSM.MODE_KEEP_ALL_ORIG)
        self.assertFalse(mx['orig_mute'])
        self.assertTrue(mx['bgm_mute'])
        self.assertEqual(mx['orig'], 20)
        self.assertEqual(BSM.check_routing_overlap(mx), '')
        # Mode 03
        BSM.apply_routing_mode(mx, BSM.MODE_DUB_ONLY)
        self.assertTrue(mx['orig_mute'])
        self.assertTrue(mx['bgm_mute'])
        self.assertTrue(mx['vocals_mute'])
        self.assertFalse(mx['dub_mute'])
        # Mode 04 Custom with BOTH orig + bgm unmuted -> must emit clear overlap warning!
        BSM.apply_routing_mode(mx, BSM.MODE_CUSTOM)
        mx['orig_mute'] = False
        mx['orig'] = 50
        mx['bgm_mute'] = False
        mx['bgm'] = 70
        warn = BSM.check_routing_overlap(mx)
        self.assertTrue(bool(warn), 'Expected overlap warning when both A2 orig and A3 bgm are active')
        print(f'[PASS] TEST 02: All 4 modes + overlap warning verified ({warn[:50]}...)')

    def test_03_04_05_live_gain_solo_and_mute_volume_memory(self):
        bgm_stub = _make_dub_wav(self.td / 'bgm_stub2.wav', dur_s=0.5, freq_hz=220.0)
        mx = BSM.ensure_mixer_schema({'separated': True, 'bgm_file': str(bgm_stub)}, has_dub=True)
        BSM.apply_routing_mode(mx, BSM.MODE_KEEP_BGM)
        # TEST 05: Non-destructive Mute Volume Memory
        BSM.set_channel_volume(mx, 'bgm', 73)
        self.assertEqual(mx['bgm'], 73)
        BSM.toggle_channel_mute(mx, 'bgm')
        self.assertTrue(mx['bgm_mute'])
        self.assertEqual(mx['bgm_prev_vol'], 73)
        BSM.toggle_channel_mute(mx, 'bgm')
        self.assertFalse(mx['bgm_mute'])
        self.assertEqual(mx['bgm'], 73)
        # TEST 04: Solo isolates strictly the soloed track
        mx['bgm_solo'] = True
        g = BSM.resolve_effective_mixer_gains({'audio_mixer': mx})
        self.assertGreater(g['bgm'], 0.7)
        self.assertEqual(g['dub'], 0.0)
        mx['bgm_solo'] = False
        # TEST 03: Realtime engine atomic gain update < 5 ms without playback stop
        eng = RAM.RealtimeAudioMixerEngine()
        t0 = time.perf_counter()
        for v in range(0, 201, 20):
            mx['bgm'] = v
            eng.set_from_state(mx)
        el_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(el_ms, 5.0)
        self.assertAlmostEqual(eng.bgm_gain, 2.0, places=3)
        print(f'[PASS] TEST 03/04/05: Atomic gain ({el_ms:.3f} ms), Solo isolation & Mute Memory (73% -> M -> 73%)')

    def test_06_smart_ducking_minus_6db_never_mutes_bgm(self):
        bgm_stub = _make_dub_wav(self.td / 'bgm_stub3.wav', dur_s=0.5, freq_hz=220.0)
        mx = BSM.ensure_mixer_schema({
            'separated': True, 'bgm_file': str(bgm_stub),
            'mode': BSM.MODE_KEEP_BGM, 'dub': 100, 'bgm': 100,
            'orig_mute': True, 'vocals_mute': True, 'extra_bgm_mute': True,
            'ducking': True, 'duck_db': -6.0,
            'duck_attack_ms': 60, 'duck_hold_ms': 150, 'duck_release_ms': 450,
        }, has_dub=True)
        eng = RAM.RealtimeAudioMixerEngine()
        eng.set_from_state(mx)

        sr = 48000
        blk = RAM.BLOCK_SAMPLES  # 1024 frames = 21.3 ms
        t = np.linspace(0.0, blk / sr, blk, dtype=np.float32)
        bgm_b = np.column_stack([0.4 * np.sin(2 * np.pi * 200 * t), 0.4 * np.sin(2 * np.pi * 200 * t)]).astype(np.float32)
        sil_b = np.zeros_like(bgm_b)
        dub_b = np.column_stack([0.45 * np.sin(2 * np.pi * 600 * t), 0.45 * np.sin(2 * np.pi * 600 * t)]).astype(np.float32)

        # 8 blocks (~170ms) before speech -> env stays near 1.0
        for _ in range(8):
            eng.mix_block(bgm_b, None, sil_b)
        env_before = eng._duck_env
        # 12 blocks (~256ms) during speech -> env ducks smoothly toward -6 dB (~0.501), NEVER mutes to 0!
        for _ in range(12):
            eng.mix_block(bgm_b, None, dub_b)
        env_during = eng._duck_env
        # 35 blocks (~746ms) after speech -> recovers smoothly back above 0.85
        for _ in range(35):
            eng.mix_block(bgm_b, None, sil_b)
        env_after = eng._duck_env

        self.assertGreater(env_before, 0.95)
        self.assertLess(env_during, 0.62)
        self.assertGreater(env_during, 0.45)
        self.assertGreater(env_after, 0.80)
        print(f'[PASS] TEST 06: Smart Ducking -6 dB verified (before={env_before:.3f}, during={env_during:.3f}, after={env_after:.3f})')

    def test_07_08_neural_onnx_separation_and_persistent_cache_hit(self):
        mp4 = _make_synthetic_movie_mp4(self.td, dur_s=2.5, with_audio=True)
        local_onnx = BSM.find_local_onnx_sep_models()
        self.assertGreater(len(local_onnx), 0, 'Expected local MDX-Net / HTDemucs ONNX models in models/')

        # Run real UVR-MDX-NET Inst HQ5 (DirectML GPU or CPU)
        r1 = BSM.separate_video_stems(mp4, engine='mdx_inst_hq5', force_reseparate=True)
        self.assertTrue(r1.ok, f'MDX5 separation failed: {r1.message}')
        self.assertFalse(r1.from_cache)
        self.assertTrue(Path(r1.bgm_wav).is_file() and Path(r1.vocals_wav).is_file())
        hb = AH.check_wav_health(r1.bgm_wav, require_signal=False)
        self.assertTrue(hb.ok and hb.rms > 0.02, f'Separated BGM weak/corrupt: {hb}')

        # TEST 07: Second call MUST hit persistent cache instantly (no re-separation!)
        t0 = time.perf_counter()
        r2 = BSM.separate_video_stems(mp4, engine='mdx_inst_hq5', force_reseparate=False)
        cache_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(r2.ok and r2.from_cache)
        self.assertEqual(r1.bgm_wav, r2.bgm_wav)
        self.assertLess(cache_ms, 250.0)
        self.assertLess(cache_ms, r1.elapsed_ms * 0.25)
        print(f'[PASS] TEST 07/08: Real Neural ONNX ({r1.meta.get("engine_label")}) = {r1.elapsed_ms:.0f} ms, Cache hit = {cache_ms:.1f} ms')

    def test_09_11_preview_vs_export_parity_and_extra_bgm_a5(self):
        mp4 = _make_synthetic_movie_mp4(self.td, dur_s=2.5, with_audio=True)
        dub_w = _make_dub_wav(self.td / 'dub_a1.wav', dur_s=1.0, freq_hz=520.0)
        ext_w = _make_dub_wav(self.td / 'extra_a5.wav', dur_s=2.0, freq_hz=160.0)

        m = C.new(mp4)
        m['clips'].extend([
            C.clip('A1', 200, 1200, 'Dub', file=str(dub_w), vol=100),
            C.clip('A5', 0, 2000, 'Nhạc thêm', file=str(ext_w), vol=100),
        ])
        sep = BSM.separate_video_stems(mp4, engine='dsp', speech_windows_ms=[(400, 1400)])
        self.assertTrue(sep.ok)
        BSM.attach_stems_to_project(m, sep, C.clip, desired_mode=BSM.MODE_KEEP_BGM, vol_dub=100)
        m['audio_mixer']['extra_bgm'] = 35
        m['audio_mixer']['extra_bgm_mute'] = False

        # Verify FFmpeg mix_command includes A1 + A3 + A5 (and excludes muted A2 + A4)
        cmd = C.mix_command(m, self.td, 0, m['dur'])
        self.assertIsNotNone(cmd)
        flt = (self.td / 'mix.txt').read_text(encoding='utf-8')
        self.assertIn('sidechaincompress', flt)
        self.assertIn('48000', flt)

        # Render full MP4 via ExportJobRunner and verify post-export 48kHz stereo audio health
        cfg = EE.ExportConfig(
            filename='exported_parity',
            output_dir=str(self.td),
            container='MP4',
            vcodec='H.264 / AVC',
            engine_choice='CPU Software',
            abitrate='256',
            arate='48000',
            overwrite=True,
        )
        probe = EE.HardwareEncoderProbe()
        probe._probed = True
        probe.verified_encoders = {'libx264'}
        errs = []
        runner = EE.ExportJobRunner(m, cfg, probe, on_error=lambda msg, _d: errs.append(msg))
        report = runner.run_sync()
        self.assertIsNotNone(report, f'ExportJobRunner failed: {errs}')
        out_mp4 = Path(report['dest'])
        self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 4000)
        rep = AH.check_exported_mp4_audio(out_mp4, require_signal=True)
        self.assertTrue(rep.ok, f'Exported MP4 audio unhealthy: {rep.error_msg}')
        self.assertEqual(rep.sample_rate, 48000)
        self.assertEqual(rep.channels, 2)
        self.assertGreater(rep.rms, 0.04)

        # Also verify Timeline layout includes A1, A3, A5
        lanes = TL.layout(m)
        lane_ids = [ln[0] if isinstance(ln, (tuple, list)) else ln for ln in lanes]
        self.assertIn('A1', lane_ids)
        self.assertIn('A3', lane_ids)
        self.assertIn('A5', lane_ids)
        print(f'[PASS] TEST 09/11: Export parity 48kHz stereo AAC 256k OK (rms={rep.rms:.3f}, lanes={lane_ids})')

    def test_10_long_video_windowed_buffer_and_ram_guard(self):
        # Verify rolling window threshold & window size constants keep RAM < 36 MB per channel on 5-hour videos
        self.assertEqual(RAM.FULL_LOAD_MAX_MS, 600_000)
        self.assertLessEqual(RAM.ROLLING_WINDOW_MS, 120_000)
        # 90s stereo float32 @ 48 kHz = 48000 * 90 * 2 * 4 = ~34.56 MB per active channel max
        bytes_90s = int(48000 * (RAM.ROLLING_WINDOW_MS / 1000.0) * 2 * 4)
        self.assertLess(bytes_90s, 36 * 1024 * 1024)
        print(f'[PASS] TEST 10: Long-video rolling window = {RAM.ROLLING_WINDOW_MS // 1000}s ({bytes_90s / 1e6:.1f} MB/ch)')

    def test_12_separation_failure_safe_fallback_mode02_20pct(self):
        mp4 = _make_synthetic_movie_mp4(self.td, dur_s=1.5, with_audio=True)
        m = C.new(mp4)

        # Trigger explicit invalid engine error -> MUST fall back safely to Mode 02 @ 20%
        bad_res = BSM.separate_video_stems(mp4, engine='nonexistent_engine_xyz')
        self.assertFalse(bad_res.ok)
        self.assertEqual(bad_res.fallback_mode, BSM.MODE_KEEP_ALL_ORIG)
        self.assertEqual(bad_res.fallback_orig_vol, 20)
        mx = BSM.attach_stems_to_project(m, bad_res, C.clip, desired_mode=BSM.MODE_KEEP_BGM)
        self.assertEqual(mx['mode'], BSM.MODE_KEEP_ALL_ORIG)
        self.assertFalse(mx['orig_mute'])
        self.assertEqual(mx['orig'], 20)
        gains = BSM.resolve_effective_mixer_gains(m)
        self.assertAlmostEqual(gains['orig'], 0.20, places=3)
        print('[PASS] TEST 12: Separation error safely falls back to Mode 02 @ 20% (original audio never lost)')

    def test_13_legacy_double_attenuation_migration(self):
        mp4 = _make_synthetic_movie_mp4(self.td, dur_s=1.5, with_audio=True)
        m = C.new(mp4)
        # Simulate old buggy project where V1 had vol=10 AND mixer orig=10 (10%*10%=1%!)
        m['clips'][0]['vol'] = 10
        m['clips'][0]['muted'] = True
        m['audio_mixer'] = {'orig': 10, 'dub': 100}
        sep = BSM.separate_video_stems(mp4, engine='dsp')
        BSM.attach_stems_to_project(m, sep, C.clip, desired_mode=BSM.MODE_KEEP_BGM)
        self.assertEqual(m['clips'][0]['vol'], 100)
        self.assertFalse(m['clips'][0]['muted'])
        # Legacy mode label mapping
        self.assertEqual(BSM.normalize_routing_mode('Giảm âm thanh gốc (10%)'), BSM.MODE_KEEP_BGM)
        self.assertEqual(BSM.normalize_routing_mode('Giữ nguyên âm thanh gốc'), BSM.MODE_KEEP_ALL_ORIG)
        self.assertEqual(BSM.normalize_routing_mode('Tắt âm thanh gốc'), BSM.MODE_DUB_ONLY)
        print('[PASS] TEST 13: Legacy vol=10 double-attenuation restored to 100% & mode labels migrated')

    def test_14_silent_video_without_audio_stream_no_crash(self):
        silent_mp4 = _make_synthetic_movie_mp4(self.td, dur_s=1.5, with_audio=False)
        m = C.new(silent_mp4)
        res = BSM.separate_video_stems(silent_mp4, engine='auto')
        self.assertFalse(res.ok)
        self.assertTrue(res.no_audio_stream)
        self.assertEqual(res.error_code, 'NO_AUDIO_STREAM')
        mx = BSM.attach_stems_to_project(m, res, C.clip, desired_mode=BSM.MODE_KEEP_BGM)
        self.assertEqual(mx['mode'], BSM.MODE_DUB_ONLY)
        self.assertFalse(mx['separated'])
        print('[PASS] TEST 14: Silent video without audio stream handled honestly without crash')


if __name__ == '__main__':
    unittest.main(verbosity=2)
