from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot


class TaskCancelledError(Exception):
    """Ngoại lệ khi người dùng hủy tác vụ đang chạy nền."""


class TaskControl:
    """Bộ điều khiển an toàn đa luồng cho Tạm dừng / Chạy tiếp / Hủy."""

    def __init__(self) -> None:
        self._pause_event = threading.Event()
        self._pause_event.set()  # Không tạm dừng mặc định
        self._cancel_event = threading.Event()
        self._hook_lock = threading.Lock()
        self._cancel_hooks: list[Callable[[], None]] = []

    def register_cancel_hook(self, fn: Callable[[], None]) -> None:
        with self._hook_lock:
            self._cancel_hooks.append(fn)

    def pause(self) -> None:
        self._pause_event.clear()

    def resume(self) -> None:
        self._pause_event.set()

    def cancel(self) -> None:
        self._cancel_event.set()
        self._pause_event.set()  # Đánh thức luồng nếu đang tạm dừng
        with self._hook_lock:
            hooks = list(self._cancel_hooks)
            self._cancel_hooks.clear()
        for fn in hooks:
            try:
                fn()
            except Exception:
                pass

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def check_point(self) -> None:
        """Gọi định kỳ trong vòng lặp tác vụ để xử lý tạm dừng hoặc hủy."""
        self._pause_event.wait()
        if self._cancel_event.is_set():
            raise TaskCancelledError("Tác vụ đã bị hủy bởi người dùng.")


class TaskSignals(QObject):
    started = Signal(str)
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)


class _Worker(QRunnable):
    def __init__(
        self,
        name: str,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        control: TaskControl,
        signals: TaskSignals,
    ) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.name = name
        self.fn = fn
        self.control = control
        self.signals = signals

    def run(self) -> None:
        self.signals.started.emit(self.name)
        try:
            result = self.fn(
                self.control,
                lambda cur, total, msg: self.signals.progress.emit(cur, total, msg),
            )
            if self.control.is_cancelled:
                self.signals.cancelled.emit(self.name)
            else:
                self.signals.finished.emit(result)
        except TaskCancelledError:
            self.signals.cancelled.emit(self.name)
        except Exception as exc:
            detail = f"{exc}\n{traceback.format_exc()}"
            self.signals.failed.emit(detail)


class BackgroundTaskManager(QObject):
    """Hàng đợi chạy tác vụ nền không làm đơ giao diện PySide6.

    Mọi callback cập nhật UI đều được chuyển về luồng chính (GUI thread) bằng QueuedConnection.
    """

    task_started = Signal(str)
    task_progress = Signal(int, int, str)
    task_finished = Signal(object)
    task_failed = Signal(str)
    task_cancelled = Signal(str)
    pause_state_changed = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._current_control: TaskControl | None = None
        self._active_signals: TaskSignals | None = None
        self._active_worker: _Worker | None = None
        self._on_finished: Callable[[Any], None] | None = None
        self._on_failed: Callable[[str], None] | None = None
        self._on_cancelled: Callable[[str], None] | None = None
        self._busy = False

    @property
    def is_busy(self) -> bool:
        return self._busy

    def submit(
        self,
        name: str,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        on_finished: Callable[[Any], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
        on_cancelled: Callable[[str], None] | None = None,
    ) -> TaskControl:
        if self._busy:
            raise RuntimeError("Đang có một tác vụ nền khác chạy. Vui lòng đợi hoặc hủy trước.")
        control = TaskControl()
        signals = TaskSignals(self)
        self._current_control = control
        self._active_signals = signals
        self._on_finished = on_finished
        self._on_failed = on_failed
        self._on_cancelled = on_cancelled
        self._busy = True

        queued = Qt.ConnectionType.QueuedConnection
        signals.started.connect(self._on_worker_started, queued)
        signals.progress.connect(self._on_worker_progress, queued)
        signals.finished.connect(self._on_worker_finished, queued)
        signals.failed.connect(self._on_worker_failed, queued)
        signals.cancelled.connect(self._on_worker_cancelled, queued)

        worker = _Worker(name, fn, control, signals)
        self._active_worker = worker
        self._pool.start(worker)
        return control

    def _cleanup_active(self) -> None:
        self._busy = False
        self._current_control = None
        self._active_worker = None
        try:
            from core.perf_profiler import get_perf_profiler

            get_perf_profiler().set_runtime_state(active_workers=0, queued_tasks=0, active_module="Idle")
        except Exception:
            pass
        if self._active_signals is not None:
            self._active_signals.deleteLater()
            self._active_signals = None

    @Slot(str)
    def _on_worker_started(self, name: str) -> None:
        try:
            from core.perf_profiler import get_perf_profiler

            get_perf_profiler().set_runtime_state(active_workers=1, queued_tasks=0, active_module=name)
        except Exception:
            pass
        self.task_started.emit(name)

    @Slot(int, int, str)
    def _on_worker_progress(self, cur: int, total: int, msg: str) -> None:
        self.task_progress.emit(cur, total, msg)

    @Slot(object)
    def _on_worker_finished(self, res: Any) -> None:
        cb = self._on_finished
        self._on_finished = None
        self._on_failed = None
        self._on_cancelled = None
        self._cleanup_active()
        self.pause_state_changed.emit(False)
        self.task_finished.emit(res)
        if cb:
            cb(res)

    @Slot(str)
    def _on_worker_failed(self, err: str) -> None:
        cb = self._on_failed
        self._on_finished = None
        self._on_failed = None
        self._on_cancelled = None
        self._cleanup_active()
        self.pause_state_changed.emit(False)
        self.task_failed.emit(err)
        if cb:
            cb(err)

    @Slot(str)
    def _on_worker_cancelled(self, task_name: str) -> None:
        cb = self._on_cancelled
        self._on_finished = None
        self._on_failed = None
        self._on_cancelled = None
        self._cleanup_active()
        self.pause_state_changed.emit(False)
        self.task_cancelled.emit(task_name)
        if cb:
            cb(task_name)

    def pause(self) -> None:
        if self._current_control and not self._current_control.is_paused:
            self._current_control.pause()
            self.pause_state_changed.emit(True)

    def resume(self) -> None:
        if self._current_control and self._current_control.is_paused:
            self._current_control.resume()
            self.pause_state_changed.emit(False)

    def cancel(self) -> None:
        if self._current_control:
            self._current_control.cancel()
            try:
                from core.subprocess_utils import terminate_managed_processes

                terminate_managed_processes(timeout_sec=1.5)
            except Exception:
                pass
            self.pause_state_changed.emit(False)

    # Alias tương thích cho các hộp thoại tiến trình (Universal Processing Center)
    pause_current = pause
    resume_current = resume
    cancel_current = cancel
