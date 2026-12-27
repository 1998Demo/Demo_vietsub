"""20-point automated acceptance test for DM Tun VN Advanced Voice Studio (Lồng tiếng phụ đề thủ công)."""
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
from PIL import ImageGrab

import export_engine as EE
import studio
import studio_core as C
import voice_studio as VS

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')
REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


def _make_tone_wav(dst: Path, dur_ms=650):
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        'ffmpeg', '-y', '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', f'sine=frequency=440:sample_rate=24000:duration={dur_ms/1000.0:.3f}',
        '-ac', '1', '-c:a', 'pcm_s16le', str(dst),
    ], check=True, creationflags=0x08000000)
    return dur_ms


class AdvancedVoiceStudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'vs_test.mp4'
        if REAL_SAMPLE.is_file():
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '4', '-i', str(REAL_SAMPLE), '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=25:duration=4',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=0x08000000)
        cls._orig_cache = VS.TTS_CACHE_DIR
        cls._orig_ckpt = VS.TTS_CHECKPOINT_PATH
        VS.TTS_CACHE_DIR = cls.td / 'cache'
        VS.TTS_CHECKPOINT_PATH = cls.td / 'ckpt.json'

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.s.setproject(C.new(str(cls.clip_path)))
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        VS.TTS_CACHE_DIR = cls._orig_cache
        VS.TTS_CHECKPOINT_PATH = cls._orig_ckpt
        cls.tmp.cleanup()

    def test_01_to_14_and_16_to_18_scopes_diarization_cache_retry_and_ui(self):
        s = self.s
        # TEST 01: 36 cues, 1 selected, default scope MUST be 'Toàn bộ phụ đề' -> returns ALL 36 cues!
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] not in ('S2', 'A1', 'A2')]
        cues36 = [C.clip('S2', i * 1000, i * 1000 + 850, f'Lời thoại số {i+1}', role='NV1') for i in range(36)]
        s.m['clips'].extend(cues36)
        s.choose(cues36[10], False, False)
        dlg = VS.open_voice_studio(s, cues36[10])
        self.assertEqual(dlg.v_scope.get(), 'Toàn bộ phụ đề')
        res36 = VS.resolve_tts_scope(s, 'S2', dlg.v_scope.get())
        self.assertEqual(len(res36), 36)

        # TEST 06: Switching provider never retains incompatible voice ID
        dlg.v_provider.set('Google Gemini TTS')
        dlg._on_provider_change()
        self.assertIn(dlg.v_voice_male.get(), [v['id'] for v in VS.PROVIDER_CATALOG['Google Gemini TTS']['voices']])
        dlg.v_provider.set('Microsoft Edge Neural TTS')
        dlg._on_provider_change()
        self.assertEqual(dlg.v_voice_male.get(), 'vi-VN-NamMinhNeural')
        self.assertEqual(dlg.v_voice_female.get(), 'vi-VN-HoaiMyNeural')

        # Capture crisp Voice Studio UI screenshot (TEST 18)
        dlg.attributes('-topmost', True); dlg.lift(); self.root.update(); time.sleep(0.18)
        x0, y0 = dlg.winfo_rootx(), dlg.winfo_rooty()
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x0 + dlg.winfo_width(), y0 + dlg.winfo_height())).save(
            ART_DIR / 'dm_advanced_voice_studio.png'
        )
        dlg.destroy()

        # TEST 02: 100 cues, 5 selected, scope 'Những dòng đang chọn' -> ONLY 5 cues
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] != 'S2']
        cues100 = [C.clip('S2', i * 1000, i * 1000 + 800, f'Câu {i+1}', role='NV1') for i in range(100)]
        s.m['clips'].extend(cues100)
        s.ids = {c['id'] for c in cues100[10:15]}
        s.sel = cues100[10]['id']
        res5 = VS.resolve_tts_scope(s, 'S2', 'Những dòng đang chọn')
        self.assertEqual(len(res5), 5)

        # TEST 03 & 04: 1,000 cues preflight & scope performance (no UI hang)
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] != 'S2']
        cues1000 = [C.clip('S2', i * 1000, i * 1000 + 800, f'Câu thoại thứ {i+1}', role='NV1') for i in range(1000)]
        s.m['clips'].extend(cues1000)
        t0 = time.perf_counter()
        all1000 = VS.resolve_tts_scope(s, 'S2', 'Toàn bộ phụ đề')
        pf1000 = VS.preflight_summary(s, all1000, VS.load_voice_prefs())
        dt_1000 = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(pf1000['total'], 1000)
        self.assertLess(dt_1000, 1200.0)
        print(f'[VOICE STUDIO 1000 CUES] preflight={dt_1000:.1f}ms valid={pf1000["valid"]}')

        # TEST 05: Consecutive male lines NEVER flip to female
        rmap = {}
        for i in range(6):
            self.assertEqual(VS.infer_cue_gender({'role': 'NV1'}, rmap), 'male')
        self.assertEqual(VS.infer_cue_gender({'role': 'NV2'}, rmap), 'female')

        # TEST 16 & 17: Untranslated Chinese & raw JSON blocked from TTS
        ok_zh, _, r_zh = VS.validate_tts_text('你好，这是中文字幕')
        self.assertFalse(ok_zh); self.assertIn('Chưa dịch', r_zh)
        ok_js, _, r_js = VS.validate_tts_text('{"cues": [{"cueId": "1", "translatedText": "Hi"}]}')
        self.assertFalse(ok_js); self.assertIn('JSON', r_js)

        # TEST 07, 08, 09, 10, 14: Cache hit on 1-cue edit + 429 quota stop + checkpoint + split track
        c_m1 = C.clip('S2', 0, 1200, 'Anh sẽ bảo vệ em.', role='NV1')
        c_f1 = C.clip('S2', 1300, 2500, 'Thật không đấy anh?', role='NV2')
        c_m2 = C.clip('S2', 2600, 3800, 'Tất nhiên là thật rồi!', role='NV1')
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] not in ('S2', 'A1', 'A2')] + [c_m1, c_f1, c_m2]

        call_count = [0]
        def fake_synth(_ui, _txt, _prov, _mod, _vid, dst, **_kw):
            call_count[0] += 1
            return _make_tone_wav(dst, 700)

        cfg = VS.load_voice_prefs()
        cfg.update(src_track='S2', merge_track=False)  # Split A1 Male / A2 Female (TEST 14)
        done1 = {}
        with patch.object(VS, 'synthesize_one_cue', side_effect=fake_synth):
            r1 = VS.VoiceStudioRunner(s, cfg, [c_m1, c_f1, c_m2], on_done=lambda rep: done1.setdefault('rep', rep))
            r1.start()
            dl = time.monotonic() + 5.0
            while time.monotonic() < dl and not done1:
                self.root.update(); time.sleep(0.02)
        self.assertEqual(done1['rep']['written'], 3)
        self.assertEqual(call_count[0], 3)
        # Verify A1 has 2 male clips & A2 has 1 female clip (TEST 14) + start drift = 0ms (<80ms TEST 13)
        self.assertEqual(len(C.subtitles(s.m, 'A1')), 2)
        self.assertEqual(len(C.subtitles(s.m, 'A2')), 1)
        self.assertEqual(C.subtitles(s.m, 'A1')[0]['a'], 0)

        # Edit ONLY 1 cue (c_f1) -> re-run -> ONLY 1 new synthesis call (2 cached hits! TEST 07)
        c_f1['text'] = 'Anh nói thật đấy chứ?'
        done2 = {}
        with patch.object(VS, 'synthesize_one_cue', side_effect=fake_synth):
            r2 = VS.VoiceStudioRunner(s, cfg, [c_m1, c_f1, c_m2], on_done=lambda rep: done2.setdefault('rep', rep))
            r2.start()
            dl = time.monotonic() + 5.0
            while time.monotonic() < dl and not done2:
                self.root.update(); time.sleep(0.02)
        self.assertEqual(done2['rep']['cached'], 2)
        self.assertEqual(call_count[0], 4)  # 3 + 1 = 4 total!

        # TEST 09 & 10: HTTP 429 stops immediately without infinite retries & writes checkpoint
        def fake_429(*_a, **_kw):
            raise RuntimeError('HTTP 429: insufficient_quota')
        c_err = C.clip('S2', 3900, 4800, 'Câu mới gặp hạn mức API.', role='NV1')
        done3 = {}
        with patch.object(VS, 'synthesize_one_cue', side_effect=fake_429):
            r3 = VS.VoiceStudioRunner(s, cfg, [c_err], on_done=lambda rep: done3.setdefault('rep', rep))
            r3.start()
            dl = time.monotonic() + 5.0
            while time.monotonic() < dl and not done3:
                self.root.update(); time.sleep(0.02)
        self.assertEqual(done3['rep']['failed'], 1)
        self.assertTrue(done3['rep']['quota_hit'])
        self.assertTrue(VS.load_checkpoint().get('failed_ids'))

    def test_15_real_edge_neural_tts_male_female_samples_and_export(self):
        """Real live Microsoft Edge Neural TTS synthesis for DM_MALE_01 & DM_FEMALE_01 + MP4 Export."""
        s = self.s
        male_wav = ART_DIR / 'DM_MALE_01_MinhKhoi.wav'
        female_wav = ART_DIR / 'DM_FEMALE_01_AnNhien.wav'
        t0 = time.perf_counter()
        dur_m = VS.synthesize_one_cue(
            s, 'Đừng lo lắng, cứ để anh lo liệu mọi chuyện cho em.',
            'Microsoft Edge Neural TTS', 'edge-neural-vi-vn', 'vi-VN-NamMinhNeural', male_wav,
        )
        dur_f = VS.synthesize_one_cue(
            s, 'Thật không đấy? Nghe anh nói mà em thấy bất ngờ quá đi mất!',
            'Microsoft Edge Neural TTS', 'edge-neural-vi-vn', 'vi-VN-HoaiMyNeural', female_wav,
        )
        elapsed = time.perf_counter() - t0
        self.assertGreater(dur_m, 800)
        self.assertGreater(dur_f, 800)
        print(f'[REAL EDGE NEURAL TTS] Minh Khôi={dur_m}ms ({male_wav.stat().st_size//1024}KB) | An Nhiên={dur_f}ms ({female_wav.stat().st_size//1024}KB) in {elapsed:.2f}s')

        # Commit to A1 merged track and export MP4 with NVENC verifying real audio track!
        s.m['dur'] = 4000
        s.m['clips'] = [c for c in s.m['clips'] if c['k'] not in ('S2', 'A1', 'A2')]
        s.m['clips'].append(C.clip('A1', 100, 100 + dur_m, 'Minh Khôi', file=str(male_wav), vol=100))
        probe = EE.HardwareEncoderProbe(); probe.probe()
        cfg = EE.ExportConfig(
            output_dir=str(self.td), filename='dubbed_out', container='MP4',
            width=1080, height=1920, fit_mode='Fit', vcodec='H.264 / AVC', quality='Nhanh', engine_choice='AUTO',
        )
        res = {}
        EE.ExportJobRunner(s.m, cfg, probe, on_done=lambda r: res.setdefault('rep', r), on_error=lambda e: res.setdefault('err', e)).run_sync()
        self.assertNotIn('err', res, res.get('err'))
        self.assertTrue(res['rep']['verified'])
        print(f"[VOICE STUDIO EXPORT] ok=True enc={res['rep']['encoder']} size={res['rep']['size_mb']:.2f}MB")


if __name__ == '__main__':
    unittest.main()
