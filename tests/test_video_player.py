from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.widgets.video_player import VideoTimelinePlayer, format_hms


def test_format_hms() -> None:
    assert format_hms(0) == "00:00:00"
    assert format_hms(65_000) == "00:01:05"
    assert format_hms(3_661_000) == "01:01:01"


def test_video_timeline_player_trim_and_rate() -> None:
    app = QApplication.instance() or QApplication([])
    player = VideoTimelinePlayer()
    player._on_duration_changed(120_000)
    assert player.duration_ms() == 120_000
    assert player.trim_range_ms() == (0, 120_000)

    player._in_ms = 10_000
    player._out_ms = 45_000
    player._update_trim_label()
    assert player.trim_range_ms() == (10_000, 45_000)
    assert "00:00:10" in player.lbl_trim.text()
    assert "00:00:45" in player.lbl_trim.text()

    player.set_playback_rate(1.5)
    player.reset_trim()
    assert player.trim_range_ms() == (0, 120_000)
    player.stop()
    app.processEvents()
