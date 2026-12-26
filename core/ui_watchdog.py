from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from core.perf_profiler import get_perf_profiler

logger = logging.getLogger("dm_tool.ui_watchdog")

_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{16,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{12,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-_.~+/]+=*)", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|license[_-]?key|secret)\s*[:=]\s*['\"]?[^'\"\s,;]+)", re.IGNORECASE),
    re.compile(r"(cookie\s*[:=]\s*['\"]?[^'\"\n]+)", re.IGNORECASE),
    re.compile(r"(password\s*[:=]\s*['\"]?[^'\"\s,;]+)", re.IGNORECASE),
]


def redact_sensitive_text(text: str) -> str:
    """Loại bỏ tuyệt đối API key, token, cookie, mật khẩu khỏi báo cáo chẩn đoán (§06)."""
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


class UIWatchdog(QObject):
    """Hệ thống phát hiện đứng hình Event Loop bằng đồng hồ đơn điệu (time.monotonic) (§06).

    Ngưỡng chẩn đoán:
    - > 100 ms : ghi nhận chậm (slow)
    - > 500 ms : cảnh báo nghẽn giao diện (warn)
    - > 2000 ms: ghi nhận đứng hình nghiêm trọng (severe)
    - > 5000 ms: xuất báo cáo chẩn đoán chi tiết kèm stack trace các luồng vào logs/freeze_reports/

    Tuyệt đối KHÔNG tự khởi động lại ứng dụng, KHÔNG ghi dữ liệu nhạy cảm, KHÔNG gây nặng UI.
    """

    stall_detected = Signal(str, float, str)  # (severity: slow|warn|severe|critical, lag_ms, report_path)

    SLOW_MS = 100.0
    WARN_MS = 500.0
    SEVERE_MS = 2000.0
    CRITICAL_MS = 5000.0

    def __init__(
        self,
        report_dir: Path | None = None,
        heartbeat_interval_ms: int = 200,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._interval_ms = max(100, int(heartbeat_interval_ms))
        self._report_dir = Path(report_dir) if report_dir else (Path(__file__).resolve().parent.parent / "logs" / "freeze_reports")
        self._lock = threading.Lock()
        self._last_hb: float = time.monotonic()
        self._expected_next: float = self._last_hb + (self._interval_ms / 1000.0)
        self._running = False
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_critical_dump: float = 0.0
        self._last_reported_stall_hb: float = 0.0
        self._counts = {"slow": 0, "warn": 0, "severe": 0, "critical": 0}
        self._max_lag_ms: float = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(self._interval_ms)
        self._timer.timeout.connect(self._on_ui_heartbeat)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_evt.clear()
        now = time.monotonic()
        with self._lock:
            self._last_hb = now
            self._expected_next = now + (self._interval_ms / 1000.0)
        self._timer.start()
        self._thread = threading.Thread(target=self._monitor_loop, name="dm-ui-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_evt.set()
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.6)
        self._thread = None

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "counts": dict(self._counts),
                "max_lag_ms": round(self._max_lag_ms, 1),
            }

    def _on_ui_heartbeat(self) -> None:
        now = time.monotonic()
        with self._lock:
            lag_ms = max(0.0, (now - self._expected_next) * 1000.0)
            self._last_hb = now
            self._expected_next = now + (self._interval_ms / 1000.0)
            if lag_ms > self._max_lag_ms:
                self._max_lag_ms = lag_ms
            if lag_ms >= self.SLOW_MS:
                self._counts["slow"] += 1
        prof = get_perf_profiler()
        prof.record_ui_lag(lag_ms, is_freeze=(lag_ms >= self.WARN_MS))

    def _monitor_loop(self) -> None:
        poll_s = max(0.15, self._interval_ms / 1000.0)
        while not self._stop_evt.wait(poll_s):
            now = time.monotonic()
            with self._lock:
                hb = self._last_hb
                overdue_ms = max(0.0, (now - self._expected_next) * 1000.0)

            if overdue_ms < self.WARN_MS:
                continue

            prof = get_perf_profiler()
            prof.record_ui_lag(overdue_ms, is_freeze=True)
            with self._lock:
                if overdue_ms > self._max_lag_ms:
                    self._max_lag_ms = overdue_ms

            if overdue_ms >= self.CRITICAL_MS and (now - self._last_critical_dump) >= 10.0:
                self._last_critical_dump = now
                with self._lock:
                    self._counts["critical"] += 1
                report_path = self.dump_freeze_report(overdue_ms, severity="critical")
                logger.error("UI Watchdog CRITICAL freeze %.0f ms -> %s", overdue_ms, report_path)
                try:
                    self.stall_detected.emit("critical", overdue_ms, str(report_path))
                except RuntimeError:
                    pass
            elif overdue_ms >= self.SEVERE_MS and hb != self._last_reported_stall_hb:
                self._last_reported_stall_hb = hb
                with self._lock:
                    self._counts["severe"] += 1
                logger.warning("UI Watchdog SEVERE freeze %.0f ms (module=%s)", overdue_ms, prof.active_module())
                try:
                    self.stall_detected.emit("severe", overdue_ms, "")
                except RuntimeError:
                    pass
            elif overdue_ms >= self.WARN_MS and hb != self._last_reported_stall_hb:
                self._last_reported_stall_hb = hb
                with self._lock:
                    self._counts["warn"] += 1
                logger.warning("UI Watchdog WARN lag %.0f ms (module=%s)", overdue_ms, prof.active_module())
                try:
                    self.stall_detected.emit("warn", overdue_ms, "")
                except RuntimeError:
                    pass

    def dump_freeze_report(self, lag_ms: float, *, severity: str = "critical") -> Path:
        """Tạo báo cáo chẩn đoán chi tiết (đã lọc toàn bộ thông tin nhạy cảm)."""
        prof = get_perf_profiler()
        snap = prof.snapshot(poll_gpu=False)

        thread_stacks: dict[str, list[str]] = {}
        try:
            frames = sys._current_frames()
            t_names = {t.ident: t.name for t in threading.enumerate()}
            for tid, frame in frames.items():
                name = t_names.get(tid, f"thread-{tid}")
                lines = [redact_sensitive_text(l.rstrip()) for l in traceback.format_stack(frame, limit=25)]
                thread_stacks[f"{name} ({tid})"] = lines
        except Exception as exc:
            thread_stacks["error"] = [str(exc)]

        try:
            from core.subprocess_utils import list_active_subprocesses

            subprocs = list_active_subprocesses()
        except Exception:
            subprocs = []

        payload = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "severity": severity,
            "lag_ms": round(float(lag_ms), 1),
            "active_module": redact_sensitive_text(prof.active_module()),
            "ai_engine": redact_sensitive_text(snap.ai_engine),
            "active_device": snap.active_device,
            "active_workers": snap.active_workers,
            "queued_tasks": snap.queued_tasks,
            "api_last_latency_ms": snap.api_last_latency_ms,
            "system": {
                "cpu_pct": snap.cpu_pct,
                "ram_used_gb": snap.ram_used_gb,
                "ram_total_gb": snap.ram_total_gb,
                "process_rss_mb": snap.process_rss_mb,
                "gpu_name": snap.gpu_name,
                "gpu_util_pct": snap.gpu_util_pct,
                "vram_used_mb": snap.vram_used_mb,
                "vram_total_mb": snap.vram_total_mb,
            },
            "active_subprocesses": [
                {"pid": sp.get("pid"), "label": redact_sensitive_text(str(sp.get("label", "")))}
                for sp in subprocs
            ],
            "thread_stacks": thread_stacks,
        }

        self._report_dir.mkdir(parents=True, exist_ok=True)
        fname = f"freeze_{time.strftime('%Y%m%d_%H%M%S')}_{int(lag_ms)}ms.json"
        out_path = self._report_dir / fname
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return out_path
