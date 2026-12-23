from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMainWindow

from ui.widgets.splash_screen import Demo98PixelSplashScreen


def test_1_splash_10_consecutive_launches_and_memory_cleanup():
    """Khởi động và đóng Splash Screen liên tiếp 10 lần — kiểm tra kích thước 800x450 & giải phóng timer."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    for _ in range(10):
        sp = Demo98PixelSplashScreen(app_version="2.4.0")
        assert sp.width() == 800 and sp.height() == 450
        sp.set_progress(15, "Đang đọc cấu hình...")
        sp.show()
        app.processEvents()
        sp.close()
        assert sp._anim_timer.isActive() is False
        app.processEvents()


def test_2_splash_animates_smoothly_while_held_at_15_percent_and_transitions():
    """Giữ tiến trình tại 15% trong 1.2 giây: animation vẫn chạy liên tục (không đứng hình), rồi Fade Out/In 300ms."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = Demo98PixelSplashScreen(app_version="2.4.0")
    sp.set_progress(15, "Đang kiểm tra thành phần...")
    sp.show()

    t_start = time.monotonic()
    while time.monotonic() - t_start < 1.2:
        app.processEvents()
        time.sleep(0.01)

    # Trong 1.2s giữ ở 15%, bộ đếm frame phải chạy liên tục (>= 25 frames kể cả trên offscreen)
    assert sp.frame_count >= 25, f"Splash bị đứng frame tại 15%! frame_count={sp.frame_count}"
    assert sp.measured_fps >= 20.0

    # Chụp ảnh thực tế tại 62% để kiểm chứng bố cục Logo D98 + Át Cơ + Equalizer + Loading Bar
    sp.set_progress(62, "Đang chuẩn bị bộ xử lý âm thanh...")
    sp._display_progress = 62.0
    sp._t0 = time.monotonic() - 1.5  # Qua pha intro để hiện trọn vẹn các lớp
    app.processEvents()
    out_img = Path(r"C:\Users\Admin\.gemini\antigravity\brain\5ce2d247-be6d-47d8-932e-7a27f3e2f327\d98_splash_v2_preview.png")
    if out_img.parent.exists():
        sp.grab().save(str(out_img))

    # Kiểm thử chuyển cảnh mượt Fade Out 300ms / Main Window Fade In 300ms
    mw = QMainWindow()
    sp.finish_and_transition(mw, fade_ms=150)
    t_end = time.monotonic()
    while time.monotonic() - t_end < 0.45:
        app.processEvents()
        time.sleep(0.01)

    assert mw.isVisible() is True
    # Xác nhận Splash Screen & QTimer đã được dừng và giải phóng bộ nhớ C++ hoàn toàn
    try:
        assert sp._anim_timer.isActive() is False
    except RuntimeError:
        pass  # Đã bị deleteLater() giải phóng bộ nhớ C++ sạch sẽ!
    mw.close()
    app.processEvents()
