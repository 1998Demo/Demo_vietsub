from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.gpu_acceleration import GPUAccelerationConfig, NvidiaTelemetry, build_vram_optimized_profile
from core.models import ProviderSpec
from core.perf_profiler import LRUMemoryCache, PerformanceProfiler, compute_latency_summary, get_perf_profiler, read_memory_stats
from core.resource_manager.resource_governor import PREVIEW_QUALITY_MODES, RESOURCE_MODES, ResourceGovernor
from core.subprocess_utils import (
    count_active_subprocesses,
    list_active_subprocesses,
    register_subprocess,
    run_managed_subprocess,
    terminate_managed_processes,
)
from core.task_queue import TaskControl
from core.ui_watchdog import UIWatchdog, redact_sensitive_text
from core.video_analyzer import analyze_video_deep
from providers.translate.openai_compat import OpenAICompatibleTranslateProvider


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_profiler_stats_and_real_memory():
    prof = PerformanceProfiler()
    for v in (10.0, 20.0, 30.0, 40.0, 50.0, 95.0, 120.0):
        prof.record_ms("ui_test", v)
    snap = prof.snapshot(poll_gpu=False)
    assert "ui_test" in snap.module_stats
    st = snap.module_stats["ui_test"]
    assert st["count"] == 7
    assert st["max_ms"] == 120.0
    assert st["p95_ms"] >= 95.0

    mem = read_memory_stats()
    assert mem["ram_total_gb"] is not None and mem["ram_total_gb"] > 1.0
    assert mem["process_rss_mb"] is not None and mem["process_rss_mb"] > 5.0


def test_lru_cache_bounded_eviction():
    cache = LRUMemoryCache(max_entries=3, max_bytes=10 * 1024 * 1024)
    for i in range(6):
        cache.put(f"k{i}", f"val{i}", est_bytes=1024)
    assert cache.get("k0") is None
    assert cache.get("k5") == "val5"
    assert cache.stats()["entries"] == 3


def test_ui_watchdog_redaction_and_freeze_report(qapp, tmp_path):
    raw = "Authorization: Bearer sk-proj-SECRET1234567890abcdef api_key=AIzaSyDummyKey1234567890"
    clean = redact_sensitive_text(raw)
    assert "sk-proj-" not in clean
    assert "AIzaSy" not in clean
    assert "[REDACTED]" in clean

    wd = UIWatchdog(report_dir=tmp_path, heartbeat_interval_ms=100)
    wd.start()
    rpt = wd.dump_freeze_report(5400.0, severity="critical")
    wd.stop()
    assert rpt.is_file()
    data = json.loads(rpt.read_text(encoding="utf-8"))
    assert data["severity"] == "critical"
    assert data["lag_ms"] == 5400.0
    assert "thread_stacks" in data


def test_resource_governor_modes_and_preview_quality():
    gov = ResourceGovernor()
    gov.update_hardware_capabilities(vram_total_mb=8151, cuda_ct2_ready=True, nvenc_ready=True)
    for code, _ in RESOURCE_MODES:
        assert gov.set_mode(code) == code
        pol = gov.current_policy()
        assert pol.cpu_ai_threads >= 2
        assert pol.timeline_media_cache_entries >= 2
        assert pol.prefer_gpu_asr is True
        assert pol.prefer_nvenc is True

    for qcode, _ in PREVIEW_QUALITY_MODES:
        assert gov.set_preview_quality(qcode) == qcode
    gov.set_preview_quality("half")
    assert gov.preview_scale_factor() == 0.5
    gov.set_preview_quality("quarter")
    assert gov.preview_scale_factor() == 0.25
    gov.set_preview_quality("full")
    assert gov.preview_scale_factor() == 1.0


def test_rtx_5060_ctranslate2_cuda_profile_routing():
    # Xác nhận RTX 5060 (ct2_cuda_available=True, torch_cuda_available=False) vẫn chọn whisper_device="cuda"
    tel = NvidiaTelemetry(
        has_nvidia=True,
        gpu_name="NVIDIA GeForce RTX 5060",
        vram_total_mb=8151,
        vram_free_mb=6200,
        nvenc_h264=True,
        ct2_cuda_available=True,
        torch_cuda_available=False,
    )
    prof = build_vram_optimized_profile(tel, GPUAccelerationConfig(perf_mode="high_perf"))
    assert prof.whisper_device == "cuda"
    assert prof.whisper_compute_type == "float16"
    assert prof.use_nvenc is True


def test_low_vram_fallback_simulation():
    # TEST 19: Mô phỏng VRAM không đủ / CPU fallback
    tel = NvidiaTelemetry(
        has_nvidia=True,
        gpu_name="Low VRAM Sim",
        vram_total_mb=2048,
        vram_free_mb=512,
        nvenc_h264=False,
        ct2_cuda_available=False,
        torch_cuda_available=False,
    )
    prof = build_vram_optimized_profile(tel, GPUAccelerationConfig(perf_mode="low_vram"))
    assert prof.whisper_device == "cpu"
    assert prof.use_nvenc is False
    assert prof.auto_unload_between_stages is True


def test_subprocess_lifecycle_and_cancellation_no_zombie():
    # TEST 14: Hủy tiến trình con giữa chừng không để lại process zombie
    ctrl = TaskControl()

    def _cancel_soon():
        time.sleep(0.2)
        ctrl.cancel()

    import threading

    t = threading.Thread(target=_cancel_soon, daemon=True)
    t.start()
    res = run_managed_subprocess(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        label="test-cancel-sleep",
        timeout=5.0,
        control=ctrl,
    )
    t.join(timeout=1.0)
    assert res.returncode != 0
    assert count_active_subprocesses() == 0
    assert list_active_subprocesses() == []


def test_openai_connection_pooling_cache_and_offline_timeout():
    # TEST 17 & 18: Connection pooling + cache không gửi trùng + lỗi mất mạng/timeout không treo
    calls = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"items": [{"id": "c1", "vi": "Xin chào"}]})
                        }
                    }
                ]
            },
        )

    class _FakeSecrets:
        def get_secret(self, _pid: str, field: str = "api_key") -> str:
            return "sk-test-fake-only"

    spec = ProviderSpec(id="openai", name="OpenAI", kind="translate", auth_type="api_key", adapter="openai", implemented=True)
    client = httpx.Client(transport=httpx.MockTransport(_handler))
    prov = OpenAICompatibleTranslateProvider(spec, secrets=_FakeSecrets(), http_client=client)

    r1 = prov.call_structured_json(model_id="gpt-4.1", system_prompt="sys", user_prompt="hello")
    r2 = prov.call_structured_json(model_id="gpt-4.1", system_prompt="sys", user_prompt="hello")
    assert r1 == r2
    assert calls["n"] == 1  # Cache hit — không gửi request API trùng lặp!

    # Mô phỏng mất mạng / timeout
    def _fail_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("simulated offline timeout")

    prov_off = OpenAICompatibleTranslateProvider(
        spec, secrets=_FakeSecrets(), http_client=httpx.Client(transport=httpx.MockTransport(_fail_handler))
    )
    from providers.translate.openai_compat import OpenAIAPIError

    with pytest.raises(OpenAIAPIError) as exc_net:
        prov_off.call_structured_json(model_id="gpt-4.1", system_prompt="sys", user_prompt="unique_req")
    assert exc_net.value.rate_kind == "network"


def test_stage01_ffprobe_cache_speedup():
    vid = Path(r"C:\Users\Admin\Videos\Hongguo\三年期满，困龙出山\S01E431.mp4")
    ff = Path(r"D:\Demo98_Vietsub\bin\ffmpeg.exe")
    if not (vid.is_file() and ff.is_file()):
        pytest.skip("Sample video or ffmpeg not present")
    t0 = time.perf_counter()
    m1 = analyze_video_deep(vid, ffmpeg_path=str(ff), generate_assets=False)
    d1 = (time.perf_counter() - t0) * 1000.0
    t1 = time.perf_counter()
    m2 = analyze_video_deep(vid, ffmpeg_path=str(ff), generate_assets=False)
    d2 = (time.perf_counter() - t1) * 1000.0
    assert m1.readable and m2.readable
    assert m1.width == m2.width == 1080
    assert m1.height == m2.height == 1920
    assert d2 < 10.0  # Lần 2 từ cache dưới 10ms!


def test_system_perf_panel_widget(qapp, tmp_path):
    from ui.widgets.system_perf_panel import SystemPerformancePanel

    panel = SystemPerformancePanel(data_root=tmp_path, start_expanded=True, compact=False)
    snap = panel.refresh_metrics()
    assert snap.health_level in ("green", "yellow", "red")
    assert panel.cmb_mode.count() == 4
    assert panel.cmb_preview_q.count() == 5
    rpt = Path(tmp_path / "diag.json")
    get_perf_profiler().export_diagnostic_report(rpt)
    assert rpt.is_file()
    panel.close()
