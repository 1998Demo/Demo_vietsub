from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMainWindow

from ui.widgets.splash_screen import Demo98PixelSplashScreen, SafeSimpleSplashScreen

ARTIFACT_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\5ce2d247-be6d-47d8-932e-7a27f3e2f327")


def _count_visible_foreground_pixels(img) -> int:
    """Đếm số điểm ảnh sáng (Logo, chữ DEMO98, lá bài Át Cơ, thanh tiến trình) để chứng minh không bị trống."""
    count = 0
    w, h = img.width(), img.height()
    for y in range(20, h - 20, 3):
        for x in range(20, w - 20, 3):
            c = QColor(img.pixel(x, y))
            if c.red() >= 140 or c.green() >= 140 or c.blue() >= 140:
                count += 1
    return count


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


def test_2_frame0_solid_opaque_background_and_all_layers_visible():
    """Kiểm tra ngay tại Frame 0: nền đặc 100% (alpha=255), không nhìn xuyên Desktop, đủ Logo + Át Cơ + Chữ + Thanh tải."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = Demo98PixelSplashScreen(app_version="2.4.0")
    sp.set_progress(15, "Đang khởi động hệ thống...")
    sp.show()
    app.processEvents()

    pix = sp.grab()
    img = pix.toImage()
    assert img.width() == 800 and img.height() == 450

    # Các điểm trong thân Splash PHẢI đặc hoàn toàn (alpha == 255)
    for px, py in [(400, 225), (200, 200), (600, 250), (400, 410), (100, 100)]:
        c = img.pixelColor(px, py)
        assert c.alpha() == 255, f"Pixel ({px},{py}) bị trong suốt alpha={c.alpha()}!"

    # Phải có đủ các lớp sáng (Logo D98, chữ DEMO98, lá bài Át Cơ, thanh tải) ngay tại Frame 0
    fg_pixels = _count_visible_foreground_pixels(img)
    assert fg_pixels >= 800, f"Frame 0 bị thiếu nội dung/logo/lá bài! fg_pixels={fg_pixels}"

    if ARTIFACT_DIR.exists():
        pix.save(str(ARTIFACT_DIR / "d98_splash_fix_frame0.png"))

    sp.close()
    app.processEvents()


def test_3_splash_animates_smoothly_captures_50_100_and_transitions():
    """Giữ tiến trình tại 15% trong 1.0 giây (không đứng hình), chụp ảnh 50% & 100%, chuyển cảnh sang Main Window."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = Demo98PixelSplashScreen(app_version="2.4.0")
    sp.set_progress(15, "Đang kiểm tra thành phần...")
    sp.show()

    t_start = time.monotonic()
    while time.monotonic() - t_start < 1.0:
        app.processEvents()
        time.sleep(0.01)

    assert sp.frame_count >= 20, f"Splash bị đứng frame tại 15%! frame_count={sp.frame_count}"
    assert sp.measured_fps >= 18.0

    # Chụp ảnh thực tế tại 50%
    sp.set_progress(50, "Đang chuẩn bị bộ xử lý âm thanh...")
    sp._display_progress = 50.0
    app.processEvents()
    if ARTIFACT_DIR.exists():
        sp.grab().save(str(ARTIFACT_DIR / "d98_splash_fix_50.png"))

    # Chụp ảnh thực tế tại 100%
    sp.set_progress(100, "Sẵn sàng!")
    sp._display_progress = 100.0
    app.processEvents()
    if ARTIFACT_DIR.exists():
        sp.grab().save(str(ARTIFACT_DIR / "d98_splash_fix_100.png"))

    # Chuyển cảnh mượt sang Main Window — Main Window phải hiển thị ngay ở opacity=1.0
    mw = QMainWindow()
    sp.finish_and_transition(mw, fade_ms=120)
    t_end = time.monotonic()
    while time.monotonic() - t_end < 0.35:
        app.processEvents()
        time.sleep(0.01)

    assert mw.isVisible() is True
    assert mw.windowOpacity() >= 0.99
    try:
        assert sp._anim_timer.isActive() is False
    except RuntimeError:
        pass
    mw.close()
    app.processEvents()


def test_4_safe_simple_splash_screen_fallback():
    """Kiểm thử chế độ Safe Startup (--safe-mode) bằng SafeSimpleSplashScreen."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = SafeSimpleSplashScreen(app_version="2.4.0")
    sp.set_progress(45, "Đang tải chế độ an toàn...")
    sp.show()
    app.processEvents()

    img = sp.grab().toImage()
    assert img.pixelColor(260, 120).alpha() == 255

    mw = QMainWindow()
    sp.finish_and_transition(mw)
    app.processEvents()
    assert mw.isVisible() is True
    mw.close()
    app.processEvents()
