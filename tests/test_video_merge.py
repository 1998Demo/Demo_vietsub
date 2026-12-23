from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from core.config_manager import ConfigManager
from core.subprocess_utils import no_window_kwargs
from core.video_merger import merge_videos_ffmpeg, probe_video_clip


def _make_sample_mp4(path: Path, color: str, duration_sec: float = 1.2) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s=320x180:r=24:d={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
    assert proc.returncode == 0, f"Không tạo được video mẫu: {proc.stderr.decode(errors='ignore')[-200:]}"


def test_real_ffmpeg_video_merge_progress_and_output_duration(tmp_path: Path):
    c1 = tmp_path / "tap_01.mp4"
    c2 = tmp_path / "tap_02.mp4"
    out = tmp_path / "merged_out.mp4"
    _make_sample_mp4(c1, "0x181822", 1.2)
    _make_sample_mp4(c2, "0x450019", 1.5)

    item1 = probe_video_clip(c1)
    item2 = probe_video_clip(c2)
    assert item1.duration_sec >= 1.0
    assert item2.duration_sec >= 1.3

    seen_pcts: list[float] = []
    res = merge_videos_ffmpeg(
        clips=[item1, item2],
        output_path=out,
        mode="auto",
        on_progress=lambda info: seen_pcts.append(info.percent),
    )

    assert out.exists() and res.output_size_bytes > 1000
    assert res.clip_count == 2
    assert 2.3 <= res.total_duration_sec <= 3.1
    assert seen_pcts and seen_pcts[-1] == 100.0


def test_video_merge_view_animations_lifecycle_and_settings(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication
    from ui.views.video_merge_view import VideoMergeView

    qss_errs: list[str] = []

    def _handler(mode: QtMsgType, _ctx, msg: str) -> None:
        if "Could not parse stylesheet" in msg:
            qss_errs.append(msg)

    qInstallMessageHandler(_handler)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")

    c1 = tmp_path / "S01E01.mp4"
    c2 = tmp_path / "S01E02.mp4"
    c3 = tmp_path / "S01E03.mp4"
    _make_sample_mp4(c1, "0x1A1A26", 1.0)
    _make_sample_mp4(c2, "0x2E0B16", 1.2)
    _make_sample_mp4(c3, "0x141418", 1.1)

    cfg = ConfigManager()
    view = VideoMergeView(config=cfg)
    view.resize(1200, 740)
    view.show()
    app.processEvents()

    try:
        # 1. Đang hiện -> animation đang chạy
        assert view.anim_icon.is_animating() is True
        assert view.drop_zone.is_animating() is True
        assert view.preview_widget.is_animating() is True

        # 2. Thêm 3 video thật -> cập nhật danh sách & Filmstrip Preview
        view.add_video_paths([c1, c2, c3])
        app.processEvents()
        assert len(view._clips) == 3
        assert len(view._row_widgets) == 3
        assert view.preview_widget._state == "ready"

        # 3. Trạng thái đang ghép -> Shimmer chạy, đường quét đúng %
        view.progress_bar.set_value(54.0)
        view.progress_bar.set_running(True, paused=False)
        view.preview_widget.set_merge_state("merging", 54.0, 1)
        app.processEvents()
        assert view.progress_bar.is_animating() is True

        # 4. Tạm dừng -> dừng ngay hiệu ứng Shimmer & Mesh
        view.progress_bar.set_running(True, paused=True)
        view.preview_widget.set_merge_state("paused", 54.0, 1)
        app.processEvents()
        assert view.progress_bar.is_animating() is False
        assert view.preview_widget.is_animating() is False

        # 5. Hoàn thành -> hợp nhất + Stroke Animation dấu tích
        view.preview_widget.set_merge_state("completed", 100.0, 2)
        view.completion_card.setVisible(True)
        app.processEvents()
        assert view.preview_widget._state == "completed"

        # 6. Tắt hiệu ứng trong Settings -> toàn bộ animation dừng
        view.set_animations_enabled(False)
        app.processEvents()
        assert view.anim_icon.is_animating() is False
        assert view.drop_zone.is_animating() is False
        assert view.preview_widget.is_animating() is False

        # 7. Bật lại rồi ẩn module (chuyển sang module khác) -> tự dừng animation
        view.set_animations_enabled(True)
        view.preview_widget.set_merge_state("ready", 0.0, -1)
        app.processEvents()
        assert view.anim_icon.is_animating() is True
        view.hide()
        app.processEvents()
        assert view.anim_icon.is_animating() is False
        assert view.drop_zone.is_animating() is False
        assert view.preview_widget.is_animating() is False

        assert len(qss_errs) == 0, f"Có lỗi QSS: {qss_errs}"
    finally:
        view.close()
        app.processEvents()
