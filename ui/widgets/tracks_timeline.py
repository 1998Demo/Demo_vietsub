from __future__ import annotations

import copy
from dataclasses import dataclass, field

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon
from ui.widgets.resizable_panels import ProSplitter


@dataclass
class TimelineClip:
    clip_id: str
    label: str
    start_ms: int
    end_ms: int
    muted: bool = False
    group_id: str = ""

    @property
    def duration_ms(self) -> int:
        return max(100, self.end_ms - self.start_ms)


@dataclass
class TimelineTrack:
    track_id: str
    kind: str  # "T" | "V" | "A"
    name: str
    muted: bool = False
    clips: list[TimelineClip] = field(default_factory=list)


def _fmt_ruler_sec(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m:02d}:{s:02d}"


class _TracksCanvas(QWidget):
    """Vùng vẽ thước thời gian (ruler), các làn Track (tinh chỉnh được độ cao), clip và playhead đỏ-trắng."""

    playhead_moved = Signal(int)
    clip_selected = Signal(str, str)
    clip_timing_changed = Signal(str, int, int)  # (clip_id, start_ms, end_ms)
    track_selected = Signal(str)

    RULER_H = 18

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks: list[TimelineTrack] = []
        self.duration_ms: int = 30_000
        self.playhead_ms: int = 0
        self.px_per_sec: float = 42.0
        self.track_h: int = 20  # Siêu gọn mặc định 20px (tinh chỉnh được 16px → 56px)
        self.snap_enabled: bool = True
        self.markers_ms: list[int] = []
        self.active_track_id: str = ""
        self.selected_clip_id: str = ""
        self._dragging_playhead = False
        self._dragging_clip: tuple[TimelineTrack, TimelineClip, int] | None = None
        self.setMinimumHeight(self.RULER_H + self.track_h * 3 + 4)

    def sync_size(self) -> None:
        total_sec = max(30, int(self.duration_ms / 1000) + 5)
        w = max(680, int(total_sec * self.px_per_sec) + 40)
        h = self.RULER_H + max(1, len(self.tracks)) * self.track_h + 2
        self.setMinimumSize(w, h)
        self.resize(w, h)
        self.update()

    def _ms_to_x(self, ms: int) -> int:
        return int(round((ms / 1000.0) * self.px_per_sec))

    def _x_to_ms(self, x: float) -> int:
        return max(0, int(round((x / max(1.0, self.px_per_sec)) * 1000.0)))

    def _clip_color(self, kind: str, muted: bool) -> QColor:
        if muted:
            return QColor("#363345")
        return {
            "T": QColor("#7c3aed"),
            "V": QColor("#2563eb"),
            "A": QColor("#0d9488"),
        }.get(kind, QColor("#6d28d9"))

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        p.fillRect(0, 0, w, h, QColor("#15161d"))

        # Thước thời gian
        p.fillRect(0, 0, w, self.RULER_H, QColor("#111218"))
        p.setPen(QColor("#272a36"))
        p.drawLine(0, self.RULER_H - 1, w, self.RULER_H - 1)

        step_sec = 1 if self.px_per_sec >= 32 else (2 if self.px_per_sec >= 16 else 5)
        total_sec = max(30, int(self.duration_ms / 1000) + 5)
        p.setFont(QFont("Consolas", 8))
        for sec in range(0, total_sec + 1, step_sec):
            x = self._ms_to_x(sec * 1000)
            p.setPen(QColor("#383c4d"))
            p.drawLine(x, self.RULER_H - 6, x, self.RULER_H - 1)
            p.setPen(QColor("#8e95ab"))
            p.drawText(x + 3, 14, _fmt_ruler_sec(sec))

        for m_ms in self.markers_ms:
            mx = self._ms_to_x(m_ms)
            p.setBrush(QColor("#f59e0b"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(mx - 3, self.RULER_H - 8, 6, 6)

        # Các làn Track & Clip
        p.setFont(QFont("Segoe UI", 8))
        for idx, track in enumerate(self.tracks):
            y = self.RULER_H + idx * self.track_h
            row_bg = QColor("#1c1e28") if track.track_id == self.active_track_id else QColor("#171922")
            p.fillRect(0, y, w, self.track_h, row_bg)
            p.setPen(QColor("#262936"))
            p.drawLine(0, y + self.track_h - 1, w, y + self.track_h - 1)

            pad_y = max(3, min(6, self.track_h // 8))
            for clip in track.clips:
                x1 = self._ms_to_x(clip.start_ms)
                x2 = max(x1 + 14, self._ms_to_x(clip.end_ms))
                rect = QRect(x1, y + pad_y, x2 - x1, max(12, self.track_h - pad_y * 2))
                is_sel = clip.clip_id == self.selected_clip_id
                fill = self._clip_color(track.kind, clip.muted or track.muted)
                p.setBrush(fill)
                p.setPen(QPen(QColor("#f43f5e") if is_sel else QColor("#4a4563"), 2 if is_sel else 1))
                p.drawRoundedRect(rect, 5, 5)

                p.setPen(QColor("#ffffff"))
                prefix = "[M] " if (clip.muted or track.muted) else ""
                grp = "[G] " if clip.group_id else ""
                p.drawText(
                    rect.adjusted(6, 0, -6, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    f"{grp}{prefix}{clip.label}",
                )

        # Playhead đỏ-trắng
        px = self._ms_to_x(self.playhead_ms)
        p.setPen(QPen(QColor("#f8fafc"), 1.5))
        p.drawLine(px, self.RULER_H - 5, px, h)
        p.setBrush(QColor("#f43f5e"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(px - 4, self.RULER_H - 12, 9, 10, 2, 2)
        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        x, y = pos.x(), pos.y()
        if y <= self.RULER_H:
            self._dragging_playhead = True
            self.playhead_ms = self._x_to_ms(x)
            self.playhead_moved.emit(self.playhead_ms)
            self.update()
            return

        track_idx = int((y - self.RULER_H) // self.track_h)
        if 0 <= track_idx < len(self.tracks):
            track = self.tracks[track_idx]
            self.active_track_id = track.track_id
            self.track_selected.emit(track.track_id)
            click_ms = self._x_to_ms(x)
            hit_clip = None
            for clip in track.clips:
                if clip.start_ms <= click_ms <= clip.end_ms:
                    hit_clip = clip
                    break
            if hit_clip is not None:
                self.selected_clip_id = hit_clip.clip_id
                self.clip_selected.emit(track.track_id, hit_clip.clip_id)
                self._dragging_clip = (track, hit_clip, click_ms - hit_clip.start_ms)
            else:
                self.selected_clip_id = ""
                self.playhead_ms = click_ms
                self.playhead_moved.emit(self.playhead_ms)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        x = event.position().x()
        if self._dragging_playhead:
            self.playhead_ms = self._x_to_ms(x)
            self.playhead_moved.emit(self.playhead_ms)
            self.update()
        elif self._dragging_clip is not None:
            track, clip, grab_offset = self._dragging_clip
            dur = clip.duration_ms
            new_start = max(0, self._x_to_ms(x) - grab_offset)
            if self.snap_enabled:
                snap_targets = [0, self.playhead_ms]
                for other in track.clips:
                    if other.clip_id != clip.clip_id:
                        snap_targets.extend([other.start_ms, other.end_ms])
                for t in snap_targets:
                    if abs(new_start - t) <= 250:
                        new_start = t
                        break
            clip.start_ms = new_start
            clip.end_ms = new_start + dur
            self.clip_timing_changed.emit(clip.clip_id, clip.start_ms, clip.end_ms)
            self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging_playhead = False
        self._dragging_clip = None


class TracksTimelineWidget(QWidget):
    """Bảng điều khiển & hiển thị Tracks đa lớp nhỏ gọn, hiện đại bằng icon SVG, tinh chỉnh được to/nhỏ & cao/thấp."""

    playhead_seeked = Signal(int)
    tracks_changed = Signal()
    text_clip_selected = Signal(str)  # layer_id
    text_clip_timing_changed = Signal(str, int, int)  # (layer_id, start_ms, end_ms)
    header_width_changed = Signal(int)  # lưu chiều rộng cột tên Tracks

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._undo_stack: list[list[TimelineTrack]] = []
        self._redo_stack: list[list[TimelineTrack]] = []
        self._clipboard: TimelineClip | None = None
        self._clip_counter = 1

        self.tracks: list[TimelineTrack] = [
            TimelineTrack(track_id="T1", kind="T", name="T1 Phụ đề"),
            TimelineTrack(track_id="V1", kind="V", name="V1 Video"),
            TimelineTrack(track_id="A1", kind="A", name="A1 Audio"),
        ]

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(3)

        # ===== THANH CÔNG CỤ SIÊU GỌN HIỆN ĐẠI (ICON SVG) =====
        tb_frame = QFrame()
        tb_frame.setObjectName("TracksToolbar")
        tb_frame.setFixedHeight(26)
        tb_frame.setStyleSheet(
            "QFrame#TracksToolbar { background-color: #14151c; border: 1px solid #262936; border-radius: 6px; }"
            "QPushButton { background-color: #1d1f2b; border: 1px solid #2c2f40; border-radius: 4px; "
            "padding: 1px 5px; font-size: 10px; color: #d5d8e8; min-height: 17px; max-height: 18px; }"
            "QPushButton:hover { background-color: #292c3d; border-color: #6366f1; color: #ffffff; }"
            "QPushButton:checked { background-color: rgba(244, 63, 94, 0.22); border-color: #f43f5e; color: #ffffff; }"
        )
        tb = QHBoxLayout(tb_frame)
        tb.setContentsMargins(4, 1, 4, 1)
        tb.setSpacing(2)

        def _div() -> QFrame:
            d = QFrame()
            d.setFixedSize(1, 16)
            d.setStyleSheet("background-color: #2c2f40;")
            return d

        def _btn(
            text: str,
            icon_name: str | None = None,
            color: str = "#cbd0e6",
            tip: str = "",
            checkable: bool = False,
            checked: bool = False,
            danger: bool = False,
            slot=None,
        ) -> QPushButton:
            b = QPushButton(f" {text}" if (text and icon_name) else text)
            if icon_name:
                b.setIcon(make_svg_icon(icon_name, color, 13))
                b.setIconSize(QSize(13, 13))
            if not text:
                b.setFixedWidth(24)
            if tip:
                b.setToolTip(tip)
            if checkable:
                b.setCheckable(True)
                b.setChecked(checked)
            if danger:
                b.setStyleSheet(
                    "QPushButton { background-color: rgba(190, 18, 60, 0.22); border: 1px solid #be123c; "
                    "border-radius: 5px; padding: 2px 5px; min-height: 20px; max-height: 22px; }"
                    "QPushButton:hover { background-color: rgba(225, 29, 72, 0.42); }"
                )
            if slot is not None:
                if checkable:
                    b.toggled.connect(slot)
                else:
                    b.clicked.connect(slot)
            return b

        tb.addWidget(_btn("", "undo", "#b9bed4", "Hoàn tác (Undo)", slot=self.undo))
        tb.addWidget(_btn("", "redo", "#b9bed4", "Làm lại (Redo)", slot=self.redo))
        tb.addWidget(_div())

        tb.addWidget(_btn("Tách", "scissors", "#f472b6", "Tách clip tại đầu phát", slot=self.split_selected_clip))
        tb.addWidget(_btn("Nhân đôi", "copy", "#a78bfa", "Nhân đôi clip đang chọn", slot=self.duplicate_selected_clip))
        tb.addWidget(_btn("", "clipboard", "#93c5fd", "Sao chép / Dán clip tại đầu phát", slot=self.copy_or_paste_clip))
        tb.addWidget(_btn("", "pin", "#fbbf24", "Đánh dấu mốc tại đầu phát", slot=self.add_marker_at_playhead))
        tb.addWidget(_btn("Gộp", "group", "#c4b5fd", "Gộp các clip trên track", slot=self.group_active_track_clips))
        tb.addWidget(_btn("Tách nhóm", "ungroup", "#cbd0e6", "Tách nhóm clip", slot=self.ungroup_active_track_clips))
        tb.addWidget(_btn("Khép trống", "close_gaps", "#38bdf8", "Khép toàn bộ khoảng trống giữa clip", slot=self.close_gaps_active_track))
        tb.addWidget(_btn("Tắt âm", "volume_off", "#fca5a5", "Tắt / bật âm thanh", slot=self.toggle_mute_selected))
        tb.addWidget(_btn("", "trash", "#fb7185", "Xóa clip đang chọn", danger=True, slot=self.delete_selected_clip))
        tb.addWidget(_div())

        tb.addWidget(_btn("+V", None, tip="Thêm track Video", slot=lambda: self.add_track("V")))
        tb.addWidget(_btn("+A", None, tip="Thêm track Audio", slot=lambda: self.add_track("A")))
        tb.addWidget(_btn("+T", None, tip="Thêm track Phụ đề", slot=lambda: self.add_track("T")))
        self.btn_snap = _btn("", "magnet", "#f43f5e", "Bật/tắt bám dính từ tính", checkable=True, checked=True, slot=self._on_snap_toggled)
        tb.addWidget(self.btn_snap)

        tb.addStretch()

        # Điều chỉnh Cao / Thấp từng làn Track
        tb.addWidget(_btn("", "height_resize", "#a78bfa", "Thu nhỏ chiều cao làn Track", slot=lambda: self.adjust_track_height(-6)))
        self.height_slider = QSlider(Qt.Orientation.Horizontal)
        self.height_slider.setRange(16, 56)
        self.height_slider.setValue(20)
        self.height_slider.setFixedWidth(56)
        self.height_slider.setToolTip("Tinh chỉnh độ cao làn Track (26px – 64px)")
        self.height_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 3px; background: #2c2f40; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #a855f7; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #c084fc; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }"
        )
        self.height_slider.valueChanged.connect(self.set_track_height)
        tb.addWidget(self.height_slider)
        tb.addWidget(_div())

        # Fit & Zoom ngang (To / Nhỏ timeline)
        tb.addWidget(_btn("Fit", "fit_view", "#cbd0e6", "Thu gọn vừa khung nhìn", slot=self.fit_to_view))
        btn_z_out = _btn("−", None, tip="Thu nhỏ timeline", slot=lambda: self.zoom_slider.setValue(max(10, self.zoom_slider.value() - 8)))
        btn_z_out.setFixedWidth(20)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 120)
        self.zoom_slider.setValue(42)
        self.zoom_slider.setFixedWidth(74)
        self.zoom_slider.setToolTip("Phóng to / Thu nhỏ thang thời gian")
        self.zoom_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 3px; background: #2c2f40; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #f43f5e; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #f43f5e; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }"
        )
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        btn_z_in = _btn("+", None, tip="Phóng to timeline", slot=lambda: self.zoom_slider.setValue(min(120, self.zoom_slider.value() + 8)))
        btn_z_in.setFixedWidth(20)

        tb.addWidget(btn_z_out)
        tb.addWidget(self.zoom_slider)
        tb.addWidget(btn_z_in)
        root.addWidget(tb_frame)

        # ===== KHU VỰC TRACK HEADERS (TRÁI, KÉO ĐỔI RỘNG) + TIMELINE CANVAS (PHẢI) =====
        self.header_splitter = ProSplitter(Qt.Orientation.Horizontal)
        self.header_splitter.setHandleWidth(6)

        self.headers_panel = QFrame()
        self.headers_panel.setMinimumWidth(95)
        self.headers_panel.setMaximumWidth(320)
        self.headers_panel.setStyleSheet("QFrame { background-color: #111218; border: 1px solid #262936; }")
        self.headers_layout = QVBoxLayout(self.headers_panel)
        self.headers_layout.setContentsMargins(0, 0, 0, 0)
        self.headers_layout.setSpacing(0)

        self.headers_scroll = QScrollArea()
        self.headers_scroll.setWidgetResizable(True)
        self.headers_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.headers_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.headers_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.headers_scroll.setMinimumWidth(95)
        self.headers_scroll.setMaximumWidth(320)
        self.headers_scroll.setWidget(self.headers_panel)

        self.canvas = _TracksCanvas()
        self.canvas.tracks = self.tracks
        self.canvas.active_track_id = "V1"
        self.canvas.playhead_moved.connect(self.playhead_seeked.emit)
        self.canvas.track_selected.connect(lambda _: self._rebuild_headers())

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setMinimumHeight(44)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scroll.setWidget(self.canvas)
        self.scroll.setStyleSheet("QScrollArea { border: 1px solid #262936; background-color: #15161d; }")

        # Đồng bộ cuộn dọc giữa cột tên Tracks và vùng vẽ Tracks
        self.scroll.verticalScrollBar().valueChanged.connect(self.headers_scroll.verticalScrollBar().setValue)
        self.headers_scroll.verticalScrollBar().valueChanged.connect(self.scroll.verticalScrollBar().setValue)

        self.header_splitter.addWidget(self.headers_scroll)
        self.header_splitter.addWidget(self.scroll)
        self.header_splitter.setStretchFactor(0, 0)
        self.header_splitter.setStretchFactor(1, 1)
        self.header_splitter.setSizes([155, 800])
        self.header_splitter.splitterMoved.connect(self._on_header_splitter_moved)
        self.header_splitter.handle_double_clicked.connect(lambda: self.set_header_width(155))
        root.addWidget(self.header_splitter, 1)

        self._rebuild_headers()
        self.canvas.sync_size()

    def set_header_width(self, px: int) -> None:
        w = max(95, min(320, int(px)))
        sizes = self.header_splitter.sizes()
        total = max(400, sum(sizes) if len(sizes) == 2 else 955)
        self.header_splitter.setSizes([w, max(200, total - w)])
        self.header_width_changed.emit(w)

    def header_width(self) -> int:
        sizes = self.header_splitter.sizes()
        return sizes[0] if sizes else 155

    def _on_header_splitter_moved(self, _pos: int, _idx: int) -> None:
        sizes = self.header_splitter.sizes()
        if sizes:
            self.header_width_changed.emit(sizes[0])

    # --- Chiều cao track (Cao / Thấp) ---
    def set_track_height(self, px: int) -> None:
        clamped = max(16, min(56, int(px)))
        self.canvas.track_h = clamped
        if self.height_slider.value() != clamped:
            self.height_slider.blockSignals(True)
            self.height_slider.setValue(clamped)
            self.height_slider.blockSignals(False)
        self._rebuild_headers()
        self.canvas.sync_size()

    def adjust_track_height(self, delta: int) -> None:
        self.set_track_height(self.canvas.track_h + delta)

    # --- Undo / Redo ---
    def _push_undo(self) -> None:
        self._undo_stack.append(copy.deepcopy(self.tracks))
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(copy.deepcopy(self.tracks))
        self.tracks = self._undo_stack.pop()
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()
        self.tracks_changed.emit()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(copy.deepcopy(self.tracks))
        self.tracks = self._redo_stack.pop()
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()
        self.tracks_changed.emit()

    # --- Đồng bộ với VideoPlayer & ReviewScript ---
    def set_duration_ms(self, dur_ms: int) -> None:
        self.canvas.duration_ms = max(10_000, int(dur_ms))
        self.canvas.sync_size()

    def set_playhead_ms(self, pos_ms: int) -> None:
        self.canvas.playhead_ms = max(0, int(pos_ms))
        self.canvas.update()

    def load_video_clip(self, name: str, duration_ms: int) -> None:
        dur = max(1000, int(duration_ms))
        self.set_duration_ms(dur)
        v1 = self._find_track("V1")
        a1 = self._find_track("A1")
        if v1:
            v1.clips = [TimelineClip(clip_id=self._next_clip_id(), label=name, start_ms=0, end_ms=dur)]
        if a1:
            a1.clips = [TimelineClip(clip_id=self._next_clip_id(), label=f"Audio · {name}", start_ms=0, end_ms=dur)]
        self.canvas.sync_size()

    def load_subtitle_clips(self, items: list[tuple[int, int, str]]) -> None:
        t1 = self._find_track("T1")
        if not t1:
            return
        t1.clips = [
            TimelineClip(clip_id=self._next_clip_id(), label=lbl[:24], start_ms=s, end_ms=max(s + 300, e))
            for s, e, lbl in items
        ]
        self.canvas.sync_size()

    # --- Thao tác clip & track ---
    def _next_clip_id(self) -> str:
        cid = f"clip_{self._clip_counter}"
        self._clip_counter += 1
        return cid

    def _find_track(self, track_id: str) -> TimelineTrack | None:
        for t in self.tracks:
            if t.track_id == track_id:
                return t
        return None

    def _selected_track_and_clip(self) -> tuple[TimelineTrack | None, TimelineClip | None]:
        t = self._find_track(self.canvas.active_track_id) or (self.tracks[0] if self.tracks else None)
        if not t:
            return None, None
        for c in t.clips:
            if c.clip_id == self.canvas.selected_clip_id:
                return t, c
        return t, (t.clips[0] if t.clips else None)

    def split_selected_clip(self) -> bool:
        track, clip = self._selected_track_and_clip()
        if not track or not clip:
            return False
        pos = self.canvas.playhead_ms
        if not (clip.start_ms + 150 < pos < clip.end_ms - 150):
            return False
        self._push_undo()
        right = TimelineClip(
            clip_id=self._next_clip_id(),
            label=f"{clip.label} (2)",
            start_ms=pos,
            end_ms=clip.end_ms,
            muted=clip.muted,
            group_id=clip.group_id,
        )
        clip.end_ms = pos
        idx = track.clips.index(clip)
        track.clips.insert(idx + 1, right)
        self.canvas.selected_clip_id = right.clip_id
        self.canvas.update()
        self.tracks_changed.emit()
        return True

    def duplicate_selected_clip(self) -> bool:
        track, clip = self._selected_track_and_clip()
        if not track or not clip:
            return False
        self._push_undo()
        dur = clip.duration_ms
        dup = TimelineClip(
            clip_id=self._next_clip_id(),
            label=f"{clip.label} (bản sao)",
            start_ms=clip.end_ms,
            end_ms=clip.end_ms + dur,
            muted=clip.muted,
        )
        track.clips.append(dup)
        self.canvas.selected_clip_id = dup.clip_id
        self.canvas.duration_ms = max(self.canvas.duration_ms, dup.end_ms + 2000)
        self.canvas.sync_size()
        self.tracks_changed.emit()
        return True

    def copy_or_paste_clip(self) -> None:
        track, clip = self._selected_track_and_clip()
        if clip is not None and self._clipboard is None:
            self._clipboard = copy.deepcopy(clip)
            return
        if self._clipboard is not None and track is not None:
            self._push_undo()
            dur = self._clipboard.duration_ms
            pasted = TimelineClip(
                clip_id=self._next_clip_id(),
                label=self._clipboard.label,
                start_ms=self.canvas.playhead_ms,
                end_ms=self.canvas.playhead_ms + dur,
                muted=self._clipboard.muted,
            )
            track.clips.append(pasted)
            self.canvas.selected_clip_id = pasted.clip_id
            self.canvas.sync_size()
            self.tracks_changed.emit()

    def add_marker_at_playhead(self) -> None:
        if self.canvas.playhead_ms not in self.canvas.markers_ms:
            self.canvas.markers_ms.append(self.canvas.playhead_ms)
            self.canvas.update()

    def group_active_track_clips(self) -> None:
        track, _ = self._selected_track_and_clip()
        if not track or len(track.clips) < 2:
            return
        self._push_undo()
        gid = f"grp_{track.track_id}"
        for c in track.clips:
            c.group_id = gid
        self.canvas.update()

    def ungroup_active_track_clips(self) -> None:
        track, _ = self._selected_track_and_clip()
        if not track:
            return
        self._push_undo()
        for c in track.clips:
            c.group_id = ""
        self.canvas.update()

    def close_gaps_active_track(self) -> None:
        track, _ = self._selected_track_and_clip()
        if not track or not track.clips:
            return
        self._push_undo()
        track.clips.sort(key=lambda c: c.start_ms)
        cursor = 0
        for c in track.clips:
            dur = c.duration_ms
            c.start_ms = cursor
            c.end_ms = cursor + dur
            cursor = c.end_ms
        self.canvas.sync_size()
        self.tracks_changed.emit()

    def toggle_mute_selected(self) -> None:
        track, clip = self._selected_track_and_clip()
        if not track:
            return
        self._push_undo()
        if clip is not None and clip.clip_id == self.canvas.selected_clip_id:
            clip.muted = not clip.muted
        else:
            track.muted = not track.muted
        self._rebuild_headers()
        self.canvas.update()

    def load_text_layers(self, layers: list[object]) -> None:
        """Đồng bộ danh sách TextLayer từ Text Studio lên các làn T1, T2, T3... màu tím trên Timeline."""
        # Giữ nguyên các track Video / Audio hiện có, cập nhật các track Text (kind == 'T')
        non_text = [t for t in self.tracks if t.kind != "T"]
        by_tid: dict[str, list[TimelineClip]] = {}
        for idx, ly in enumerate(layers):
            tid = str(getattr(ly, "track_id", "") or "T1")
            if not tid.startswith("T"):
                tid = "T1"
            snippet = str(getattr(ly, "text", "") or getattr(ly, "name", f"Text {idx + 1}")).replace("\n", " ")[:28]
            by_tid.setdefault(tid, []).append(
                TimelineClip(
                    clip_id=str(getattr(ly, "layer_id", f"txt_{idx}")),
                    label=snippet or f"Text {idx + 1}",
                    start_ms=int(getattr(ly, "start_ms", 0)),
                    end_ms=max(int(getattr(ly, "start_ms", 0)) + 200, int(getattr(ly, "end_ms", 5000))),
                    muted=not bool(getattr(ly, "visible", True)),
                    group_id=str(getattr(ly, "group_id", "")),
                )
            )
        if not by_tid:
            by_tid["T1"] = []

        text_tracks = [
            TimelineTrack(track_id=tid, kind="T", name=f"{tid} Văn bản", clips=clips)
            for tid, clips in sorted(by_tid.items())
        ]
        self.tracks = text_tracks + non_text
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

    def delete_selected_clip(self) -> bool:
        track, clip = self._selected_track_and_clip()
        if not track or not clip:
            return False
        self._push_undo()
        track.clips = [c for c in track.clips if c.clip_id != clip.clip_id]
        self.canvas.selected_clip_id = ""
        self.canvas.update()
        self.tracks_changed.emit()
        return True

    def add_track(self, kind: str) -> TimelineTrack:
        self._push_undo()
        count = sum(1 for t in self.tracks if t.kind == kind) + 1
        label_map = {"V": "Video", "A": "Audio", "T": "Phụ đề"}
        tid = f"{kind}{count}"
        new_track = TimelineTrack(track_id=tid, kind=kind, name=f"{tid} {label_map.get(kind, '')}")
        self.tracks.append(new_track)
        self.canvas.active_track_id = tid
        self._rebuild_headers()
        self.canvas.sync_size()
        self.tracks_changed.emit()
        return new_track

    def _move_track(self, idx: int, delta: int) -> None:
        target = idx + delta
        if 0 <= target < len(self.tracks):
            self._push_undo()
            self.tracks[idx], self.tracks[target] = self.tracks[target], self.tracks[idx]
            self._rebuild_headers()
            self.canvas.update()

    def _remove_track(self, idx: int) -> None:
        if len(self.tracks) <= 1:
            return
        self._push_undo()
        self.tracks.pop(idx)
        self._rebuild_headers()
        self.canvas.sync_size()

    def _toggle_track_mute(self, idx: int) -> None:
        if 0 <= idx < len(self.tracks):
            self._push_undo()
            self.tracks[idx].muted = not self.tracks[idx].muted
            self._rebuild_headers()
            self.canvas.update()

    def _on_snap_toggled(self, checked: bool) -> None:
        self.canvas.snap_enabled = checked

    def _on_zoom_changed(self, value: int) -> None:
        self.canvas.px_per_sec = float(value)
        self.canvas.sync_size()

    def fit_to_view(self) -> None:
        vw = max(400, self.scroll.viewport().width() - 30)
        total_sec = max(5.0, self.canvas.duration_ms / 1000.0)
        px_per_sec = max(10, min(120, int(vw / total_sec)))
        self.zoom_slider.setValue(px_per_sec)

    def _rebuild_headers(self) -> None:
        while self.headers_layout.count():
            item = self.headers_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        hdr_top = QLabel("  Tracks")
        hdr_top.setFixedHeight(_TracksCanvas.RULER_H)
        hdr_top.setStyleSheet("color: #8e95ab; font-weight: 600; font-size: 11px; border-bottom: 1px solid #262936;")
        self.headers_layout.addWidget(hdr_top)

        for idx, tr in enumerate(self.tracks):
            row = QFrame()
            row.setFixedHeight(self.canvas.track_h)
            is_act = tr.track_id == self.canvas.active_track_id
            bg = "rgba(244, 63, 94, 0.14)" if is_act else "#14151c"
            border_l = "3px solid #f43f5e" if is_act else "3px solid transparent"
            row.setStyleSheet(
                f"QFrame {{ background-color: {bg}; border-left: {border_l}; border-bottom: 1px solid #262936; }}"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 0, 3, 0)
            rl.setSpacing(1)

            lbl = QLabel(f"• {tr.name}")
            lbl.setStyleSheet(
                "color: #fb7185; font-size: 11px; font-weight: 600; border: none; background: transparent;"
            )
            rl.addWidget(lbl, 1)

            for ico_name, ico_col, tip, fn in [
                ("volume_off" if tr.muted else "volume_on", "#fb7185" if tr.muted else "#8e95ab", "Tắt/bật tiếng track", lambda _=False, i=idx: self._toggle_track_mute(i)),
                ("arrow_up", "#8e95ab", "Đưa track lên", lambda _=False, i=idx: self._move_track(i, -1)),
                ("arrow_down", "#8e95ab", "Đưa track xuống", lambda _=False, i=idx: self._move_track(i, 1)),
                ("close_x", "#8e95ab", "Xóa track", lambda _=False, i=idx: self._remove_track(i)),
            ]:
                b = QPushButton()
                b.setIcon(make_svg_icon(ico_name, ico_col, 11))
                b.setIconSize(QSize(11, 11))
                b.setToolTip(tip)
                b.setFixedSize(17, 17)
                b.setStyleSheet(
                    "QPushButton { border: none; background: transparent; padding: 0; border-radius: 3px; }"
                    "QPushButton:hover { background-color: #292c3d; }"
                )
                b.clicked.connect(fn)
                rl.addWidget(b)

            self.headers_layout.addWidget(row)

        self.headers_layout.addStretch()
