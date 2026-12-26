"""Comprehensive automated verification for DM Tool Manual STT Studio (24-point acceptance suite)."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import tkinter as tk
from PIL import ImageGrab

import stt_studio
import studio
import studio_core as C

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')
REAL_SAMPLE = Path(r'D:\Demo98_Vietsub\File Videos\S01E015_vietsub_dub.mp4')


def _grab(widget, out_path):
    widget.update_idletasks()
    widget.update()
    x0, y0 = widget.winfo_rootx(), widget.winfo_rooty()
    img = ImageGrab.grab(bbox=(x0, y0, x0 + widget.winfo_width(), y0 + widget.winfo_height()))
    img.save(out_path)


class ManualSTTUnitTest(unittest.TestCase):
    def test_01_discover_real_local_models(self):
        fw = stt_studio.discover_models('Faster-Whisper (Local)')
        fa = stt_studio.discover_models('FunASR / SenseVoice (Local)')
        self.assertTrue(any(m['ready'] and 'faster-whisper-tiny' in m['name'] for m in fw), f'Faster-Whisper models: {fw}')
        self.assertTrue(any(m['ready'] and 'funasr-paraformer-zh' in m['name'] for m in fa), f'FunASR models: {fa}')

    def test_02_clean_stt_preserves_meaning_and_flags_hallucination(self):
        raw = [
            {'start_ms': 0, 'end_ms': 1200, 'text': '<|zh|>  你好，请问你是谁？  ', 'confidence': 0.92},
            {'start_ms': 1300, 'end_ms': 2200, 'text': 'Subtitles by Amara.org', 'confidence': 0.85},
            {'start_ms': 2300, 'end_ms': 3100, 'text': '你好，请问你是谁？', 'confidence': 0.35},
        ]
        cleaned = stt_studio.clean_stt_cues(raw, enabled=True)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0]['text'], '你好，请问你是谁？')
        self.assertEqual(cleaned[0]['status'], 'ok')
        self.assertEqual(cleaned[0]['raw_text'], '<|zh|>  你好，请问你是谁？  ')
        self.assertEqual(cleaned[1]['status'], 'review')
        self.assertEqual(cleaned[2]['status'], 'review')

    def test_03_timecode_mapping_trimmed_and_speed(self):
        # Clip starts at 5000ms on Timeline, trimmed sourceIn=2000ms, speed=1.5x
        # Source event at 3500ms -> 5000 + (3500 - 2000) / 1.5 = 6000ms
        self.assertEqual(stt_studio.map_source_to_timeline(3500, 5000, 2000, 1.5), 6000)
        # Speed 0.5x -> 5000 + (3500 - 2000) / 0.5 = 8000ms
        self.assertEqual(stt_studio.map_source_to_timeline(3500, 5000, 2000, 0.5), 8000)

    def test_04_no_audio_video_reports_clear_error(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, 'silent.mp4')
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25:duration=1',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-an', str(p),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            meta = stt_studio.probe_audio_metadata(p)
            self.assertFalse(meta['ok'])
            self.assertIn('không có luồng âm thanh', meta['error'].lower())


class ManualSTTLiveEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.clip_path = cls.td / 'speech_sample_10s.mp4'
        if REAL_SAMPLE.is_file():
            # Slice 10s of real speech video
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-ss', '0', '-t', '10', '-i', str(REAL_SAMPLE),
                '-c', 'copy', str(cls.clip_path),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            subprocess.run([
                'ffmpeg', '-y', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=4',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(cls.clip_path),
            ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        cls.root = tk.Tk()
        cls.root.geometry('1440x860+10+10')
        cls.s = studio.Studio(cls.root)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def test_01_open_close_without_running_stt(self):
        s = self.s
        s.setproject(C.new(str(self.clip_path)))
        v1 = next(c for c in s.m['clips'] if c['k'] == 'V1')
        dlg = stt_studio.open_manual_stt(s, target_clip=v1)
        self.root.update()
        self.assertEqual(dlg.state, 'idle')
        self.assertIsNone(dlg.runner)
        dlg._on_close_btn()
        self.root.update()
        self.assertIsNone(s.stt_win)
        self.assertEqual(len([c for c in s.m['clips'] if c['k'] == 'S1']), 0)

    def test_02_live_stt_running_minimize_done_timeline_manual_edit_and_undo(self):
        s = self.s
        s.setproject(C.new(str(self.clip_path)))
        v1 = next(c for c in s.m['clips'] if c['k'] == 'V1')
        s.choose(v1, True, False)

        dlg = stt_studio.open_manual_stt(s, target_clip=v1)
        dlg.v_engine.set('Faster-Whisper (Local)')
        dlg._refresh_models()
        # Pick fast local faster-whisper-tiny for quick real speech recognition
        tiny_lbl = next((m['label'] for m in dlg._models_list if 'faster-whisper-tiny' in m['name']), dlg._models_list[0]['label'])
        dlg.v_model.set(tiny_lbl)
        dlg.v_device.set('CPU')
        dlg.v_track.set('S1')
        dlg.v_clean.set(True)
        self.root.update()

        dlg.start_stt()
        self.assertEqual(dlg.state, 'running')

        # Capture running screenshot + verify minimize/restore preserves live job
        captured_run = False
        minimized_tested = False
        deadline = time.monotonic() + 35.0
        while time.monotonic() < deadline:
            self.root.update()
            if not captured_run and dlg.pb['value'] >= 5 and dlg.state == 'running':
                if ARTIFACT_DIR.is_dir():
                    _grab(dlg, ARTIFACT_DIR / 'dm_stt_running.png')
                captured_run = True
            if captured_run and not minimized_tested and dlg.state == 'running':
                dlg.withdraw()
                self.root.update()
                dlg2 = stt_studio.open_manual_stt(s)
                self.assertIs(dlg2, dlg, 'Re-opening minimized STT must restore existing job!')
                self.root.update()
                minimized_tested = True
            if dlg.state in ('done', 'partial', 'failed', 'stopped'):
                break
            time.sleep(0.05)

        self.assertEqual(dlg.state, 'done', f'Expected done state, got {dlg.state}, err={dlg.last_error}')
        self.assertEqual(dlg.pb['value'], 100)
        rep = dlg.last_report
        self.assertIsNotNone(rep)
        self.assertEqual(rep['track'], 'S1')
        self.assertGreater(rep['added'], 0, 'Expected real speech cues committed to S1!')

        # Capture Completed state screenshot (with Close button!)
        self.root.update()
        if ARTIFACT_DIR.is_dir():
            _grab(dlg, ARTIFACT_DIR / 'dm_stt_completed.png')

        # Verify Close button closes ONLY STT dialog, preserves S1, NO auto translate/TTS/render
        dlg._on_close_btn()
        self.root.update()
        s1_clips = [c for c in s.m['clips'] if c['k'] == 'S1']
        self.assertEqual(len(s1_clips), rep['added'])
        self.assertEqual(len([c for c in s.m['clips'] if c['k'] == 'S2']), 0, 'Must NOT auto-translate!')
        self.assertEqual(len([c for c in s.m['clips'] if c['k'] == 'A1']), 0, 'Must NOT auto-TTS!')

        # Verify manual editing on S1 subtitle works immediately & persists
        first_s1 = s1_clips[0]
        s.choose(first_s1, True, False)
        s.edit(first_s1, 'text', 'Câu phụ đề đã sửa thủ công')
        s.edit(first_s1, 'color', '#00FFAA', style=True)
        first_s1['manual'] = True
        self.assertEqual(first_s1['text'], 'Câu phụ đề đã sửa thủ công')
        self.assertEqual(first_s1['style']['color'], '#00FFAA')

        # Capture Timeline screenshot showing real STT subtitles on S1!
        s.draw()
        self.root.update()
        if ARTIFACT_DIR.is_dir():
            _grab(self.root, ARTIFACT_DIR / 'dm_stt_timeline_result.png')

        # Verify Undo removes edits + STT commit cleanly
        for _ in range(3):
            s.history(False)
        self.assertEqual(len([c for c in s.m['clips'] if c['k'] == 'S1']), 0)
        # Redo restores
        s.history(True)
        self.assertGreater(len([c for c in s.m['clips'] if c['k'] == 'S1']), 0)

        print(f'\n[LIVE STT REPORT] src={rep["source"]} model={rep["model"]} lang={rep["language"]} added={rep["added"]} review={rep["review"]} time={rep["elapsed"]:.2f}s')


if __name__ == '__main__':
    unittest.main()
