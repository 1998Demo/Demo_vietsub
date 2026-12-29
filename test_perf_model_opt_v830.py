"""TunVN v5.33.0 — P0 Performance, Model Manager 7-State Lifecycle, OOM Recovery,
Safe Quarantine Cleanup & 10-Cycle Memory Stability Suite (v830)."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ai_runtime_core as AIR
import smart_stt_engine as SSE
import system_resource_manager as SRM


class TestPerfModelOptV830(unittest.TestCase):
    def test_01_model_manager_7_states_and_concurrent_dedup(self):
        mm = AIR.ModelManager(max_models=2, max_vram_budget_mb=3000)
        key = ('stt', 'demo-model')
        self.assertEqual(mm.state_of(key), AIR.ModelState.UNLOADED)

        load_calls = []
        def _slow_loader():
            time.sleep(0.05)
            load_calls.append(1)
            return {'obj': 'weights'}

        # 6 threads request the same model concurrently -> loader MUST execute exactly ONCE!
        results = []
        threads = [threading.Thread(target=lambda: results.append(mm.get_or_load(key, _slow_loader, domain='stt', vram_mb=1500))) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(load_calls), 1)
        self.assertEqual(len(results), 6)
        self.assertEqual(mm.state_of(key), AIR.ModelState.READY)

        # Acquire marks RUNNING and blocks eviction!
        self.assertTrue(mm.acquire(key))
        self.assertEqual(mm.state_of(key), AIR.ModelState.RUNNING)
        self.assertEqual(mm.evict_idle(max_idle_s=0.0), 0)
        self.assertIsNotNone(mm.get(key))

        # Release marks IDLE -> evict_idle frees it cleanly -> UNLOADED
        mm.release(key)
        self.assertEqual(mm.state_of(key), AIR.ModelState.IDLE)
        self.assertEqual(mm.evict_idle(max_idle_s=0.0), 1)
        self.assertEqual(mm.state_of(key), AIR.ModelState.UNLOADED)

    def test_02_cuda_oom_recovery_halves_batch_and_evicts_idle(self):
        mm = AIR.ModelManager(max_models=3, max_vram_budget_mb=6000)
        mm.put(('ocr', 'm1'), object(), domain='ocr', vram_mb=800)
        mm.put(('stt', 'm2'), object(), domain='stt', vram_mb=2000)
        mm.acquire(('stt', 'm2'))
        rec = mm.recover_from_cuda_oom(keep_domain='stt', current_batch=8)
        self.assertEqual(rec['evicted'], 1)
        self.assertEqual(rec['next_batch'], 4)
        self.assertFalse(rec['fallback_cpu'])
        self.assertIsNotNone(mm.get(('stt', 'm2')))  # active model kept!
        self.assertIsNone(mm.get(('ocr', 'm1')))     # idle other-domain evicted!
        mm.release(('stt', 'm2'))

    def test_03_cpu_thread_budgets_anti_oversubscription(self):
        res = AIR.configure_cpu_thread_budgets(reserve_for_ui=2)
        self.assertGreaterEqual(res['ai_threads'], 2)
        self.assertLessEqual(res['ai_threads'], 6)
        self.assertIn('OMP_NUM_THREADS', os.environ)
        self.assertIn('MKL_NUM_THREADS', os.environ)

    def test_04_inventory_and_safe_quarantine_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='tunvn_inv_') as td:
            root = Path(td)
            (root / 'stt_whisper' / 'whisper-large-v3-turbo').mkdir(parents=True)
            (root / 'stt_whisper' / 'whisper-large-v3-turbo' / 'model.bin').write_bytes(b'x' * 2048)
            (root / 'stt_whisper' / 'faster-whisper-tiny').mkdir(parents=True)
            (root / 'stt_whisper' / 'faster-whisper-tiny' / 'model.bin').write_bytes(b'y' * 4096)
            (root / 'ocr').mkdir(parents=True)
            (root / 'ocr' / 'broken.part').write_bytes(b'z' * 1024)

            inv = SRM.inventory_local_models(root)
            cats = {x['rel']: x['category'] for x in inv['items']}
            self.assertEqual(cats['stt_whisper/whisper-large-v3-turbo'], 'A')
            self.assertEqual(cats['stt_whisper/faster-whisper-tiny'], 'D')
            self.assertEqual(cats['ocr/broken.part'], 'F')

            dry = SRM.cleanup_redundant_tunvn_models(root, dry_run=True)
            self.assertEqual(dry['candidates_count'], 2)
            self.assertTrue((root / 'stt_whisper' / 'faster-whisper-tiny').exists())

            real = SRM.cleanup_redundant_tunvn_models(root, dry_run=False)
            self.assertEqual(real['moved_count'], 2)
            # Main model A untouched; redundant D & corrupt F moved to recoverable _quarantine/
            self.assertTrue((root / 'stt_whisper' / 'whisper-large-v3-turbo' / 'model.bin').is_file())
            self.assertFalse((root / 'stt_whisper' / 'faster-whisper-tiny').exists())
            self.assertTrue((root / '_quarantine').is_dir())

    def test_05_10_cycle_stability_no_memory_leak_no_stale_video(self):
        """Simulate 10 full video-switch + model-use + evict cycles verifying bounded RSS & distinct video_id."""
        mm = AIR.ModelManager(max_models=2, max_vram_budget_mb=4000)
        proc = psutil.Process(os.getpid())
        rss_start = proc.memory_info().rss / (1024 * 1024)
        seen_vids = set()
        for i in range(10):
            vid = SSE.compute_video_id(f'video_cycle_{i}.mp4')
            seen_vids.add(vid)
            k = ('stt', f'model_{i % 2}')
            mm.get_or_load(k, lambda: bytearray(512 * 1024), domain='stt', vram_mb=1500)
            mm.acquire(k)
            mm.release(k)
            mm.evict_idle(max_idle_s=0.0)
        self.assertEqual(len(seen_vids), 10)
        self.assertEqual(mm.stats()['count'], 0)
        rss_end = proc.memory_info().rss / (1024 * 1024)
        # RSS growth across 10 cycles must stay tightly bounded (< 30 MB)
        self.assertLess(rss_end - rss_start, 30.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
