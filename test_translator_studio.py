"""20-point automated acceptance suite for DM Tool Professional Manual Subtitle Translator 2026."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
import tkinter as tk

import gemini_provider as GP
import studio
import studio_core as C
import translator_studio as TS

MOCK_KEY = 'AIzaSyMockTranslatorTestKey20269999'


class _MockTransHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_POST(self):
        if self.headers.get('x-goog-api-key') != MOCK_KEY:
            self.send_response(401); self.end_headers(); return
        ln = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(ln).decode('utf-8'))
        user_txt = body['contents'][0]['parts'][0]['text']
        payload = json.loads(user_txt)
        out = []
        for c in payload.get('cues', []):
            out.append({
                'cueId': c['cueId'],
                'translatedText': f"Bản dịch Việt: {c['sourceText']}",
                'dubbingText': f"Lời đọc Việt: {c['sourceText']}",
                'needsReview': False,
            })
        resp = {
            'candidates': [{'content': {'parts': [{'text': json.dumps({'cues': out}, ensure_ascii=False)}]}}],
            'usageMetadata': {'promptTokenCount': 200, 'candidatesTokenCount': 90},
        }
        raw = json.dumps(resp).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(raw)


class ManualTranslator2026Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.vid = cls.td / 'trans_test.mp4'
        subprocess.run([
            'ffmpeg', '-y', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=40',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-an', str(cls.vid),
        ], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        cls.srv = HTTPServer(('127.0.0.1', 0), _MockTransHandler)
        cls.base_url = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

        cls.root = tk.Tk()
        cls.root.geometry('1280x760+10+10')
        cls.s = studio.Studio(cls.root)
        cls.s.gemini = GP.GeminiProvider(api_key=MOCK_KEY, base_url=cls.base_url, registry=cls.s.gemini_registry)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.s.close()
        except Exception:
            pass
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def test_01_presets_cps_cleaner_and_model_filtering(self):
        self.assertEqual(len(TS.STYLE_PRESETS), 17)
        self.assertEqual(len(TS.MODEL_DEMAND_PRESETS), 5)
        txt, raw, cps, issues = TS.clean_translated_text('```Xin chào   bạn !```', 1000, max_cps=10, enabled=True)
        self.assertEqual(txt, 'Xin chào bạn!')
        self.assertGreater(cps, 10)
        self.assertTrue(any('CPS cao' in i for i in issues))
        # Ensure TTS/STT models never pass translation capability check
        ok_tts, _ = self.s.gemini.registry.validate_model_capability('gemini-3.8-flash-tts', 'translation')
        ok_stt, _ = self.s.gemini.registry.validate_model_capability('gemini-transcribe-1', 'translation')
        self.assertFalse(ok_tts)
        self.assertFalse(ok_stt)

    def test_02_20_translate_1_cue_10_cues_manual_protect_undo_and_no_auto_tts(self):
        s = self.s
        s.setproject(C.new(str(self.vid)))
        for i in range(1, 34):
            s.m['clips'].append(C.clip('S1', (i - 1) * 1000, (i - 1) * 1000 + 800, f'台词 {i}', role='NV1'))
        if 'S1' in s.m['hidden']:
            s.m['hidden'].remove('S1')
        s1_all = C.subtitles(s.m, 'S1')
        self.assertEqual(len(s1_all), 33)

        # 1) Translate ONLY 1 selected cue -> 32 others untouched!
        c1 = s1_all[0]
        s.choose(c1, False, False)
        dlg = TS.open_manual_translator(s, target_clip=c1)
        dlg.v_src_trk.set('S1')
        dlg.v_scope.set('Chỉ dòng đang chọn')
        self.assertEqual(TS.OUTPUT_MODES[0], 'Thay thế Track nguồn bằng bản dịch')
        dlg.v_out_mode.set(TS.OUTPUT_MODES[1])
        dlg.v_dest_trk.set('S2')
        dlg.v_provider.set('Google Gemini')
        dlg.v_model.set('gemini-helium')
        dlg.start_translate()

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and dlg.state == 'running':
            self.root.update()
            time.sleep(0.03)
        self.assertEqual(dlg.state, 'done')
        self.assertEqual(dlg.last_report['written'], 1)
        self.assertEqual(len(C.subtitles(s.m, 'S2')), 1)
        self.assertEqual(len(C.subtitles(s.m, 'A1')), 0, 'Must NOT auto-TTS after translate!')

        # Protect manually edited S2 cue + custom font
        s2_0 = C.subtitles(s.m, 'S2')[0]
        s2_0['text'] = 'Câu đã sửa tay giữ nguyên'
        s2_0['style']['font'] = 'Times New Roman'
        s2_0['manual'] = True

        # 2) Translate batch of 10 selected cues (includes c1 -> must protect manual s2_0!)
        s.ids = {x['id'] for x in s1_all[:10]}
        dlg.v_scope.set('Các dòng được chọn')
        dlg.v_protect.set(True)
        dlg.start_translate()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and dlg.state == 'running':
            self.root.update()
            time.sleep(0.03)
        self.assertEqual(dlg.state, 'done')
        self.assertEqual(dlg.last_report['written'], 9)
        self.assertEqual(dlg.last_report['skipped_manual'], 1)
        self.assertEqual(len(C.subtitles(s.m, 'S2')), 10)
        # Verify manual cue text & font preserved
        s2_first = C.subtitles(s.m, 'S2')[0]
        self.assertEqual(s2_first['text'], 'Câu đã sửa tay giữ nguyên')
        self.assertEqual(s2_first['style']['font'], 'Times New Roman')

        # 3) Close dialog preserves results; Undo reverts the 9-cue batch cleanly!
        dlg._on_close()
        self.root.update()
        self.assertEqual(len(C.subtitles(s.m, 'S2')), 10)
        s.history(False)
        self.assertEqual(len(C.subtitles(s.m, 'S2')), 1)
        s.history(True)
        self.assertEqual(len(C.subtitles(s.m, 'S2')), 10)


if __name__ == '__main__':
    unittest.main()
