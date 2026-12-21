from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from ui.main_window import run_app


def _install_crash_hook() -> None:
    def _hook(exc_type, exc_value, exc_tb) -> None:
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
        log_path = Path(local_app) / "HVSub" / "crash.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            log_path.write_text(text, encoding="utf-8")
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


if __name__ == "__main__":
    _install_crash_hook()
    sys.exit(run_app())
