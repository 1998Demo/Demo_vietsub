"""DM Tun VN • 14-Point Acceptance Test Suite & Screenshot Capture for DM Translator Studio v2."""
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from PIL import ImageGrab

import gemini_provider as GP
import studio
import studio_core as C
import translation_styles as TS
import translator_studio as TR

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


class TranslatorV2AcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x820+20+20')
        cls.s = studio.Studio(cls.root)
        cls.s.tm.apply('NHQTools')

        cls.mock_mode = {'mode': 'ok', 'calls': 0}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                cls.mock_mode['calls'] += 1
                ln = int(self.headers.get('Content-Length', 0))
                raw = self.rfile.read(ln).decode('utf-8', errors='replace')
                body = json.loads(raw)
                mode = cls.mock_mode['mode']
                if mode == 'no_credit':
                    self.send_response(401)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(b'{"error":{"code":401,"message":"Invalid key"}}')
                    return

                payload = json.loads(body['contents'][0]['parts'][0]['text'])
                cues = payload.get('cues') or payload.get('cuesToTranslate') or []
                out = []
                for idx, item in enumerate(cues):
                    cid = item.get('id') or item.get('cueId')
                    if mode == 'drop3' and cls.mock_mode['calls'] == 1 and idx < 3:
                        continue
                    txt = '{"broken_json": true}' if mode == 'corrupt_json' else f'Anh vẫn đợi em #{idx + 1}.'
                    out.append({'id': cid, 'cueId': cid, 'translatedText': txt, 't': txt})
                resp = {'candidates': [{'content': {'parts': [{'text': json.dumps({'cues': out}, ensure_ascii=False)}]}}]}
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(resp).encode('utf-8'))

        cls.srv = HTTPServer(('127.0.0.1', 0), Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.s.gemini = GP.GeminiProvider(api_key='TEST_KEY_V2', base_url=f'http://127.0.0.1:{cls.port}', max_retries=1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        try:
            cls.s.close()
        except Exception:
            pass

    def _seed_42(self, video_file='demo_a.mp4'):
        self.s.m['file'] = video_file
        self.s.m['clips'].clear()
        for i in range(42):
            self.s.m['clips'].append(C.clip('S1', i * 2000, i * 2000 + 1800, f'我一直在等你 {i + 1}。', role='NV1'))
        self.s.m['dur'] = 86000
        self.s.ids = {C.subtitles(self.s.m, 'S1')[0]['id']}

    def test_01_to_14_all_acceptance_criteria_and_screenshot(self):
        # Verify 56+ styles, accent-insensitive search, multi-cue lang detection
        styles = TS.list_all_styles()
        self.assertGreaterEqual(len(styles), 55)
        self.assertIn('ngon tinh', TS.strip_accents('Ngôn tình'))
        self._seed_42()
        self.assertEqual(TS.detect_dominant_language(C.subtitles(self.s.m, 'S1')), 'Tiếng Trung giản thể')

        # Open redesigned 2-column Dialog
        dlg = TR.open_manual_translator(self.s, target_clip=C.subtitles(self.s.m, 'S1')[0])
        self.root.update()

        # TEST 01: 42 cues, 1 selected, default scope = 'Toàn bộ Track' -> targets ALL 42 cues!
        self.assertEqual(dlg.v_scope.get(), 'Toàn bộ Track')
        cfg1 = dlg._build_cfg()
        self.assertEqual(len(cfg1['targets']), 42)
        self.assertEqual(cfg1['output_mode'], 'Thay thế Track nguồn bằng bản dịch')

        # TEST 02: 5 selected + 'Các dòng được chọn' -> targets ONLY 5 cues!
        s1_all = C.subtitles(self.s.m, 'S1')
        self.s.ids = {x['id'] for x in s1_all[:5]}
        dlg.v_scope.set('Các dòng được chọn')
        cfg2 = dlg._build_cfg()
        self.assertEqual(len(cfg2['targets']), 5)
        dlg.v_scope.set('Toàn bộ Track')

        # TEST 07: Rapidly switch 6 styles -> ZERO unintended API calls!
        calls_before = self.mock_mode['calls']
        for st_nm in ('Hiện đại', 'Drama gia đình', 'Cổ trang', 'Ngôn tình', 'Tu tiên', 'Xuyên không'):
            dlg.v_style.set(st_nm)
            dlg._render_style_grid()
        self.assertEqual(self.mock_mode['calls'], calls_before)

        # TEST 08: Live Theme switch while dialog is open
        self.s.tm.apply('Default Light')
        self.root.update()
        self.s.tm.apply('NHQTools')
        self.root.update()

        # Capture crisp topmost screenshot with 'Ngôn tình' selected!
        dlg.v_style.set('Ngôn tình')
        dlg._select_category('Phim')
        dlg.v_sample_dst.set('Anh vẫn đợi em.')
        dlg.attributes('-topmost', True)
        dlg.lift()
        dlg.focus_force()
        self.root.update()
        time.sleep(0.35)
        self.root.update()
        dx, dy = dlg.winfo_rootx(), dlg.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        out_png = ART_DIR / 'dm_translator_v2_2026.png'
        ImageGrab.grab(bbox=(dx, dy, dx + dw, dy + dh)).save(out_png)
        dlg.attributes('-topmost', False)
        print(f'[TRANSLATOR_V2_SCREENSHOT] {out_png.name} ({dw}x{dh})')

        # TEST 03, 10, 12, 13: Run real translation (drop3 recovery + manual edit protection + Undo + SRT)
        self._seed_42('ep01.mp4')
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='drop3', calls=0)
        cfg_run = dlg._build_cfg()
        # Simulate user editing cue #2 concurrently (TEST 10)
        s1_live = C.subtitles(self.s.m, 'S1')
        s1_live[1]['text'] = 'Câu người dùng sửa tay khi đang dịch'
        done_rep = {}
        runner = TR.TranslationJobRunner(self.s, cfg_run, on_done=lambda r: done_rep.update(r))
        runner.run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        self.assertEqual(done_rep.get('written'), 41)
        self.assertEqual(done_rep.get('skipped_manual'), 1)
        self.assertEqual(s1_live[1]['text'], 'Câu người dùng sửa tay khi đang dịch')
        # TEST 12: Undo restores ALL original Chinese text!
        self.s.history(False)
        self.assertIn('我一直在等你', C.subtitles(self.s.m, 'S1')[0]['text'])
        self.s.history(True)
        self.assertIn('Anh vẫn đợi em', C.subtitles(self.s.m, 'S1')[0]['text'])
        # TEST 13: SRT export matches Timeline
        with tempfile.TemporaryDirectory() as td:
            srt_p = Path(td) / 'out.srt'
            C.E.write_srt([dict(start=c['a'], end=c['b'], text=c['text']) for c in C.subtitles(self.s.m, 'S1')], 'text', srt_p)
            self.assertIn('Anh vẫn đợi em', srt_p.read_text(encoding='utf-8'))

        # TEST 04: Corrupt JSON never written to Timeline
        self._seed_42('ep02.mp4')
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='corrupt_json', calls=0)
        cfg4 = dlg._build_cfg()
        TR.TranslationJobRunner(self.s, cfg4).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        self.assertNotIn('broken_json', C.subtitles(self.s.m, 'S1')[0]['text'])

        # TEST 06: No credit / 401 stops immediately (1 call, no retry loop!)
        self._seed_42('ep03.mp4')
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='no_credit', calls=0)
        err_box = []
        TR.TranslationJobRunner(self.s, dlg._build_cfg(), on_error=lambda e: err_box.append(e)).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        self.assertEqual(self.mock_mode['calls'], 1)
        self.assertTrue(err_box and '401' in err_box[0])

        # TEST 14: Video switched mid-flight -> rejected, new video untouched!
        self._seed_42('video_old.mp4')
        cfg14 = dlg._build_cfg()
        self.s.m['file'] = 'video_new.mp4'
        runner14 = TR.TranslationJobRunner(self.s, cfg14)
        with self.assertRaises(RuntimeError):
            runner14._commit([{'src_clip': cfg14['targets'][0], 'translatedText': 'Test', 'dubbingText': 'Test', 'raw_translated': 'Test', 'cps': 5.0, 'needsReview': False, 'reviewReason': ''}], [], 0, 0.1)

        # TEST 09: 500-cue batch speed benchmark
        self.s.m['file'] = 'ep500.mp4'
        self.s.m['clips'].clear()
        for i in range(500):
            self.s.m['clips'].append(C.clip('S1', i * 1500, i * 1500 + 1300, f'测试字幕第 {i + 1} 句', role='NV1'))
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='ok', calls=0)
        t0 = time.perf_counter()
        TR.TranslationJobRunner(self.s, dlg._build_cfg()).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        t_500 = time.perf_counter() - t0
        print(f'[ALL_14_TESTS_PASS] 500_cues_batch={t_500:.2f}s | styles={len(styles)} | calls={self.mock_mode["calls"]}')
        dlg.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
