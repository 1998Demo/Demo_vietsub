from __future__ import annotations

import datetime
import json
import os
import sys
import time
import traceback
from pathlib import Path

PROCESS_START_MONO = time.perf_counter()

# Giới hạn số luồng OpenMP/MKL/CTranslate2/ONNX + chế độ ngủ thụ động (PASSIVE)
# để AI chạy nền KHÔNG làm nghẽn CPU / treo vòng lặp giao diện Windows (Not Responding)
_AI_THREADS = str(max(2, min(4, (os.cpu_count() or 4) // 2)))
for _k, _v in (
    ("OMP_NUM_THREADS", _AI_THREADS),
    ("MKL_NUM_THREADS", _AI_THREADS),
    ("OPENBLAS_NUM_THREADS", _AI_THREADS),
    ("NUMEXPR_NUM_THREADS", _AI_THREADS),
    ("CT2_INTER_THREADS", "1"),
    ("CT2_INTRA_THREADS", _AI_THREADS),
    ("OMP_WAIT_POLICY", "PASSIVE"),
    ("KMP_BLOCKTIME", "0"),
    ("KMP_DUPLICATE_LIB_OK", "TRUE"),
):
    os.environ.setdefault(_k, _v)

ROOT_DIR = Path(__file__).resolve().parent
STARTUP_LOG = ROOT_DIR / "logs" / "startup_error.log"


def _attach_external_ai_runtime() -> None:
    """Attach optional external Python 3.11 AI runtime (torch, funasr, vieneu, rapidocr, cv2, librosa)
    at the tail of sys.path so bundled core packages always take priority."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "runtime" / "ai-runtime-py311-win64" / "site-packages")
        candidates.append(exe_dir / "_internal" / "runtime" / "ai-runtime-py311-win64" / "site-packages")
    candidates.append(ROOT_DIR / "runtime" / "ai-runtime-py311-win64" / "site-packages")
    for sp in candidates:
        if not sp.is_dir():
            continue
        sp_str = str(sp)
        if sp_str not in sys.path:
            sys.path.append(sp_str)
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            for dll_rel in ("torch/lib", "cv2", "onnxruntime/capi"):
                dll_dir = sp / dll_rel
                if dll_dir.is_dir():
                    try:
                        os.add_dll_directory(str(dll_dir))
                    except Exception:
                        pass
        break


_attach_external_ai_runtime()


def _write_error_log(text: str) -> None:
    try:
        from core.ui_watchdog import redact_sensitive_text

        safe_text = redact_sensitive_text(text)
    except Exception:
        safe_text = text
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{stamp}]\n{safe_text}\n{'-' * 60}\n"
    try:
        STARTUP_LOG.parent.mkdir(parents=True, exist_ok=True)
        with STARTUP_LOG.open("a", encoding="utf-8") as fh:
            fh.write(entry)
    except Exception:
        pass
    try:
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
        crash_log = Path(local_app) / "Demo98VietSub" / "crash.log"
        crash_log.parent.mkdir(parents=True, exist_ok=True)
        crash_log.write_text(entry, encoding="utf-8")
    except Exception:
        pass


def _install_crash_hook() -> None:
    def _hook(exc_type, exc_value, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _write_error_log(text)
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def _read_app_version_fast() -> str:
    try:
        vf = ROOT_DIR / "config" / "version.json"
        if vf.is_file():
            return str(json.loads(vf.read_text(encoding="utf-8")).get("version", "2.4.0"))
    except Exception:
        pass
    return "2.4.0"


def _check_internet_quick(timeout: float = 2.5) -> tuple[bool, str]:
    """Kiểm tra nhanh kết nối mạng trên luồng nền khi người dùng bấm [Kiểm tra kết nối]."""
    import socket

    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True, "Kết nối Internet hoạt động bình thường. Hãy nhấn Thử lại."
        except OSError:
            continue
    return False, "Không phát hiện kết nối Internet. Vui lòng kiểm tra Wi-Fi hoặc dây mạng."


def launch_application(argv: list[str] | None = None) -> int:
    """
    Trình khởi động 11 chặng Non-Blocking của DM Tool – Demo98 VietSub:
    - Hiển thị Splash Screen 720×440 tức thì (< 0.6s) TRƯỚC khi import các module nặng.
    - StartupProfiler ghi logs/startup_profile.log & logs/startup_diagnostics.json (đã lọc dữ liệu nhạy cảm).
    - Single Instance Lock (mở lần 2 sẽ kích hoạt cửa sổ đang chạy).
    - Chạy Giai đoạn 02–07 ở luồng nền (Hardware + FFmpeg + Model Scan song song an toàn; xác minh 38% có timeout).
    - Chạy Giai đoạn 08–11 trên UI Thread với Lazy-Loaded MainWindow + bơm event mượt 60 FPS + Fade 220ms.
    """
    args = set((argv if argv is not None else sys.argv)[1:])
    safe_mode = "--safe-mode" in args
    disable_splash = "--disable-splash" in args
    software_rendering = "--software-rendering" in args
    low_power = "--low-power" in args

    if software_rendering:
        os.environ["QT_OPENGL"] = "software"
        os.environ["QT_QUICK_BACKEND"] = "software"

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Demo98.VietSub.Studio")
        except Exception:
            pass

    from PySide6.QtCore import Qt, QThread, QTimer
    from PySide6.QtWidgets import QApplication

    if software_rendering:
        try:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseSoftwareOpenGL, True)
        except Exception:
            pass

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Demo98 VietSub")
    app.setOrganizationName("Demo98")
    try:
        from core.branding import get_app_icon

        app.setWindowIcon(get_app_icon())
    except Exception:
        pass

    # 1. Single Instance Check (trừ khi chạy test offscreen)
    from core.single_instance import SingleInstanceGuard

    guard: SingleInstanceGuard | None = None
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        guard = SingleInstanceGuard()
        if not guard.try_acquire():
            return 0

    # Chế độ offscreen hoặc --disable-splash -> mở trực tiếp MainWindow
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or disable_splash:
        from ui.main_window import HVSubMainWindow

        win = HVSubMainWindow()
        win.show()
        rc = app.exec()
        if guard is not None:
            guard.release()
        return rc

    # 2. Khởi tạo StartupProfiler & hiển thị Splash Screen 720×440 tức thì (Giai đoạn 01: 0–5%)
    from core.startup_pipeline import STARTUP_STAGE_SPECS, StartupPipelineWorker
    from core.startup_profiler import StartupProfiler
    from ui.widgets.splash_screen import Demo98LauncherSplash, SafeSimpleSplashScreen

    profiler = StartupProfiler(ROOT_DIR, process_start_mono=PROCESS_START_MONO)
    profiler.register_stages([(s[0], s[1], s[2], s[3], s[4], s[5]) for s in STARTUP_STAGE_SPECS])
    profiler.mark_milestone("qapp_ready_ms")
    profiler.start_stage("ui_init", "Đang khởi tạo DM Tool...")

    app_ver = _read_app_version_fast()
    if safe_mode:
        splash = SafeSimpleSplashScreen(app_version=app_ver)
    else:
        try:
            splash = Demo98LauncherSplash(
                app_version=app_ver,
                low_power_mode=low_power,
                stage_specs=STARTUP_STAGE_SPECS,
                report_provider=profiler.format_redacted_text_report,
            )
        except Exception:
            splash = SafeSimpleSplashScreen(app_version=app_ver)

    splash.set_progress(4, "Đang khởi tạo DM Tool...", stage_id="ui_init")
    splash.show()
    app.processEvents()
    dur_ui = profiler.finish_stage("ui_init", status="done", detail="Splash 720×440 sẵn sàng")
    profiler.mark_milestone("splash_first_frame_ms")
    splash.update_stage("ui_init", "done", dur_ui, "Splash sẵn sàng")
    splash.set_progress(5, "Đang tải cấu hình hệ thống...", stage_id="config_load")

    state: dict[str, object] = {"active_thread": None, "active_worker": None}

    def _cleanup_worker() -> None:
        w = state.get("active_worker")
        t = state.get("active_thread")
        if w is not None:
            try:
                w.cancel()  # type: ignore[attr-defined]
            except Exception:
                pass
        if t is not None:
            try:
                if t.isRunning():  # type: ignore[attr-defined]
                    t.quit()  # type: ignore[attr-defined]
                    t.wait(1000)  # type: ignore[attr-defined]
            except RuntimeError:
                pass

    def _on_cancel() -> None:
        _cleanup_worker()
        try:
            from core.subprocess_utils import terminate_managed_processes

            terminate_managed_processes(timeout_sec=1.0)
        except Exception:
            pass
        if guard is not None:
            guard.release()
        app.quit()

    def _on_check_connection() -> None:
        import threading

        splash.set_connection_status("Đang kiểm tra mạng...", state="running")

        def _probe() -> None:
            ok, msg = _check_internet_quick(timeout=2.5)
            QTimer.singleShot(
                0,
                lambda: splash.show_auth_error(
                    "Kết quả kiểm tra kết nối",
                    msg,
                ),
            )

        threading.Thread(target=_probe, daemon=True, name="dm-net-check").start()

    def _start_pipeline_worker() -> None:
        _cleanup_worker()
        worker_thread = QThread()
        worker = StartupPipelineWorker(ROOT_DIR, profiler)
        worker.moveToThread(worker_thread)
        state["active_thread"] = worker_thread
        state["active_worker"] = worker
        state["bg_ok"] = False
        state["bg_ctx"] = {}
        state["err_title"] = ""
        state["err_trace"] = ""
        state["auth_halted"] = False

        worker_thread.started.connect(worker.run)
        worker.progress_changed.connect(
            lambda pct, msg, ind, sid: splash.set_progress(pct, msg, indeterminate=ind, stage_id=sid)
        )
        worker.stage_updated.connect(splash.update_stage)
        worker.hardware_ready.connect(splash.set_hardware_info)
        worker.system_status_changed.connect(lambda txt: splash.set_connection_status(txt, state="running"))

        def _on_auth_error(title: str, msg: str, _code: str) -> None:
            state["auth_halted"] = True
            splash.show_auth_error(title, msg)
            profiler.save_reports()
            if worker_thread.isRunning():
                worker_thread.quit()

        def _on_bg_done(ok: bool, ctx: object, err_title: str, err_trace: str) -> None:
            state["bg_ok"] = ok
            state["bg_ctx"] = ctx if isinstance(ctx, dict) else {}
            state["err_title"] = err_title
            state["err_trace"] = err_trace
            if worker_thread.isRunning():
                worker_thread.quit()

        def _on_thread_finished() -> None:
            worker.deleteLater()
            worker_thread.deleteLater()
            if worker.is_cancelled or getattr(splash, "is_cancelled", False):
                return
            if state.get("auth_halted"):
                # Giữ nguyên Splash với 3 nút [Thử lại] / [Kiểm tra kết nối] / [Thoát] (§IV)
                return
            if not state.get("bg_ok"):
                _write_error_log(str(state.get("err_trace") or ""))
                profiler.save_reports()
                splash.close()
                from ui.dialogs.startup_error_dialog import StartupErrorDialog

                dlg = StartupErrorDialog(
                    title="Không thể khởi động Demo98 VietSub",
                    cause=str(state.get("err_title") or "Đã xảy ra lỗi không xác định."),
                    details=str(state.get("err_trace") or ""),
                    log_path=STARTUP_LOG,
                )
                res = dlg.exec()
                if guard is not None:
                    guard.release()
                if res == StartupErrorDialog.RESULT_RETRY:
                    os.execv(sys.executable, [sys.executable] + sys.argv)
                app.quit()
                return

            # ===== GIAI ĐOẠN 08–11: DỰNG MAIN WINDOW (LAZY VIEWS) TRÊN MAIN THREAD =====
            try:
                ctx = state.get("bg_ctx") or {}
                cls = ctx.get("main_window_cls")  # type: ignore[union-attr]
                if cls is None:
                    from ui.main_window import HVSubMainWindow as cls

                def _on_mw_progress(stage_id: str, phase: str, pct: int, msg: str) -> None:
                    if phase == "start":
                        profiler.start_stage(stage_id, msg)
                        splash.update_stage(stage_id, "running", 0.0, msg)
                    elif phase == "done":
                        dur = profiler.finish_stage(stage_id, status="done", detail=msg)
                        splash.update_stage(stage_id, "done", dur, msg)
                    splash.set_progress(pct, msg, indeterminate=False, stage_id=stage_id)

                profiler.mark_milestone("main_window_construct_start_ms")
                win = cls(on_startup_progress=_on_mw_progress)  # type: ignore[misc]
                profiler.mark_milestone("main_window_ready_ms")
                state["main_window"] = win

                if guard is not None:
                    def _bring_to_front() -> None:
                        win.setWindowState(win.windowState() & ~Qt.WindowState.WindowMinimized)
                        win.show()
                        win.raise_()
                        win.activateWindow()

                    guard.activate_requested.connect(_bring_to_front)

                profiler.set_splash_metrics(
                    getattr(splash, "measured_fps", 0.0),
                    getattr(splash, "p95_frame_time_ms", 0.0),
                )
                splash.finish_and_transition(win, fade_ms=220)
                profiler.mark_milestone("main_window_visible_ms")
                profiler.save_reports()

                # Nhóm D (§XI): Khởi chạy tác vụ không thiết yếu sau khi giao diện chính đã mở hoàn toàn
                def _post_launch_tasks() -> None:
                    try:
                        from connectors.gemini_web.server import start_background_server

                        start_background_server(wait_ready_sec=0.0)
                    except Exception:
                        pass

                QTimer.singleShot(800, _post_launch_tasks)
            except Exception as exc:
                err_tb = traceback.format_exc()
                _write_error_log(err_tb)
                profiler.save_reports()
                splash.close()
                from ui.dialogs.startup_error_dialog import StartupErrorDialog

                StartupErrorDialog(
                    title="Lỗi dựng giao diện chính",
                    cause=str(exc),
                    details=err_tb,
                    log_path=STARTUP_LOG,
                ).exec()
                if guard is not None:
                    guard.release()
                app.quit()

        worker.auth_error.connect(_on_auth_error)
        worker.background_finished.connect(_on_bg_done)
        worker_thread.finished.connect(_on_thread_finished)
        QTimer.singleShot(20, worker_thread.start)

    splash.cancel_requested.connect(_on_cancel)
    splash.retry_requested.connect(_start_pipeline_worker)
    splash.check_connection_requested.connect(_on_check_connection)

    _start_pipeline_worker()

    rc = app.exec()
    _cleanup_worker()
    if guard is not None:
        guard.release()
    return rc


if __name__ == "__main__":
    _install_crash_hook()
    try:
        sys.exit(launch_application(sys.argv))
    except Exception:
        err_text = traceback.format_exc()
        _write_error_log(err_text)
        if sys.stderr is not None:
            sys.stderr.write("LỖI KHỞI ĐỘNG DEMO98 VIETSUB:\n" + err_text + "\n")
        sys.exit(1)
