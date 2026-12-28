"""TunVN v5.17.0 — P0 Resource Manager Auto-Connect, Auto-Resume, Auto-Install & AI Task Recovery Tests."""
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import tempfile
import threading
import unittest

import ai_recovery_engine as ARE
import system_resource_manager as SRM


class TestResourceRecoveryV660(unittest.TestCase):
    def test_01_manifest_five_priority_resources_auto_install(self):
        by_id = {s.id: s for s in SRM.RESOURCE_MANIFEST}
        for rid in ('paddle_ocr', 'lama_inpaint', 'sttn_inpaint', 'realesrgan_upscale', 'kokoro_tts'):
            self.assertIn(rid, by_id, f'Missing manifest entry: {rid}')
            spec = by_id[rid]
            self.assertNotIn(spec.install_mode, ('verify', 'cmd_guide'), f'{rid} must not require manual download')
            if spec.install_mode == 'http_file':
                self.assertTrue(spec.download_url.startswith('https://'), f'{rid} missing https download_url')
                self.assertTrue(bool(spec.install_arg), f'{rid} missing install_arg target path')
            elif spec.install_mode == 'channel_venv':
                self.assertTrue(bool(spec.install_arg), f'{rid} missing channel key')
        # LaMa and STTN must be separated
        self.assertNotEqual(by_id['lama_inpaint'].install_arg, by_id['sttn_inpaint'].install_arg)

        # Real on-disk verification check (must not crash and must return valid ResourceStatus)
        v = SRM.ResourceVerifier()
        valid_statuses = {e.value for e in SRM.ResourceStatus}
        for rid in ('ffmpeg_suite', 'vieneu_tts', 'paddle_ocr', 'lama_inpaint', 'sttn_inpaint'):
            st = v.check_one(by_id[rid], force_net=False)
            self.assertIn(st.status, valid_statuses)
        print('[PASS] test_01_manifest_five_priority_resources_auto_install')

    def test_02_http_range_resume_50pct_disconnect(self):
        payload = bytes((i * 31) % 256 for i in range(512 * 1024))  # 512 KB deterministic binary
        expected_sha = hashlib.sha256(payload).hexdigest()
        etag = '"tunvn-test-etag-v1"'
        state = {'reqs': 0, 'range_headers': []}

        class ResumeHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                state['reqs'] += 1
                rng = self.headers.get('Range')
                state['range_headers'].append(rng)
                if state['reqs'] == 1:
                    # Send 200 OK with full Content-Length, then drop after 256 KB
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/octet-stream')
                    self.send_header('Content-Length', str(len(payload)))
                    self.send_header('ETag', etag)
                    self.end_headers()
                    self.wfile.write(payload[:256 * 1024])
                    self.wfile.flush()
                    return
                # Second request: must have Range header
                start = 0
                if rng and rng.startswith('bytes='):
                    start = int(rng.split('=')[1].split('-')[0])
                rem = payload[start:]
                self.send_response(206)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(len(rem)))
                self.send_header('Content-Range', f'bytes {start}-{len(payload)-1}/{len(payload)}')
                self.send_header('ETag', etag)
                self.end_headers()
                self.wfile.write(rem)

        srv = HTTPServer(('127.0.0.1', 0), ResumeHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                td_p = Path(td)
                mgr = SRM.SystemDownloadManager(db_path=td_p / 'q.db')
                mgr.settings['resource_dir'] = str(td_p)
                mgr.settings['auto_retry_offline'] = True

                # Seed a 256 KB .part file + metadata to simulate a mid-download crash/disconnect
                dest = td_p / 'models' / 'resume_test.bin'
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_suffix('.bin.part')
                part.write_bytes(payload[:256 * 1024])
                meta = dest.with_suffix('.bin.download.json')
                meta.write_text('{"etag": "\\"tunvn-test-etag-v1\\"", "downloaded_bytes": 262144}', encoding='utf-8')
                state['reqs'] = 1  # Next request is the resume request

                spec = SRM.ResourceSpec(
                    id='test_resume', name='Test Resume', desc='Test', group='Tiện ích hệ thống',
                    icon_kind='runtime', version='1.0', device='CPU', license='MIT', official_url='http://127.0.0.1',
                    est_size_mb=0.5, install_mode='http_file', install_arg='models/resume_test.bin',
                    download_url=f'http://127.0.0.1:{port}/model.bin',
                )
                st = SRM.ResourceRuntimeState(spec=spec)
                mgr.states[spec.id] = st
                mgr._download_http_file(st, threading.Event(), threading.Event(), sleep_fn=lambda _s: None)

                self.assertTrue(dest.is_file(), 'Destination file not created')
                self.assertFalse(part.exists(), '.part file was not cleaned up')
                self.assertFalse(meta.exists(), '.download.json was not cleaned up')
                self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(), expected_sha)
                self.assertEqual(state['range_headers'], ['bytes=262144-'])
                self.assertEqual(mgr.queue_store.list_resumable(), [])
                mgr.shutdown()
        finally:
            srv.shutdown()
            srv.server_close()
        print('[PASS] test_02_http_range_resume_50pct_disconnect')

    def test_03_auto_reconnect_503_429_and_404_fast_fail(self):
        payload = b'TUNVN_VALID_BINARY_WEIGHTS_' * 4096
        expected_sha = hashlib.sha256(payload).hexdigest()
        state = {'retry_hits': 0, 'notfound_hits': 0}

        class FlakyHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path == '/flaky':
                    state['retry_hits'] += 1
                    if state['retry_hits'] == 1:
                        self.send_response(503)
                        self.end_headers()
                        return
                    if state['retry_hits'] == 2:
                        self.send_response(429)
                        self.send_header('Retry-After', '3')
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/octet-stream')
                    self.send_header('Content-Length', str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path == '/missing':
                    state['notfound_hits'] += 1
                    self.send_response(404)
                    self.end_headers()

        srv = HTTPServer(('127.0.0.1', 0), FlakyHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as td:
                td_p = Path(td)
                mgr = SRM.SystemDownloadManager(db_path=td_p / 'q.db')
                mgr.settings['resource_dir'] = str(td_p)
                sleeps = []

                spec_ok = SRM.ResourceSpec(
                    id='test_flaky', name='Flaky', desc='Flaky', group='Tiện ích hệ thống',
                    icon_kind='runtime', version='1.0', device='CPU', license='MIT', official_url='http://127.0.0.1',
                    est_size_mb=0.1, install_mode='http_file', install_arg='models/flaky.bin',
                    download_url=f'http://127.0.0.1:{port}/flaky',
                )
                st_ok = SRM.ResourceRuntimeState(spec=spec_ok)
                mgr._download_http_file(st_ok, threading.Event(), threading.Event(), sleep_fn=lambda s: sleeps.append(s))
                self.assertEqual(state['retry_hits'], 3)
                self.assertEqual(len(sleeps), 2)
                self.assertGreaterEqual(sleeps[1], 3.0)  # Respected Retry-After: 3
                self.assertEqual(hashlib.sha256((td_p / 'models/flaky.bin').read_bytes()).hexdigest(), expected_sha)

                # HTTP 404 must fast-fail in 1 attempt
                spec_404 = SRM.ResourceSpec(
                    id='test_404', name='Missing', desc='404', group='Tiện ích hệ thống',
                    icon_kind='runtime', version='1.0', device='CPU', license='MIT', official_url='http://127.0.0.1',
                    est_size_mb=0.1, install_mode='http_file', install_arg='models/missing.bin',
                    download_url=f'http://127.0.0.1:{port}/missing',
                )
                st_404 = SRM.ResourceRuntimeState(spec=spec_404)
                with self.assertRaises(RuntimeError) as ctx:
                    mgr._download_http_file(st_404, threading.Event(), threading.Event(), sleep_fn=lambda _s: None)
                self.assertIn('404', str(ctx.exception))
                self.assertEqual(state['notfound_hits'], 1, 'HTTP 404 must NOT retry!')
                mgr.shutdown()
        finally:
            srv.shutdown()
            srv.server_close()
        print('[PASS] test_03_auto_reconnect_503_429_and_404_fast_fail')

    def test_04_reject_html_and_git_lfs_pointers(self):
        self.assertTrue(SRM._is_html_or_lfs_pointer(b'<!DOCTYPE html><html>Error</html>', 'text/html'))
        self.assertTrue(SRM._is_html_or_lfs_pointer(b'version https://git-lfs.github.com/spec/v1\noid sha256:abc\n', 'application/octet-stream'))
        self.assertEqual(SRM._is_html_or_lfs_pointer(b'\x80\x04\x95binary_onnx_data', 'application/octet-stream'), '')
        print('[PASS] test_04_reject_html_and_git_lfs_pointers')

    def test_05_sqlite_queue_persistence_and_49_line_ai_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / 'download_queue.db'
            store1 = SRM.DownloadQueueStore(db_path=db_p)
            store1.upsert('lama_inpaint', '1.0', SRM.ResourceStatus.WAITING_NETWORK.value, 1024, 4096, 'e1', 'a.part', 'a.pt', 1, 'net drop', user_paused=False)
            store1.upsert('sttn_inpaint', '1.0', SRM.ResourceStatus.PAUSED.value, 512, 4096, 'e2', 'b.part', 'b.pt', 0, '', user_paused=True)

            # Simulate app restart with fresh manager reading same SQLite DB
            mgr2 = SRM.SystemDownloadManager(db_path=db_p)
            resumable = mgr2.queue_store.list_resumable()
            self.assertEqual([r['resource_id'] for r in resumable], ['lama_inpaint'], 'Must resume only non-paused tasks')
            plan = mgr2.repair_all_plan()
            self.assertIn('lama_inpaint', plan['repair_ids'])
            mgr2.shutdown()

            # 49-line AI Translation Error Recovery test using real AIResultValidator + AIRetryManager
            s1_clips = [
                {'id': f's1_{i:02d}', 'k': 'S1', 'a': i * 1000, 'b': (i + 1) * 1000, 'text': f'第{i+1}句台词', 'pair': f'p_{i:02d}'}
                for i in range(49)
            ]
            val = ARE.AIResultValidator()
            # 0/49 translated initially -> validator must flag all 49 missing lines
            errs = val.validate_translation(s1_clips, [], job_id='j49', video_id='v49', track_id='S2', model='qwen3:8b')
            self.assertEqual(len(errs), 49)
            self.assertTrue(all(e.status == ARE.ItemStatus.FAILED.value for e in errs))

            # Retry all 49 lines via real AIRetryManager.retry_failed_translations
            rm = ARE.AIRetryManager()
            rec = rm.retry_failed_translations(
                s1_clips,
                [c['id'] for c in s1_clips],
                translate_batch_fn=lambda batch, _ctx: {c['id']: f'Lời thoại số {int(c["id"].split("_")[1]) + 1}' for c in batch},
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(len(rec['succeeded']), 49)
            self.assertEqual(len(rec['failed']), 0)
            s2_clips = [
                {'id': f's2_{i:02d}', 'k': 'S2', 'a': c['a'], 'b': c['b'], 'text': rec['succeeded'][c['id']], 'pair': c['pair']}
                for i, c in enumerate(s1_clips)
            ]
            post_errs = val.validate_translation(s1_clips, s2_clips, job_id='j49_2', video_id='v49', track_id='S2', model='qwen3:8b')
            self.assertEqual(len(post_errs), 0, f'Expected 0 errors after 49-line recovery, got {len(post_errs)}: {post_errs[:1]}')
        print('[PASS] test_05_sqlite_queue_persistence_and_49_line_ai_recovery')


if __name__ == '__main__':
    unittest.main(verbosity=2)
