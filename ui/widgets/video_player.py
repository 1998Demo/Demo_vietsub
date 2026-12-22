from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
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
from ui.widgets.text_studio.preview_overlay import VideoPreviewCanvas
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

        # Bộ chia dọc (QSplitter) cho phép kéo thả tinh chỉnh cao/thấp giữa khung Video và toàn bộ bảng điều khiển
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(7)
        self.splitter.setStyleSheet(
            "QSplitter::handle:vertical { background-color: #2b243f; border-top: 1px solid #3f355c; "
            "border-bottom: 1px solid #3f355c; border-radius: 3px; margin: 1px 0; }"
            "QSplitter::handle:vertical:hover { background-color: #a855f7; }"
        )

        # Phần trên: Khung hiển thị Video + Lớp phủ Text Studio tương tác trực tiếp (~80% chiều cao)
        self.video_canvas = VideoPreviewCanvas()
        self.video_widget = self.video_canvas  # Giữ bí danh tương thích ngược
        self.player.setVideoSink(self.video_canvas.video_sink)

        # Phần dưới: Toàn bộ bảng điều khiển (Thanh kéo cao/thấp + Timeline + Play + Tracks) thu nhỏ 60%
        self.controls_dock = QWidget()
        dock_layout = QVBoxLayout(self.controls_dock)
        dock_layout.setContentsMargins(0, 0, 0, 0)
        dock_layout.setSpacing(2)

        # Thanh nắm kéo & nút chỉnh nhanh độ cao toàn bộ bảng điều khiển
        grip_bar = QHBoxLayout()
        grip_bar.setContentsMargins(2, 0, 2, 0)
        grip_bar.setSpacing(4)
        lbl_grip = QLabel("⋮⋮ Kéo vạch trên hoặc bấm ▲/▼ để chỉnh độ cao bảng điều khiển")
        lbl_grip.setStyleSheet("color: #7e7599; font-size: 10px;")
        btn_dock_up = QPushButton("▲ Cao hơn")
        btn_dock_down = QPushButton("▼ Thấp hơn")
        btn_dock_toggle = QPushButton("Thu gọn")
        btn_dock_toggle.setCheckable(True)
        for gb in (btn_dock_up, btn_dock_down, btn_dock_toggle):
            gb.setStyleSheet(
                "QPushButton { padding: 1px 6px; font-size: 10px; min-height: 16px; max-height: 17px; "
                "background-color: #1c1829; border: 1px solid #2e2642; border-radius: 4px; color: #c4b5fd; }"
                "QPushButton:hover { border-color: #a855f7; color: #ffffff; }"
            )
        btn_dock_up.clicked.connect(lambda: self.adjust_dock_height(55))
        btn_dock_down.clicked.connect(lambda: self.adjust_dock_height(-55))
        btn_dock_toggle.toggled.connect(self._toggle_dock_compact)
        grip_bar.addWidget(lbl_grip)
        grip_bar.addStretch()
        grip_bar.addWidget(btn_dock_up)
        grip_bar.addWidget(btn_dock_down)
        grip_bar.addWidget(btn_dock_toggle)
        dock_layout.addLayout(grip_bar)

        self.range_bar = RangeHighlightBar()
        self.range_bar.setFixedHeight(6)
        dock_layout.addWidget(self.range_bar)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setFixedHeight(14)
        self.timeline_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #2d2542; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f43f5e, stop:1 #a855f7); border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #ffffff; border: 2px solid #a855f7; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }"
        )
        self.timeline_slider.sliderPressed.connect(self._on_slider_pressed)
        self.timeline_slider.sliderReleased.connect(self._on_slider_released)
        self.timeline_slider.sliderMoved.connect(self._on_slider_moved)
        dock_layout.addWidget(self.timeline_slider)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)

        self.lbl_time = QLabel("00:00:00 / 00:00:00")
        self.lbl_time.setStyleSheet("color: #d8d0ec; font-family: Consolas, monospace; font-size: 10px;")
        bar.addWidget(self.lbl_time)

        compact_btn_qss = "QPushButton { padding: 1px 6px; font-size: 10px; min-height: 18px; max-height: 20px; border-radius: 4px; }"

        btn_back5 = QPushButton(" -5s")
        btn_back5.setIcon(make_svg_icon("skip_back", "#cbd0e6", 11))
        btn_back5.setIconSize(QSize(11, 11))
        btn_back5.setStyleSheet(compact_btn_qss)
        btn_back5.setToolTip("Lùi 5 giây")
        btn_back5.clicked.connect(lambda: self.seek_relative(-5000))

        self.btn_play = QPushButton(" Phát")
        self.btn_play.setIcon(make_svg_icon("play", "#ffffff", 11))
        self.btn_play.setIconSize(QSize(11, 11))
        self.btn_play.setProperty("primary", True)
        self.btn_play.setStyleSheet("QPushButton { padding: 1px 8px; font-size: 10px; min-height: 18px; max-height: 20px; border-radius: 4px; }")
        self.btn_play.clicked.connect(self.toggle_play)

        btn_fwd5 = QPushButton(" +5s")
        btn_fwd5.setIcon(make_svg_icon("skip_fwd", "#cbd0e6", 11))
        btn_fwd5.setIconSize(QSize(11, 11))
        btn_fwd5.setStyleSheet(compact_btn_qss)
        btn_fwd5.setToolTip("Tua tới 5 giây")
        btn_fwd5.clicked.connect(lambda: self.seek_relative(5000))

        bar.addWidget(btn_back5)
        bar.addWidget(self.btn_play)
        bar.addWidget(btn_fwd5)

        bar.addSpacing(4)
        btn_set_in = QPushButton("[ Đầu")
        btn_set_in.setStyleSheet(compact_btn_qss)
        btn_set_in.setToolTip("Đặt mốc bắt đầu (In) tại vị trí đang xem")
        btn_set_in.clicked.connect(self.mark_in_at_current)

        btn_set_out = QPushButton("Cuối ]")
        btn_set_out.setStyleSheet(compact_btn_qss)
        btn_set_out.setToolTip("Đặt mốc kết thúc (Out) tại vị trí đang xem")
        btn_set_out.clicked.connect(self.mark_out_at_current)

        btn_reset_trim = QPushButton()
        btn_reset_trim.setIcon(make_svg_icon("refresh", "#93c5fd", 11))
        btn_reset_trim.setIconSize(QSize(11, 11))
        btn_reset_trim.setStyleSheet(compact_btn_qss)
        btn_reset_trim.setToolTip("Đặt lại đoạn chọn toàn bộ video")
        btn_reset_trim.setFixedWidth(22)
        btn_reset_trim.clicked.connect(self.reset_trim)

        self.lbl_trim = QLabel("Đoạn: Toàn bộ")
        self.lbl_trim.setStyleSheet("color: #c4b5fd; font-size: 10px;")

        bar.addWidget(btn_set_in)
        bar.addWidget(btn_set_out)
        bar.addWidget(btn_reset_trim)
        bar.addWidget(self.lbl_trim)
        bar.addStretch()

        self.btn_mute = QPushButton()
        self.btn_mute.setIcon(make_svg_icon("volume_on", "#cbd0e6", 12))
        self.btn_mute.setIconSize(QSize(12, 12))
        self.btn_mute.setCheckable(True)
        self.btn_mute.setStyleSheet(compact_btn_qss)
        self.btn_mute.setFixedWidth(24)
        self.btn_mute.toggled.connect(self._on_mute_toggled)
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(85)
        self.vol_slider.setFixedWidth(60)
        self.vol_slider.valueChanged.connect(lambda v: self.audio_output.setVolume(v / 100.0))
        bar.addWidget(self.btn_mute)
        bar.addWidget(self.vol_slider)

        dock_layout.addLayout(bar)

        self.tracks_widget = TracksTimelineWidget()
        self.tracks_widget.playhead_seeked.connect(self.seek_ms)
        dock_layout.addWidget(self.tracks_widget, 1)

        self.splitter.addWidget(self.video_widget)
        self.splitter.addWidget(self.controls_dock)
        self.splitter.setStretchFactor(0, 8)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([780, 150])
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
            total_h = max(320, self.height())
            # Bảng điều khiển gọn ~20% (thu nhỏ ~60%), Video chiếm ~80%
            dock_h = max(135, min(190, int(total_h * 0.22)))
            self.splitter.setSizes([max(180, total_h - dock_h), dock_h])

    def adjust_dock_height(self, delta_px: int) -> None:
        sizes = self.splitter.sizes()
        if len(sizes) != 2:
            return
        total = sum(sizes)
        new_dock = max(75, min(int(total * 0.65), sizes[1] + delta_px))
        self.splitter.setSizes([max(140, total - new_dock), new_dock])

    def _toggle_dock_compact(self, compact: bool) -> None:
        self.tracks_widget.setVisible(not compact)
        sizes = self.splitter.sizes()
        if len(sizes) == 2:
            total = sum(sizes)
            dock_h = 62 if compact else max(145, int(total * 0.22))
            self.splitter.setSizes([max(140, total - dock_h), dock_h])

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
        self.video_canvas.set_time_ms(value)

    def _on_position_changed(self, pos: int) -> None:
        self.video_canvas.set_time_ms(pos)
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
