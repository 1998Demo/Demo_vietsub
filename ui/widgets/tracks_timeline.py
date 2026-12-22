from __future__ import annotations

import copy
from dataclasses import dataclass, field

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)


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
    """Vùng vẽ thước thời gian (ruler), các làn Track, clip và đầu phát (playhead) đỏ-trắng."""

    playhead_moved = Signal(int)
    clip_selected = Signal(str, str)  # (track_id, clip_id)
    track_selected = Signal(str)

    RULER_H = 26
    TRACK_H = 44

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks: list[TimelineTrack] = []
        self.duration_ms: int = 30_000
        self.playhead_ms: int = 0
        self.px_per_sec: float = 42.0
        self.snap_enabled: bool = True
        self.markers_ms: list[int] = []
        self.active_track_id: str = ""
        self.selected_clip_id: str = ""
        self._dragging_playhead = False
        self._dragging_clip: tuple[TimelineTrack, TimelineClip, int] | None = None
        self.setMinimumHeight(self.RULER_H + self.TRACK_H * 3 + 6)

    def sync_size(self) -> None:
        total_sec = max(30, int(self.duration_ms / 1000) + 5)
        w = max(700, int(total_sec * self.px_per_sec) + 40)
        h = self.RULER_H + max(3, len(self.tracks)) * self.TRACK_H + 6
        self.setMinimumSize(w, h)
        self.resize(w, h)
        self.update()

    def _ms_to_x(self, ms: int) -> int:
        return int(round((ms / 1000.0) * self.px_per_sec))

    def _x_to_ms(self, x: float) -> int:
        return max(0, int(round((x / max(1.0, self.px_per_sec)) * 1000.0)))

    def _clip_color(self, kind: str, muted: bool) -> QColor:
        if muted:
            return QColor("#3f3a4d")
        return {
            "T": QColor("#7c3aed"),
            "V": QColor("#2563eb"),
            "A": QColor("#0d9488"),
        }.get(kind, QColor("#6d28d9"))

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Nền tổng thể
        p.fillRect(0, 0, w, h, QColor("#181920"))

        # Thước thời gian (Ruler)
        p.fillRect(0, 0, w, self.RULER_H, QColor("#14151b"))
        p.setPen(QColor("#2c2f3b"))
        p.drawLine(0, self.RULER_H - 1, w, self.RULER_H - 1)

        step_sec = 1 if self.px_per_sec >= 32 else (2 if self.px_per_sec >= 16 else 5)
        total_sec = max(30, int(self.duration_ms / 1000) + 5)
        font = QFont("Consolas", 8)
        p.setFont(font)
        for sec in range(0, total_sec + 1, step_sec):
            x = self._ms_to_x(sec * 1000)
            p.setPen(QColor("#3c4050"))
            p.drawLine(x, self.RULER_H - 7, x, self.RULER_H - 1)
            p.setPen(QColor("#9aa0b4"))
            p.drawText(x + 3, 15, _fmt_ruler_sec(sec))

        # Markers trên thước
        for m_ms in self.markers_ms:
            mx = self._ms_to_x(m_ms)
            p.setBrush(QColor("#f59e0b"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(mx - 3, self.RULER_H - 9, 6, 6)

        # Vẽ từng Track & Clip
        clip_font = QFont("Segoe UI", 9)
        p.setFont(clip_font)
        for idx, track in enumerate(self.tracks):
            y = self.RULER_H + idx * self.TRACK_H
            row_bg = QColor("#1f212a") if track.track_id == self.active_track_id else QColor("#1a1c24")
            p.fillRect(0, y, w, self.TRACK_H, row_bg)
            p.setPen(QColor("#2a2d3a"))
            p.drawLine(0, y + self.TRACK_H - 1, w, y + self.TRACK_H - 1)

            for clip in track.clips:
                x1 = self._ms_to_x(clip.start_ms)
                x2 = max(x1 + 14, self._ms_to_x(clip.end_ms))
                rect = QRect(x1, y + 6, x2 - x1, self.TRACK_H - 12)
                is_sel = clip.clip_id == self.selected_clip_id
                fill = self._clip_color(track.kind, clip.muted or track.muted)
                p.setBrush(fill)
                p.setPen(QPen(QColor("#f43f5e") if is_sel else QColor("#4c4663"), 2 if is_sel else 1))
                p.drawRoundedRect(rect, 6, 6)

                p.setPen(QColor("#ffffff"))
                title = f"🔇 {clip.label}" if (clip.muted or track.muted) else clip.label
                if clip.group_id:
                    title = f"📦 {title}"
                p.drawText(rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)

        # Playhead đỏ-trắng xuyên suốt các track
        px = self._ms_to_x(self.playhead_ms)
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.drawLine(px, self.RULER_H - 6, px, h)
        p.setBrush(QColor("#f43f5e"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(px - 5, self.RULER_H - 13, 10, 11, 2, 2)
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

        track_idx = int((y - self.RULER_H) // self.TRACK_H)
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
                # Bám dính vào đầu phát hoặc mép các clip lân cận trong khoảng ±250ms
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
            self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging_playhead = False
        self._dragging_clip = None


class TracksTimelineWidget(QWidget):
    """Bảng điều khiển & hiển thị Tracks đa lớp (T1 Phụ đề, V1 Video, A1 Audio) đồng bộ VideoTimelinePlayer."""

    playhead_seeked = Signal(int)
    tracks_changed = Signal()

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
        root.setSpacing(4)

        # ===== THANH CÔNG CỤ ĐIỀU KHIỂN TRACKS (đúng thứ tự ảnh mẫu) =====
        tb_frame = QFrame()
        tb_frame.setObjectName("TracksToolbar")
        tb_frame.setStyleSheet(
            "QFrame#TracksToolbar { background-color: #16171e; border: 1px solid #2a2d3a; border-radius: 8px; padding: 3px 6px; }"
            "QPushButton { background-color: #222430; border: 1px solid #323546; border-radius: 6px; padding: 4px 8px; font-size: 11px; color: #e2e4f0; }"
            "QPushButton:hover { background-color: #2d3040; border-color: #525773; }"
            "QPushButton:checked { background-color: rgba(244, 63, 94, 0.25); border-color: #f43f5e; color: #ffffff; }"
        )
        tb = QHBoxLayout(tb_frame)
        tb.setContentsMargins(2, 2, 2, 2)
        tb.setSpacing(4)

        btn_undo = QPushButton("↶")
        btn_undo.setToolTip("Hoàn tác (Undo)")
        btn_undo.clicked.connect(self.undo)

        btn_redo = QPushButton("↷")
        btn_redo.setToolTip("Làm lại (Redo)")
        btn_redo.clicked.connect(self.redo)

        btn_split = QPushButton("✂ Tách")
        btn_split.setToolTip("Tách clip đang chọn tại vị trí đầu phát")
        btn_split.clicked.connect(self.split_selected_clip)

        btn_dup = QPushButton("Nhân đôi")
        btn_dup.setToolTip("Nhân đôi clip đang chọn")
        btn_dup.clicked.connect(self.duplicate_selected_clip)

        btn_paste = QPushButton("📋")
        btn_paste.setToolTip("Sao chép / Dán clip tại đầu phát")
        btn_paste.clicked.connect(self.copy_or_paste_clip)

        btn_marker = QPushButton("📌")
        btn_marker.setToolTip("Đánh dấu mốc tại vị trí đầu phát")
        btn_marker.clicked.connect(self.add_marker_at_playhead)

        btn_group = QPushButton("Gộp")
        btn_group.setToolTip("Gộp các clip trên track đang chọn")
        btn_group.clicked.connect(self.group_active_track_clips)

        btn_ungroup = QPushButton("Tách nhóm")
        btn_ungroup.setToolTip("Tách nhóm clip")
        btn_ungroup.clicked.connect(self.ungroup_active_track_clips)

        btn_ripple = QPushButton("⇥ Khép trống")
        btn_ripple.setToolTip("Xóa toàn bộ khoảng trống giữa các clip trên track đang chọn")
        btn_ripple.clicked.connect(self.close_gaps_active_track)

        btn_mute = QPushButton("🔇 Tắt âm")
        btn_mute.setToolTip("Tắt/bật tiếng clip hoặc track đang chọn")
        btn_mute.clicked.connect(self.toggle_mute_selected)

        btn_del = QPushButton("🗑")
        btn_del.setToolTip("Xóa clip đang chọn")
        btn_del.setStyleSheet(
            "QPushButton { background-color: rgba(190, 18, 60, 0.25); border: 1px solid #be123c; color: #fda4af; border-radius: 6px; padding: 4px 8px; }"
            "QPushButton:hover { background-color: rgba(190, 18, 60, 0.45); }"
        )
        btn_del.clicked.connect(self.delete_selected_clip)

        btn_add_v = QPushButton("+V")
        btn_add_v.setToolTip("Thêm track Video mới")
        btn_add_v.clicked.connect(lambda: self.add_track("V"))

        btn_add_a = QPushButton("+A")
        btn_add_a.setToolTip("Thêm track Audio mới")
        btn_add_a.clicked.connect(lambda: self.add_track("A"))

        btn_add_t = QPushButton("+T")
        btn_add_t.setToolTip("Thêm track Phụ đề / Text mới")
        btn_add_t.clicked.connect(lambda: self.add_track("T"))

        self.btn_snap = QPushButton("🧲")
        self.btn_snap.setCheckable(True)
        self.btn_snap.setChecked(True)
        self.btn_snap.setToolTip("Bật/tắt chế độ bám dính (Magnetic Snap)")
        self.btn_snap.toggled.connect(self._on_snap_toggled)

        for b in (
            btn_undo,
            btn_redo,
            btn_split,
            btn_dup,
            btn_paste,
            btn_marker,
            btn_group,
            btn_ungroup,
            btn_ripple,
            btn_mute,
            btn_del,
            btn_add_v,
            btn_add_a,
            btn_add_t,
            self.btn_snap,
        ):
            tb.addWidget(b)

        tb.addStretch()

        btn_fit = QPushButton("Fit")
        btn_fit.setToolTip("Thu gọn toàn bộ thời lượng vừa khung nhìn")
        btn_fit.clicked.connect(self.fit_to_view)

        btn_z_out = QPushButton("−")
        btn_z_out.setFixedWidth(24)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 120)
        self.zoom_slider.setValue(42)
        self.zoom_slider.setFixedWidth(95)
        self.zoom_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #2c2f3b; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #f43f5e; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #f43f5e; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }"
        )
        btn_z_in = QPushButton("+")
        btn_z_in.setFixedWidth(24)

        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        btn_z_out.clicked.connect(lambda: self.zoom_slider.setValue(max(10, self.zoom_slider.value() - 8)))
        btn_z_in.clicked.connect(lambda: self.zoom_slider.setValue(min(120, self.zoom_slider.value() + 8)))

        tb.addWidget(btn_fit)
        tb.addWidget(btn_z_out)
        tb.addWidget(self.zoom_slider)
        tb.addWidget(btn_z_in)
        root.addWidget(tb_frame)

        # ===== KHU VỰC HIỂN THỊ TRACK HEADERS (TRÁI) + TIMELINE CANVAS (PHẢI) =====
        body_row = QHBoxLayout()
        body_row.setSpacing(0)

        self.headers_panel = QFrame()
        self.headers_panel.setFixedWidth(138)
        self.headers_panel.setStyleSheet("QFrame { background-color: #14151b; border: 1px solid #2a2d3a; }")
        self.headers_layout = QVBoxLayout(self.headers_panel)
        self.headers_layout.setContentsMargins(0, 0, 0, 0)
        self.headers_layout.setSpacing(0)

        self.canvas = _TracksCanvas()
        self.canvas.tracks = self.tracks
        self.canvas.active_track_id = "V1"
        self.canvas.playhead_moved.connect(self.playhead_seeked.emit)
        self.canvas.track_selected.connect(lambda _: self._rebuild_headers())

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFixedHeight(176)
        self.scroll.setWidget(self.canvas)
        self.scroll.setStyleSheet("QScrollArea { border: 1px solid #2a2d3a; background-color: #181920; }")

        body_row.addWidget(self.headers_panel)
        body_row.addWidget(self.scroll, 1)
        root.addLayout(body_row)

        self._rebuild_headers()
        self.canvas.sync_size()

    # --- Quản lý trạng thái Undo/Redo ---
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

    # --- Các thao tác nút điều khiển Tracks ---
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
        hdr_top.setStyleSheet("color: #9aa0b4; font-weight: 600; font-size: 11px; border-bottom: 1px solid #2a2d3a;")
        self.headers_layout.addWidget(hdr_top)

        for idx, tr in enumerate(self.tracks):
            row = QFrame()
            row.setFixedHeight(_TracksCanvas.TRACK_H)
            is_act = tr.track_id == self.canvas.active_track_id
            bg = "rgba(190, 18, 60, 0.22)" if is_act else "#16171e"
            border_l = "3px solid #f43f5e" if is_act else "3px solid transparent"
            row.setStyleSheet(
                f"QFrame {{ background-color: {bg}; border-left: {border_l}; border-bottom: 1px solid #2a2d3a; }}"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 2, 4, 2)
            rl.setSpacing(2)

            lbl = QLabel(f"• {tr.name}")
            lbl.setStyleSheet("color: #f43f5e; font-size: 11px; font-weight: 600; border: none; background: transparent;")
            rl.addWidget(lbl, 1)

            for txt, tip, fn in [
                ("🔇" if tr.muted else "🔊", "Tắt/bật tiếng track", lambda _=False, i=idx: self._toggle_track_mute(i)),
                ("↑", "Đưa track lên", lambda _=False, i=idx: self._move_track(i, -1)),
                ("↓", "Đưa track xuống", lambda _=False, i=idx: self._move_track(i, 1)),
                ("×", "Xóa track", lambda _=False, i=idx: self._remove_track(i)),
            ]:
                b = QPushButton(txt)
                b.setToolTip(tip)
                b.setFixedSize(18, 18)
                b.setStyleSheet("QPushButton { border: none; background: transparent; color: #8c92a8; font-size: 10px; padding: 0; } QPushButton:hover { color: #ffffff; }")
                b.clicked.connect(fn)
                rl.addWidget(b)

            self.headers_layout.addWidget(row)

        self.headers_layout.addStretch()
