from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.perf_profiler import get_perf_profiler, read_memory_stats
from core.subprocess_utils import count_active_subprocesses
from core.ui_watchdog import redact_sensitive_text


@dataclass
class StartupStageRecord:
    stage_id: str
    index: int
    title: str
    weight_start: int
    weight_end: int
    status: str = "pending"  # pending | running | done | warning | error | skipped
    started_at_ms: float = 0.0
    duration_ms: float = 0.0
    detail: str = ""
    error: str = ""
    mandatory: bool = True


class StartupProfiler:
    """Hệ thống đo đạc chi tiết quá trình khởi động bằng đồng hồ đơn điệu (time.perf_counter · §III).

    - Ghi logs/startup_profile.log và logs/startup_diagnostics.json.
    - Lọc sạch tuyệt đối mật khẩu, API Key, token và mã bản quyền nhạy cảm.
    - Xếp hạng tự động các tác vụ gây chậm nhất theo thời gian đo thực tế.
    """

    def __init__(self, root_dir: Path | None = None, process_start_mono: float | None = None) -> None:
        self.root_dir = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
        self._t0: float = process_start_mono if process_start_mono is not None else time.perf_counter()
        self._lock = threading.RLock()
        self._milestones: dict[str, float] = {"process_start_ms": 0.0}
        self._stages: dict[str, StartupStageRecord] = {}
        self._stage_starts: dict[str, float] = {}
        self._events: list[str] = []
        self._network_latency_ms: float | None = None
        self._ui_lag_blocks: int = 0
        self._splash_fps: float = 0.0
        self._splash_p95_frame_ms: float = 0.0
        self._hardware_summary: dict[str, Any] = {}

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000.0, 2)

    def mark_milestone(self, name: str) -> float:
        ms = self.elapsed_ms()
        with self._lock:
            self._milestones[name] = ms
            self._events.append(f"[{ms:8.1f} ms] MILESTONE {name}")
        return ms

    def register_stages(self, specs: list[tuple[str, int, str, int, int, bool]]) -> None:
        with self._lock:
            for sid, idx, title, w0, w1, mandatory in specs:
                self._stages[sid] = StartupStageRecord(
                    stage_id=sid,
                    index=idx,
                    title=title,
                    weight_start=w0,
                    weight_end=w1,
                    mandatory=mandatory,
                )

    def start_stage(self, stage_id: str, detail: str = "") -> None:
        now = time.perf_counter()
        rel_ms = round((now - self._t0) * 1000.0, 2)
        with self._lock:
            self._stage_starts[stage_id] = now
            rec = self._stages.get(stage_id)
            if rec is not None:
                rec.status = "running"
                rec.started_at_ms = rel_ms
                if detail:
                    rec.detail = redact_sensitive_text(detail)
            self._events.append(f"[{rel_ms:8.1f} ms] START  {stage_id}: {redact_sensitive_text(detail)}")

    def finish_stage(
        self,
        stage_id: str,
        *,
        status: str = "done",
        detail: str = "",
        error: str = "",
    ) -> float:
        now = time.perf_counter()
        rel_ms = round((now - self._t0) * 1000.0, 2)
        with self._lock:
            st = self._stage_starts.get(stage_id, now)
            dur = round((now - st) * 1000.0, 2)
            rec = self._stages.get(stage_id)
            if rec is not None:
                rec.status = status
                rec.duration_ms = dur
                if detail:
                    rec.detail = redact_sensitive_text(detail)
                if error:
                    rec.error = redact_sensitive_text(error)
            self._events.append(
                f"[{rel_ms:8.1f} ms] END    {stage_id} [{status}] ({dur:.1f} ms) {redact_sensitive_text(detail or error)}"
            )
            return dur

    def set_splash_metrics(self, fps: float, p95_frame_ms: float) -> None:
        with self._lock:
            self._splash_fps = round(float(fps), 1)
            self._splash_p95_frame_ms = round(float(p95_frame_ms), 2)

    def set_network_latency(self, latency_ms: float | None) -> None:
        with self._lock:
            self._network_latency_ms = round(float(latency_ms), 1) if latency_ms is not None else None

    def set_hardware_summary(self, hw: dict[str, Any]) -> None:
        with self._lock:
            self._hardware_summary = dict(hw)

    def stages_list(self) -> list[StartupStageRecord]:
        with self._lock:
            return sorted(self._stages.values(), key=lambda r: r.index)

    def slowest_stages(self, top_n: int = 5) -> list[dict[str, Any]]:
        stages = self.stages_list()
        ordered = sorted(stages, key=lambda r: r.duration_ms, reverse=True)
        return [
            {
                "stage_id": r.stage_id,
                "title": r.title,
                "duration_ms": r.duration_ms,
                "status": r.status,
            }
            for r in ordered[:top_n]
            if r.duration_ms > 0
        ]

    def build_diagnostics_dict(self) -> dict[str, Any]:
        mem = read_memory_stats()
        snap = get_perf_profiler().snapshot(poll_gpu=False)
        try:
            disk = shutil.disk_usage(str(self.root_dir))
            disk_free_gb = round(disk.free / (1024 ** 3), 2)
        except Exception:
            disk_free_gb = None

        with self._lock:
            stages_out = [asdict(r) for r in sorted(self._stages.values(), key=lambda x: x.index)]
            gpu_name = snap.gpu_name
            if (not gpu_name or gpu_name == "Không khả dụng") and self._hardware_summary.get("gpu_label"):
                gpu_name = str(self._hardware_summary["gpu_label"])
            vram_total = snap.vram_total_mb or self._hardware_summary.get("vram_total_mb") or 0
            return {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "total_startup_ms": self.elapsed_ms(),
                "milestones_ms": dict(self._milestones),
                "slowest_tasks": self.slowest_stages(6),
                "stages": stages_out,
                "metrics": {
                    "cpu_pct": snap.cpu_pct,
                    "ram_total_gb": mem.get("ram_total_gb"),
                    "ram_avail_gb": mem.get("ram_avail_gb"),
                    "process_rss_mb": mem.get("process_rss_mb"),
                    "gpu_name": gpu_name,
                    "vram_used_mb": snap.vram_used_mb,
                    "vram_total_mb": vram_total,
                    "disk_free_gb": disk_free_gb,
                    "network_latency_ms": self._network_latency_ms,
                    "ui_latency_p95_ms": snap.ui_latency_p95_ms,
                    "event_loop_blocks": snap.freeze_count,
                    "splash_fps": self._splash_fps,
                    "splash_p95_frame_ms": self._splash_p95_frame_ms,
                    "active_threads": threading.active_count(),
                    "active_subprocesses": count_active_subprocesses(),
                },
                "hardware": dict(self._hardware_summary),
            }

    def format_redacted_text_report(self) -> str:
        d = self.build_diagnostics_dict()
        lines = [
            f"=== DEMO98 VIETSUB — BÁO CÁO CHẨN ĐOÁN KHỞI ĐỘNG ({d['timestamp']}) ===",
            f"Tổng thời gian khởi động: {d['total_startup_ms']:.1f} ms",
            f"Splash FPS: {d['metrics']['splash_fps']} FPS (P95 frame: {d['metrics']['splash_p95_frame_ms']} ms)",
            f"RAM tiến trình: {d['metrics']['process_rss_mb']} MB | RAM trống: {d['metrics']['ram_avail_gb']} / {d['metrics']['ram_total_gb']} GB",
            f"GPU: {d['metrics']['gpu_name']} | Threads: {d['metrics']['active_threads']} | Subprocess: {d['metrics']['active_subprocesses']}",
            "",
            "--- CHI TIẾT CÁC CÔNG ĐOẠN ---",
        ]
        for st in d["stages"]:
            err_s = f" | Lỗi: {st['error']}" if st["error"] else ""
            lines.append(f"  {st['index']:02d}. {st['title']} [{st['status']}] — {st['duration_ms']:.1f} ms · {st['detail']}{err_s}")
        lines.append("")
        lines.append("--- TÁC VỤ CHẬM NHẤT ---")
        for sl in d["slowest_tasks"]:
            lines.append(f"  • {sl['title']}: {sl['duration_ms']:.1f} ms")
        return redact_sensitive_text("\n".join(lines))

    def save_reports(self) -> tuple[Path, Path]:
        logs_dir = self.root_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = logs_dir / "startup_profile.log"
        json_path = logs_dir / "startup_diagnostics.json"
        diag = self.build_diagnostics_dict()
        try:
            json_path.write_text(
                redact_sensitive_text(json.dumps(diag, ensure_ascii=False, indent=2)),
                encoding="utf-8",
            )
        except Exception:
            pass
        try:
            with self._lock:
                event_txt = "\n".join(self._events)
            text_body = self.format_redacted_text_report() + "\n\n--- DÒNG THỜI GIAN ---\n" + redact_sensitive_text(event_txt) + "\n"
            log_path.write_text(text_body, encoding="utf-8")
        except Exception:
            pass
        return log_path, json_path
