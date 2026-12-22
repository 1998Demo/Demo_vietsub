from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon
from ui.widgets.tracks_timeline import TracksTimelineWidget


def format_hms(ms: int) -> str:
    ms = max(0, int(ms))
    total_sec = ms // 1000
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class RangeHighlightBar(QWidget):
    """Thanh hiển thị vùng đoạn cắt (In → Out) và vị trí phát hiện tại trực quan ngay trên timeline."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(10)
        self._duration_ms = 0
        self._position_ms = 0
        self._in_ms = 0
        self._out_ms = 0

    def set_state(self, duration_ms: int, position_ms: int, in_ms: int, out_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self._position_ms = max(0, int(position_ms))
        self._in_ms = max(0, int(in_ms))
        self._out_ms = max(0, int(out_ms))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()

        # Nền timeline
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#241e35"))
        painter.drawRoundedRect(0, 2, w, h - 4, 3, 3)

        if self._duration_ms > 0:
            # Vùng In → Out được tô tím-hồng nổi bật
            start_ratio = min(1.0, self._in_ms / self._duration_ms)
            end_ratio = min(1.0, (self._out_ms if self._out_ms > self._in_ms else self._duration_ms) / self._duration_ms)
            x1 = int(start_ratio * w)
            x2 = max(x1 + 2, int(end_ratio * w))
            painter.setBrush(QColor("#a855f7"))
            painter.drawRoundedRect(x1, 2, x2 - x1, h - 4, 3, 3)

            # Vạch vị trí đầu phát (playhead)
            px = int(min(1.0, self._position_ms / self._duration_ms) * w)
            painter.setBrush(QColor("#f43f5e"))
            painter.drawRect(max(0, px - 1), 0, 3, h)

        painter.end()


class VideoTimelinePlayer(QWidget):
    """Trình phát video tích hợp QMediaPlayer + QVideoWidget + Timeline tua & cắt đoạn In/Out."""

    time_updated = Signal(int, int)  # (position_ms, duration_ms)
    trim_changed = Signal(int, int)  # (in_ms, out_ms)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._video_path: Path | None = None
        self._duration_ms: int = 0
        self._in_ms: int = 0
        self._out_ms: int = 0
        self._seeking: bool = False

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.85)
        self.player.setAudioOutput(self.audio_output)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Bộ chia dọc (QSplitter) cho phép kéo thả tinh chỉnh cao/thấp giữa khung Video và bảng Tracks
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(5)
        self.splitter.setStyleSheet(
            "QSplitter::handle:vertical { background-color: #262936; border-radius: 2px; margin: 1px 0; }"
            "QSplitter::handle:vertical:hover { background-color: #a855f7; }"
        )

        # Phần trên: Khung Video + thanh tua + nút Play/Trim
        top_box = QWidget()
        top_layout = QVBoxLayout(top_box)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(5)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumHeight(140)
        self.video_widget.setStyleSheet("background-color: #0b0912; border-radius: 8px;")
        self.player.setVideoOutput(self.video_widget)
        top_layout.addWidget(self.video_widget, 1)

        self.range_bar = RangeHighlightBar()
        top_layout.addWidget(self.range_bar)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 5px; background: #2d2542; border-radius: 3px; }"
            "QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f43f5e, stop:1 #a855f7); border-radius: 3px; }"
            "QSlider::handle:horizontal { background: #ffffff; border: 2px solid #a855f7; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }"
        )
        self.timeline_slider.sliderPressed.connect(self._on_slider_pressed)
        self.timeline_slider.sliderReleased.connect(self._on_slider_released)
        self.timeline_slider.sliderMoved.connect(self._on_slider_moved)
        top_layout.addWidget(self.timeline_slider)

        bar = QHBoxLayout()
        bar.setSpacing(5)

        self.lbl_time = QLabel("00:00:00 / 00:00:00")
        self.lbl_time.setStyleSheet("color: #d8d0ec; font-family: Consolas, monospace; font-size: 11px;")
        bar.addWidget(self.lbl_time)

        btn_back5 = QPushButton(" -5s")
        btn_back5.setIcon(make_svg_icon("skip_back", "#cbd0e6", 13))
        btn_back5.setIconSize(QSize(13, 13))
        btn_back5.setToolTip("Lùi 5 giây")
        btn_back5.clicked.connect(lambda: self.seek_relative(-5000))

        self.btn_play = QPushButton(" Phát")
        self.btn_play.setIcon(make_svg_icon("play", "#ffffff", 13))
        self.btn_play.setIconSize(QSize(13, 13))
        self.btn_play.setProperty("primary", True)
        self.btn_play.setMinimumWidth(78)
        self.btn_play.clicked.connect(self.toggle_play)

        btn_fwd5 = QPushButton(" +5s")
        btn_fwd5.setIcon(make_svg_icon("skip_fwd", "#cbd0e6", 13))
        btn_fwd5.setIconSize(QSize(13, 13))
        btn_fwd5.setToolTip("Tua tới 5 giây")
        btn_fwd5.clicked.connect(lambda: self.seek_relative(5000))

        bar.addWidget(btn_back5)
        bar.addWidget(self.btn_play)
        bar.addWidget(btn_fwd5)

        bar.addSpacing(6)
        btn_set_in = QPushButton("[ Điểm đầu")
        btn_set_in.setToolTip("Đặt mốc bắt đầu (In) tại vị trí đang xem")
        btn_set_in.clicked.connect(self.mark_in_at_current)

        btn_set_out = QPushButton("Điểm cuối ]")
        btn_set_out.setToolTip("Đặt mốc kết thúc (Out) tại vị trí đang xem")
        btn_set_out.clicked.connect(self.mark_out_at_current)

        btn_reset_trim = QPushButton()
        btn_reset_trim.setIcon(make_svg_icon("refresh", "#93c5fd", 13))
        btn_reset_trim.setIconSize(QSize(13, 13))
        btn_reset_trim.setToolTip("Đặt lại đoạn chọn toàn bộ video")
        btn_reset_trim.setFixedWidth(26)
        btn_reset_trim.clicked.connect(self.reset_trim)

        self.lbl_trim = QLabel("Đoạn: Toàn bộ")
        self.lbl_trim.setStyleSheet("color: #c4b5fd; font-size: 11px;")

        bar.addWidget(btn_set_in)
        bar.addWidget(btn_set_out)
        bar.addWidget(btn_reset_trim)
        bar.addWidget(self.lbl_trim)
        bar.addStretch()

        self.btn_mute = QPushButton()
        self.btn_mute.setIcon(make_svg_icon("volume_on", "#cbd0e6", 14))
        self.btn_mute.setIconSize(QSize(14, 14))
        self.btn_mute.setCheckable(True)
        self.btn_mute.setFixedWidth(28)
        self.btn_mute.toggled.connect(self._on_mute_toggled)
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(85)
        self.vol_slider.setFixedWidth(68)
        self.vol_slider.valueChanged.connect(lambda v: self.audio_output.setVolume(v / 100.0))
        bar.addWidget(self.btn_mute)
        bar.addWidget(self.vol_slider)

        top_layout.addLayout(bar)

        # Phần dưới: Bảng điều khiển & hiển thị Tracks đa lớp (kéo splitter để tinh chỉnh cao/thấp)
        self.tracks_widget = TracksTimelineWidget()
        self.tracks_widget.playhead_seeked.connect(self.seek_ms)

        self.splitter.addWidget(top_box)
        self.splitter.addWidget(self.tracks_widget)
        self.splitter.setStretchFactor(0, 7)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([700, 260])
        self._did_initial_split = False
        layout.addWidget(self.splitter, 1)

        # Kết nối tín hiệu QMediaPlayer
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.playbackStateChanged.connect(self._on_playback_state_changed)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._did_initial_split:
            self._did_initial_split = True
            total_h = max(300, self.height())
            self.splitter.setSizes([int(total_h * 0.72), int(total_h * 0.28)])

    def load_video(self, path: Path, auto_play: bool = False) -> None:
        p = Path(path)
        if not p.is_file():
            return
        self._video_path = p
        self._in_ms = 0
        self._out_ms = 0
        self.player.setSource(QUrl.fromLocalFile(str(p.resolve())))
        if auto_play:
            self.player.play()
        else:
            self.player.pause()
        self.tracks_widget.load_video_clip(p.name, self._duration_ms or 30_000)
        self._update_trim_label()

    def stop(self) -> None:
        self.player.stop()

    def toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def set_playback_rate(self, rate: float) -> None:
        self.player.setPlaybackRate(max(0.25, min(4.0, float(rate))))

    def seek_ms(self, ms: int) -> None:
        clamped = max(0, min(self._duration_ms or ms, int(ms)))
        self.player.setPosition(clamped)

    def seek_relative(self, delta_ms: int) -> None:
        self.seek_ms(self.player.position() + delta_ms)

    def current_position_ms(self) -> int:
        return int(self.player.position())

    def duration_ms(self) -> int:
        return int(self._duration_ms)

    def trim_range_ms(self) -> tuple[int, int]:
        out_val = self._out_ms if self._out_ms > self._in_ms else self._duration_ms
        return self._in_ms, out_val

    def mark_in_at_current(self) -> None:
        pos = self.current_position_ms()
        self._in_ms = pos
        if self._out_ms and self._out_ms <= self._in_ms:
            self._out_ms = self._duration_ms
        self._update_trim_label()
        self.trim_changed.emit(*self.trim_range_ms())

    def mark_out_at_current(self) -> None:
        pos = self.current_position_ms()
        self._out_ms = max(pos, self._in_ms + 500)
        self._update_trim_label()
        self.trim_changed.emit(*self.trim_range_ms())

    def reset_trim(self) -> None:
        self._in_ms = 0
        self._out_ms = self._duration_ms
        self._update_trim_label()
        self.trim_changed.emit(*self.trim_range_ms())

    def _update_trim_label(self) -> None:
        in_ms, out_ms = self.trim_range_ms()
        if self._duration_ms > 0 and (in_ms > 0 or (0 < out_ms < self._duration_ms)):
            self.lbl_trim.setText(f"Đoạn: {format_hms(in_ms)} → {format_hms(out_ms)}")
        else:
            self.lbl_trim.setText("Đoạn: Toàn bộ")
        self.range_bar.set_state(self._duration_ms, self.current_position_ms(), in_ms, out_ms)

    def _on_slider_pressed(self) -> None:
        self._seeking = True

    def _on_slider_released(self) -> None:
        self._seeking = False
        self.player.setPosition(self.timeline_slider.value())

    def _on_slider_moved(self, value: int) -> None:
        self.lbl_time.setText(f"{format_hms(value)} / {format_hms(self._duration_ms)}")
        self.range_bar.set_state(self._duration_ms, value, *self.trim_range_ms())

    def _on_position_changed(self, pos: int) -> None:
        if not self._seeking:
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setValue(pos)
            self.timeline_slider.blockSignals(False)
            self.lbl_time.setText(f"{format_hms(pos)} / {format_hms(self._duration_ms)}")
            self.range_bar.set_state(self._duration_ms, pos, *self.trim_range_ms())
            self.tracks_widget.set_playhead_ms(pos)
        self.time_updated.emit(pos, self._duration_ms)

    def _on_duration_changed(self, dur: int) -> None:
        self._duration_ms = max(0, int(dur))
        self.timeline_slider.setRange(0, self._duration_ms)
        if self._out_ms == 0:
            self._out_ms = self._duration_ms
        if self._video_path is not None and self._duration_ms > 0:
            self.tracks_widget.load_video_clip(self._video_path.name, self._duration_ms)
        else:
            self.tracks_widget.set_duration_ms(self._duration_ms)
        self.lbl_time.setText(f"{format_hms(self.current_position_ms())} / {format_hms(self._duration_ms)}")
        self._update_trim_label()
        self.time_updated.emit(self.current_position_ms(), self._duration_ms)

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.btn_play.setText(" Tạm dừng")
            self.btn_play.setIcon(make_svg_icon("pause", "#ffffff", 15))
        else:
            self.btn_play.setText(" Phát")
            self.btn_play.setIcon(make_svg_icon("play", "#ffffff", 15))

    def _on_mute_toggled(self, muted: bool) -> None:
        self.audio_output.setMuted(muted)
        self.btn_mute.setIcon(make_svg_icon("volume_off" if muted else "volume_on", "#fb7185" if muted else "#cbd0e6", 14))
