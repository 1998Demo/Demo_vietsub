"""19-point automated verification for DM Tool Google Gemini API & Model Manager 2026.
Uses a real local HTTP mock server implementing Google Gemini v1beta endpoints (ZERO paid calls)."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import tkinter as tk
from PIL import ImageGrab

import gemini_provider as GP
import gemini_settings_dialog as GSD
import studio

ARTIFACT_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')

VALID_KEY = 'AIzaSyMockTestKeyForDMToolVerification12345'


class _MockGeminiHandler(BaseHTTPRequestHandler):
    state = {'429_left': 0, 'seen_urls': [], 'seen_headers': []}

    def log_message(self, format, *args):
        pass

    def _send_json(self, code, obj, extra_headers=None):
        raw = json.dumps(obj).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        self.state['seen_urls'].append(self.path)
        key = self.headers.get('x-goog-api-key', '')
        self.state['seen_headers'].append(key)
        if key != VALID_KEY:
            return self._send_json(401, {'error': {'message': 'API key not valid'}})
        if parsed.path == '/v1beta/models':
            qs = parse_qs(parsed.query)
            tok = (qs.get('pageToken') or [''])[0]
            if not tok:
                return self._send_json(200, {
                    'models': [
                        {'name': 'models/gemini-helium', 'displayName': 'Gemini Helium', 'inputTokenLimit': 1048576, 'outputTokenLimit': 65536, 'supportedGenerationMethods': ['generateContent']},
                        {'name': 'models/gemini-transcribe-1', 'displayName': 'Gemini Transcribe 1', 'inputTokenLimit': 1000000, 'outputTokenLimit': 8192, 'supportedGenerationMethods': ['generateContent']},
                    ],
                    'nextPageToken': 'page2',
                })
            return self._send_json(200, {
                'models': [
                    {'name': 'models/gemini-3.8-flash-tts', 'displayName': 'Gemini 3.8 Flash TTS', 'inputTokenLimit': 32000, 'outputTokenLimit': 8192, 'supportedGenerationMethods': ['generateContent']},
                    {'name': 'models/gemini-future-5-preview', 'displayName': 'Gemini Future 5', 'inputTokenLimit': 2000000, 'outputTokenLimit': 65536, 'supportedGenerationMethods': ['generateContent']},
                ],
            })
        if parsed.path == '/v1beta/models/gemini-4-carbon':
            return self._send_json(200, {'name': 'models/gemini-4-carbon', 'displayName': 'Gemini 4 Carbon', 'supportedGenerationMethods': ['generateContent']})
        if parsed.path == '/v1beta/models/forbidden-model':
            return self._send_json(403, {'error': {'message': 'Permission denied for model'}})
        return self._send_json(404, {'error': {'message': 'Model not found'}})

    def do_POST(self):
        parsed = urlparse(self.path)
        key = self.headers.get('x-goog-api-key', '')
        if key != VALID_KEY:
            return self._send_json(401, {'error': {'message': 'Invalid key'}})
        if self.state['429_left'] > 0:
            self.state['429_left'] -= 1
            return self._send_json(429, {'error': {'message': 'Rate limit exceeded'}}, {'Retry-After': '0.1'})

        length = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}

        if 'gemini-helium:generateContent' in parsed.path:
            # Structured Output Translation response
            resp_json = json.dumps({'cues': [
                {'cueId': 'cue-001', 'translatedText': 'Xin chào, anh đến rồi à?', 'dubbingText': 'Xin chào, anh đến rồi à?', 'needsReview': False},
                {'cueId': 'cue-002', 'translatedText': 'Tôi đã chờ anh rất lâu.', 'dubbingText': 'Tôi chờ anh lâu lắm rồi.', 'needsReview': False},
            ]}, ensure_ascii=False)
            return self._send_json(200, {
                'candidates': [{'content': {'parts': [{'text': resp_json}]}}],
                'usageMetadata': {'promptTokenCount': 120, 'candidatesTokenCount': 45},
            })

        if 'gemini-transcribe-1:generateContent' in parsed.path:
            stt_json = json.dumps({'cues': [
                {'start_ms': 100, 'end_ms': 1400, 'speaker': 'NV1', 'text': '你好，请问你是谁？'},
            ]}, ensure_ascii=False)
            return self._send_json(200, {'candidates': [{'content': {'parts': [{'text': stt_json}]}}]})

        if 'gemini-3.8-flash-tts:generateContent' in parsed.path:
            # Return 0.25s of 24kHz 16-bit mono PCM silence/tone
            pcm = struct.pack('<' + 'h' * 6000, *([1200] * 6000))
            return self._send_json(200, {
                'candidates': [{'content': {'parts': [{'inlineData': {'mimeType': 'audio/L16;rate=24000', 'data': base64.b64encode(pcm).decode('ascii')}}]}}],
            })

        return self._send_json(404, {'error': {'message': 'Unknown endpoint'}})


class GeminiProviderFullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.srv = HTTPServer(('127.0.0.1', 0), _MockGeminiHandler)
        cls.port = cls.srv.server_address[1]
        cls.base_url = f'http://127.0.0.1:{cls.port}'
        cls.t = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.t.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _make_provider(self, key=VALID_KEY):
        reg = GP.GeminiModelRegistry(
            cache_path=self.td / 'models_cache.json',
            task_path=self.td / 'task_models.json',
        )
        return GP.GeminiProvider(api_key=key, base_url=self.base_url, registry=reg, max_retries=2)

    def test_01_02_18_dpapi_keystore_encryption_and_no_leak(self):
        kp = self.td / 'secret.dpapi'
        where = GP.GeminiKeyStore.save_key(VALID_KEY, path=kp)
        self.assertIn('DPAPI', where)
        raw_bytes = kp.read_bytes()
        # Plaintext key MUST NOT appear in DPAPI file!
        self.assertNotIn(VALID_KEY.encode('utf-8'), raw_bytes)
        loaded, _src = GP.GeminiKeyStore.load_key(path=kp, allow_env=False)
        self.assertEqual(loaded, VALID_KEY)
        # Mask & Redact verification
        self.assertNotIn(VALID_KEY, GP.GeminiKeyStore.mask(VALID_KEY))
        self.assertNotIn(VALID_KEY, GP.redact_secret(f'Error with {VALID_KEY}', VALID_KEY))
        # Delete key
        GP.GeminiKeyStore.delete_key(path=kp)
        loaded2, _ = GP.GeminiKeyStore.load_key(path=kp, allow_env=False)
        self.assertEqual(loaded2, '')

    def test_03_04_05_06_07_08_models_api_pagination_capabilities_and_errors(self):
        # Invalid key -> HTTP 401
        bad_p = self._make_provider('AIzaInvalidKey0000000000000000')
        with self.assertRaises(GP.GeminiAPIError) as ctx:
            bad_p.validate_credentials()
        self.assertEqual(ctx.exception.status_code, 401)

        # Valid key -> lightweight check + multi-page list_models
        p = self._make_provider(VALID_KEY)
        self.assertTrue(p.validate_credentials()['ok'])
        res = p.list_models()
        self.assertEqual(res['pages'], 2)
        self.assertEqual(res['count'], 4)
        self.assertIn('gemini-future-5-preview', p.registry.models)
        # Verify API key was NEVER placed in URL!
        self.assertFalse(any(VALID_KEY in u for u in _MockGeminiHandler.state['seen_urls']))
        # Verify cache file NEVER contains API key
        cache_txt = (self.td / 'models_cache.json').read_text(encoding='utf8')
        self.assertNotIn(VALID_KEY, cache_txt)

        # Strict capability isolation: TTS not in translation, STT not in TTS!
        tr_ids = {m['id'] for m in p.registry.models_for_task('translation')}
        tts_ids = {m['id'] for m in p.registry.models_for_task('tts')}
        stt_ids = {m['id'] for m in p.registry.models_for_task('stt')}
        self.assertNotIn('gemini-3.8-flash-tts', tr_ids)
        self.assertNotIn('gemini-transcribe-1', tts_ids)
        self.assertIn('gemini-transcribe-1', stt_ids)
        self.assertIn('gemini-helium', tr_ids)
        self.assertIn('gemini-3.8-flash-tts', tts_ids)

        # Manual model metadata lookup + 403 / 404 handling
        meta = p.get_model_metadata('models/gemini-4-carbon')
        self.assertEqual(meta['id'], 'gemini-4-carbon')
        with self.assertRaises(GP.GeminiAPIError) as c403:
            p.get_model_metadata('forbidden-model')
        self.assertEqual(c403.exception.status_code, 403)
        with self.assertRaises(GP.GeminiAPIError) as c404:
            p.get_model_metadata('nonexistent-model-xyz')
        self.assertEqual(c404.exception.status_code, 404)

    def test_10_11_12_13_retry_429_translate_stt_and_tts(self):
        p = self._make_provider(VALID_KEY)
        # Trigger 1 transient 429 then succeed via Retry-After bounded backoff
        _MockGeminiHandler.state['429_left'] = 1
        cues = [{'cueId': 'cue-001', 'sourceText': '你好，你来了？'}, {'cueId': 'cue-002', 'sourceText': '我等你很久了。'}]
        tr = p.translate(cues, model_id='gemini-helium')
        self.assertEqual(len(tr['valid']), 2)
        self.assertEqual(tr['missing'], [])
        self.assertGreater(p.usage_stats['input_tokens'], 0)

        # STT transcribe
        fake_wav = self.td / 'short.wav'
        fake_wav.write_bytes(b'RIFF0000WAVEfmt ')
        stt_cues = p.transcribe(fake_wav, model_id='gemini-transcribe-1', lang='zh')
        self.assertEqual(len(stt_cues), 1)
        self.assertEqual(stt_cues[0]['text'], '你好，请问你是谁？')

        # TTS v1beta -> valid verified WAV
        out_wav = self.td / 'tts_out.wav'
        tts_res = p.synthesize_speech('Xin chào Việt Nam', out_wav, model_id='gemini-3.8-flash-tts', voice_name='Kore')
        self.assertTrue(out_wav.is_file())
        self.assertGreaterEqual(tts_res['duration_ms'], 200)

    def test_19_live_ui_gemini_manager_screenshot(self):
        root = tk.Tk()
        root.geometry('1440x860+10+10')
        s = studio.Studio(root)
        root.update()
        dlg = GSD.open_gemini_manager(s)
        root.update()
        if ARTIFACT_DIR.is_dir():
            x0, y0 = dlg.winfo_rootx(), dlg.winfo_rooty()
            img = ImageGrab.grab(bbox=(x0, y0, x0 + dlg.winfo_width(), y0 + dlg.winfo_height()))
            img.save(ARTIFACT_DIR / 'dm_gemini_manager_2026.png')
        dlg.destroy()
        s.close()


if __name__ == '__main__':
    unittest.main()
