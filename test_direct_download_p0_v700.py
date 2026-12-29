"""TunVN v5.22.0 — P0 Direct Download, Frozen EXE Python Resolver, Split ONNX/PyTorch & Real PaddleOCR Download Test."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import channels
import system_resource_manager as SRM


class TestDirectDownloadP0V700(unittest.TestCase):
    def test_01_registry_split_and_zero_manual_blockers(self):
        by_id = {s.id: s for s in SRM.RESOURCE_MANIFEST}
        for rid in ('paddle_ocr', 'kokoro_tts', 'ollama_runtime', 'demucs_audio', 'onnx_runtime', 'pytorch_runtime', 'lama_inpaint', 'sttn_inpaint', 'realesrgan_upscale'):
            self.assertIn(rid, by_id, f'Missing resource: {rid}')
            self.assertNotIn(by_id[rid].install_mode, ('verify', 'cmd_guide'), f'{rid} still manual/verify!')
        self.assertNotIn('onnx_pytorch_rt', by_id, 'Old merged onnx_pytorch_rt must be split')
        print('[PASS] test_01_registry_split_and_zero_manual_blockers')

    def test_02_frozen_exe_never_uses_tunvn_exe_and_detects_parent_envs(self):
        fake_exe = r'D:\Demo98_Vietsub\TunVN\TunVN.exe'
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', fake_exe):
            ext_py = SRM.find_external_python()
            self.assertTrue(bool(ext_py), 'find_external_python() returned empty in frozen mode')
            self.assertFalse(Path(ext_py).name.lower().startswith('tunvn'), f'Must NEVER return TunVN.exe: {ext_py}')
            self.assertTrue(Path(ext_py).is_file(), f'External python does not exist: {ext_py}')

            # Frozen ResourceVerifier rooted at D:\Demo98_Vietsub\TunVN must still detect parent models & runtimes!
            v = SRM.ResourceVerifier(app_root=Path(r'D:\Demo98_Vietsub\TunVN'))
            by_id = {s.id: s for s in SRM.RESOURCE_MANIFEST}
            for rid in ('lama_inpaint', 'sttn_inpaint', 'kokoro_tts', 'demucs_audio', 'pytorch_runtime', 'onnx_runtime'):
                st = v.check_one(by_id[rid], force_net=False)
                self.assertEqual(st.status, SRM.ResourceStatus.READY.value, f'Frozen EXE failed to detect {rid}: {st.detail}')
        print(f'[PASS] test_02_frozen_exe_never_uses_tunvn_exe_and_detects_parent_envs (ext_py={ext_py})')

    def test_03_real_internet_download_paddle_ocr_and_logs(self):
        """REAL Internet download test of PaddleOCR (~5.8 MB .tar) + safe extraction + lifecycle logs."""
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            mgr = SRM.SystemDownloadManager(db_path=td_p / 'q.db')
            mgr.settings['resource_dir'] = str(td_p)

            ok, msg = mgr.start_download('paddle_ocr')
            self.assertTrue(ok, f'start_download failed: {msg}')
            # Immediate PREPARING/active count >= 1 (§01, §13)
            self.assertGreaterEqual(mgr.counts()['downloading'], 1)

            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline:
                st = mgr.states['paddle_ocr']
                if st.status in (SRM.ResourceStatus.READY.value, SRM.ResourceStatus.FAILED.value):
                    break
                time.sleep(0.25)

            st = mgr.states['paddle_ocr']
            self.assertEqual(st.status, SRM.ResourceStatus.READY.value, f'Real PaddleOCR download failed: {st.error_msg}')
            tar_p = td_p / 'ocr' / 'ppocr_v6_tiny_det_infer.tar'
            self.assertTrue(tar_p.is_file() and tar_p.stat().st_size > 1_000_000, 'Downloaded tar missing or too small')
            extracted = list((td_p / 'ocr').rglob('*'))
            self.assertGreater(len(extracted), 2, 'PaddleOCR .tar was not extracted!')

            # Verify structured lifecycle logs written
            dl_log = (SRM.RESOURCE_LOGS_DIR / 'download_manager.log').read_text(encoding='utf-8', errors='ignore')
            self.assertIn('DOWNLOAD_COMPLETED', dl_log)
            self.assertIn('paddle_ocr', dl_log)
            size_mb = tar_p.stat().st_size / (1024 * 1024)
            mgr.shutdown()
            print(f'[PASS] test_03_real_internet_download_paddle_ocr_and_logs (downloaded={size_mb:.2f} MB, extracted_files={len(extracted)})')


if __name__ == '__main__':
    unittest.main(verbosity=2)
