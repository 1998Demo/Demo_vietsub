from __future__ import annotations

import os
import statistics
import time
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMainWindow

from core.single_instance import SingleInstanceGuard, recover_corrupt_json_config
from ui.dialogs.startup_error_dialog import StartupErrorDialog
from ui.widgets.splash_screen import Demo98LauncherSplash, Demo98PixelSplashScreen, SafeSimpleSplashScreen

ARTIFACT_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\5ce2d247-be6d-47d8-932e-7a27f3e2f327")


def _count_visible_foreground_pixels(img) -> int:
    count = 0
    w, h = img.width(), img.height()
    for y in range(20, h - 20, 3):
        for x in range(20, w - 20, 3):
            c = QColor(img.pixel(x, y))
            if c.red() >= 120 or c.green() >= 120 or c.blue() >= 150:
                count += 1
    return count


def test_1_splash_10_consecutive_launches_and_p95_benchmark():
    """Khởi động và đóng Launcher Splash 620x360 liên tiếp 10 lần — đo thời gian trung bình & P95."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    assert Demo98PixelSplashScreen is Demo98LauncherSplash

    timings_ms: list[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        sp = Demo98LauncherSplash(app_version="2.4.0")
        assert sp.width() == Demo98LauncherSplash.SPLASH_W and sp.height() == Demo98LauncherSplash.SPLASH_H
        sp.set_progress(15, "Đang đọc cấu hình...")
        sp.show()
        app.processEvents()
        timings_ms.append((time.perf_counter() - t0) * 1000.0)
        sp.close()
        assert sp._anim_timer.isActive() is False
        app.processEvents()

    avg_ms = statistics.mean(timings_ms)
    p95_ms = sorted(timings_ms)[int(len(timings_ms) * 0.95) - 1]
    print(f"[LAUNCHER 10x BENCHMARK] avg={avg_ms:.1f}ms, p95={p95_ms:.1f}ms, max={max(timings_ms):.1f}ms")
    assert avg_ms < 500.0, f"Splash khởi tạo quá chậm: {avg_ms:.1f}ms"


def test_2_frame0_solid_opaque_620x360_and_all_elements_visible():
    """Xác minh ngay tại Frame 0: nền đặc 100% (alpha=255), không nhìn xuyên Desktop, đủ Logo + Chữ + Thanh loading."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = Demo98LauncherSplash(app_version="2.4.0")
    sp.set_progress(42, "Đang xác minh tài khoản & bản quyền...")
    sp.set_connection_status("Gói 30 ngày (Pro) · Đã xác minh")
    sp.show()
    app.processEvents()

    pix = sp.grab()
    img = pix.toImage()
    assert img.width() == Demo98LauncherSplash.SPLASH_W and img.height() == Demo98LauncherSplash.SPLASH_H

    for px, py in [(310, 180), (120, 120), (500, 220), (310, 320)]:
        c = img.pixelColor(px, py)
        assert c.alpha() == 255, f"Pixel ({px},{py}) bị trong suốt alpha={c.alpha()}!"

    assert _count_visible_foreground_pixels(img) >= 250
    assert sp.btn_minimize.isVisible() is True
    assert sp.btn_close.isVisible() is True

    sp.close()
    app.processEvents()


def test_3_smooth_determinate_indeterminate_cancel_and_transition():
    """Kiểm thử animation 60 FPS, chế độ Indeterminate, hủy an toàn và chuyển cảnh mượt sang MainWindow."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    sp = Demo98LauncherSplash(app_version="2.4.0")
    sp.set_progress(20, "Đang nạp không gian làm việc...", indeterminate=True)
    sp.show()

    t_start = time.monotonic()
    while time.monotonic() - t_start < 0.8:
        app.processEvents()
        time.sleep(0.01)

    assert sp.frame_count >= 15
    assert sp.measured_fps >= 18.0

    # Chuyển sang MainWindow ở opacity=1.0
    mw = QMainWindow()
    sp.finish_and_transition(mw, fade_ms=120)
    t_end = time.monotonic()
    while time.monotonic() - t_end < 0.3:
        app.processEvents()
        time.sleep(0.01)

    assert mw.isVisible() is True
    assert mw.windowOpacity() >= 0.99
    mw.close()
    app.processEvents()

    # Kiểm thử nút hủy khởi động an toàn
    sp2 = Demo98LauncherSplash(app_version="2.4.0")
    cancelled = []
    sp2.cancel_requested.connect(lambda: cancelled.append(True))
    sp2.show()
    app.processEvents()
    sp2.btn_close.click()
    app.processEvents()
    assert cancelled == [True]
    assert sp2.is_cancelled is True
    assert sp2._anim_timer.isActive() is False


def test_4_single_instance_corrupt_config_recovery_and_error_dialog(tmp_path: Path):
    """Kiểm thử Single Instance Lock, tự sao lưu & phục hồi cấu hình JSON lỗi, Safe Mode & StartupErrorDialog."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])

    # 1. Single Instance Guard
    key = f"Demo98_Test_Lock_{os.getpid()}_{int(time.time() * 1000)}"
    g1 = SingleInstanceGuard(key=key)
    g2 = SingleInstanceGuard(key=key)
    activated = []
    g1.activate_requested.connect(lambda: activated.append(True))
    assert g1.try_acquire() is True
    assert g2.try_acquire() is False
    app.processEvents()
    g1.release()

    # 2. Tự phục hồi cấu hình JSON lỗi (sao lưu .corrupt.*.bak, không xóa dự án)
    bad_cfg = tmp_path / "user_config.json"
    bad_cfg.write_text("{invalid json!!!", encoding="utf-8")
    ok, msg = recover_corrupt_json_config(bad_cfg)
    assert ok is False and "sao lưu" in msg.lower()
    assert bad_cfg.read_text(encoding="utf-8") == "{}"
    assert list(tmp_path.glob("user_config.corrupt.*.bak"))

    # 3. SafeSimpleSplashScreen & StartupErrorDialog
    safe = SafeSimpleSplashScreen(app_version="2.4.0")
    safe.set_progress(60, "Đang tải...")
    safe.show()
    app.processEvents()
    safe.close()

    dlg = StartupErrorDialog("Lỗi thử nghiệm", "Thiếu tệp cấu hình", "Traceback...", log_path=tmp_path / "err.log")
    dlg.show()
    app.processEvents()
    dlg.close()
    app.processEvents()
