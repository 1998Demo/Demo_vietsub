"""Automated Verification & Benchmark Suite for DM Tun VN Gemini Turbo Translation Engine."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time
import unittest

import gemini_provider as GP
import gemini_turbo_translator as GTT
from studio_core import clip


class GeminiTurboTranslatorTest(unittest.TestCase):
    def test_01_http2_and_orjson_transport_ready(self):
        prov = GP.GeminiProvider(api_key='AIzaSyDummyTestKey0000000000000000')
        self.assertIsNotNone(GP._orjson, 'orjson should be installed and active')
        self.assertIsNotNone(GP._httpx, 'httpx should be installed and active')
        self.assertTrue(prov._http2_enabled, 'HTTPS GeminiProvider must enable HTTP/2 multiplexing')

    def test_02_thinking_budget_zero_and_400_fallback(self):
        seen_bodies = []

        class _H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                ln = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(ln).decode('utf-8'))
                seen_bodies.append(body)
                # First request has thinkingConfig -> simulate a model that returns 400
                if 'thinkingConfig' in body.get('generationConfig', {}):
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"thinkingConfig not supported"}}')
                    return
                payload = json.loads(body['contents'][0]['parts'][0]['text'])
                out = [{'cueId': c['cueId'], 'translatedText': 'Xin chào bạn!', 'dubbingText': 'Xin chào bạn!', 'needsReview': False} for c in payload['cues']]
                resp = {'candidates': [{'content': {'parts': [{'text': json.dumps({'cues': out})}]}}]}
                raw = json.dumps(resp).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(('127.0.0.1', 0), _H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            prov = GP.GeminiProvider(api_key='AIzaSyTestFallbackKey12345678901234', base_url=f'http://127.0.0.1:{srv.server_address[1]}')
            res = prov.translate([{'cueId': 'c1', 'sourceText': '你好'}], model_id='gemini-helium', fast_mode=True)
            self.assertEqual(len(seen_bodies), 2)
            self.assertEqual(seen_bodies[0]['generationConfig']['thinkingConfig']['thinkingBudget'], 0)
            self.assertNotIn('thinkingConfig', seen_bodies[1]['generationConfig'])
            self.assertEqual(res['valid']['c1']['translatedText'], 'Xin chào bạn!')
        finally:
            srv.shutdown()
            srv.server_close()

    def test_03_200_cues_parallel_dedup_context_and_cjk_auto_repair(self):
        # 200 cues: 160 unique + 40 repeated common phrases -> dedup saves 40 cues automatically!
        # Also simulate: 3 dropped IDs + 2 residual CJK lines in Pass 1 -> Auto-Repair fixes 100%!
        clips = []
        for i in range(160):
            clips.append(clip('S1', i * 1000, i * 1000 + 900, f'台词内容第{i + 1}句', role='NV1' if i % 2 == 0 else 'NV2'))
        for j in range(40):
            clips.append(clip('S1', (160 + j) * 1000, (160 + j) * 1000 + 900, '台词内容第1句', role='NV1'))

        drop_ids = {clips[5]['id'], clips[42]['id'], clips[99]['id']}
        cjk_ids = {clips[12]['id'], clips[77]['id']}
        call_info = {'pass1_batches': 0, 'repair_batches': 0, 'saw_context': False, 'saw_glossary': False}

        class _FakeTurboProvider:
            def translate(self, req_cues, **kw):
                time.sleep(0.25)
                is_repair = 'SỬA LỖI BẮT BUỘC' in kw.get('context', '')
                if kw.get('prev_context') or kw.get('next_context'):
                    call_info['saw_context'] = True
                if kw.get('glossary') and kw['glossary'].get('speakers'):
                    call_info['saw_glossary'] = True
                valid = {}
                if is_repair:
                    call_info['repair_batches'] += 1
                    for q in req_cues:
                        valid[q['cueId']] = {
                            'translatedText': f'Bản dịch chuẩn xác cho {q["cueId"]}',
                            'dubbingText': f'Bản dịch chuẩn xác cho {q["cueId"]}',
                            'needsReview': False,
                        }
                else:
                    call_info['pass1_batches'] += 1
                    for q in req_cues:
                        cid = q['cueId']
                        if cid in drop_ids:
                            continue  # simulate dropped cueId
                        if cid in cjk_ids:
                            valid[cid] = {'translatedText': 'Bản dịch còn sót 汉字 chưa dịch', 'dubbingText': 'sót 汉字', 'needsReview': False}
                        else:
                            valid[cid] = {'translatedText': f'Lời thoại tiếng Việt {cid}', 'dubbingText': f'Lời thoại tiếng Việt {cid}', 'needsReview': False}
                return {'valid': valid, 'missing': [], 'duplicates': []}

        cache = {}
        lock = threading.Lock()
        turbo = GTT.GeminiTurboTranslator(_FakeTurboProvider(), cache, lock)

        t0 = time.perf_counter()
        res = turbo.translate_targets(
            clips, clips,
            model_id='gemini-helium', dst_lang='Tiếng Việt', style='Phim Trung hiện đại',
            full_ctx='Dịch tự nhiên', ctx_win=3,
            confirmed_samples=[{'source': '总裁', 'translation': 'Tổng giám đốc'}],
            auto_repair=True,
        )
        t_cold = time.perf_counter() - t0
        st = res['stats']

        # Verify 100% completeness & 0 residual CJK!
        self.assertEqual(len(res['translated_map']), 200)
        self.assertEqual(len(res['failed_ids']), 0)
        for cid, item in res['translated_map'].items():
            self.assertFalse(GTT.has_untranslated_cjk(item['translatedText'], 'Tiếng Việt'), f'Residual CJK in {cid}')
        self.assertEqual(st['dedup_hits'], 40)
        self.assertEqual(st['repaired'], 5)
        self.assertTrue(call_info['saw_context'])
        self.assertTrue(call_info['saw_glossary'])
        self.assertEqual(call_info['pass1_batches'], 4)  # 160 unique / 45 per batch = 4 parallel HTTP/2 batches!
        self.assertEqual(call_info['repair_batches'], 1)

        # Warm cache run (200 cues -> 0 API calls!)
        t1 = time.perf_counter()
        res2 = turbo.translate_targets(clips, clips, model_id='gemini-helium', dst_lang='Tiếng Việt', style='Phim Trung hiện đại', full_ctx='Dịch tự nhiên')
        t_warm_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(res2['stats']['api_batches'], 0)
        self.assertEqual(res2['stats']['cache_hits'], 200)
        self.assertEqual(len(res2['translated_map']), 200)

        # Old baseline: 200 / 12 = 17 sequential calls * 0.25s = 4.25s
        print(
            f'[GEMINI_TURBO_200] cold={t_cold:.3f}s (vs old seq 4.25s => {4.25 / t_cold:.1f}x) | '
            f'dedup={st["dedup_hits"]} | auto_repaired={st["repaired"]}/5 | '
            f'warm_cache={t_warm_ms:.1f}ms (0 API calls)'
        )


if __name__ == '__main__':
    unittest.main(verbosity=2)
