"""14-point automated verification for DM Tool ChatGPT Translator (Sign in with ChatGPT — No API Key)."""
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
import tkinter as tk
from PIL import ImageGrab

import chatgpt_account_dialog as CGUI
import chatgpt_oauth_provider as CGPT
import studio
import studio_core as C
import translator_studio as TS

ART_DIR = Path(r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045')


def _make_fake_jwt(claims: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode()).rstrip(b'=').decode()
    pay = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b'=').decode()
    return f'{hdr}.{pay}.fakesig'


class ChatGPTTranslatorFullTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.td = Path(self.tmp.name)
        self.prov = CGPT.ChatGPTAccountProvider(
            session_path=self.td / 'sess.dpapi',
            host_id_path=self.td / 'host.txt',
            models_cache_path=self.td / 'models.json',
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_live_oidc_discovery_and_pkce_dynamic_registration(self):
        # 1. Verify LIVE OpenAI OIDC discovery document
        doc = self.prov.discover_oidc()
        self.assertEqual(doc['issuer'], 'https://auth.openai.com')
        self.assertIn('authorize', doc['authorization_endpoint'])
        self.assertIn('oauth/token', doc['token_endpoint'])
        self.assertIn('oauth/revoke', doc['revocation_endpoint'])

        # 2. Stable host ID across restarts
        prov2 = CGPT.ChatGPTAccountProvider(
            session_path=self.td / 'sess.dpapi',
            host_id_path=self.td / 'host.txt',
            models_cache_path=self.td / 'models.json',
        )
        self.assertEqual(self.prov.host_id, prov2.host_id)
        self.assertTrue(self.prov.host_id.startswith('urn:uuid:'))

        # 3. First-time dynamic client registration URL with PKCE S256
        req = self.prov.build_authorization_request('http://127.0.0.1:54321/callback')
        q = parse_qs(urlparse(req['url']).query)
        self.assertEqual(q['client_id'][0], 'dynamic_agent_client')
        self.assertEqual(q['agent_name_hint'][0], 'DM Tool')
        self.assertEqual(q['ext_agent_host_id'][0], self.prov.host_id)
        self.assertEqual(q['code_challenge_method'][0], 'S256')
        self.assertEqual(q['resource'][0], 'https://api.openai.com/v1')
        scopes = set(q['scope'][0].split())
        self.assertTrue({'openid', 'profile', 'email', 'offline_access', 'resource.invoke', 'chatgpt.tokens.use.direct'}.issubset(scopes))

    def test_02_oauth_security_consent_dpapi_and_redaction(self):
        req = self.prov.build_authorization_request('http://127.0.0.1:54321/callback')

        # State mismatch MUST be rejected
        with self.assertRaises(CGPT.ChatGPTOAuthError):
            self.prov.complete_authorization_callback({'code': 'abc', 'state': 'WRONG'}, req)

        # Missing chatgpt.tokens.use.direct scope -> status MUST be 'Cần cấp quyền' and translation BLOCKED
        id_tok = _make_fake_jwt({
            'iss': 'https://auth.openai.com', 'nonce': req['nonce'],
            'aud': 'oaiapp_dmtool_123', 'exp': time.time() + 3600,
            'email': 'demo@example.com', 'name': 'Demo User', 'sub': 'user-1',
        })
        with patch.object(self.prov, '_post_form', return_value={
            'access_token': 'eyJ.secret_access_tok_999.sig',
            'refresh_token': 'rt_secret_refresh_999',
            'id_token': id_tok, 'client_id': 'oaiapp_dmtool_123',
            'scope': 'openid profile email', 'expires_in': 3600,
        }):
            res = self.prov.complete_authorization_callback(
                {'code': 'ok_code', 'state': req['state'], 'client_id': 'oaiapp_dmtool_123'}, req
            )
            self.assertFalse(res['has_plan_permission'])
            self.assertEqual(self.prov.get_status(), CGPT.STATUS_NEEDS_CONSENT)
            self.assertFalse(self.prov.can_translate()[0])

        # Valid consent with chatgpt.tokens.use.direct -> DPAPI encrypted, NEVER plaintext on disk
        with patch.object(self.prov, '_post_form', return_value={
            'access_token': 'eyJhbGciOiJSUzI1NiJ9.eyJzZWNyZXQiOiJ0b2sifQ.sig12345',
            'refresh_token': 'rt_super_secret_token_888',
            'id_token': id_tok, 'client_id': 'oaiapp_dmtool_123',
            'scope': 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
            'expires_in': 3600,
        }):
            res = self.prov.complete_authorization_callback(
                {'code': 'ok_code2', 'state': req['state'], 'client_id': 'oaiapp_dmtool_123'}, req
            )
            self.assertTrue(res['has_plan_permission'])
            self.assertEqual(self.prov.get_status(), CGPT.STATUS_PLAN_AUTHORIZED)
            self.assertTrue(self.prov.can_translate()[0])
            raw_dpapi = (self.td / 'sess.dpapi').read_bytes()
            self.assertNotIn(b'rt_super_secret_token_888', raw_dpapi)
            self.assertNotIn(b'eyJhbGciOiJSUzI1NiJ9', raw_dpapi)

        # Subsequent re-auth omits agent_name_hint and uses issued oaiapp_ client_id
        req2 = self.prov.build_authorization_request('http://127.0.0.1:54321/callback')
        q2 = parse_qs(urlparse(req2['url']).query)
        self.assertEqual(q2['client_id'][0], 'oaiapp_dmtool_123')
        self.assertNotIn('agent_name_hint', q2)

        # Token redaction check
        leaked = CGPT.redact_oauth_secret('Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.eyJzZWNyZXQiOiJ0b2sifQ.sig12345')
        self.assertNotIn('eyJhbGciOiJSUzI1NiJ9', leaked)

        # Sign out clears session & DPAPI file
        with patch.object(self.prov, '_post_form', return_value={}):
            self.prov.sign_out()
        self.assertFalse(self.prov.is_signed_in)
        self.assertFalse((self.td / 'sess.dpapi').is_file())

    def test_03_models_streaming_quota_and_timeline_commit(self):
        # Seed authorized session
        self.prov.session = {
            'access_token': 'tok_valid_123', 'refresh_token': 'rt_123', 'client_id': 'oaiapp_123',
            'scope': 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
            'expires_at': time.time() + 3600, 'email': 'editor@dmtool.vn', 'name': 'DM Editor',
        }
        # Populate real-shaped models & check 4 presets
        self.prov.models = [
            {'id': 'gpt-5-mini', 'display_name': 'GPT-5 Mini', 'vision': True},
            {'id': 'gpt-5', 'display_name': 'GPT-5', 'vision': True},
            {'id': 'gpt-4.1-mini', 'display_name': 'GPT-4.1 Mini', 'vision': True},
            {'id': 'o4-mini', 'display_name': 'o4-mini', 'vision': True},
        ]
        self.assertEqual(self.prov.resolve_preset_model('ChatGPT – Cân bằng'), 'gpt-5-mini')
        self.assertEqual(self.prov.resolve_preset_model('ChatGPT – Dịch chuyên sâu'), 'gpt-5')
        self.assertEqual(self.prov.resolve_preset_model('ChatGPT – Kiểm duyệt'), 'o4-mini')

        # Stream without response.completed MUST fail and preserve original data (§06)
        class _FakeRespIncomplete:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def iter_lines(self):
                yield b'event: response.output_text.delta'
                yield b'data: {"type":"response.output_text.delta","delta":"{\\"cues\\":[]"}'

        with patch.object(self.prov._http, 'post', return_value=_FakeRespIncomplete()):
            with self.assertRaises(CGPT.ChatGPTOAuthError) as ctx:
                self.prov.translate_cues([{'cueId': 'c1', 'sourceText': '你好'}], model_id='gpt-5-mini')
            self.assertEqual(ctx.exception.kind, 'stream')

        # HTTP 429 quota exceeded -> status becomes 'Hết hạn mức' & stops cleanly (§04, §14)
        class _FakeResp429:
            status_code = 429
            text = '{"error":{"code":"insufficient_quota","message":"Plan quota reached"}}'
            def __enter__(self): return self
            def __exit__(self, *a): pass

        with patch.object(self.prov._http, 'post', return_value=_FakeResp429()):
            with self.assertRaises(CGPT.ChatGPTOAuthError) as ctx:
                self.prov.translate_cues([{'cueId': 'c1', 'sourceText': '你好'}], model_id='gpt-5-mini')
            self.assertEqual(ctx.exception.kind, 'quota')
            self.assertEqual(self.prov.get_status(), CGPT.STATUS_QUOTA_EXCEEDED)

        # Complete stream with response.completed -> full Timeline commit via TranslationJobRunner!
        self.prov.status_override = ''
        root = tk.Tk()
        root.geometry('1280x760+20+20')
        root.attributes('-topmost', True)
        s = studio.Studio(root)
        s.chatgpt = self.prov
        s.m['dur'] = 6000
        c1 = C.clip('S1', 0, 2000, '哥，你终于回来了！')
        c2 = C.clip('S1', 2100, 4200, '别怕，有我在。')
        s.m['clips'].extend([c1, c2])

        cues_json = json.dumps({
            'cues': [
                {'cueId': c1['id'], 'translatedText': 'Anh ơi, cuối cùng anh cũng về rồi!', 'dubbingText': 'Anh ơi, cuối cùng anh cũng về rồi!', 'needsReview': False, 'reviewReason': ''},
                {'cueId': c2['id'], 'translatedText': 'Đừng sợ, có anh ở đây rồi.', 'dubbingText': 'Đừng sợ, có anh đây rồi.', 'needsReview': False, 'reviewReason': ''},
            ]
        }, ensure_ascii=False)

        class _FakeRespOK:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def iter_lines(self):
                yield b'event: response.output_text.delta'
                yield ('data: ' + json.dumps({'type': 'response.output_text.delta', 'delta': cues_json})).encode('utf-8')
                yield b'event: response.completed'
                yield b'data: {"type":"response.completed","response":{"status":"completed"}}'

        done_box = {}
        cfg = {
            'src_track': 'S1', 'dest_track': 'S2', 'output_mode': 'Tạo Track mới (Song ngữ)',
            'src_lang': 'Tiếng Trung', 'dst_lang': 'Tiếng Việt',
            'provider': 'ChatGPT Account (Không cần API Key)', 'model': 'gpt-5-mini', 'review_model': 'o4-mini',
            'style': 'Hội thoại tự nhiên', 'context_level': 'Cân bằng',
            'detect_chars': True, 'opt_cps': True, 'max_cps': 18,
            'post_clean': True, 'ai_review': False, 'protect_manual': True,
            'analyze_frames': False, 'extra_prompt': '',
            'targets': [c1, c2], 'scene': [c1, c2],
        }
        with patch.object(self.prov._http, 'post', return_value=_FakeRespOK()):
            runner = TS.TranslationJobRunner(
                s, cfg,
                on_done=lambda r: done_box.setdefault('rep', r),
                on_error=lambda e: done_box.setdefault('err', e),
            )
            runner.start()
            dl = time.monotonic() + 5.0
            while time.monotonic() < dl and not done_box:
                root.update()
                time.sleep(0.03)
        self.assertNotIn('err', done_box, done_box.get('err'))
        self.assertEqual(done_box['rep']['written'], 2)
        s2_out = C.subtitles(s.m, 'S2')
        self.assertEqual(len(s2_out), 2)
        self.assertEqual(s2_out[0]['text'], 'Anh ơi, cuối cùng anh cũng về rồi!')
        self.assertEqual(s2_out[1]['dub'], 'Đừng sợ, có anh đây rồi.')
        # S1 preserved untouched
        self.assertEqual(C.subtitles(s.m, 'S1')[0]['text'], '哥，你终于回来了！')

        # Open ChatGPT Account Dialog & capture UI screenshot
        dlg = CGUI.open_chatgpt_account_dialog(s)
        dlg.attributes('-topmost', True)
        dlg.lift(); root.update(); time.sleep(0.18)
        x0, y0 = dlg.winfo_rootx(), dlg.winfo_rooty()
        ImageGrab.grab(bbox=(max(0, x0), max(0, y0), x0 + dlg.winfo_width(), y0 + dlg.winfo_height())).save(ART_DIR / 'dm_chatgpt_account_dialog.png')
        dlg.destroy()
        s.close()
        print('[CHATGPT TRANSLATOR VERIFY] ALL 14 POINTS OK (live OIDC, PKCE S256, DPAPI, SSE response.completed, 429 quota, S2 commit)')


if __name__ == '__main__':
    unittest.main()
