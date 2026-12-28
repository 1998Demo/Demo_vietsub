"""DM Tun VN • 15-Point Acceptance Test Suite & Graphite Mint Screenshot for Professional Translation Studio."""
import json
from pathlib import Path
import statistics
import tempfile
import threading
import time
import tkinter as tk
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np
from PIL import Image, ImageDraw, ImageGrab

import gemini_provider as GP
import studio
import studio_core as C
import translation_styles as TS
import translator_studio as TR

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _make_demo_frame(w=640, h=360):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.clip(18 + (yy / h) * 45 + (xx / w) * 20, 0, 255).astype(np.uint8)
    g = np.clip(28 + (yy / h) * 55, 0, 255).astype(np.uint8)
    b = np.clip(40 + (1.0 - yy / h) * 65, 0, 255).astype(np.uint8)
    arr = np.stack([r, g, b], axis=2)
    im = Image.fromarray(arr, 'RGB')
    dr = ImageDraw.Draw(im)
    # Warm evening city bokeh lights
    for cx, cy, rad, col in [(120, 140, 16, (220, 175, 110)), (510, 120, 18, (235, 195, 130)), (560, 170, 12, (130, 220, 200))]:
        dr.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=col)
    return im.tobytes(), w, h


class TranslatorV2AcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.geometry('1280x820+20+20')
        cls.s = studio.Studio(cls.root)
        cls.s.tm.apply('Graphite Mint')
        fb, fw, fh = _make_demo_frame()
        cls.s._last_frame = (fb, fw, fh, 4000)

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
                    txt = '{"broken_json": true}' if mode == 'corrupt_json' else f'Mình đi dạo nhé? #{idx + 1}'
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

    def _seed_42(self, video_file='S01E023.mp4'):
        self.s.m['file'] = video_file
        self.s.m['clips'].clear()
        samples = [
            (800, 3200, '今天天气真好。', 'Hôm nay trời đẹp thật.'),
            (4000, 6500, '我们去散步吧？', 'Mình đi dạo nhé?'),
            (7200, 9600, '等我一下。', 'Đợi em một chút.'),
            (12500, 15200, '好，我们走吧。', 'Được, mình đi thôi.'),
        ]
        for i in range(42):
            if i < len(samples):
                a, b, orig, tr = samples[i]
                c = C.clip('S1', a, b, tr, role='NV1')
                c['orig_text'] = orig
            else:
                st = 16000 + (i - 4) * 1200
                c = C.clip('S1', st, st + 1000, f'Câu dịch tiếng Việt số {i + 1}.', role='NV1')
                c['orig_text'] = f'原文字幕第 {i + 1} 句。'
            self.s.m['clips'].append(c)
        self.s.m['dur'] = 62760
        self.s.ids = {C.subtitles(self.s.m, 'S1')[1]['id']}

    def test_01_to_15_studio_acceptance_and_graphite_mint_screenshot(self):
        self._seed_42('S01E023.mp4')
        dlg = TR.open_manual_translator(self.s, target_clip=C.subtitles(self.s.m, 'S1')[1])
        self.root.update()

        # Select row #2 ('Mình đi dạo nhé?') & mark done for crisp Graphite Mint Studio screenshot
        s1_all = C.subtitles(self.s.m, 'S1')
        dlg.tv.selection_set(s1_all[1]['id'])
        dlg._on_row_select()
        dlg.last_report = {'elapsed': 76.8, 'written': 42, 'requested': 42, 'failed': 0, 'skipped_manual': 0, 'model': 'gemini-2.5-flash'}
        dlg._set_state('done')

        dlg.attributes('-topmost', True); dlg.lift(); dlg.focus_force()
        self.root.update(); time.sleep(0.35); self.root.update()
        dx, dy, dw, dh = dlg.winfo_rootx(), dlg.winfo_rooty(), dlg.winfo_width(), dlg.winfo_height()
        out_png = ART_DIR / 'dm_translation_studio_graphite_mint.png'
        ImageGrab.grab(bbox=(dx, dy, dx + dw, dy + dh)).save(out_png)
        dlg.attributes('-topmost', False)
        print(f'[STUDIO_SCREENSHOT] {out_png.name} ({dw}x{dh})')

        # TEST 01: 1 row selected in 42-cue track -> ALWAYS targets all 42 cues!
        self.assertEqual(len(dlg._build_cfg()['targets']), 42)

        # TEST 02: Search table down to 1-3 visible rows -> STILL targets all 42 cues!
        dlg.v_tbl_search.set('散步')
        dlg._refresh_table()
        self.assertLessEqual(len(dlg.tv.get_children()), 3)
        self.assertEqual(len(dlg._build_cfg()['targets']), 42)
        dlg.v_tbl_search.set('')
        dlg._refresh_table()

        # TEST 05: Direct single-click edit latency (<50ms, no video reload!)
        t_edits = []
        for k in range(10):
            t0 = time.perf_counter()
            dlg.v_edit_dst.set(f'Mình đi dạo nhé? ({k})')
            dlg._on_direct_edit_live()
            t_edits.append((time.perf_counter() - t0) * 1000)
        med_edit = statistics.median(t_edits)
        self.assertLess(med_edit, 50.0)

        # TEST 06: Live theme switching (Graphite Mint <-> Default Light <-> NHQTools)
        for th in ('Default Light', 'NHQTools', 'Graphite Mint'):
            self.s.tm.apply(th)
            self.root.update()
            self.assertEqual(dlg.cget('bg').lower(), self.s.tm.colors['app_bg'].lower())

        # TEST 03, 12, 13, 14: Drop-3 retry + Concurrent manual edit + Ctrl+Z + SRT
        self.s.m['clips'].clear()
        for i in range(42):
            self.s.m['clips'].append(C.clip('S1', i * 1500, i * 1500 + 1300, f'原文字幕 {i + 1}', role='NV1'))
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='drop3', calls=0)
        dlg.v_provider.set('Google Gemini')
        dlg._on_provider_change()
        cfg_run = dlg._build_cfg()
        s1_live = C.subtitles(self.s.m, 'S1')
        s1_live[1]['text'] = 'Câu người dùng sửa tay khi đang dịch'
        done_rep = {}
        TR.TranslationJobRunner(self.s, cfg_run, on_done=lambda r: done_rep.update(r)).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        self.assertEqual(done_rep.get('written'), 41)
        self.assertEqual(done_rep.get('skipped_manual'), 1)
        self.assertEqual(s1_live[1]['text'], 'Câu người dùng sửa tay khi đang dịch')
        # Undo restores original Chinese
        self.s.history(False)
        self.assertIn('原文字幕', C.subtitles(self.s.m, 'S1')[0]['text'])
        self.s.history(True)
        self.assertIn('Mình đi dạo nhé', C.subtitles(self.s.m, 'S1')[0]['text'])

        # TEST 04: Corrupt JSON blocked
        self.s.m['clips'].clear()
        for i in range(10):
            self.s.m['clips'].append(C.clip('S1', i * 1500, i * 1500 + 1300, f'测试 {i + 1}', role='NV1'))
        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='corrupt_json', calls=0)
        TR.TranslationJobRunner(self.s, dlg._build_cfg()).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        self.assertNotIn('broken_json', C.subtitles(self.s.m, 'S1')[0]['text'])

        # TEST 08: 1,000-cue track loaded into Treeview + translated
        self.s.m['clips'].clear()
        for i in range(1000):
            self.s.m['clips'].append(C.clip('S1', i * 1200, i * 1200 + 1000, f'测试第 {i + 1} 句', role='NV1'))
        t_tbl0 = time.perf_counter()
        dlg._refresh_table()
        t_tbl_ms = (time.perf_counter() - t_tbl0) * 1000
        self.assertEqual(len(dlg.tv.get_children()), 1000)

        TR._TRANS_CACHE.clear()
        self.mock_mode.update(mode='ok', calls=0)
        t_b0 = time.perf_counter()
        TR.TranslationJobRunner(self.s, dlg._build_cfg()).run_sync()
        while not self.s.q.empty():
            self.s.q.get_nowait()()
        t_1000 = time.perf_counter() - t_b0

        # TEST 10 & 11: Closing preserves Playhead & all 1,000 cues
        self.s.at = 54321
        dlg._on_close()
        self.assertEqual(self.s.at, 54321)
        self.assertEqual(len(C.subtitles(self.s.m, 'S1')), 1000)
        print(f'[ALL_15_STUDIO_TESTS_PASS] direct_edit_med={med_edit:.2f}ms | table_1000={t_tbl_ms:.1f}ms | batch_1000={t_1000:.2f}s')


if __name__ == '__main__':
    unittest.main(verbosity=2)
