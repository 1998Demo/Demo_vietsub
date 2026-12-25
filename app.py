from __future__ import annotations

import datetime
import json
import os
import sys
import time
import traceback
from pathlib import Path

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
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{stamp}]\n{text}\n{'-' * 60}\n"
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


def launch_application(argv: list[str] | None = None) -> int:
    """
    Trình khởi động nhanh 7 chặng của Demo98 VietSub:
    - Hiển thị Splash 620x360 tức thì (< 0.5s) TRƯỚC khi import các module nặng.
    - Single Instance Lock (mở lần 2 sẽ kích hoạt cửa sổ đang chạy).
    - Tự phục hồi cấu hình JSON lỗi (sao lưu bản lỗi, không xóa dự án).
    - Kiểm tra phiên đăng nhập & bản quyền ở luồng nền, không chặn UI Thread.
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

    from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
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
    from core.single_instance import SingleInstanceGuard, recover_corrupt_json_config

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

    # 2. Giai đoạn 1: Hiển thị Splash Screen 620x360 tức thì!
    from ui.widgets.splash_screen import Demo98LauncherSplash, SafeSimpleSplashScreen

    app_ver = _read_app_version_fast()
    if safe_mode:
        splash = SafeSimpleSplashScreen(app_version=app_ver)
    else:
        try:
            splash = Demo98LauncherSplash(app_version=app_ver, low_power_mode=low_power)
        except Exception:
            splash = SafeSimpleSplashScreen(app_version=app_ver)

    splash.set_progress(8, "Đang khởi tạo ứng dụng...")
    splash.show()

    # 3. Worker khởi động nền (Giai đoạn 2 -> 5: Cấu hình, Bản quyền, DB, Lazy Import)
    class _StartupWorker(QObject):
        progress = Signal(int, str, bool)  # pct, status, indeterminate
        conn_badge = Signal(str)
        finished = Signal(bool, str, str)  # ok, error_title, error_trace

        def __init__(self) -> None:
            super().__init__()
            self.cancelled = False
            self.main_window_cls = None
            self.license_badge = "Chế độ cục bộ"

        def run(self) -> None:
            try:
                if self.cancelled:
                    return
                # Giai đoạn 2: Đọc & kiểm tra toàn vẹn cấu hình (tự khôi phục nếu JSON lỗi)
                self.progress.emit(20, "Đang đọc cấu hình & giao diện...", False)
                recover_corrupt_json_config(ROOT_DIR / "config" / "user_config.json")
                from core.config_manager import ConfigManager

                _cfg = ConfigManager(ROOT_DIR)

                if self.cancelled:
                    return
                # Giai đoạn 3: Xác minh phiên đăng nhập & bản quyền (offline-safe, không treo mạng)
                self.progress.emit(38, "Đang xác minh tài khoản & bản quyền...", False)
                try:
                    from core.license_manager import LicenseManager

                    lm = LicenseManager(ROOT_DIR / "data" / "licensing.db")
                    snap = lm.get_current_status()
                    if snap.signed_in and snap.verified:
                        self.license_badge = f"{snap.plan_name} · Đã xác minh"
                    elif snap.signed_in and snap.is_expired:
                        self.license_badge = "Bản quyền hết hạn"
                    else:
                        self.license_badge = "Chế độ cục bộ · Sẵn sàng"
                except Exception:
                    self.license_badge = "Chế độ ngoại tuyến"
                self.conn_badge.emit(self.license_badge)

                if self.cancelled:
                    return
                # Giai đoạn 4: Kiểm tra cơ sở dữ liệu & bố cục người dùng
                self.progress.emit(56, "Đang chuẩn bị cơ sở dữ liệu & bố cục...", False)
                from core.database import Database
                from core.workspace_layout import WorkspaceLayoutManager

                _ = Database(ROOT_DIR / "data" / "hvsub.db")
                _ = WorkspaceLayoutManager(_cfg).load()

                if self.cancelled:
                    return
                # Giai đoạn 5: Lazy import giao diện chính (dùng Indeterminate shimmer mượt mà)
                self.progress.emit(72, "Đang nạp không gian làm việc Demo98 VietSub...", True)
                from ui.main_window import HVSubMainWindow

                self.main_window_cls = HVSubMainWindow
                self.progress.emit(88, "Đang hoàn thiện cửa sổ chính...", False)
                self.finished.emit(True, "", "")
            except Exception as exc:
                self.finished.emit(False, str(exc), traceback.format_exc())

    state: dict[str, object] = {}
    worker_thread = QThread()
    worker = _StartupWorker()
    worker.moveToThread(worker_thread)
    worker_thread.started.connect(worker.run)
    worker.progress.connect(lambda pct, msg, ind: splash.set_progress(pct, msg, indeterminate=ind))
    worker.conn_badge.connect(splash.set_connection_status)

    def _on_cancel() -> None:
        worker.cancelled = True
        try:
            if worker_thread is not None and worker_thread.isRunning():
                worker_thread.quit()
                worker_thread.wait(800)
        except RuntimeError:
            pass
        if guard is not None:
            guard.release()
        app.quit()

    splash.cancel_requested.connect(_on_cancel)

    def _on_worker_done(ok: bool, err_title: str, err_trace: str) -> None:
        state["ok"] = ok
        state["err_title"] = err_title
        state["err_trace"] = err_trace
        if worker_thread.isRunning():
            worker_thread.quit()

    def _on_thread_finished() -> None:
        worker.deleteLater()
        worker_thread.deleteLater()
        if worker.cancelled or getattr(splash, "is_cancelled", False):
            return

        if not state.get("ok"):
            _write_error_log(str(state.get("err_trace") or ""))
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

        # Giai đoạn 6: Tạo cửa sổ chính trên Main Thread, đạt 100% & chuyển tiếp mượt
        try:
            cls = worker.main_window_cls
            win = cls()  # type: ignore[misc]
            state["main_window"] = win

            if guard is not None:
                def _bring_to_front() -> None:
                    win.setWindowState(win.windowState() & ~Qt.WindowState.WindowMinimized)
                    win.show()
                    win.raise_()
                    win.activateWindow()

                guard.activate_requested.connect(_bring_to_front)

            splash.finish_and_transition(win, fade_ms=180)

            # Giai đoạn 7: Khởi chạy tác vụ nền không thiết yếu sau khi giao diện chính đã mở
            def _post_launch_tasks() -> None:
                try:
                    from connectors.gemini_web.server import start_background_server

                    start_background_server(wait_ready_sec=0.0)
                except Exception:
                    pass

            QTimer.singleShot(600, _post_launch_tasks)
        except Exception as exc:
            err_tb = traceback.format_exc()
            _write_error_log(err_tb)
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

    worker.finished.connect(_on_worker_done)
    worker_thread.finished.connect(_on_thread_finished)
    state["thread"] = worker_thread
    state["worker"] = worker

    # Khởi chạy luồng nền sau 30ms để Splash vẽ ngay Frame 0 mượt mà
    QTimer.singleShot(30, worker_thread.start)

    rc = app.exec()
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
