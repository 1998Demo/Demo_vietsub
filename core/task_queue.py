from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class TaskCancelledError(Exception):
    """Ngoại lệ khi người dùng hủy tác vụ đang chạy nền."""


class TaskControl:
    """Bộ điều khiển an toàn đa luồng cho Tạm dừng / Chạy tiếp / Hủy."""

    def __init__(self) -> None:
        self._pause_event = threading.Event()
        self._pause_event.set()  # Không tạm dừng mặc định
        self._cancel_event = threading.Event()

    def pause(self) -> None:
        self._pause_event.clear()

    def resume(self) -> None:
        self._pause_event.set()

    def cancel(self) -> None:
        self._cancel_event.set()
        self._pause_event.set()  # Đánh thức luồng nếu đang tạm dừng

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
    """Hàng đợi chạy tác vụ nền không làm đơ giao diện PySide6."""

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
        signals = TaskSignals()
        self._current_control = control
        self._busy = True

        signals.started.connect(self.task_started.emit)
        signals.progress.connect(self.task_progress.emit)

        def _handle_finished(res: Any) -> None:
            self._busy = False
            self._current_control = None
            self.pause_state_changed.emit(False)
            self.task_finished.emit(res)
            if on_finished:
                on_finished(res)

        def _handle_failed(err: str) -> None:
            self._busy = False
            self._current_control = None
            self.pause_state_changed.emit(False)
            self.task_failed.emit(err)
            if on_failed:
                on_failed(err)

        def _handle_cancelled(task_name: str) -> None:
            self._busy = False
            self._current_control = None
            self.pause_state_changed.emit(False)
            self.task_cancelled.emit(task_name)
            if on_cancelled:
                on_cancelled(task_name)

        signals.finished.connect(_handle_finished)
        signals.failed.connect(_handle_failed)
        signals.cancelled.connect(_handle_cancelled)

        worker = _Worker(name, fn, control, signals)
        self._pool.start(worker)
        return control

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
            self.pause_state_changed.emit(False)
