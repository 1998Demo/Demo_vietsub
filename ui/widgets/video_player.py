from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.compact_ui import make_horizontal_scroll_strip
from ui.widgets.resizable_panels import CornerResizeHandle, ProSplitter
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
            t = get_theme_manager().tokens()
            start_ratio = min(1.0, self._in_ms / self._duration_ms)
            end_ratio = min(1.0, (self._out_ms if self._out_ms > self._in_ms else self._duration_ms) / self._duration_ms)
            x1 = int(start_ratio * w)
            x2 = max(x1 + 2, int(end_ratio * w))
            painter.setBrush(QColor(t.accent))
            painter.drawRoundedRect(x1, 2, x2 - x1, h - 4, 3, 3)

            # Vạch vị trí đầu phát (playhead)
            px = int(min(1.0, self._position_ms / self._duration_ms) * w)
            painter.setBrush(QColor(t.accent_bright))
            painter.drawRect(max(0, px - 1), 0, 3, h)

        painter.end()


class VideoTimelinePlayer(QWidget):
    """Trình phát video tích hợp VideoPreviewCanvas + Timeline 80/20 có thể kéo chỉnh mượt mà."""

    time_updated = Signal(int, int)  # (position_ms, duration_ms)
    trim_changed = Signal(int, int)  # (in_ms, out_ms)
    video_ratio_changed = Signal(float)  # tỷ lệ chiều cao Video Player (0.30..0.90)
    corner_resized = Signal(int, int)  # (dx, dy) khi kéo góc panel

    MIN_VIDEO_RATIO = 0.30
    MAX_VIDEO_RATIO = 0.85
    DEFAULT_VIDEO_RATIO = 0.62
    MIN_TIMELINE_H = 175

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._video_path: Path | None = None
        self._duration_ms: int = 0
        self._in_ms: int = 0
        self._out_ms: int = 0
        self._seeking: bool = False
        self._pending_seek_ms: int | None = None
        self._scrub_target_ms: int | None = None
        self._scrub_seek_timer = QTimer(self)
        self._scrub_seek_timer.setSingleShot(True)
        self._scrub_seek_timer.setInterval(33)  # Tối đa ~30 seek/giây (latest-wins), không dồn lệnh tua (§09)
        self._scrub_seek_timer.timeout.connect(self._flush_scrub_seek)
        self._video_ratio: float = self.DEFAULT_VIDEO_RATIO
        self._applying_split: bool = False

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.85)
        self.player.setAudioOutput(self.audio_output)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Bộ chia dọc chuyên nghiệp 7px phát sáng tím, kéo ns-resize, Double-click khôi phục 80/20
        self.splitter = ProSplitter(Qt.Orientation.Vertical)
        self.splitter.splitterMoved.connect(self._on_vertical_splitter_moved)
        self.splitter.handle_double_clicked.connect(self.reset_split_ratio)

        # Phần trên: Khung hiển thị Video + Lớp phủ Text Studio (mặc định 80% chiều cao)
        self.video_canvas = VideoPreviewCanvas()
        self.video_canvas.setMinimumHeight(120)
        self.video_widget = self.video_canvas  # Bí danh tương thích ngược
        self.player.setVideoSink(self.video_canvas.video_sink)

        # Phần dưới: Timeline & Tracks sát khu vực điều khiển phía dưới (mặc định 20%, tối thiểu 100px)
        self.controls_dock = QWidget()
        self.controls_dock.setMinimumHeight(self.MIN_TIMELINE_H)
        dock_layout = QVBoxLayout(self.controls_dock)
        dock_layout.setContentsMargins(0, 2, 0, 0)
        dock_layout.setSpacing(2)

        self.range_bar = RangeHighlightBar()
        self.range_bar.setFixedHeight(6)
        dock_layout.addWidget(self.range_bar)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setFixedHeight(14)
        self._apply_timeline_theme()
        get_theme_manager().theme_changed.connect(lambda _t: self._apply_timeline_theme())
        self.timeline_slider.sliderPressed.connect(self._on_slider_pressed)
        self.timeline_slider.sliderReleased.connect(self._on_slider_released)
        self.timeline_slider.sliderMoved.connect(self._on_slider_moved)
        dock_layout.addWidget(self.timeline_slider)

        # ===== THANH ĐIỀU KHIỂN PHÁT VIDEO 3 KHU VỰC (PLAY/PAUSE LUÔN Ở CHÍNH TÂM NGANG) =====
        self._loop_enabled = False
        self._preview_last_vol = 85
        self._is_preview_fullscreen = False

        transport_bar = QFrame()
        transport_bar.setObjectName("VideoTransportBar")
        transport_bar.setFixedHeight(38)
        transport_bar.setStyleSheet("QFrame#VideoTransportBar { background: transparent; border: none; }")
        t_grid = QGridLayout(transport_bar)
        t_grid.setContentsMargins(4, 1, 4, 1)
        t_grid.setHorizontalSpacing(4)
        t_grid.setColumnStretch(0, 1)
        t_grid.setColumnStretch(1, 0)
        t_grid.setColumnStretch(2, 1)

        def _icon_btn(icon_name: str, tip: str, size: int = 16, checkable: bool = False) -> QPushButton:
            b = QPushButton("")
            b.setFixedSize(26, 26)
            b.setIcon(make_svg_icon(icon_name, "#D4D4DC", size))
            b.setIconSize(QSize(size, size))
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 0; }"
                "QPushButton:hover { background-color: rgba(255, 255, 255, 0.08); }"
                "QPushButton:checked { background-color: rgba(255, 133, 0, 0.18); border-color: rgba(255, 133, 0, 0.55); }"
            )
            return b

        # --- KHU VỰC TRÁI: Thời gian hiện tại / Tổng thời lượng (HH:MM:SS) + Trim gọn ---
        left_w = QWidget()
        left_w.setStyleSheet("background: transparent;")
        left_l = QHBoxLayout(left_w)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(4)
        self.lbl_time = QLabel("00:00:00 / 00:00:00")
        self.lbl_time.setStyleSheet("color: #E4E4EC; font-family: Consolas, monospace; font-size: 11px; font-weight: 600;")
        left_l.addWidget(self.lbl_time)

        compact_trim_qss = "QPushButton { padding: 1px 5px; font-size: 10px; min-height: 20px; max-height: 22px; border-radius: 5px; }"
        btn_set_in = QPushButton("[In")
        btn_set_in.setStyleSheet(compact_trim_qss)
        btn_set_in.setToolTip("Đặt mốc bắt đầu (In) tại vị trí đang xem")
        btn_set_in.clicked.connect(self.mark_in_at_current)

        btn_set_out = QPushButton("Out]")
        btn_set_out.setStyleSheet(compact_trim_qss)
        btn_set_out.setToolTip("Đặt mốc kết thúc (Out) tại vị trí đang xem")
        btn_set_out.clicked.connect(self.mark_out_at_current)

        btn_reset_trim = _icon_btn("rotate_ccw", "Đặt lại đoạn chọn toàn bộ video", size=13)
        btn_reset_trim.setFixedSize(22, 22)
        btn_reset_trim.clicked.connect(self.reset_trim)

        self.lbl_trim = QLabel("")
        self.lbl_trim.setStyleSheet("color: #A1A1AA; font-size: 10px;")

        left_l.addWidget(btn_set_in)
        left_l.addWidget(btn_set_out)
        left_l.addWidget(btn_reset_trim)
        left_l.addWidget(self.lbl_trim)
        left_l.addStretch()

        # --- KHU VỰC CHÍNH GIỮA: Về đầu · -5s · -1f · [PLAY/PAUSE TRÒN] · +1f · +5s · Đến cuối · Lặp lại ---
        self._center_transport = QWidget()
        self._center_transport.setStyleSheet("background: transparent;")
        center_l = QHBoxLayout(self._center_transport)
        center_l.setContentsMargins(0, 0, 0, 0)
        center_l.setSpacing(4)

        self.btn_to_start = _icon_btn("skip_back", "Về đầu video", size=16)
        self.btn_to_start.clicked.connect(lambda: self.seek_ms(0))

        self.btn_back5 = _icon_btn("rotate_ccw_5", "Lùi 5 giây", size=16)
        self.btn_back5.clicked.connect(lambda: self.seek_relative(-5000))

        self.btn_step_back = _icon_btn("step_back", "Lùi 1 khung hình", size=16)
        self.btn_step_back.clicked.connect(lambda: self.seek_relative(-33))

        self.btn_play = QPushButton("")
        self.btn_play.setFixedSize(32, 32)
        self.btn_play.setIconSize(QSize(16, 16))
        self.btn_play.setToolTip("Phát / Tạm dừng (Space)")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self.toggle_play)

        self.btn_step_fwd = _icon_btn("step_forward", "Tiến 1 khung hình", size=16)
        self.btn_step_fwd.clicked.connect(lambda: self.seek_relative(33))

        self.btn_fwd5 = _icon_btn("rotate_cw_5", "Tiến 5 giây", size=16)
        self.btn_fwd5.clicked.connect(lambda: self.seek_relative(5000))

        self.btn_to_end = _icon_btn("skip_forward", "Đến cuối video", size=16)
        self.btn_to_end.clicked.connect(lambda: self.seek_ms(max(0, self._duration_ms - 100)))

        self.btn_repeat = _icon_btn("repeat", "Phát lặp lại", size=16, checkable=True)
        self.btn_repeat.toggled.connect(lambda c: setattr(self, "_loop_enabled", bool(c)))

        for w in (
            self.btn_to_start,
            self.btn_back5,
            self.btn_step_back,
            self.btn_play,
            self.btn_step_fwd,
            self.btn_fwd5,
            self.btn_to_end,
            self.btn_repeat,
        ):
            center_l.addWidget(w)

        # --- KHU VỰC PHẢI: Bật/tắt âm Preview · Thanh âm lượng Preview · Vừa khung · Toàn màn hình ---
        right_w = QWidget()
        right_w.setStyleSheet("background: transparent;")
        right_l = QHBoxLayout(right_w)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(4)
        right_l.addStretch()

        self.btn_mute = _icon_btn("volume_2", "Bật / tắt âm thanh Preview (không ảnh hưởng âm lượng xuất)", size=16, checkable=True)
        self.btn_mute.toggled.connect(self._on_mute_toggled)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(85)
        self.vol_slider.setFixedWidth(56)
        self.vol_slider.setToolTip("Âm lượng nghe thử Preview trên máy (không đổi âm lượng video xuất)")
        self.vol_slider.valueChanged.connect(self._on_preview_vol_changed)

        self.btn_fit_frame = _icon_btn("scan", "Vừa khung hình Preview (khôi phục tỷ lệ 80/20)", size=15)
        self.btn_fit_frame.clicked.connect(self.reset_split_ratio)

        self.btn_fullscreen = _icon_btn("maximize", "Phóng lớn / Thu nhỏ khung Preview", size=15, checkable=True)
        self.btn_fullscreen.toggled.connect(self._toggle_preview_maximize)

        self.corner_handle = CornerResizeHandle(
            mode="nwse",
            tooltip="Kéo góc để điều chỉnh đồng thời chiều rộng và chiều cao khung Video / Timeline",
        )
        self.corner_handle.dragged.connect(self._on_corner_dragged)

        for w in (self.btn_mute, self.vol_slider, self.btn_fit_frame, self.btn_fullscreen, self.corner_handle):
            right_l.addWidget(w)

        t_grid.addWidget(left_w, 0, 0)
        t_grid.addWidget(self._center_transport, 0, 1, alignment=Qt.AlignmentFlag.AlignCenter)
        t_grid.addWidget(right_w, 0, 2)
        dock_layout.addWidget(make_horizontal_scroll_strip(transport_bar))

        self._style_play_button()
        get_theme_manager().theme_changed.connect(lambda _t: self._style_play_button())

        self.tracks_widget = TracksTimelineWidget()
        self.tracks_widget.playhead_seeked.connect(lambda ms: self.seek_ms(ms, coalesce=True))
        self.tracks_widget.clip_volume_changed.connect(lambda vol: self.audio_output.setVolume(max(0.0, min(1.0, vol))))
        dock_layout.addWidget(self.tracks_widget, 1)

        self.splitter.addWidget(self.video_widget)
        self.splitter.addWidget(self.controls_dock)
        self.splitter.setStretchFactor(0, 8)
        self.splitter.setStretchFactor(1, 2)
        self._did_initial_split = False
        self._applying_split = False
        self._pending_ratio_apply = False
        layout.addWidget(self.splitter, 1)

        # Kết nối tín hiệu QMediaPlayer
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.playbackStateChanged.connect(self._on_playback_state_changed)
        self.player.mediaStatusChanged.connect(self._on_media_status_changed)

    def _apply_timeline_theme(self) -> None:
        slider_qss = (
            "QSlider::groove:horizontal { height: 4px; background: #26262E; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #BE123C, stop:1 #F43F5E); border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #FFFFFF; border: 2px solid #E11D48; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }"
        )
        self.timeline_slider.setStyleSheet(slider_qss)
        if hasattr(self, "vol_slider"):
            self.vol_slider.setStyleSheet(slider_qss)
        self.range_bar.update()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._did_initial_split:
            self._did_initial_split = True
            self._schedule_ratio_apply()

    def resizeEvent(self, event: QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self._did_initial_split and not self._applying_split:
            self._schedule_ratio_apply()

    def _schedule_ratio_apply(self) -> None:
        if self._pending_ratio_apply:
            return
        self._pending_ratio_apply = True
        QTimer.singleShot(0, self._flush_ratio_apply)

    def _flush_ratio_apply(self) -> None:
        self._pending_ratio_apply = False
        if not self.isVisible() or self._applying_split:
            return
        self._apply_video_ratio(self._video_ratio)

    def set_video_ratio(self, ratio: float, emit_signal: bool = False) -> None:
        clamped = max(self.MIN_VIDEO_RATIO, min(self.MAX_VIDEO_RATIO, float(ratio)))
        self._video_ratio = clamped
        self._apply_video_ratio(clamped)
        if emit_signal:
            self.video_ratio_changed.emit(clamped)

    def video_ratio(self) -> float:
        return self._video_ratio

    def reset_split_ratio(self) -> None:
        """Nhấp đúp thanh phân cách -> khôi phục đúng tỷ lệ 80% Video / 20% Timeline."""
        self.set_video_ratio(self.DEFAULT_VIDEO_RATIO, emit_signal=True)

    def _apply_video_ratio(self, ratio: float) -> None:
        if self._applying_split:
            return
        total_h = max(240, self.splitter.height() or self.height() or 600)
        handle_w = self.splitter.handleWidth()
        usable = max(200, total_h - handle_w)
        # Giữ Video trong [30%..90%] và Timeline tối thiểu 100px
        min_video = int(usable * self.MIN_VIDEO_RATIO)
        max_video = min(int(usable * self.MAX_VIDEO_RATIO), usable - self.MIN_TIMELINE_H)
        max_video = max(min_video, max_video)
        video_h = max(min_video, min(max_video, int(round(usable * ratio))))
        dock_h = max(self.MIN_TIMELINE_H, usable - video_h)
        cur = self.splitter.sizes()
        if len(cur) == 2 and abs(cur[0] - video_h) <= 2 and abs(cur[1] - dock_h) <= 2:
            return
        self._applying_split = True
        try:
            self.splitter.setSizes([video_h, dock_h])
        finally:
            self._applying_split = False

    def _on_vertical_splitter_moved(self, _pos: int, _index: int) -> None:
        if self._applying_split:
            return
        sizes = self.splitter.sizes()
        if len(sizes) != 2:
            return
        total = max(1, sum(sizes))
        raw_ratio = sizes[0] / total
        clamped = max(self.MIN_VIDEO_RATIO, min(self.MAX_VIDEO_RATIO, raw_ratio))
        if sizes[1] < self.MIN_TIMELINE_H or abs(clamped - raw_ratio) > 0.005:
            self._apply_video_ratio(clamped)
        self._video_ratio = clamped
        self.video_ratio_changed.emit(self._video_ratio)

    def _on_corner_dragged(self, dx: int, dy: int) -> None:
        if dy != 0:
            total = max(200, self.splitter.height() or 600)
            new_ratio = self._video_ratio + (dy / total)
            self.set_video_ratio(new_ratio, emit_signal=True)
        if dx != 0:
            self.corner_resized.emit(dx, dy)

    def adjust_dock_height(self, delta_px: int) -> None:
        total = max(200, self.splitter.height() or 600)
        new_ratio = self._video_ratio - (delta_px / total)
        self.set_video_ratio(new_ratio, emit_signal=True)

    def _toggle_dock_compact(self, compact: bool) -> None:
        self.tracks_widget.setVisible(not compact)
        self.set_video_ratio(0.88 if compact else self.DEFAULT_VIDEO_RATIO, emit_signal=True)

    def load_video(self, path: Path, auto_play: bool = False) -> None:
        p = Path(path)
        if not p.is_file():
            return
        resolved = p.resolve()
        same_video = (
            self._video_path is not None
            and self._video_path.resolve() == resolved
            and self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.InvalidMedia)
        )
        self._video_path = p
        self._in_ms = 0
        self._out_ms = 0
        self._pending_seek_ms = None
        if not same_video:
            self.player.setSource(QUrl.fromLocalFile(str(resolved)))
        if auto_play:
            self.player.play()
        else:
            self.player.pause()
        self.tracks_widget.load_video_clip(p.name, self._duration_ms or 30_000, video_path=p)
        self._update_trim_label()

    def pause(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def stop(self) -> None:
        self._pending_seek_ms = None
        self.player.stop()

    def toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def set_playback_rate(self, rate: float) -> None:
        r = max(0.25, min(4.0, float(rate)))
        self.player.setPlaybackRate(r)
        self.tracks_widget.set_video_speed(r)

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            if self._pending_seek_ms is not None:
                target = max(0, int(self._pending_seek_ms))
                if self._duration_ms > 0:
                    target = min(self._duration_ms, target)
                self._pending_seek_ms = None
                self.player.setPosition(target)

    def _flush_scrub_seek(self) -> None:
        target = self._scrub_target_ms
        self._scrub_target_ms = None
        if target is None:
            return
        if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            self._pending_seek_ms = target
            return
        self.player.setPosition(target)

    def seek_ms(self, ms: int, *, coalesce: bool = False) -> None:
        clamped = max(0, min(self._duration_ms or ms, int(ms)))
        # Tránh gọi setPosition ngay lúc FFmpeg decoder đang LoadingMedia (nguyên nhân treo C++ mutex trên Windows)
        if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            self._pending_seek_ms = clamped
            self.video_canvas.set_time_ms(clamped)
            self.tracks_widget.set_playhead_ms(clamped)
            return
        if coalesce:
            # Ưu tiên vị trí mới nhất (latest-wins) khi kéo playhead liên tục (§09)
            self._scrub_target_ms = clamped
            self.video_canvas.set_time_ms(clamped)
            self.tracks_widget.set_playhead_ms(clamped)
            if not self._scrub_seek_timer.isActive():
                self._scrub_seek_timer.start()
            return
        self._scrub_seek_timer.stop()
        self._scrub_target_ms = None
        self._pending_seek_ms = None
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
            self.tracks_widget.load_video_clip(self._video_path.name, self._duration_ms, video_path=self._video_path)
        else:
            self.tracks_widget.set_duration_ms(self._duration_ms)
        self.lbl_time.setText(f"{format_hms(self.current_position_ms())} / {format_hms(self._duration_ms)}")
        self._update_trim_label()
        self.time_updated.emit(self.current_position_ms(), self._duration_ms)

    def _style_play_button(self) -> None:
        tok = get_theme_manager().tokens()
        is_playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setStyleSheet(
            f"QPushButton {{ background-color: {tok.accent}; border: none; border-radius: 19px; padding: 0; }}"
            f"QPushButton:hover {{ background-color: {tok.accent_hover}; }}"
            f"QPushButton:pressed {{ background-color: {tok.accent_active}; }}"
        )
        self.btn_play.setIcon(make_svg_icon("pause" if is_playing else "play", tok.text_on_accent, 19))

    def _on_preview_vol_changed(self, v: int) -> None:
        if v > 0:
            self._preview_last_vol = v
        self.audio_output.setVolume(v / 100.0)

    def _toggle_preview_maximize(self, checked: bool) -> None:
        self._is_preview_fullscreen = checked
        self.tracks_widget.setVisible(not checked)
        self.btn_fullscreen.setIcon(make_svg_icon("minimize" if checked else "maximize", "#D4D4DC", 17))

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self._style_play_button()
        if (
            self._loop_enabled
            and state == QMediaPlayer.PlaybackState.StoppedState
            and self._duration_ms > 0
            and self.player.position() >= self._duration_ms - 300
        ):
            self.player.setPosition(0)
            self.player.play()

    def _on_mute_toggled(self, muted: bool) -> None:
        self.audio_output.setMuted(muted)
        self.btn_mute.setIcon(make_svg_icon("volume_x" if muted else "volume_2", "#EF4444" if muted else "#D4D4DC", 18))
