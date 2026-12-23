from __future__ import annotations

import os
import time
from pathlib import Path

from core.gpu_acceleration import (
    GPUAccelerationConfig,
    NvidiaTelemetry,
    build_vram_optimized_profile,
    probe_nvidia_gpu_telemetry,
)


def test_1_real_nvidia_telemetry_and_nvenc_detection():
    tel = probe_nvidia_gpu_telemetry(check_nvenc=True)
    # Trên máy có NVIDIA GPU thật (RTX 5060 8GB), phải đọc được tên GPU, Driver, VRAM & NVENC
    assert tel.gui_render_backend
    if tel.has_nvidia:
        assert tel.vram_total_mb >= 2000
        assert tel.driver_version != "—"
        assert tel.nvenc_h264 is True


def test_2_rtx_3050_4gb_and_cpu_only_profiles():
    tel_3050 = NvidiaTelemetry(
        has_nvidia=True,
        gpu_name="NVIDIA GeForce RTX 3050 Laptop GPU",
        driver_version="560.94",
        vram_total_mb=4096,
        vram_free_mb=3400,
        vram_used_mb=696,
        nvenc_h264=True,
        nvenc_hevc=True,
        nvdec_cuda=True,
    )
    prof_3050 = build_vram_optimized_profile(tel_3050, GPUAccelerationConfig(perf_mode="auto_perf"))
    assert "4GB VRAM" in prof_3050.profile_name
    assert prof_3050.safe_vram_budget_mb <= 3200
    assert prof_3050.llm_context_length == 2048
    assert prof_3050.use_nvenc is True
    assert prof_3050.auto_unload_between_stages is True

    # Chế độ CPU Only (không có GPU hoặc người dùng chọn CPU Only)
    prof_cpu = build_vram_optimized_profile(NvidiaTelemetry(has_nvidia=False), GPUAccelerationConfig(perf_mode="cpu_only"))
    assert prof_cpu.whisper_device == "cpu" and prof_cpu.use_nvenc is False


def test_3_splash_texture_cache_fps_and_frame_time_p95():
    """Đo FPS, avg_frame_time_ms & p95_frame_time_ms khi giữ 15% liên tục (không đứng hình)."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from ui.widgets.splash_screen import Demo98PixelSplashScreen

    app = QApplication.instance() or QApplication([])
    sp = Demo98PixelSplashScreen(app_version="2.4.0")
    sp.set_progress(15, "Đang kiểm tra phần cứng GPU...")
    sp.show()
    try:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.5:
            app.processEvents()
            time.sleep(0.01)

        assert sp.frame_count >= 35
        assert sp.avg_frame_time_ms < 25.0
        assert sp.p95_frame_time_ms < 40.0
        print(
            f"\n[SPLASH BENCHMARK] frames={sp.frame_count}, fps={sp.measured_fps:.1f}, "
            f"avg_paint={sp.avg_frame_time_ms:.2f}ms, p95_paint={sp.p95_frame_time_ms:.2f}ms"
        )
    finally:
        sp.close()
        app.processEvents()
