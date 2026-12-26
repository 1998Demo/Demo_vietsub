from __future__ import annotations

import atexit
import subprocess
import sys
import threading
import time
from typing import Any

_PROC_LOCK = threading.Lock()
_ACTIVE_PROCS: dict[int, tuple[subprocess.Popen[Any], str, float]] = {}


def no_window_kwargs() -> dict[str, Any]:
    """Trả về tham số ẩn hoàn toàn cửa sổ console (CMD/Terminal đen) khi gọi tiến trình con trên Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def register_subprocess(proc: subprocess.Popen[Any], label: str = "subprocess") -> None:
    """Đăng ký tiến trình con do ứng dụng khởi chạy để theo dõi và dọn sạch khi hủy hoặc thoát (§05/§12)."""
    if proc is None or proc.pid is None:
        return
    with _PROC_LOCK:
        _ACTIVE_PROCS[int(proc.pid)] = (proc, str(label), time.monotonic())


def unregister_subprocess(proc: subprocess.Popen[Any] | int | None) -> None:
    if proc is None:
        return
    pid = int(proc) if isinstance(proc, int) else (int(proc.pid) if proc.pid is not None else -1)
    with _PROC_LOCK:
        _ACTIVE_PROCS.pop(pid, None)


def _prune_finished_locked() -> None:
    dead = [pid for pid, (p, _, _) in _ACTIVE_PROCS.items() if p.poll() is not None]
    for pid in dead:
        _ACTIVE_PROCS.pop(pid, None)


def count_active_subprocesses() -> int:
    with _PROC_LOCK:
        _prune_finished_locked()
        return len(_ACTIVE_PROCS)


def list_active_subprocesses() -> list[dict[str, Any]]:
    now = time.monotonic()
    with _PROC_LOCK:
        _prune_finished_locked()
        return [
            {
                "pid": pid,
                "label": lbl,
                "age_sec": round(max(0.0, now - started), 1),
            }
            for pid, (_p, lbl, started) in _ACTIVE_PROCS.items()
        ]


def terminate_managed_processes(label_prefix: str | None = None, timeout_sec: float = 2.0) -> int:
    """Kết thúc an toàn các tiến trình con (FFmpeg/FFprobe/...) do ứng dụng tạo ra để tránh tiến trình zombie."""
    with _PROC_LOCK:
        _prune_finished_locked()
        targets = [
            (pid, proc, lbl)
            for pid, (proc, lbl, _) in list(_ACTIVE_PROCS.items())
            if (not label_prefix) or lbl.startswith(label_prefix)
        ]
    killed = 0
    for pid, proc, _lbl in targets:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout_sec)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                killed += 1
        except Exception:
            pass
        finally:
            unregister_subprocess(pid)
    return killed


def run_managed_subprocess(
    cmd: list[str],
    *,
    label: str = "ffmpeg",
    timeout: float | None = 120.0,
    control: Any | None = None,
    text: bool = True,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> subprocess.CompletedProcess[Any]:
    """Chạy subprocess có đăng ký vòng đời, hỗ trợ hủy tức thì (TaskControl) và tránh nghẽn pipe stdout/stderr."""
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        **no_window_kwargs(),
    }
    if text:
        kwargs["text"] = True
        kwargs["encoding"] = encoding
        kwargs["errors"] = errors

    proc = subprocess.Popen(cmd, **kwargs)
    register_subprocess(proc, label=label)
    start_t = time.monotonic()
    out_chunks: list[Any] = []
    err_chunks: list[Any] = []

    def _drain(stream: Any, sink: list[Any]) -> None:
        if stream is None:
            return
        try:
            sink.append(stream.read())
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    try:
        while proc.poll() is None:
            if control is not None and getattr(control, "is_cancelled", False):
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            if timeout is not None and (time.monotonic() - start_t) > timeout:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(0.05)
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        stdout_val = out_chunks[0] if out_chunks else ("" if text else b"")
        stderr_val = err_chunks[0] if err_chunks else ("" if text else b"")
        return subprocess.CompletedProcess(cmd, proc.returncode if proc.returncode is not None else -1, stdout_val, stderr_val)
    finally:
        unregister_subprocess(proc)


atexit.register(terminate_managed_processes)
