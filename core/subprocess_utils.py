from __future__ import annotations

import subprocess
import sys
from typing import Any


def no_window_kwargs() -> dict[str, Any]:
    """Trả về tham số ẩn hoàn toàn cửa sổ console (CMD/Terminal đen) khi gọi tiến trình con trên Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
