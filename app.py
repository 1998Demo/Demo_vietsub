from __future__ import annotations

import datetime
import os
import sys
import traceback
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
STARTUP_LOG = ROOT_DIR / "logs" / "startup_error.log"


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


if __name__ == "__main__":
    _install_crash_hook()
    cli_args = set(sys.argv[1:])
    safe_mode = "--safe-mode" in cli_args
    disable_splash = "--disable-splash" in cli_args
    software_rendering = "--software-rendering" in cli_args

    if software_rendering:
        os.environ["QT_OPENGL"] = "software"
        os.environ["QT_QUICK_BACKEND"] = "software"

    try:
        from ui.main_window import run_app

        sys.exit(
            run_app(
                safe_mode=safe_mode,
                disable_splash=disable_splash,
                software_rendering=software_rendering,
            )
        )
    except Exception:
        err_text = traceback.format_exc()
        _write_error_log(err_text)
        if sys.stderr is not None:
            sys.stderr.write("LỖI KHỞI ĐỘNG DEMO98 VIETSUB:\n" + err_text + "\n")
        if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"Demo98 VietSub gặp lỗi khi khởi động.\n\nChi tiết đã được lưu tại:\n{STARTUP_LOG}\n\n{err_text.splitlines()[-1]}",
                    "Lỗi khởi động — Demo98 VietSub",
                    0x10,
                )
            except Exception:
                pass
        sys.exit(1)
