from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.main_window import HVSubMainWindow


def test_main_window_smoke_and_navigation(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    # Dùng thư mục root dự án để đọc config/providers.json nhưng tách DB/cache tạm
    project_root = Path(__file__).resolve().parent.parent
    win = HVSubMainWindow(root_dir=project_root)

    # Chuyển qua đủ 7 mục thanh bên: Dự án, Dịch, Lồng tiếng, Review Phim AI, Kết nối, Kho Model, Cài đặt
    for i in range(7):
        win.switch_page(i)
        assert win.stack.currentIndex() == i

    # Kiểm tra đổi theme Sáng / Tối không lỗi
    win.apply_theme("light")
    win.apply_theme("dark")

    # Kiểm tra nhập SRT thật vào UI và bấm Dịch toàn bộ qua BackgroundTaskManager (không văng app)
    sample_srt = tmp_path / "smoke.srt"
    sample_srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello HVSub\n", encoding="utf-8")
    win.import_subtitle_file(sample_srt)
    assert win.current_project is not None
    assert len(win.current_segments) == 1

    import time

    win.start_translate_all("mock_translate", "mock-vi-fast")
    deadline = time.time() + 5.0
    while win.task_manager.is_busy and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert not win.task_manager.is_busy
    assert "[VI-GĐ1]" in win.current_segments[0].translated_text

    # Dọn dự án test khỏi DB chính
    if win.current_project and win.current_project.id is not None:
        win.delete_project(win.current_project.id)

    win.close()
    app.processEvents()
