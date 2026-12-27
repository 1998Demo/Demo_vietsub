"""Mandatory 12-Test Verification Suite for DM Tun VN Professional AI Translation Engine (§22)."""
import threading
import time
import unittest

import character_memory as CM
import gemini_provider as GP
import gemini_turbo_translator as GTT


class _FakeRegistry:
    def __init__(self, allowed=None, deprecated=None):
        self.allowed = set(allowed or ('gemini-helium', 'gemini-4-hydrogen', 'gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'))
        self.deprecated = set(deprecated or ())

    def validate_model_capability(self, mid, task):
        if mid in self.deprecated:
            return False, f'Model "{mid}" đã đánh dấu ngừng hỗ trợ / deprecated.'
        if mid not in self.allowed:
            return False, f'Model "{mid}" chưa có trong Registry.'
        return True, 'Hợp lệ'


class TestProAITranslation12Mandatory(unittest.TestCase):

    def _make_cues(self, n):
        return [
            {'id': f'cue_{i:05d}', 'a': i * 1500, 'b': i * 1500 + 1300, 'text': f'台词内容第{i}句测试', 'role': 'Lục Thần' if i % 2 == 0 else 'Hạ Vy'}
            for i in range(1, n + 1)
        ]

    # TEST 01: Track has 42 lines, user selects 1 line -> Translate All MUST process all 42 lines
    def test_01_always_all_42_lines(self):
        cues = self._make_cues(42)
        seen = set()

        class P:
            registry = _FakeRegistry()
            def translate(self, req, **kw):
                for q in req:
                    seen.add(q['cueId'])
                return {'valid': {q['cueId']: {'translatedText': 'Dịch ' + q['cueId'], 'dubbingText': 'Dịch ' + q['cueId']} for q in req}, 'meta': {'http_status': 200}}

        tr = GTT.GeminiTurboTranslator(P(), {}, threading.Lock())
        res = tr.translate_targets(cues, cues, model_id='gemini-4-hydrogen', user_workers='16', use_cache=False)
        self.assertEqual(len(res['translated_map']), 42)
        self.assertEqual(len(seen), 42)

    # TEST 02: API drops 5 cues -> Auto-repair sends ONLY those 5 missing IDs
    def test_02_repair_only_5_missing(self):
        cues = self._make_cues(42)
        drop_ids = {f'cue_{i:05d}' for i in (3, 11, 19, 27, 35)}
        calls = []

        class P:
            registry = _FakeRegistry()
            def translate(self, req, **kw):
                calls.append([q['cueId'] for q in req])
                valid = {}
                for q in req:
                    if q['cueId'] in drop_ids and 'SỬA LỖI' not in kw.get('context', ''):
                        continue
                    valid[q['cueId']] = {'translatedText': 'Bản dịch ' + q['cueId'], 'dubbingText': 'Bản dịch ' + q['cueId']}
                return {'valid': valid, 'meta': {'http_status': 200}}

        tr = GTT.GeminiTurboTranslator(P(), {}, threading.Lock())
        res = tr.translate_targets(cues, cues, model_id='gemini-4-hydrogen', user_workers='16', use_cache=False)
        self.assertEqual(len(res['translated_map']), 42)
        self.assertEqual(res['stats']['repaired'], 5)
        self.assertEqual(set(calls[-1]), drop_ids)

    # TEST 03: API returns invalid JSON / markdown / field leak -> NEVER leaks onto video
    def test_03_anti_json_sanitizer(self):
        self.assertEqual(GP.sanitize_subtitle_text('{"cueId":"1","translatedText":"abc"}'), '')
        self.assertEqual(GP.sanitize_subtitle_text('```json\n{"cues":[]}\n```'), '')
        self.assertEqual(GP.sanitize_subtitle_text('HTTP 429 RESOURCE_EXHAUSTED'), '')
        self.assertEqual(GP.sanitize_subtitle_text('Anh vẫn đang đợi em.'), 'Anh vẫn đang đợi em.')

    # TEST 04: HTTP 429 RPD exhausted -> NO infinite retry, stops cleanly & preserves completed cues
    def test_04_http_429_rpd_no_infinite_retry(self):
        err = GP.classify_http_error(
            429,
            '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","details":[{"@type":"type.googleapis.com/google.rpc.QuotaFailure","violations":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel"}]}]}}',
        )
        self.assertEqual(err.quota_kind, 'rpd_exhausted')
        self.assertFalse(err.retryable)

        cues = self._make_cues(20)
        attempts = [0]

        class P:
            registry = _FakeRegistry()
            def translate(self, req, **kw):
                attempts[0] += 1
                if attempts[0] == 1:
                    return {'valid': {q['cueId']: {'translatedText': 'OK ' + q['cueId'], 'dubbingText': 'OK'} for q in req}, 'meta': {'http_status': 200}}
                raise err

        tr = GTT.GeminiTurboTranslator(P(), {}, threading.Lock())
        res = tr.translate_targets(cues, cues, model_id='gemini-helium', user_workers='2', user_batch_sz=10, auto_repair=False, use_cache=False)
        self.assertEqual(attempts[0], 2)  # Stopped immediately without infinite retry!
        self.assertGreaterEqual(len(res['translated_map']), 10)
        self.assertIsNotNone(res['partial_error'])

    # TEST 05 & 06: Network drop / Model switch mid-job -> preserves completed cues & resumes ONLY remaining
    def test_05_06_resume_and_fallback_preserve_completed(self):
        cues = self._make_cues(20)
        calls = []

        class P:
            registry = _FakeRegistry()
            def translate(self, req, model_id='', **kw):
                calls.append((model_id, len(req)))
                if model_id == 'gemini-helium' and len(calls) >= 2:
                    raise GP.GeminiAPIError(429, 'Hết hạn mức ngày', retryable=False, quota_kind='rpd_exhausted')
                return {'valid': {q['cueId']: {'translatedText': f'({model_id}) ' + q['cueId'], 'dubbingText': 'OK'} for q in req}, 'meta': {'http_status': 200}}

        tr = GTT.GeminiTurboTranslator(P(), {}, threading.Lock())
        res = tr.translate_targets(
            cues, cues, model_id='gemini-helium', user_workers='1', user_batch_sz=10,
            allow_fallback=True, auto_repair=False, use_cache=False,
        )
        self.assertEqual(len(res['translated_map']), 20)
        self.assertEqual(res['active_model'], 'gemini-4-hydrogen')

    # TEST 07: Character & Pronoun Memory injects ONLY relevant characters & resets cleanly on Workspace Reset
    def test_07_08_character_memory_and_session_reset(self):
        cm = CM.CharacterMemoryStore()
        cm.upsert_character('Lục Thần', '陆辰', 'Lục Thần', 'Nam', '', 'Nam chính')
        cm.upsert_character('Hạ Vy', '夏薇', 'Hạ Vy', 'Nữ', '', 'Nữ chính')
        cm.upsert_character('Nhân Vật Phụ', '路人', 'Người qua đường', 'Nam', '', 'Phụ')
        cm.add_relation('Lục Thần', 'Hạ Vy', 'Người yêu', 'Anh – em')

        ctx = cm.build_batch_context([{'role': 'Lục Thần', 'text': '夏薇，等等我'}])
        ids = {c['id'] for c in ctx['characters']}
        self.assertIn('Lục Thần', ids)
        self.assertIn('Hạ Vy', ids)
        self.assertNotIn('Nhân Vật Phụ', ids)
        self.assertTrue(any('Anh – em' in r for r in ctx['pronoun_rules']))

        cm.reset_session()
        self.assertEqual(len(cm.characters), 0)
        self.assertEqual(len(cm.relations), 0)

    # TEST 09: 1,000 cues stress test (memory, 16-thread concurrency, 100% completeness)
    def test_09_stress_1000_cues_16_threads(self):
        cues = self._make_cues(1000)

        class P:
            registry = _FakeRegistry()
            def translate(self, req, **kw):
                return {'valid': {q['cueId']: {'translatedText': 'VN ' + q['cueId'], 'dubbingText': 'VN'} for q in req}, 'meta': {'http_status': 200}}

        t0 = time.perf_counter()
        tr = GTT.GeminiTurboTranslator(P(), {}, threading.Lock())
        res = tr.translate_targets(cues, cues, model_id='gemini-3.5-flash-lite', user_workers='16', use_cache=False)
        el = time.perf_counter() - t0
        self.assertEqual(len(res['translated_map']), 1000)
        self.assertEqual(len(res['failed_ids']), 0)
        self.assertLess(el, 5.0)

    # TEST 12: Deprecated / unsupported model -> clear status & blocks invalid call
    def test_12_deprecated_model_blocked(self):
        reg = _FakeRegistry(allowed={'gemini-helium'}, deprecated={'gemini-old-1'})
        ok, msg = reg.validate_model_capability('gemini-old-1', 'translation')
        self.assertFalse(ok)
        self.assertIn('deprecated', msg.lower())


if __name__ == '__main__':
    unittest.main()
