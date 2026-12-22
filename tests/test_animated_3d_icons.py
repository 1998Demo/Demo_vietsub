from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.icons import make_3d_icon
from ui.widgets.animated_button import Animated3DButton


def test_3d_icon_renders_visible_pixels() -> None:
    app = QApplication.instance() or QApplication([])
    icon = make_3d_icon("review", "#f43f5e", "#a855f7", size=24)
    pm = icon.pixmap(48, 48)
    img = pm.toImage()
    non_zero = sum(1 for y in range(img.height()) for x in range(img.width()) if img.pixelColor(x, y).alpha() > 0)
    assert non_zero > 100
    app.processEvents()


def test_animated_3d_button_animations() -> None:
    app = QApplication.instance() or QApplication([])
    btn = Animated3DButton("Bắt đầu", icon_name="review", base_icon_size=20)
    assert not btn.icon().isNull()
    btn._animate_to(24, 18.0)
    app.processEvents()
    btn.set_3d_icon("tts", ("#34d399", "#06b6d4"))
    assert not btn.icon().isNull()
    app.processEvents()
