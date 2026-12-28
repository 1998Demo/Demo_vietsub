"""TunVN — System Center, AI Resource Manager & Digital Download Center Acceptance Suite (§23)."""
import gc
import http.server
import os
from pathlib import Path
import socketserver
import statistics
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
import zipfile
import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import system_resource_manager as SRM


class TestSystemCenterV630(unittest.TestCase):
    def test_01_manifest_verifier_search_and_zip_slip_guard(self):
        self.assertGreaterEqual(len(SRM.RESOURCE_MANIFEST), 15)
        self.assertEqual(SRM.strip_vi_accents('Lồng tiếng tiếng Việt'), 'long tieng tieng viet')
        self.assertGreater(SRM.get_disk_free_gb(ROOT), 0.1)

        verifier = SRM.ResourceVerifier()
        ff_st = verifier.check_one(next(s for s in SRM.RESOURCE_MANIFEST if s.id == 'ffmpeg_suite'))
        self.assertEqual(ff_st.status, SRM.ResourceStatus.READY.value)
        font_st = verifier.check_one(next(s for s in SRM.RESOURCE_MANIFEST if s.id == 'vi_fonts_pack'))
        self.assertEqual(font_st.status, SRM.ResourceStatus.READY.value)

        # Verify Zip-Slip security guard (§21)
        with tempfile.TemporaryDirectory() as td:
            bad_zip = Path(td) / 'evil.zip'
            with zipfile.ZipFile(str(bad_zip), 'w') as zf:
                zf.writestr('../escape.txt', 'malicious')
            with self.assertRaises(RuntimeError):
                SRM.safe_extract_zip(bad_zip, Path(td) / 'out')

    def test_02_real_http_download_background_survival(self):
        """Real local HTTP download verifying chunked streaming, verification, and completion."""
        payload = b'TUNVN_MODEL_BYTES_' * 12000  # ~216 KB real binary stream

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def log_message(self, *_):
                pass

        srv = socketserver.TCPServer(('127.0.0.1', 0), _Handler)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()

        with tempfile.TemporaryDirectory() as td:
            mgr = SRM.SystemDownloadManager(ui=None)
            mgr.settings['resource_dir'] = td
            test_spec = SRM.ResourceSpec(
                id='test_dl_item', name='Test Model', group='Runtime', desc='Test',
                icon_kind='runtime', version='1.0', license='MIT', official_url='http://127.0.0.1',
                download_url=f'http://127.0.0.1:{port}/model.bin',
                install_mode='http_file', install_arg='test/model.bin', est_size_mb=0.2,
            )
            mgr.states['test_dl_item'] = SRM.ResourceRuntimeState(spec=test_spec)
            try:
                ok, _msg = mgr.start_download('test_dl_item')
                self.assertTrue(ok)
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline and 'test_dl_item' in mgr._active_ids:
                    time.sleep(0.05)
                dest = Path(td) / 'test' / 'model.bin'
                self.assertTrue(dest.is_file())
                self.assertEqual(dest.stat().st_size, len(payload))
                self.assertEqual(mgr.states['test_dl_item'].progress_pct, 100.0)
            finally:
                mgr.shutdown()
                srv.shutdown()
                srv.server_close()

    def test_03_dashboard_ui_50x_tab_switch_and_open_close_cycles(self):
        """Full Studio GUI test: 5 tabs (<100ms P95), search, filter, 5x open/close RAM stability."""
        import studio

        proc = psutil.Process(os.getpid())
        root = tk.Tk()
        root.geometry('1280x760')
        root.withdraw()
        app = studio.Studio(root)
        try:
            dlg = app.open_system_center('resources')
            root.update_idletasks()
            root.update()

            # 1. Benchmark 50x Tab Switch across all 5 tabs (§23: target < 100ms)
            tabs = ['notices', 'resources', 'downloads', 'updates', 'settings']
            lat = []
            for i in range(50):
                t0 = time.perf_counter()
                dlg.switch_tab(tabs[i % len(tabs)])
                root.update_idletasks()
                lat.append((time.perf_counter() - t0) * 1000.0)
            p95 = sorted(lat)[47]
            print(f'\n[BENCH] System Center 50x Tab Switch: avg={statistics.mean(lat):.2f}ms | P95={p95:.2f}ms | max={max(lat):.2f}ms')
            self.assertLess(p95, 100.0, f'Tab switch P95 {p95:.2f}ms exceeded 100ms!')

            # 2. Test Vietnamese accent-insensitive search
            dlg.switch_tab('resources')
            dlg.v_search.set('long tieng')
            dlg._render_resource_rows()
            self.assertGreater(len(dlg.res_inner.winfo_children()), 0)
            dlg.v_search.set('')

            # 3. Test 5x close & reopen cycles (zero timer leaks, stable RAM)
            dlg._on_close()
            gc.collect()
            ram_before = proc.memory_info().rss / (1024 * 1024)
            for _ in range(5):
                w = app.open_system_center('resources')
                root.update_idletasks()
                w._on_close()
                self.assertIsNone(w._poll_id)
            gc.collect()
            ram_after = proc.memory_info().rss / (1024 * 1024)
            print(f'[BENCH] 5x System Center open/close RAM delta: {ram_after - ram_before:+.2f} MB')
            self.assertLess(ram_after - ram_before, 20.0)
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
