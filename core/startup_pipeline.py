from __future__ import annotations

import os
import platform
import shutil
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from core.perf_profiler import query_nvidia_live_stats, read_memory_stats
from core.single_instance import recover_corrupt_json_config
from core.startup_profiler import StartupProfiler
from core.subprocess_utils import no_window_kwargs, terminate_managed_processes

# 11 Giai đoạn khởi động chuẩn DM Tool (§VI)
# (stage_id, index, title, w_start, w_end, mandatory, running_text)
STARTUP_STAGE_SPECS: list[tuple[str, int, str, int, int, bool, str]] = [
    ("ui_init", 1, "Khởi tạo giao diện", 0, 5, True, "Đang khởi tạo DM Tool..."),
    ("config_load", 2, "Đọc cấu hình", 5, 12, True, "Đang tải cấu hình hệ thống..."),
    ("hardware_detect", 3, "Kiểm tra phần cứng", 12, 20, False, "Đang nhận diện phần cứng..."),
    ("video_engine_check", 4, "Kiểm tra FFmpeg & Video Engine", 20, 30, False, "Đang kiểm tra thành phần xử lý video..."),
    ("account_verify", 5, "Xác minh tài khoản & bản quyền", 30, 45, True, "Đang xác minh tài khoản và bản quyền..."),
    ("ai_services_init", 6, "Khởi tạo dịch vụ AI", 45, 55, True, "Đang chuẩn bị dịch vụ AI..."),
    ("model_check", 7, "Kiểm tra tài nguyên & model AI", 55, 65, False, "Đang kiểm tra tài nguyên AI..."),
    ("preview_init", 8, "Khởi tạo Preview Player", 65, 75, True, "Đang khởi tạo trình phát video..."),
    ("timeline_init", 9, "Khởi tạo Timeline & Âm thanh", 75, 85, True, "Đang chuẩn bị không gian biên tập..."),
    ("restore_settings", 10, "Khôi phục thiết lập cá nhân", 85, 95, False, "Đang khôi phục thiết lập cá nhân..."),
    ("finalize", 11, "Hoàn thiện hệ thống", 95, 100, True, "DM Tool đã sẵn sàng."),
]


def _probe_hardware_fast() -> dict[str, Any]:
    """Đọc nhanh CPU, RAM, GPU thật không chặn lâu (không nạp PyTorch/CUDA DLL nặng)."""
    mem = read_memory_stats()
    cpus = os.cpu_count() or 4
    cpu_label = f"{cpus} luồng"
    if platform.processor():
        cpu_label = f"{platform.processor()[:24]} ({cpus}T)"
    gpu_stats = query_nvidia_live_stats(timeout_sec=1.5)
    gpu_label = gpu_stats.name if gpu_stats.available else "Đồ họa tích hợp / CPU"
    vram_label = f"{gpu_stats.vram_free_mb}/{gpu_stats.vram_total_mb} MB" if gpu_stats.vram_total_mb else "Không khả dụng"
    ram_avail = mem.get("ram_avail_gb")
    ram_tot = mem.get("ram_total_gb")
    ram_label = f"{ram_avail:.1f}/{ram_tot:.1f} GB trống" if (ram_avail is not None and ram_tot is not None) else "Không khả dụng"
    return {
        "cpu_label": cpu_label,
        "cpu_threads": cpus,
        "ram_label": ram_label,
        "ram_avail_gb": ram_avail,
        "ram_total_gb": ram_tot,
        "gpu_available": gpu_stats.available,
        "gpu_label": gpu_label,
        "vram_label": vram_label,
        "vram_total_mb": gpu_stats.vram_total_mb or 0,
    }


def _probe_ffmpeg_fast(root_dir: Path, configured_path: str = "") -> dict[str, Any]:
    """Kiểm tra nhanh FFmpeg & FFprobe (không giải mã thử lúc khởi động để giữ tốc độ tối đa)."""
    candidates = []
    if configured_path and configured_path != "ffmpeg":
        candidates.append(Path(configured_path))
    candidates.extend([
        root_dir / "bin" / "ffmpeg.exe",
        root_dir / "dist" / "Demo98VietSub" / "bin" / "ffmpeg.exe",
    ])
    ff_bin = ""
    for c in candidates:
        if c.is_file():
            ff_bin = str(c)
            break
    if not ff_bin:
        ff_bin = shutil.which("ffmpeg") or ""
    fp_bin = ""
    if ff_bin:
        cand_fp = Path(ff_bin).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if cand_fp.is_file():
            fp_bin = str(cand_fp)
    if not fp_bin:
        fp_bin = shutil.which("ffprobe") or ""

    ver = ""
    if ff_bin:
        try:
            r = subprocess.run(
                [ff_bin, "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
                **no_window_kwargs(),
            )
            if r.returncode == 0 and r.stdout:
                first = r.stdout.splitlines()[0]
                ver = first.replace("ffmpeg version ", "").split(" ")[0]
        except Exception:
            ver = "Đã cài"

    return {
        "ok": bool(ff_bin),
        "ffmpeg_path": ff_bin,
        "ffprobe_path": fp_bin,
        "version": ver,
        "label": f"FFmpeg {ver}" if (ff_bin and ver) else ("Đã sẵn sàng" if ff_bin else "Chưa cài FFmpeg"),
    }


def _scan_models_light(root_dir: Path) -> dict[str, Any]:
    """Chỉ kiểm tra sự tồn tại thư mục model AI trên ổ đĩa (NHÓM C — KHÔNG nạp model vào RAM/VRAM · §XI)."""
    models_root = root_dir / "models"
    groups = {
        "ASR (Whisper)": models_root / "stt_whisper",
        "Piper TTS": models_root / "tts_piper",
        "Piper (Local V1)": models_root / "piper",
        "Kokoro / VieNeu": models_root / "tts_vieneu",
        "OCR / Mask": models_root / "ocr",
    }
    found: list[str] = []
    missing: list[str] = []
    for name, p in groups.items():
        if p.is_dir() and any(p.iterdir()):
            found.append(name)
        else:
            missing.append(name)
    return {
        "found": found,
        "missing": missing,
        "summary": f"{len(found)} nhóm model sẵn sàng" if found else "Chưa tải model cục bộ (tùy chọn)",
    }


class StartupPipelineWorker(QObject):
    """Worker khởi động nền chạy Giai đoạn 02 -> 07 (Non-Blocking Startup · §V & §VI)."""

    progress_changed = Signal(float, str, bool, str)  # (pct, status_text, indeterminate, stage_id)
    stage_updated = Signal(str, str, float, str, str)  # (stage_id, status, dur_ms, detail, error)
    hardware_ready = Signal(dict)
    system_status_changed = Signal(str)
    auth_error = Signal(str, str, str)  # (title, message, state_code)
    background_finished = Signal(bool, object, str, str)  # (ok, context_dict, err_title, err_trace)

    def __init__(
        self,
        root_dir: Path,
        profiler: StartupProfiler,
        *,
        auth_server_url: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.root_dir = Path(root_dir)
        self.profiler = profiler
        self._auth_server_url = auth_server_url
        self._cancel_evt = threading.Event()
        self._retry_evt = threading.Event()

    def cancel(self) -> None:
        self._cancel_evt.set()
        try:
            terminate_managed_processes(timeout_sec=1.0)
        except Exception:
            pass

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_evt.is_set()

    def _emit_stage_start(self, stage_id: str, pct: float, text: str, indeterminate: bool = False) -> None:
        self.profiler.start_stage(stage_id, text)
        self.progress_changed.emit(pct, text, indeterminate, stage_id)
        self.stage_updated.emit(stage_id, "running", 0.0, text, "")

    def _emit_stage_end(
        self,
        stage_id: str,
        pct: float,
        *,
        status: str = "done",
        detail: str = "",
        error: str = "",
    ) -> None:
        dur = self.profiler.finish_stage(stage_id, status=status, detail=detail, error=error)
        self.stage_updated.emit(stage_id, status, dur, detail, error)
        self.progress_changed.emit(pct, detail or error, False, stage_id)

    def run(self) -> None:
        ctx: dict[str, Any] = {}
        try:
            if self.is_cancelled:
                return

            # ===== GIAI ĐOẠN 02 — ĐỌC CẤU HÌNH (5–12%) =====
            self._emit_stage_start("config_load", 6.0, "Đang tải cấu hình hệ thống...")
            recover_corrupt_json_config(self.root_dir / "config" / "user_config.json")
            from core.config_manager import ConfigManager

            cfg = ConfigManager(self.root_dir)
            ctx["config"] = cfg
            self._emit_stage_end("config_load", 12.0, detail="Cấu hình hợp lệ")

            if self.is_cancelled:
                return

            # ===== GIAI ĐOẠN 03 & 04 & 07 SONG SONG AN TOÀN (Hardware + FFmpeg + Model Scan) =====
            self._emit_stage_start("hardware_detect", 14.0, "Đang nhận diện phần cứng...")
            self._emit_stage_start("video_engine_check", 22.0, "Đang kiểm tra thành phần xử lý video...")
            self._emit_stage_start("model_check", 56.0, "Đang kiểm tra tài nguyên AI...")

            ff_cfg = str(cfg.get("ffmpeg_path", "ffmpeg") or "ffmpeg")
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="dm-boot-probe") as pool:
                f_hw = pool.submit(_probe_hardware_fast)
                f_ff = pool.submit(_probe_ffmpeg_fast, self.root_dir, ff_cfg)
                f_md = pool.submit(_scan_models_light, self.root_dir)
                hw_info = f_hw.result(timeout=4.0)
                ff_info = f_ff.result(timeout=4.0)
                md_info = f_md.result(timeout=4.0)

            if self.is_cancelled:
                return

            ctx["hardware"] = hw_info
            ctx["ffmpeg"] = ff_info
            ctx["models"] = md_info
            self.profiler.set_hardware_summary({**hw_info, "ffmpeg": ff_info["label"]})

            self._emit_stage_end("hardware_detect", 20.0, detail=f"{hw_info['gpu_label']} · {hw_info['ram_label']}")
            self._emit_stage_end(
                "video_engine_check",
                30.0,
                status="done" if ff_info["ok"] else "warning",
                detail=ff_info["label"],
                error="" if ff_info["ok"] else "Thiếu FFmpeg (vẫn có thể vào ứng dụng)",
            )
            self.hardware_ready.emit({
                "cpu": hw_info["cpu_label"],
                "ram": hw_info["ram_label"],
                "gpu": hw_info["gpu_label"],
                "ffmpeg": ff_info["label"],
                "conn": "Đang xác minh...",
            })

            if self.is_cancelled:
                return

            # ===== GIAI ĐOẠN 05 — XÁC MINH TÀI KHOẢN & BẢN QUYỀN (30–45%) =====
            # Không hiển thị "Sẵn sàng" ở 38%! Luôn có timeout & không bao giờ treo vô hạn (§IV)
            self._emit_stage_start("account_verify", 34.0, "Đang xác minh tài khoản và bản quyền...", indeterminate=True)
            self.system_status_changed.emit("Đang xác minh bản quyền...")
            from core.license_manager import LicenseManager

            lm = LicenseManager(self.root_dir / "data" / "licensing.db")
            srv_url = self._auth_server_url or str(cfg.get("license_verify_url", "") or "").strip()
            auth_res = lm.verify_account_and_license(
                server_verify_url=srv_url,
                connect_timeout=3.0,
                read_timeout=5.0,
                max_retries=1,
                cancel_event=self._cancel_evt,
                on_waiting_server=lambda msg: self.progress_changed.emit(38.0, msg, True, "account_verify"),
            )
            if self.is_cancelled:
                return

            self.profiler.set_network_latency(auth_res.get("network_latency_ms"))
            ctx["license"] = auth_res

            if not auth_res.get("can_proceed", False):
                err_msg = str(auth_res.get("error") or auth_res.get("detail") or "Xác minh tài khoản thất bại.")
                self._emit_stage_end("account_verify", 38.0, status="error", detail=err_msg, error=err_msg)
                self.system_status_changed.emit(str(auth_res.get("badge") or "Lỗi xác thực"))
                self.auth_error.emit("Xác minh tài khoản & bản quyền", err_msg, str(auth_res.get("state") or "error"))
                return

            st_auth = "warning" if auth_res.get("state") == "expired" else "done"
            self._emit_stage_end("account_verify", 45.0, status=st_auth, detail=str(auth_res.get("detail") or ""))
            self.system_status_changed.emit(str(auth_res.get("badge") or "Đang nạp hệ thống..."))
            self.hardware_ready.emit({"conn": str(auth_res.get("badge") or "Cục bộ")})

            if self.is_cancelled:
                return

            # ===== GIAI ĐOẠN 06 — KHỞI TẠO DỊCH VỤ AI & CSDL (45–55%) =====
            # KHÔNG gọi API dịch thử tính phí lúc khởi động!
            self._emit_stage_start("ai_services_init", 47.0, "Đang chuẩn bị dịch vụ AI...")
            from core.database import Database
            from core.workspace_layout import WorkspaceLayoutManager

            _ = Database(self.root_dir / "data" / "hvsub.db")
            _ = WorkspaceLayoutManager(cfg).load()
            self._emit_stage_end("ai_services_init", 55.0, detail="Cơ sở dữ liệu & bộ quản lý AI sẵn sàng")

            if self.is_cancelled:
                return

            # ===== GIAI ĐOẠN 07 — BÁO KẾT QUẢ KIỂM TRA MODEL + LAZY IMPORT MAINWINDOW (55–65%) =====
            self._emit_stage_end(
                "model_check",
                60.0,
                status="done" if md_info["found"] else "warning",
                detail=md_info["summary"],
            )
            self.progress_changed.emit(62.0, "Đang nạp mô-đun không gian làm việc...", True, "preview_init")
            from ui.main_window import HVSubMainWindow

            ctx["main_window_cls"] = HVSubMainWindow
            self.progress_changed.emit(65.0, "Đã nạp mô-đun giao diện chính", False, "preview_init")
            self.background_finished.emit(True, ctx, "", "")
        except Exception as exc:
            tb = traceback.format_exc()
            self.background_finished.emit(False, ctx, str(exc), tb)
