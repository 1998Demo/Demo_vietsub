from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from core.hv_tracks import AutoTrackCue, extract_audio_waveform_peaks, speaker_color_hex
from core.timeline_controller import (
    TIMELINE_PURPLE_THEME,
    TRACK_COLORS,
    TimelineController,
)
from core.timeline_media import TimelineMediaData, TimelineMediaLoader
from core.timeline_sync import bounds as sync_bounds
from core.timeline_sync import voice_range as sync_voice_range
from ui.icons import make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.compact_ui import make_horizontal_scroll_strip
from ui.widgets.resizable_panels import ProSplitter


class _ResettableSlider(QSlider):
    """Thanh trượt hỗ trợ nhấp đúp để đặt lại giá trị mặc định."""

    def __init__(self, orientation: Qt.Orientation, default_value: int, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._default_value = int(default_value)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.setValue(self._default_value)
        event.accept()


@dataclass
class TimelineClip:
    clip_id: str
    label: str
    start_ms: int
    end_ms: int
    muted: bool = False
    group_id: str = ""
    source_in_ms: int = 0
    source_out_ms: int = 0
    source_path: str = ""
    has_embedded_audio: bool = True
    volume: float = 1.0  # 0.0..2.0
    speed: float = 1.0
    # Liên kết Auto-Tracks (Phụ đề <-> Giọng lồng)
    cue_id: str = ""
    video_id: str = ""
    speaker_id: str = ""
    source_text: str = ""
    translated_text: str = ""
    voice_id: str = ""
    color_hex: str = ""
    linked: bool = False  # Mặc định chỉnh sửa độc lập (§08), bật Link bằng Ctrl+L
    dirty_tts: bool = False
    warnings: list[str] = field(default_factory=list)
    delay_ms: int = 0
    orig_start_ms: int = 0
    orig_end_ms: int = 0
    waveform_peaks: list[float] = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return max(100, self.end_ms - self.start_ms)


@dataclass
class TimelineTrack:
    track_id: str
    kind: str  # "T" | "S" | "O" | "V" | "A"
    name: str
    muted: bool = False
    solo: bool = False
    locked: bool = False
    visible: bool = True
    collapsed: bool = False
    height_override: int = 0
    clips: list[TimelineClip] = field(default_factory=list)


# Thứ tự 10 track độc lập chuẩn DM Tool / CapCut PC (§02 & §13):
# T1 (Text) -> S1 (Phụ đề gốc) -> S2 (Phụ đề dịch) -> V1 (Video gốc) -> V2 (Lớp phủ) -> C1 (Che sub) -> F1 (Bộ lọc) -> A1 (Giọng AI) -> A2 (Âm thanh gốc) -> A3 (Nhạc nền)
_CAPCUT_TRACK_ORDER: dict[str, int] = {
    "T2": 8,
    "T1": 10,
    "S1": 20,
    "SUB_ORIG": 20,
    "S2": 30,
    "SUB_VI": 30,
    "V1": 40,
    "V2": 50,
    "O1": 50,
    "C1": 60,
    "M1": 60,
    "F1": 70,
    "A1": 80,
    "DUB_AI": 80,
    "A2": 90,
    "A3": 100,
}


def _track_sort_key(tr: TimelineTrack) -> tuple[int, str]:
    if tr.track_id in _CAPCUT_TRACK_ORDER:
        return (_CAPCUT_TRACK_ORDER[tr.track_id], tr.track_id)
    base = {"T": 12, "S": 25, "V": 45, "O": 52, "C": 62, "M": 62, "F": 72, "A": 85}.get(tr.kind, 99)
    return (base, tr.track_id)


def _fmt_ruler_sec(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m:02d}:{s:02d}"


class _TracksCanvas(QWidget):
    """Vùng vẽ thước thời gian (ruler), Combined Video+Audio Track (75% Filmstrip + 25% Cyan Waveform),
    Text Track, Audio Track theo phong cách Minimalist Dark Purple + Cyan và Playhead màu trắng."""

    playhead_moved = Signal(int)
    clip_selected = Signal(str, str)
    selection_changed = Signal(list)  # list[str] of selected clip_ids
    clip_double_clicked = Signal(str, str)
    clip_timing_changed = Signal(str, int, int)  # (clip_id, start_ms, end_ms)
    batch_move_committed = Signal(list, int)  # (list[clip_id], delta_ms)
    clip_volume_changed = Signal(str, float)  # (clip_id, volume 0..2)
    track_selected = Signal(str)
    audio_clip_action = Signal(str, str)  # (action_code, cue_id)
    context_menu_action = Signal(str, list)  # (action_code, list[clip_id])
    wheel_zoom_requested = Signal(int, float)  # (delta steps +1/-1, mouse_x_in_viewport)
    wheel_hscroll_requested = Signal(int)  # delta px

    RULER_H = 22

    def __init__(self, parent: QWidget | None = None, controller: TimelineController | None = None) -> None:
        super().__init__(parent)
        self.controller = controller or TimelineController()
        self.tracks: list[TimelineTrack] = []
        self.duration_ms: int = 30_000
        self.video_duration_ms: int = 0
        self.playhead_ms: int = 0
        self.track_h: int = 68  # Chiều cao Track Video+Audio hợp nhất mặc định 68px (60–80px)
        self.snap_enabled: bool = True
        self.markers_ms: list[int] = []
        self.active_track_id: str = "V1"
        self.selected_clip_id: str = ""
        self.selected_clip_ids: set[str] = set()
        self.linked_cue_id: str = ""
        self.solo_speaker_id: str = ""
        self.media_by_path: dict[str, TimelineMediaData] = {}
        self._dragging_playhead = False
        self._dragging_clip: tuple[TimelineTrack, TimelineClip, int] | None = None
        self._batch_drag_origins: dict[str, tuple[TimelineTrack, TimelineClip, int, int]] = {}
        self._batch_drag_delta_ms: int = 0
        self._drag_hud_pos: QPointF | None = None
        self._resizing_clip: tuple[TimelineTrack, TimelineClip, str] | None = None
        self._dragging_volume: tuple[TimelineClip, QRectF] | None = None
        self._snap_guide_ms: int | None = None
        # Trạng thái quét chuột chọn nhiều Clip (Marquee Box Selection · ngưỡng 4px)
        self._marquee_press_pos: QPointF | None = None
        self._marquee_cur_pos: QPointF | None = None
        self._marquee_active: bool = False
        self._marquee_additive: bool = False
        self._marquee_base_sel: set[str] = set()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(self.RULER_H + self.track_h + 24)

    def row_height_for(self, track: TimelineTrack) -> int:
        if track.collapsed:
            return 20
        if track.height_override >= 20:
            return track.height_override
        if track.track_id == "V1" or (track.kind == "V" and track.track_id != "V2"):
            return max(52, self.track_h)
        if track.kind == "A":
            return 40
        if track.kind == "S":
            return 32
        if track.kind == "T" or track.track_id == "V2" or track.kind == "O":
            return 30
        if track.kind in ("C", "M", "F"):
            return 28
        return 30

    def track_y_bounds(self, idx: int) -> tuple[int, int]:
        y = self.RULER_H
        for i in range(idx):
            y += self.row_height_for(self.tracks[i])
        h = self.row_height_for(self.tracks[idx]) if 0 <= idx < len(self.tracks) else self.track_h
        return y, h

    def track_at_y(self, y: float) -> int:
        cur = float(self.RULER_H)
        for idx, tr in enumerate(self.tracks):
            rh = float(self.row_height_for(tr))
            if cur <= y < cur + rh:
                return idx
            cur += rh
        return -1

    @property
    def px_per_sec(self) -> float:
        return self.controller.pixels_per_second

    @px_per_sec.setter
    def px_per_sec(self, value: float) -> None:
        base = max(1.0, self.controller.base_pixels_per_second)
        self.controller.zoom_factor = max(
            self.controller.MIN_ZOOM,
            min(self.controller.MAX_ZOOM, float(value) / base),
        )

    def sync_size(self) -> None:
        self.controller.project_duration_sec = max(10.0, self.duration_ms / 1000.0)
        parent_w = float(self.parentWidget().width()) if self.parentWidget() is not None else 0.0
        eff_vp = max(680.0, self.controller.viewport_width, parent_w)
        self.controller.viewport_width = eff_vp
        w = max(int(round(eff_vp)), int(round(self.controller.content_width)))
        total_h = self.RULER_H + sum(self.row_height_for(t) for t in self.tracks) + 6
        self.setMinimumSize(w, max(44, total_h))
        self.resize(w, max(44, total_h))
        self.update()

    def _ms_to_x(self, ms: int) -> int:
        return int(round(self.controller.time_to_canvas_x(ms / 1000.0)))

    def _x_to_ms(self, x: float) -> int:
        return max(0, int(round((x / max(1.0, self.controller.pixels_per_second)) * 1000.0)))

    def _media_for(self, clip: TimelineClip) -> TimelineMediaData | None:
        if not clip.source_path:
            return None
        key = str(Path(clip.source_path).resolve()) if clip.source_path else ""
        return self.media_by_path.get(key) or self.media_by_path.get(clip.source_path)

    # ------------------------------------------------------------------
    # Paint (Viewport-culled Filmstrip 75% + Cyan Waveform 25% + Red #FF1744)
    # ------------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        vis_rect = event.rect()
        vis_left = max(0, vis_rect.left() - 60)
        vis_right = min(w, vis_rect.right() + 60)

        # Nền Dark Purple tối giản theo bảng màu chuẩn
        p.fillRect(vis_rect, QColor(TIMELINE_PURPLE_THEME["timeline_bg"]))

        # 1. Thước thời gian phía trên (Ruler) — tự động tính khoảng chia chống chồng chữ
        p.fillRect(QRect(vis_left, 0, max(1, vis_right - vis_left), self.RULER_H), QColor(TIMELINE_PURPLE_THEME["toolbar_bg"]))
        p.setPen(QColor(TIMELINE_PURPLE_THEME["border"]))
        p.drawLine(vis_left, self.RULER_H - 1, vis_right, self.RULER_H - 1)

        major_step, minor_step = self.controller.compute_ruler_step(min_label_spacing_px=76.0)
        start_t = max(0.0, (self._x_to_ms(vis_left) / 1000.0) - major_step)
        max_sec = max(self.controller.project_duration_sec + major_step, (self._x_to_ms(vis_right) / 1000.0) + major_step)
        first_major_idx = max(0, int(start_t // major_step))
        last_major_idx = int(max_sec // major_step) + 1

        p.setFont(QFont("Consolas", 8))
        for idx in range(first_major_idx, last_major_idx + 1):
            t_sec = idx * major_step
            x = self._ms_to_x(int(round(t_sec * 1000.0)))
            if vis_left - 40 <= x <= vis_right + 40:
                p.setPen(QColor("#4B4261"))
                p.drawLine(x, self.RULER_H - 7, x, self.RULER_H - 1)
                p.setPen(QColor(TIMELINE_PURPLE_THEME["text_secondary"]))
                lbl = f"{t_sec:.1f}s" if major_step < 1.0 else _fmt_ruler_sec(int(round(t_sec)))
                p.drawText(x + 4, 13, lbl)
            if minor_step > 0.0:
                sub_count = int(round(major_step / minor_step))
                for s_i in range(1, sub_count):
                    st = t_sec + s_i * minor_step
                    sx = self._ms_to_x(int(round(st * 1000.0)))
                    if vis_left <= sx <= vis_right:
                        p.setPen(QColor(TIMELINE_PURPLE_THEME["grid_line"]))
                        p.drawLine(sx, self.RULER_H - 4, sx, self.RULER_H - 1)

        for m_ms in self.markers_ms:
            mx = self._ms_to_x(m_ms)
            if vis_left <= mx <= vis_right:
                p.setBrush(QColor("#F59E0B"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(mx - 3, self.RULER_H - 8, 6, 6)

        # 2. Vẽ từng làn Track & Clip (chỉ vẽ vùng đang hiển thị trên viewport)
        any_solo = any(t.solo for t in self.tracks)
        cur_y = self.RULER_H
        for track in self.tracks:
            rh = self.row_height_for(track)
            row_bg = QColor("#1B1429") if track.track_id == self.active_track_id else QColor(TIMELINE_PURPLE_THEME["track_bg"])
            p.fillRect(QRect(vis_left, cur_y, max(1, vis_right - vis_left), rh), row_bg)
            p.setPen(QColor(TIMELINE_PURPLE_THEME["border"]))
            p.drawLine(vis_left, cur_y + rh - 1, vis_right, cur_y + rh - 1)

            pad_y = 3 if track.kind == "V" else 2
            track_eff_muted = track.muted or (any_solo and not track.solo)
            for clip in track.clips:
                x1 = self._ms_to_x(clip.start_ms)
                x2 = max(x1 + 14, self._ms_to_x(clip.end_ms))
                if x2 < vis_left or x1 > vis_right:
                    continue

                rect = QRectF(float(x1), float(cur_y + pad_y), float(x2 - x1), float(max(12, rh - pad_y * 2)))
                is_sel = (
                    (clip.clip_id in self.selected_clip_ids)
                    or (clip.clip_id == self.selected_clip_id)
                    or (bool(self.linked_cue_id) and clip.cue_id == self.linked_cue_id)
                )
                speaker_muted = bool(self.solo_speaker_id) and bool(clip.speaker_id) and (clip.speaker_id != self.solo_speaker_id)
                is_muted = clip.muted or track_eff_muted or speaker_muted or (not track.visible)

                if track.kind == "V":
                    self._paint_combined_video_clip(p, clip, rect, vis_left, vis_right, is_sel, is_muted)
                elif track.kind == "A":
                    self._paint_audio_clip(p, clip, rect, vis_left, vis_right, is_sel, is_muted)
                else:
                    self._paint_text_clip(p, clip, rect, is_sel, is_muted)

            cur_y += rh

        # 2.5 Đường căn chỉnh thông minh (Smart Alignment Guide) khi kéo/snap Clip
        if self._snap_guide_ms is not None:
            gx = float(self._ms_to_x(self._snap_guide_ms))
            if vis_left - 4 <= gx <= vis_right + 4:
                p.setPen(QPen(QColor("#22D3EE"), 1.2, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(gx, float(self.RULER_H)), QPointF(gx, float(h)))

        # 2.55 Vạch ranh giới cuối Video thực (KHÔNG giấu clip vượt biên)
        if self.video_duration_ms > 0:
            bx = float(self._ms_to_x(self.video_duration_ms))
            if vis_left - 4 <= bx <= vis_right + 4:
                p.setPen(QPen(QColor("#EF4444"), 1.5, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(bx, float(self.RULER_H)), QPointF(bx, float(h)))

        # 2.6 Khung quét chuột chọn nhiều Clip (Marquee Box Selection - Tím chủ đạo)
        if self._marquee_active and self._marquee_press_pos is not None and self._marquee_cur_pos is not None:
            mrect = QRectF(self._marquee_press_pos, self._marquee_cur_pos).normalized()
            acc = QColor(TIMELINE_PURPLE_THEME["purple"])
            fill_c = QColor(acc.red(), acc.green(), acc.blue(), 46)
            p.setBrush(fill_c)
            p.setPen(QPen(acc, 1.5, Qt.PenStyle.SolidLine))
            p.drawRect(mrect)

        # 2.7 HUD hiển thị độ dịch chuyển +/-ms khi di chuyển nhóm Clip
        if self._dragging_clip is not None and self._drag_hud_pos is not None and self._batch_drag_delta_ms != 0:
            sign = "+" if self._batch_drag_delta_ms > 0 else ""
            hud = f" {sign}{self._batch_drag_delta_ms}ms ({len(self._batch_drag_origins)} Clip) "
            hx = max(6.0, min(float(w - 150), self._drag_hud_pos.x() + 10.0))
            hy = max(float(self.RULER_H + 4), self._drag_hud_pos.y() - 24.0)
            hr = QRectF(hx, hy, 140.0, 20.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(17, 14, 27, 235))
            p.drawRoundedRect(hr, 5.0, 5.0)
            p.setPen(QColor(TIMELINE_PURPLE_THEME["cyan"]))
            p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            p.drawText(hr, Qt.AlignmentFlag.AlignCenter, hud)

        # 3. Playhead màu TRẮNG (#FFFFFF) sắc nét có đầu kéo phía trên
        ph_col = QColor(TIMELINE_PURPLE_THEME["playhead"])
        px = float(self._ms_to_x(self.playhead_ms))
        if vis_left - 12 <= px <= vis_right + 12:
            p.setPen(QPen(ph_col, 1.6))
            p.drawLine(QPointF(px, 10.0), QPointF(px, float(h)))
            head = QPolygonF([
                QPointF(px - 6.0, 1.0),
                QPointF(px + 6.0, 1.0),
                QPointF(px + 6.0, 7.0),
                QPointF(px, 13.0),
                QPointF(px - 6.0, 7.0),
            ])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ph_col)
            p.drawPolygon(head)

        p.end()

    def _paint_combined_video_clip(
        self,
        p: QPainter,
        clip: TimelineClip,
        rect: QRectF,
        vis_left: int,
        vis_right: int,
        is_sel: bool,
        is_muted: bool,
    ) -> None:
        """Vẽ Combined Video+Audio Clip: 75% trên Filmstrip Thumbnails thật + 25% dưới Waveform #22D3EE."""
        p.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, 4.0, 4.0)
        p.setClipPath(clip_path)

        has_wave = clip.has_embedded_audio
        thumb_h = round(rect.height() * 0.75) if has_wave else rect.height()
        wave_h = rect.height() - thumb_h

        thumb_rect = QRectF(rect.left(), rect.top(), rect.width(), thumb_h)
        wave_rect = QRectF(rect.left(), rect.top() + thumb_h, rect.width(), wave_h)

        # Nền đen xám cho khung filmstrip
        p.fillRect(thumb_rect, QColor("#151821"))

        media = self._media_for(clip)
        draw_left = max(rect.left(), float(vis_left))
        draw_right = min(rect.right(), float(vis_right))

        # --- PHẦN TRÊN (75%): FILMSTRIP THUMBNAILS LIÊN TỤC ---
        if media and media.thumbnails:
            sample_img = media.thumbnails[0][1]
            img_ratio = max(0.5, min(2.2, sample_img.width() / max(1.0, float(sample_img.height()))))
            tile_w = max(26.0, thumb_h * img_ratio)
            # Chỉ vẽ các tile nằm trong viewport nhìn thấy
            first_tile = max(0, int((draw_left - rect.left()) // tile_w))
            last_tile = int((draw_right - rect.left()) // tile_w) + 1

            src_in = clip.source_in_ms
            src_span = (clip.source_out_ms - clip.source_in_ms) if clip.source_out_ms > clip.source_in_ms else clip.duration_ms
            clip_w = max(1.0, rect.width())

            for ti in range(first_tile, last_tile + 1):
                tx = rect.left() + ti * tile_w
                if tx >= rect.right():
                    break
                tw = min(tile_w, rect.right() - tx)
                # Tính thời điểm thực tế giữa ô thumbnail -> map sang khung hình thật
                frac = max(0.0, min(1.0, ((tx + tw * 0.5) - rect.left()) / clip_w))
                src_t_ms = src_in + int(round(frac * src_span * clip.speed))
                img = media.thumbnail_at(src_t_ms)
                if img is not None and not img.isNull():
                    target = QRectF(tx, thumb_rect.top(), tw, thumb_rect.height())
                    # Cắt tỷ lệ trung tâm (aspect-fill) không méo hình
                    src_w = img.width()
                    src_h = img.height()
                    target_ratio = tw / max(1.0, thumb_rect.height())
                    cur_ratio = src_w / max(1.0, float(src_h))
                    if cur_ratio > target_ratio:
                        crop_w = src_h * target_ratio
                        src_r = QRectF((src_w - crop_w) * 0.5, 0.0, crop_w, float(src_h))
                    else:
                        crop_h = src_w / max(0.1, target_ratio)
                        src_r = QRectF(0.0, (src_h - crop_h) * 0.5, float(src_w), crop_h)
                    p.drawImage(target, img, src_r)
                    # Vạch ngăn tinh tế 1px giữa các khung hình
                    p.setPen(QColor(0, 0, 0, 90))
                    p.drawLine(QPointF(tx, thumb_rect.top()), QPointF(tx, thumb_rect.bottom()))
        else:
            # Khi đang giải mã nền bằng FFmpeg hoặc chưa gán file video thật
            p.setPen(QColor("#8e95ab"))
            p.setFont(QFont("Segoe UI", 8))
            msg = f"  {clip.label}" + (" · Đang trích xuất khung hình..." if clip.source_path else "")
            p.drawText(thumb_rect.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, msg)

        # --- PHẦN DƯỚI (25%): EMBEDDED AUDIO WAVEFORM (#22D3EE) ---
        if has_wave and wave_h >= 6:
            p.fillRect(wave_rect, QColor("#10141a"))
            p.setPen(QColor("#1e293b"))
            p.drawLine(QPointF(wave_rect.left(), wave_rect.top()), QPointF(wave_rect.right(), wave_rect.top()))
            self._paint_waveform_strip(p, clip, media, wave_rect, draw_left, draw_right, is_muted)

        p.restore()

        # Viền clip: xanh ngọc Cyan (#22D3EE) khi được chọn, xám tím tối khi bình thường, bo góc 4px
        border_col = QColor(TIMELINE_PURPLE_THEME["cyan"]) if is_sel else QColor(TIMELINE_PURPLE_THEME["grid_line"])
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(border_col, 2.0 if is_sel else 1.0))
        p.drawRoundedRect(rect, 4.0, 4.0)

    def _paint_audio_clip(
        self,
        p: QPainter,
        clip: TimelineClip,
        rect: QRectF,
        vis_left: int,
        vis_right: int,
        is_sel: bool,
        is_muted: bool,
    ) -> None:
        p.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, 4.0, 4.0)
        p.setClipPath(clip_path)

        spk_col = QColor(clip.color_hex or speaker_color_hex(clip.speaker_id or "NV1"))
        bg_col = QColor("#151820") if is_muted else QColor(spk_col.red(), spk_col.green(), spk_col.blue(), 34)
        p.fillRect(rect, QColor("#10141a"))
        p.fillRect(rect, bg_col)

        # Thanh màu phân biệt nhân vật bên trái clip
        p.fillRect(QRectF(rect.left(), rect.top(), 4.0, rect.height()), QColor("#475569") if is_muted else spk_col)

        media = self._media_for(clip)
        draw_left = max(rect.left() + 4.0, float(vis_left))
        draw_right = min(rect.right(), float(vis_right))
        self._paint_waveform_strip(p, clip, media, rect, draw_left, draw_right, is_muted)

        # Nhãn nhân vật + thời lượng thực tế + trạng thái cần tạo lại giọng
        dur_s = clip.duration_ms / 1000.0
        prefix = "[M] " if is_muted else ""
        dirty_tag = " [Sửa→Tạo lại]" if clip.dirty_tts else ""
        warn_tag = " [!]" if clip.warnings else ""
        title = f"{prefix}{clip.speaker_id} · {dur_s:.1f}s{dirty_tag}{warn_tag}" if clip.speaker_id else f"{prefix}{clip.label}"
        p.setPen(QColor("#f8fafc"))
        p.setFont(QFont("Segoe UI", 7, QFont.Weight.DemiBold))
        p.drawText(rect.adjusted(7, 1, -6, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, title)
        p.restore()

        if is_sel:
            b_col = QColor(get_theme_manager().tokens().accent)
            b_w = 2.0
        elif clip.dirty_tts:
            b_col = QColor("#F59E0B")
            b_w = 1.6
        elif clip.warnings:
            b_col = QColor("#EF4444")
            b_w = 1.6
        else:
            b_col = QColor(spk_col.red(), spk_col.green(), spk_col.blue(), 150)
            b_w = 1.1
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(b_col, b_w))
        p.drawRoundedRect(rect, 4.0, 4.0)

    def _paint_waveform_strip(
        self,
        p: QPainter,
        clip: TimelineClip,
        media: TimelineMediaData | None,
        wave_rect: QRectF,
        draw_left: float,
        draw_right: float,
        is_muted: bool,
    ) -> None:
        mid_y = wave_rect.center().y()
        max_amp = max(2.0, (wave_rect.height() * 0.42))
        vol_scale = 0.0 if is_muted else max(0.0, min(2.0, clip.volume))

        # Đường trục giữa mờ
        p.setPen(QColor(34, 211, 238, 45))
        p.drawLine(QPointF(draw_left, mid_y), QPointF(draw_right, mid_y))

        peaks: list[float] = []
        bar_step = 2.0
        vis_w = max(2.0, draw_right - draw_left)
        num_bars = max(1, int(vis_w / bar_step))
        if clip.waveform_peaks and wave_rect.width() > 4:
            # Sóng âm thực tế riêng của Audio Clip TTS
            f0 = max(0.0, min(1.0, (draw_left - wave_rect.left()) / max(1.0, wave_rect.width())))
            f1 = max(f0 + 0.0001, min(1.0, (draw_right - wave_rect.left()) / max(1.0, wave_rect.width())))
            n_src = len(clip.waveform_peaks)
            for i in range(num_bars):
                frac = f0 + (f1 - f0) * (i / max(1, num_bars))
                idx = min(n_src - 1, max(0, int(frac * n_src)))
                peaks.append(clip.waveform_peaks[idx])
        elif media and media.waveform_peaks and wave_rect.width() > 4:
            src_in = clip.source_in_ms
            src_span = (clip.source_out_ms - clip.source_in_ms) if clip.source_out_ms > clip.source_in_ms else clip.duration_ms
            f0 = max(0.0, min(1.0, (draw_left - wave_rect.left()) / max(1.0, wave_rect.width())))
            f1 = max(f0 + 0.0001, min(1.0, (draw_right - wave_rect.left()) / max(1.0, wave_rect.width())))
            s_ms = src_in + int(round(f0 * src_span * clip.speed))
            e_ms = src_in + int(round(f1 * src_span * clip.speed))
            peaks = media.waveform_slice(s_ms, e_ms, num_bars)

        if peaks:
            base_wave = QColor(clip.color_hex) if clip.color_hex else QColor(TIMELINE_PURPLE_THEME["waveform"])
            wave_col = QColor("#475569") if is_muted else base_wave
            p.setPen(QPen(wave_col, 1.4))
            for i, pk in enumerate(peaks):
                x = draw_left + i * bar_step
                amp = min(max_amp, max(1.0, pk * max_amp * min(1.5, vol_scale)))
                p.drawLine(QPointF(x, mid_y - amp), QPointF(x, mid_y + amp))

        # Đường chỉnh âm lượng trực tiếp (volume line)
        vol_y = wave_rect.bottom() - (min(2.0, max(0.0, clip.volume)) / 2.0) * (wave_rect.height() - 2.0) - 1.0
        p.setPen(QPen(QColor(255, 255, 255, 110) if not is_muted else QColor(148, 163, 184, 80), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(draw_left, vol_y), QPointF(draw_right, vol_y))

    def _paint_text_clip(self, p: QPainter, clip: TimelineClip, rect: QRectF, is_sel: bool, is_muted: bool) -> None:
        if clip.cue_id:
            spk_col = QColor(clip.color_hex or speaker_color_hex(clip.speaker_id or "NV1"))
            fill = QColor("#2a2c36") if is_muted else QColor(spk_col.red(), spk_col.green(), spk_col.blue(), 55)
            border = (
                QColor(get_theme_manager().tokens().accent)
                if is_sel
                else (QColor("#F59E0B") if clip.dirty_tts else (QColor("#EF4444") if clip.warnings else spk_col))
            )
            p.setBrush(fill)
            p.setPen(QPen(border, 2.0 if is_sel else 1.2))
            p.drawRoundedRect(rect, 4.0, 4.0)
            p.fillRect(QRectF(rect.left(), rect.top(), 3.0, rect.height()), spk_col)
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Segoe UI", 8))
            tag = f"{clip.speaker_id}: " if clip.speaker_id else ""
            warn = " [!]" if clip.warnings else ""
            p.drawText(rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{tag}{clip.label}{warn}")
            return

        fill = QColor("#363345") if is_muted else (QColor("#b91c1c") if clip.clip_id.startswith("mask_") else QColor("#EA580C"))
        p.setBrush(fill)
        p.setPen(QPen(QColor(get_theme_manager().tokens().accent) if is_sel else QColor("#4a4563"), 2.0 if is_sel else 1.0))
        p.drawRoundedRect(rect, 4.0, 4.0)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Segoe UI", 8))
        prefix = "[M] " if is_muted else ""
        grp = "[G] " if clip.group_id else ""
        p.drawText(rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{grp}{prefix}{clip.label}")

    # ------------------------------------------------------------------
    # Mouse Interaction (Scrub, Drag Clip, Direct Waveform Volume Drag)
    # ------------------------------------------------------------------

    def _hit_test_clip(self, x: float, y: float) -> tuple[TimelineTrack | None, TimelineClip | None, str]:
        """Trả về (track, clip, edge: 'left'|'right'|'body'|'')."""
        track_idx = self.track_at_y(y)
        if not (0 <= track_idx < len(self.tracks)):
            return None, None, ""
        track = self.tracks[track_idx]
        for clip in track.clips:
            x1 = float(self._ms_to_x(clip.start_ms))
            x2 = max(x1 + 14.0, float(self._ms_to_x(clip.end_ms)))
            if x1 - 4.0 <= x <= x2 + 4.0:
                if abs(x - x1) <= 6.0 and (x2 - x1) >= 20.0:
                    return track, clip, "left"
                if abs(x - x2) <= 6.0 and (x2 - x1) >= 20.0:
                    return track, clip, "right"
                if x1 <= x <= x2:
                    return track, clip, "body"
        return track, None, ""

    def _clip_rect_for(self, track_idx: int, clip: TimelineClip) -> QRectF:
        ty, rh = self.track_y_bounds(track_idx)
        pad_y = 3 if self.tracks[track_idx].kind == "V" else 2
        x1 = float(self._ms_to_x(clip.start_ms))
        x2 = max(x1 + 14.0, float(self._ms_to_x(clip.end_ms)))
        return QRectF(x1, float(ty + pad_y), x2 - x1, float(max(12, rh - pad_y * 2)))

    def select_clips_in_rect(self, mrect: QRectF, additive: bool = False, base: set[str] | None = None) -> list[str]:
        """Chọn tất cả Clip giao với khung quét chuột (bỏ qua Track đang khóa)."""
        hits: set[str] = set(base) if (additive and base is not None) else set()
        norm = mrect.normalized()
        for t_idx, tr in enumerate(self.tracks):
            if tr.locked or not tr.visible:
                continue
            for c in tr.clips:
                if self._clip_rect_for(t_idx, c).intersects(norm):
                    hits.add(c.clip_id)
        self.selected_clip_ids = hits
        self.selected_clip_id = next(iter(hits), "") if len(hits) == 1 else (self.selected_clip_id if self.selected_clip_id in hits else next(iter(hits), ""))
        self.linked_cue_id = ""
        self.selection_changed.emit(sorted(hits))
        self.update()
        return sorted(hits)

    def _emit_selection_changed(self) -> None:
        self.selection_changed.emit(sorted(self.selected_clip_ids))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position()
        x, y = pos.x(), pos.y()
        mods = event.modifiers()

        if y <= self.RULER_H:
            self._dragging_playhead = True
            self.playhead_ms = self._x_to_ms(x)
            self.playhead_moved.emit(self.playhead_ms)
            self.update()
            return

        track_idx = self.track_at_y(y)
        track, hit_clip, edge = self._hit_test_clip(x, y) if (0 <= track_idx < len(self.tracks)) else (None, None, "")
        click_ms = self._x_to_ms(x)

        if track is not None:
            self.active_track_id = track.track_id
            self.track_selected.emit(track.track_id)

        if track is not None and hit_clip is not None:
            if track.locked:
                # Không cho chọn/kéo Clip thuộc Track đang khóa
                self.update()
                return

            if event.button() == Qt.MouseButton.RightButton:
                if hit_clip.clip_id not in self.selected_clip_ids:
                    self.selected_clip_ids = {hit_clip.clip_id}
                    self.selected_clip_id = hit_clip.clip_id
                    self.linked_cue_id = hit_clip.cue_id if hit_clip.linked else ""
                    self._emit_selection_changed()
                self.clip_selected.emit(track.track_id, hit_clip.clip_id)
                self.update()
                return

            # Phím bổ trợ: Ctrl+Click (thêm/bỏ) · Shift+Click (chọn dải liên tiếp)
            if mods & Qt.KeyboardModifier.ControlModifier:
                if hit_clip.clip_id in self.selected_clip_ids:
                    self.selected_clip_ids.discard(hit_clip.clip_id)
                else:
                    self.selected_clip_ids.add(hit_clip.clip_id)
                self.selected_clip_id = hit_clip.clip_id if hit_clip.clip_id in self.selected_clip_ids else next(iter(self.selected_clip_ids), "")
                self.linked_cue_id = ""
                self._emit_selection_changed()
                self.update()
                return
            elif (mods & Qt.KeyboardModifier.ShiftModifier) and self.selected_clip_id:
                ordered = sorted(track.clips, key=lambda c: c.start_ms)
                ids = [c.clip_id for c in ordered]
                if self.selected_clip_id in ids and hit_clip.clip_id in ids:
                    i0, i1 = ids.index(self.selected_clip_id), ids.index(hit_clip.clip_id)
                    lo, hi = min(i0, i1), max(i0, i1)
                    for cid in ids[lo : hi + 1]:
                        self.selected_clip_ids.add(cid)
                    self.selected_clip_id = hit_clip.clip_id
                    self._emit_selection_changed()
                    self.update()
                    return

            if hit_clip.clip_id not in self.selected_clip_ids:
                self.selected_clip_ids = {hit_clip.clip_id}
                # Nếu Clip đang liên kết (linked=True) -> tự động chọn luôn Clip cùng cue_id
                if hit_clip.cue_id and hit_clip.linked:
                    for tr2 in self.tracks:
                        if tr2.locked:
                            continue
                        for c2 in tr2.clips:
                            if c2.cue_id == hit_clip.cue_id and c2.linked:
                                self.selected_clip_ids.add(c2.clip_id)
            self.selected_clip_id = hit_clip.clip_id
            self.linked_cue_id = hit_clip.cue_id if hit_clip.linked else ""
            self.clip_selected.emit(track.track_id, hit_clip.clip_id)
            self._emit_selection_changed()

            if edge in ("left", "right"):
                self._resizing_clip = (track, hit_clip, edge)
            else:
                ty, rh = self.track_y_bounds(track_idx)
                pad_y = 3 if track.kind == "V" else 2
                clip_h = max(12, rh - pad_y * 2)
                wave_top = ty + pad_y + (clip_h * 0.75 if (track.kind == "V" and hit_clip.has_embedded_audio) else 0.0)
                if (track.kind == "A" or (track.kind == "V" and hit_clip.has_embedded_audio)) and y >= wave_top and (mods & Qt.KeyboardModifier.ShiftModifier):
                    wrect = QRectF(0.0, wave_top, float(self.width()), max(8.0, (ty + rh - pad_y) - wave_top))
                    self._dragging_volume = (hit_clip, wrect)
                    self._apply_volume_from_y(hit_clip, wrect, y)
                else:
                    # Chuẩn bị di chuyển 1 hoặc cả nhóm Clip đã chọn (giữ nguyên khoảng cách tương đối)
                    self._dragging_clip = (track, hit_clip, click_ms - hit_clip.start_ms)
                    self._batch_drag_origins = {}
                    for tr2 in self.tracks:
                        if tr2.locked:
                            continue
                        for c2 in tr2.clips:
                            if c2.clip_id in self.selected_clip_ids:
                                self._batch_drag_origins[c2.clip_id] = (tr2, c2, c2.start_ms, c2.end_ms)
                    self._batch_drag_delta_ms = 0
                    self._drag_hud_pos = pos
            self.update()
            return

        # Nhấn chuột trái ở vùng trống: phân biệt Click (tua video + bỏ chọn) và Kéo >=4px (Marquee Box Selection)
        if event.button() == Qt.MouseButton.LeftButton:
            self._marquee_press_pos = pos
            self._marquee_cur_pos = pos
            self._marquee_active = False
            self._marquee_additive = bool(mods & Qt.KeyboardModifier.ControlModifier)
            self._marquee_base_sel = set(self.selected_clip_ids)
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        track, hit_clip, _edge = self._hit_test_clip(pos.x(), pos.y())
        if track is not None and hit_clip is not None and not track.locked:
            self.selected_clip_id = hit_clip.clip_id
            self.selected_clip_ids = {hit_clip.clip_id}
            self.linked_cue_id = hit_clip.cue_id if hit_clip.linked else ""
            self.clip_double_clicked.emit(track.track_id, hit_clip.clip_id)
            self.update()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # type: ignore[override]
        pos = event.pos()
        track, hit_clip, _edge = self._hit_test_clip(float(pos.x()), float(pos.y()))
        if track is None or hit_clip is None:
            return
        if hit_clip.clip_id not in self.selected_clip_ids:
            self.selected_clip_ids = {hit_clip.clip_id}
            self.selected_clip_id = hit_clip.clip_id
            self.linked_cue_id = hit_clip.cue_id if hit_clip.linked else ""
            self._emit_selection_changed()
        self.clip_selected.emit(track.track_id, hit_clip.clip_id)
        self.update()

        sel_ids = sorted(self.selected_clip_ids)
        is_multi = len(sel_ids) > 1
        is_audio = track.kind == "A"
        is_sub = bool(hit_clip.cue_id) and track.kind in ("T", "S")

        menu = QMenu(self)
        actions: list[tuple[str, str]] = []
        if is_audio and hit_clip.cue_id and not is_multi:
            actions.extend([
                ("preview_cue", "Phát thử câu này"),
                ("loop_cue", "Phát lặp vùng chọn"),
                ("show_source", "Xem lời thoại gốc"),
                ("edit_translation", "Chỉnh sửa bản dịch"),
                ("retranslate_cue", "Dịch lại dòng chọn"),
                ("resynthesize_cue", "Tạo lại giọng dòng chọn"),
                ("---", ""),
            ])
        elif is_sub and not is_multi:
            actions.extend([
                ("edit_translation", "Chỉnh sửa bản dịch"),
                ("retranslate_cue", "Dịch lại dòng chọn"),
                ("resynthesize_cue", "Tạo lại giọng dòng chọn"),
                ("---", ""),
            ])
        elif is_multi:
            actions.extend([
                ("batch_shift_ms", f"Dịch chuyển thời gian ({len(sel_ids)} Clip)..."),
                ("batch_resynthesize", f"Tạo lại giọng {len(sel_ids)} dòng chọn"),
                ("batch_retranslate", f"Dịch lại {len(sel_ids)} dòng chọn"),
                ("---", ""),
            ])

        actions.extend([
            ("split_at_playhead", "Cắt tại Playhead (Ctrl+B)"),
            ("copy_clips", "Sao chép (Ctrl+C)"),
            ("paste_clips", "Dán (Ctrl+V)"),
            ("duplicate_clips", "Nhân bản (Ctrl+D)"),
            ("delete_clips", "Xóa (Delete)"),
            ("ripple_delete_clips", "Xóa và khép khoảng trống (Shift+Delete)"),
            ("---", ""),
            ("select_all_in_track", "Chọn tất cả trong Track"),
            ("select_all_same_kind", "Chọn tất cả cùng loại"),
            ("select_before", "Chọn từ đây về trước"),
            ("select_after", "Chọn từ đây về sau"),
            ("---", ""),
            ("group_clips", "Nhóm (Ctrl+G)"),
            ("ungroup_clips", "Tách nhóm (Ctrl+Shift+G)"),
            ("toggle_link", "Bỏ liên kết (Ctrl+L)" if hit_clip.linked else "Liên kết (Ctrl+L)"),
            ("toggle_lock_track", "Mở khóa Track" if track.locked else "Khóa Track"),
            ("shift_time_dialog", "Dịch chuyển thời gian (+/- ms)..."),
        ])
        if is_audio and hit_clip.cue_id:
            actions.extend([
                ("---", ""),
                ("change_speaker", "Thay đổi nhân vật"),
                ("change_voice", "Thay đổi giọng đọc"),
                ("adjust_speed", "Điều chỉnh tốc độ"),
                ("adjust_volume", "Điều chỉnh âm lượng"),
                ("adjust_delay", "Điều chỉnh độ trễ (ms)"),
                ("fit_to_sub", "Đồng bộ với phụ đề"),
                ("restore_pos", "Khôi phục vị trí ban đầu"),
            ])

        cue_specific = {
            "preview_cue", "loop_cue", "show_source", "edit_translation", "retranslate_cue",
            "resynthesize_cue", "change_speaker", "change_voice", "adjust_speed",
            "adjust_volume", "adjust_delay", "fit_to_sub", "restore_pos",
        }
        for code, title in actions:
            if code == "---":
                menu.addSeparator()
                continue
            act = QAction(title, menu)
            if code in cue_specific and hit_clip.cue_id:
                act.triggered.connect(lambda _=False, c=code, cid=hit_clip.cue_id: self.audio_clip_action.emit(c, cid))
            else:
                act.triggered.connect(lambda _=False, c=code, ids=sel_ids: self.context_menu_action.emit(c, ids))
            menu.addAction(act)
        menu.exec(event.globalPos())

    def _apply_volume_from_y(self, clip: TimelineClip, wrect: QRectF, y: float) -> None:
        ratio = 1.0 - max(0.0, min(1.0, (y - wrect.top()) / max(1.0, wrect.height())))
        clip.volume = round(ratio * 2.0, 2)
        self.clip_volume_changed.emit(clip.clip_id, clip.volume)

    def _auto_scroll_for_marquee(self, pos: QPointF) -> None:
        parent = self.parentWidget()
        scroll = parent.parentWidget() if parent is not None else None
        if isinstance(scroll, QScrollArea):
            vp = scroll.viewport()
            local = self.mapTo(vp, pos.toPoint())
            hbar = scroll.horizontalScrollBar()
            vbar = scroll.verticalScrollBar()
            if local.x() < 24:
                hbar.setValue(hbar.value() - 18)
            elif local.x() > vp.width() - 24:
                hbar.setValue(hbar.value() + 18)
            if local.y() < 24:
                vbar.setValue(vbar.value() - 12)
            elif local.y() > vp.height() - 24:
                vbar.setValue(vbar.value() + 12)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        x, y = pos.x(), pos.y()
        alt_no_snap = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)

        if self._dragging_playhead:
            self.playhead_ms = self._x_to_ms(x)
            self.playhead_moved.emit(self.playhead_ms)
            self.update()
            return
        if self._dragging_volume is not None:
            clip, wrect = self._dragging_volume
            self._apply_volume_from_y(clip, wrect, y)
            self.update()
            return
        if self._marquee_press_pos is not None:
            dist = abs(x - self._marquee_press_pos.x()) + abs(y - self._marquee_press_pos.y())
            if not self._marquee_active and dist >= 4.0:
                self._marquee_active = True
            if self._marquee_active:
                self._marquee_cur_pos = pos
                self._auto_scroll_for_marquee(pos)
                self.select_clips_in_rect(
                    QRectF(self._marquee_press_pos, self._marquee_cur_pos),
                    additive=self._marquee_additive,
                    base=self._marquee_base_sel,
                )
            return
        if self._resizing_clip is not None:
            track, clip, edge = self._resizing_clip
            target_ms = max(0, self._x_to_ms(x))
            self._snap_guide_ms = None
            if self.snap_enabled and not alt_no_snap:
                snap_targets = [0, self.playhead_ms]
                for other in track.clips:
                    if other.clip_id != clip.clip_id:
                        snap_targets.extend([other.start_ms, other.end_ms])
                for t in snap_targets:
                    if abs(target_ms - t) <= 200:
                        target_ms = t
                        self._snap_guide_ms = t
                        break
            if edge == "left":
                clip.start_ms = min(clip.end_ms - 120, target_ms)
            else:
                clip.end_ms = max(clip.start_ms + 120, target_ms)
            self.clip_timing_changed.emit(clip.clip_id, clip.start_ms, clip.end_ms)
            self.update()
            return
        if self._dragging_clip is not None:
            track, anchor_clip, grab_offset = self._dragging_clip
            orig_anchor = self._batch_drag_origins.get(anchor_clip.clip_id)
            orig_anchor_start = orig_anchor[2] if orig_anchor else anchor_clip.start_ms
            raw_new_start = self._x_to_ms(x) - grab_offset
            self._snap_guide_ms = None
            if self.snap_enabled and not alt_no_snap:
                snap_targets = [0, self.playhead_ms]
                for other in track.clips:
                    if other.clip_id not in self._batch_drag_origins:
                        snap_targets.extend([other.start_ms, other.end_ms])
                for t in snap_targets:
                    if abs(raw_new_start - t) <= 220:
                        raw_new_start = t
                        self._snap_guide_ms = t
                        break
            delta = raw_new_start - orig_anchor_start
            # Không cho bất kỳ Clip nào trong nhóm bị dịch sang thời gian âm
            min_orig = min((v[2] for v in self._batch_drag_origins.values()), default=0)
            if min_orig + delta < 0:
                delta = -min_orig
            self._batch_drag_delta_ms = int(delta)
            self._drag_hud_pos = pos
            for _cid, (_tr2, c2, o_s, o_e) in self._batch_drag_origins.items():
                c2.start_ms = max(0, o_s + delta)
                c2.end_ms = max(c2.start_ms + 100, o_e + delta)
            self.update()
            return

        # Hover: đổi con trỏ khi chạm cạnh trái/phải Clip + Tooltip lời gốc/bản dịch/cảnh báo
        track, hit_clip, edge = self._hit_test_clip(x, y)
        if hit_clip is not None and track is not None and not track.locked and edge in ("left", "right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        if hit_clip is not None and hit_clip.cue_id:
            parts = []
            if hit_clip.speaker_id:
                link_s = "🔗 Liên kết" if hit_clip.linked else "⛓ Độc lập"
                parts.append(f"[{hit_clip.speaker_id}] {hit_clip.start_ms/1000:.2f}s → {hit_clip.end_ms/1000:.2f}s ({hit_clip.duration_ms/1000:.2f}s · {link_s})")
            if hit_clip.translated_text:
                parts.append(f"Bản dịch: {hit_clip.translated_text}")
            if hit_clip.source_text:
                parts.append(f"Lời gốc: {hit_clip.source_text}")
            if hit_clip.voice_id:
                parts.append(f"Giọng đọc: {hit_clip.voice_id} · Tốc độ: {hit_clip.speed:.2f}x")
            if hit_clip.dirty_tts:
                parts.append("⚠ Bản dịch vừa sửa — bấm 'Tạo lại giọng' để cập nhật")
            for w in hit_clip.warnings:
                parts.append(f"⚠ {w}")
            QToolTip.showText(event.globalPosition().toPoint(), "\n".join(parts), self)
        else:
            QToolTip.hideText()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        # Nếu nhấn vùng trống nhưng di chuyển < 4px -> Click để bỏ chọn & tua Playhead
        if self._marquee_press_pos is not None:
            if not self._marquee_active:
                self.selected_clip_ids.clear()
                self.selected_clip_id = ""
                self.linked_cue_id = ""
                self._emit_selection_changed()
                self.playhead_ms = self._x_to_ms(event.position().x())
                self.playhead_moved.emit(self.playhead_ms)
            self._marquee_press_pos = None
            self._marquee_cur_pos = None
            self._marquee_active = False
            self.update()

        if self._dragging_clip is not None and self._batch_drag_delta_ms != 0:
            moved_ids = list(self._batch_drag_origins.keys())
            delta = self._batch_drag_delta_ms
            for cid, (_tr2, c2, _os, _oe) in self._batch_drag_origins.items():
                self.clip_timing_changed.emit(cid, c2.start_ms, c2.end_ms)
            self.batch_move_committed.emit(moved_ids, delta)

        self._dragging_playhead = False
        self._dragging_clip = None
        self._batch_drag_origins.clear()
        self._batch_drag_delta_ms = 0
        self._drag_hud_pos = None
        self._resizing_clip = None
        self._dragging_volume = None
        if self._snap_guide_ms is not None:
            self._snap_guide_ms = None
            self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:  # type: ignore[override]
        mods = event.modifiers()
        dy = event.angleDelta().y()
        if mods & Qt.KeyboardModifier.ControlModifier:
            # Tính tọa độ X của con trỏ trong viewport để zoom đúng tại vị trí chuột
            anchor_vp_x = float(event.position().x()) - self.controller.scroll_offset_x
            parent = self.parentWidget()
            scroll = parent.parentWidget() if parent is not None else None
            if isinstance(scroll, QScrollArea):
                anchor_vp_x = float(self.mapTo(scroll.viewport(), event.position().toPoint()).x())
            self.wheel_zoom_requested.emit(1 if dy > 0 else -1, max(0.0, anchor_vp_x))
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ShiftModifier:
            self.wheel_hscroll_requested.emit(-dy)
            event.accept()
            return
        super().wheelEvent(event)


class TracksTimelineWidget(QWidget):
    """Bảng điều khiển & hiển thị Tracks hiện đại với Combined Video+Audio Track
    (75% Filmstrip Thumbnails + 25% Sóng âm #22D3EE), Tách âm thanh, Auto-Tracks Phụ đề/Giọng lồng và cột tên kéo rộng được."""

    playhead_seeked = Signal(int)
    tracks_changed = Signal()
    text_clip_selected = Signal(str)  # layer_id
    text_clip_timing_changed = Signal(str, int, int)  # (layer_id, start_ms, end_ms)
    header_width_changed = Signal(int)
    clip_volume_changed = Signal(float)  # âm lượng 0..2 khi chỉnh trực tiếp trên waveform
    cue_selected = Signal(str, str)  # (cue_id, "sub" | "audio")
    cue_double_clicked = Signal(str, str)  # (cue_id, "sub" | "audio")
    cue_timing_edited = Signal(str, bool, int, int)  # (cue_id, is_audio, start_ms, end_ms)
    audio_clip_context_action = Signal(str, str)  # (action_code, cue_id)
    selection_changed = Signal(list)  # list[clip_id]
    batch_deleted = Signal(list, bool)  # (list[tuple[track_id, clip_id, cue_id]], ripple)
    batch_cue_action = Signal(str, list)  # (action_code, list[cue_id])
    play_pause_requested = Signal()
    save_project_requested = Signal()
    # Tín hiệu mới cho Timeline Redesign (A–I)
    preview_speed_changed = Signal(float)  # 0.25..4.00 (chỉ Preview, KHÔNG đổi thời lượng xuất)
    orig_volume_changed = Signal(int)  # 0..200 (%)
    dub_volume_changed = Signal(int)  # 0..200 (%)
    project_format_applied = Signal(dict)  # {aspect_ratio, resolution, fps}
    timeline_expand_toggled = Signal(bool)
    step_frame_requested = Signal(int)  # -1 | +1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._undo_stack: list[list[TimelineTrack]] = []
        self._redo_stack: list[list[TimelineTrack]] = []
        self._clipboard: TimelineClip | None = None
        self._clip_counter = 1
        self._is_playing: bool = False
        self._timeline_expanded: bool = False
        self._orig_muted: bool = False
        self._dub_muted: bool = False
        self._orig_last_vol: int = 115
        self._dub_last_vol: int = 120

        # Bộ điều khiển tọa độ & Zoom thống nhất duy nhất cho mọi track
        self.controller = TimelineController()

        self.media_loader = TimelineMediaLoader(parent=self)
        self.media_loader.media_ready.connect(self._on_media_ready)

        # Mặc định gộp Video + Audio gốc thành 1 Track V1 duy nhất (không hiện A1 riêng trừ khi Tách âm thanh)
        self.tracks: list[TimelineTrack] = [
            TimelineTrack(track_id="T1", kind="T", name="T1 Văn bản"),
            TimelineTrack(track_id="V1", kind="V", name="Video"),
        ]

        t = TIMELINE_PURPLE_THEME
        self.setStyleSheet(f"TracksTimelineWidget {{ background-color: {t['main_bg']}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        purple_slider_qss = (
            f"QSlider::groove:horizontal {{ height: 4px; background: {t['border']}; border-radius: 2px; }}"
            f"QSlider::sub-page:horizontal {{ background: {t['purple']}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: #F5F3FA; border: 2px solid {t['purple']}; "
            "width: 10px; height: 10px; margin: -4px 0; border-radius: 6px; }"
            f"QSlider::handle:horizontal:hover {{ background: #FFFFFF; border-color: {t['purple_hover']}; }}"
        )

        # =====================================================================
        # KHU VỰC A: THANH THỜI GIAN & ĐIỀU KHIỂN PHÁT VIDEO (32px, Play căn giữa tuyệt đối)
        # =====================================================================
        transport_bar = QFrame()
        transport_bar.setObjectName("TimelineTransportBar")
        transport_bar.setFixedHeight(32)
        transport_bar.setStyleSheet(
            f"QFrame#TimelineTransportBar {{ background-color: {t['toolbar_bg']}; "
            f"border-top: 1px solid {t['border']}; border-bottom: 1px solid {t['border']}; }}"
        )
        tr_l = QHBoxLayout(transport_bar)
        tr_l.setContentsMargins(10, 0, 10, 0)
        tr_l.setSpacing(6)

        # Trái: Thời gian 00:00:00 / 00:00:00 (nhấn để nhảy nhanh tới mốc)
        left_box = QWidget()
        left_box.setStyleSheet("background: transparent;")
        ll = QHBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        self.btn_timecode = QPushButton("00:00:00 / 00:00:30")
        self.btn_timecode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_timecode.setToolTip("Nhấn để nhảy nhanh đến mốc thời gian (MM:SS hoặc HH:MM:SS)")
        self.btn_timecode.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {t['text_primary']}; "
            "font-family: 'Consolas', 'JetBrains Mono', monospace; font-size: 11.5px; font-weight: 600; "
            "padding: 2px 6px; border-radius: 4px; }"
            f"QPushButton:hover {{ background-color: {t['track_hover']}; color: {t['cyan']}; }}"
        )
        self.btn_timecode.clicked.connect(self._prompt_jump_to_time)
        ll.addWidget(self.btn_timecode)
        ll.addStretch()
        tr_l.addWidget(left_box, 1)

        # Giữa: Lùi 1 khung | Play/Pause (Tím chủ đạo) | Tiến 1 khung
        center_box = QWidget()
        center_box.setStyleSheet("background: transparent;")
        cl = QHBoxLayout(center_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)

        nav_btn_qss = (
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; color: {t['text_secondary']}; }}"
            f"QPushButton:hover {{ background-color: {t['track_hover']}; color: {t['text_primary']}; }}"
        )
        self.btn_step_back = QPushButton()
        self.btn_step_back.setIcon(make_svg_icon("chevron_left", t["text_secondary"], 15))
        self.btn_step_back.setIconSize(QSize(15, 15))
        self.btn_step_back.setFixedSize(26, 24)
        self.btn_step_back.setToolTip("Lùi 1 khung hình (←)")
        self.btn_step_back.setStyleSheet(nav_btn_qss)
        self.btn_step_back.clicked.connect(lambda: self._step_frame(-1))

        self.btn_play_pause = QPushButton()
        self.btn_play_pause.setIcon(make_svg_icon("play", "#FFFFFF", 13))
        self.btn_play_pause.setIconSize(QSize(13, 13))
        self.btn_play_pause.setFixedSize(30, 24)
        self.btn_play_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_pause.setToolTip("Phát / Tạm dừng (Space)")
        self.btn_play_pause.setStyleSheet(
            f"QPushButton {{ background-color: {t['purple']}; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {t['purple_hover']}; }}"
            f"QPushButton:pressed {{ background-color: {t['purple_active']}; }}"
        )
        self.btn_play_pause.clicked.connect(self._on_play_pause_clicked)

        self.btn_step_fwd = QPushButton()
        self.btn_step_fwd.setIcon(make_svg_icon("chevron_right", t["text_secondary"], 15))
        self.btn_step_fwd.setIconSize(QSize(15, 15))
        self.btn_step_fwd.setFixedSize(26, 24)
        self.btn_step_fwd.setToolTip("Tiến 1 khung hình (→)")
        self.btn_step_fwd.setStyleSheet(nav_btn_qss)
        self.btn_step_fwd.clicked.connect(lambda: self._step_frame(1))

        cl.addWidget(self.btn_step_back)
        cl.addWidget(self.btn_play_pause)
        cl.addWidget(self.btn_step_fwd)
        tr_l.addWidget(center_box, 0, Qt.AlignmentFlag.AlignCenter)

        # Phải: Mở rộng / Thu gọn chiều cao Timeline
        right_box = QWidget()
        right_box.setStyleSheet("background: transparent;")
        rl_top = QHBoxLayout(right_box)
        rl_top.setContentsMargins(0, 0, 0, 0)
        rl_top.setSpacing(4)
        rl_top.addStretch()

        self.btn_expand_timeline = QPushButton()
        self.btn_expand_timeline.setIcon(make_svg_icon("maximize", t["text_secondary"], 13))
        self.btn_expand_timeline.setIconSize(QSize(13, 13))
        self.btn_expand_timeline.setFixedSize(24, 24)
        self.btn_expand_timeline.setCheckable(True)
        self.btn_expand_timeline.setToolTip("Mở rộng / Thu gọn khu vực Timeline")
        self.btn_expand_timeline.setStyleSheet(nav_btn_qss)
        self.btn_expand_timeline.toggled.connect(self._on_expand_toggled)
        rl_top.addWidget(self.btn_expand_timeline)
        tr_l.addWidget(right_box, 1)

        self._timeline_transport_bar = transport_bar
        self._timeline_transport_bar.hide()

        # =====================================================================
        # KHU VỰC B & C: THANH CÔNG CỤ ICON-ONLY (TRÁI) + TỐC ĐỘ & ZOOM (PHẢI) (34px)
        # =====================================================================
        tb_frame = QFrame()
        tb_frame.setObjectName("TracksToolbar")
        tb_frame.setFixedHeight(34)
        tb_frame.setStyleSheet(
            f"QFrame#TracksToolbar {{ background-color: {t['toolbar_bg']}; border-bottom: 1px solid {t['border']}; }}"
            f"QPushButton {{ background-color: transparent; border: 1px solid transparent; border-radius: 6px; "
            f"padding: 2px; font-size: 11px; color: {t['text_secondary']}; }}"
            f"QPushButton:hover {{ background-color: {t['track_hover']}; border-color: {t['border']}; color: {t['text_primary']}; }}"
            f"QPushButton:checked {{ background-color: rgba(147, 51, 234, 0.24); border-color: {t['purple']}; color: #FFFFFF; }}"
        )
        tb = QHBoxLayout(tb_frame)
        tb.setContentsMargins(8, 2, 8, 2)
        tb.setSpacing(3)

        def _div() -> QFrame:
            d = QFrame()
            d.setFixedSize(1, 16)
            d.setStyleSheet(f"background-color: {t['border']}; margin: 0 3px;")
            return d

        def _btn(
            text: str,
            icon_name: str | None = None,
            color: str = t["text_secondary"],
            tip: str = "",
            checkable: bool = False,
            checked: bool = False,
            danger: bool = False,
            slot=None,
        ) -> QPushButton:
            b = QPushButton(text)
            if icon_name:
                b.setIcon(make_svg_icon(icon_name, color, 15))
                b.setIconSize(QSize(15, 15))
            if not text:
                b.setFixedSize(26, 26)
            else:
                b.setFixedHeight(26)
                b.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; "
                    f"padding: 0 6px; font-size: 10.5px; font-weight: 600; color: {t['text_secondary']}; }}"
                    f"QPushButton:hover {{ background-color: {t['track_hover']}; border-color: {t['purple']}; color: #FFFFFF; }}"
                )
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if tip:
                b.setToolTip(tip)
            if checkable:
                b.setCheckable(True)
                b.setChecked(checked)
            if danger:
                b.setStyleSheet(
                    "QPushButton { background-color: transparent; border: 1px solid transparent; border-radius: 6px; }"
                    "QPushButton:hover { background-color: rgba(239, 68, 68, 0.22); border-color: #EF4444; }"
                )
            if slot is not None:
                if checkable:
                    b.toggled.connect(slot)
                else:
                    b.clicked.connect(slot)
            return b

        # Nhóm 1: Lịch sử (Undo / Redo)
        tb.addWidget(_btn("", "undo_2", t["text_secondary"], "Hoàn tác (Ctrl+Z)", slot=self.undo))
        tb.addWidget(_btn("", "redo_2", t["text_secondary"], "Làm lại (Ctrl+Y)", slot=self.redo))
        tb.addWidget(_div())

        # Nhóm 2: Cắt & Biên tập (Compact Icon-Only)
        tb.addWidget(_btn("", "scissors", t["text_primary"], "Tách clip tại Playhead (Ctrl+B)", slot=self.split_selected_clip))
        tb.addWidget(_btn("", "copy", t["text_secondary"], "Nhân đôi clip đang chọn (Ctrl+D)", slot=self.duplicate_selected_clip))
        tb.addWidget(_btn("", "clipboard", t["text_secondary"], "Sao chép / Dán clip (Ctrl+C / Ctrl+V)", slot=self.copy_or_paste_clip))
        tb.addWidget(_btn("", "trash_2", t["error"], "Xóa clip đang chọn (Delete)", danger=True, slot=self.delete_selected_clip))
        tb.addWidget(_div())

        # Nhóm 3: Nhóm, Khép trống, Tách âm, Tắt âm, Bám dính, Mốc
        tb.addWidget(_btn("", "group", t["text_secondary"], "Nhóm clip đang chọn (Ctrl+G)", slot=self.group_selected_clips))
        tb.addWidget(_btn("", "ungroup", t["text_secondary"], "Tách nhóm clip (Ctrl+Shift+G)", slot=self.ungroup_selected_clips))
        tb.addWidget(_btn("", "close_gaps", t["cyan"], "Khép toàn bộ khoảng trống giữa clip (Ripple)", slot=self.close_gaps_active_track))
        tb.addWidget(_btn("", "audio_lines", t["cyan"], "Tách âm thanh gốc ra Track Audio độc lập", slot=self.detach_audio_from_selected_clip))
        tb.addWidget(_btn("", "volume_x", t["text_secondary"], "Tắt / bật âm thanh clip đang chọn", slot=self.toggle_mute_selected))
        self.btn_snap = _btn("", "magnet", t["purple_hover"], "Bật/tắt bám dính từ tính (Snap)", checkable=True, checked=True, slot=self._on_snap_toggled)
        tb.addWidget(self.btn_snap)
        tb.addWidget(_btn("", "pin", "#F59E0B", "Đánh dấu mốc (Marker) tại Playhead", slot=self.add_marker_at_playhead))
        tb.addWidget(_div())

        # Nhóm 4: Thêm Track (+V / +A / +T)
        tb.addWidget(_btn("+V", "video", t["text_secondary"], tip="Thêm track Video", slot=lambda: self.add_track("V")))
        tb.addWidget(_btn("+A", "music", t["text_secondary"], tip="Thêm track Nhạc nền / Giọng AI", slot=lambda: self.add_track("A")))
        tb.addWidget(_btn("+T", "type", t["text_secondary"], tip="Thêm track Văn bản / Phụ đề", slot=lambda: self.add_track("T")))

        self.lbl_sel_count = QLabel("")
        self.lbl_sel_count.setStyleSheet(
            f"color: {t['cyan']}; font-size: 10.5px; font-weight: 700; padding-left: 6px; border: none; background: transparent;"
        )
        tb.addWidget(self.lbl_sel_count)

        self.btn_sync_warnings = QPushButton("✓ 0 cảnh báo")
        self.btn_sync_warnings.setFixedHeight(22)
        self.btn_sync_warnings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_warnings.setToolTip("Kiểm tra đồng bộ phụ đề & giọng lồng so với thời lượng video gốc")
        self.btn_sync_warnings.setStyleSheet(
            "QPushButton { background: rgba(34, 197, 94, 0.14); border: 1px solid rgba(34, 197, 94, 0.45); "
            "border-radius: 5px; padding: 0 7px; font-size: 10px; font-weight: 700; color: #22C55E; }"
        )
        self.btn_sync_warnings.clicked.connect(self._jump_to_first_sync_warning)
        self._sync_warning_targets_ms: list[int] = []
        tb.addWidget(self.btn_sync_warnings)

        tb.addStretch()

        # Giữ height_slider ẩn để tương thích 100% API/test cũ (set_track_height / adjust_track_height)
        self.height_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.height_slider.setRange(44, 110)
        self.height_slider.setValue(68)
        self.height_slider.hide()
        self.height_slider.valueChanged.connect(self.set_track_height)

        # ----- KHU VỰC C: TỐC ĐỘ XEM TRƯỚC (Preview-Only) + ZOOM (25%..500%) -----
        mini_step_qss = (
            f"QPushButton {{ background: transparent; border: none; color: {t['text_secondary']}; "
            "font-size: 13px; font-weight: 700; border-radius: 4px; padding: 0; }"
            f"QPushButton:hover {{ background-color: {t['track_hover']}; color: #FFFFFF; }}"
        )

        lbl_spd_title = QLabel("Tốc độ")
        lbl_spd_title.setStyleSheet(f"color: {t['text_secondary']}; font-size: 11px; padding-right: 2px;")
        tb.addWidget(lbl_spd_title)

        btn_spd_dec = QPushButton("−")
        btn_spd_dec.setFixedSize(20, 22)
        btn_spd_dec.setStyleSheet(mini_step_qss)
        btn_spd_dec.setToolTip("Giảm tốc độ xem trước (-0.25x)")
        btn_spd_dec.clicked.connect(lambda: self._step_preview_speed(-25))
        tb.addWidget(btn_spd_dec)

        self.speed_slider = _ResettableSlider(Qt.Orientation.Horizontal, default_value=100)
        self.speed_slider.setRange(25, 400)  # 0.25x .. 4.00x
        self.speed_slider.setValue(100)
        self.speed_slider.setFixedWidth(78)
        self.speed_slider.setToolTip("Tốc độ xem trước (chỉ Preview, không đổi thời lượng xuất · Nhấp đúp về 1.00x)")
        self.speed_slider.setStyleSheet(purple_slider_qss)
        self.speed_slider.valueChanged.connect(self._on_preview_speed_changed)
        tb.addWidget(self.speed_slider)

        btn_spd_inc = QPushButton("+")
        btn_spd_inc.setFixedSize(20, 22)
        btn_spd_inc.setStyleSheet(mini_step_qss)
        btn_spd_inc.setToolTip("Tăng tốc độ xem trước (+0.25x)")
        btn_spd_inc.clicked.connect(lambda: self._step_preview_speed(25))
        tb.addWidget(btn_spd_inc)

        self.lbl_speed_val = QLabel("1.00x")
        self.lbl_speed_val.setFixedWidth(36)
        self.lbl_speed_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_speed_val.setStyleSheet(
            f"color: {t['text_primary']}; font-family: 'Consolas', monospace; font-size: 11px; font-weight: 600;"
        )
        tb.addWidget(self.lbl_speed_val)

        tb.addWidget(_div())

        # Fit & Zoom Timeline đồng bộ toàn bộ Track (25% .. 500%)
        self.btn_fit_view = _btn("", "scan", t["text_secondary"], "Vừa toàn bộ video vào khung nhìn (Ctrl+0)", slot=self.fit_to_view)
        tb.addWidget(self.btn_fit_view)

        btn_z_out = QPushButton("−")
        btn_z_out.setFixedSize(20, 22)
        btn_z_out.setStyleSheet(mini_step_qss)
        btn_z_out.setToolTip("Thu nhỏ Timeline (Ctrl + -)")
        btn_z_out.clicked.connect(lambda: self.zoom_by_factor(1.0 / 1.2))
        tb.addWidget(btn_z_out)

        self.zoom_slider = _ResettableSlider(Qt.Orientation.Horizontal, default_value=100)
        self.zoom_slider.setRange(25, 500)  # 25% .. 500%
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(96)
        self.zoom_slider.setToolTip("Phóng to / Thu nhỏ Timeline (25% – 500% · Nhấp đúp về 100%)")
        self.zoom_slider.setStyleSheet(purple_slider_qss)
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        tb.addWidget(self.zoom_slider)

        btn_z_in = QPushButton("+")
        btn_z_in.setFixedSize(20, 22)
        btn_z_in.setStyleSheet(mini_step_qss)
        btn_z_in.setToolTip("Phóng to Timeline (Ctrl + +)")
        btn_z_in.clicked.connect(lambda: self.zoom_by_factor(1.2))
        tb.addWidget(btn_z_in)

        self.lbl_zoom_val = QLabel("100%")
        self.lbl_zoom_val.setFixedWidth(36)
        self.lbl_zoom_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_zoom_val.setStyleSheet(
            f"color: {t['text_secondary']}; font-family: 'Consolas', monospace; font-size: 10.5px;"
        )
        tb.addWidget(self.lbl_zoom_val)

        root.addWidget(make_horizontal_scroll_strip(tb_frame))

        # =====================================================================
        # KHU VỰC D, E, F, G: TRACK HEADERS (TRÁI) + RULER, TRACKS, PLAYHEAD (PHẢI)
        # =====================================================================
        self.header_splitter = ProSplitter(Qt.Orientation.Horizontal)
        self.header_splitter.setHandleWidth(5)

        self.headers_panel = QFrame()
        self.headers_panel.setMinimumWidth(88)
        self.headers_panel.setMaximumWidth(320)
        self.headers_panel.setStyleSheet(
            f"QFrame {{ background-color: {t['toolbar_bg']}; border-right: 1px solid {t['border']}; }}"
        )
        self.headers_layout = QVBoxLayout(self.headers_panel)
        self.headers_layout.setContentsMargins(0, 0, 0, 0)
        self.headers_layout.setSpacing(0)

        self.headers_scroll = QScrollArea()
        self.headers_scroll.setWidgetResizable(True)
        self.headers_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.headers_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.headers_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.headers_scroll.setMinimumWidth(88)
        self.headers_scroll.setMaximumWidth(320)
        self.headers_scroll.setWidget(self.headers_panel)

        self.canvas = _TracksCanvas(controller=self.controller)
        self.canvas.tracks = self.tracks
        self.canvas.active_track_id = "V1"
        self.canvas.playhead_moved.connect(self._on_canvas_playhead_moved)
        self.canvas.track_selected.connect(lambda _: self._rebuild_headers())
        self.canvas.clip_volume_changed.connect(lambda _cid, vol: self.clip_volume_changed.emit(vol))
        self.canvas.clip_selected.connect(self._on_canvas_clip_selected)
        self.canvas.selection_changed.connect(self._on_canvas_selection_changed)
        self.canvas.clip_double_clicked.connect(self._on_canvas_clip_double_clicked)
        self.canvas.clip_timing_changed.connect(self._on_canvas_clip_timing_changed)
        self.canvas.audio_clip_action.connect(self.audio_clip_context_action.emit)
        self.canvas.context_menu_action.connect(self._on_context_menu_action)
        self.canvas.wheel_zoom_requested.connect(self._on_wheel_zoom)
        self.canvas.wheel_hscroll_requested.connect(
            lambda dx: self.scroll.horizontalScrollBar().setValue(self.scroll.horizontalScrollBar().value() + dx)
        )
        self._show_orig_sub_track = True
        self._waveform_cache: dict[str, list[float]] = {}
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setMinimumHeight(44)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scroll.setWidget(self.canvas)
        self.scroll.setStyleSheet(
            f"QScrollArea {{ border: none; background-color: {t['timeline_bg']}; }}"
            f"QScrollBar:horizontal {{ height: 7px; background: {t['main_bg']}; }}"
            f"QScrollBar::handle:horizontal {{ background: {t['grid_line']}; border-radius: 3px; min-width: 28px; }}"
            f"QScrollBar::handle:horizontal:hover {{ background: {t['purple']}; }}"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
        )

        self.scroll.verticalScrollBar().valueChanged.connect(self.headers_scroll.verticalScrollBar().setValue)
        self.headers_scroll.verticalScrollBar().valueChanged.connect(self.scroll.verticalScrollBar().setValue)
        self.scroll.horizontalScrollBar().valueChanged.connect(self._on_hscroll_changed)

        self.header_splitter.addWidget(self.headers_scroll)
        self.header_splitter.addWidget(self.scroll)
        self.header_splitter.setStretchFactor(0, 0)
        self.header_splitter.setStretchFactor(1, 1)
        self.header_splitter.setSizes([148, 840])
        self.header_splitter.splitterMoved.connect(self._on_header_splitter_moved)
        self.header_splitter.handle_double_clicked.connect(lambda: self.set_header_width(148))
        root.addWidget(self.header_splitter, 1)

        # =====================================================================
        # KHU VỰC H & I: THANH ÂM LƯỢNG (TRÁI) + CẤU HÌNH ĐỊNH DẠNG XUẤT (PHẢI) (38px)
        # =====================================================================
        bottom_bar = QFrame()
        bottom_bar.setObjectName("TimelineBottomBar")
        bottom_bar.setFixedHeight(38)
        bottom_bar.setStyleSheet(
            f"QFrame#TimelineBottomBar {{ background-color: {t['toolbar_bg']}; border-top: 1px solid {t['border']}; }}"
        )
        bl = QHBoxLayout(bottom_bar)
        bl.setContentsMargins(10, 0, 10, 0)
        bl.setSpacing(6)

        # --- H: Giọng gốc & Giọng lồng ---
        vol_lbl_qss = (
            f"QPushButton {{ background: transparent; border: none; color: {t['text_secondary']}; "
            "font-size: 11px; font-weight: 500; padding: 2px 4px; border-radius: 4px; }"
            f"QPushButton:hover {{ background-color: {t['track_hover']}; color: {t['text_primary']}; }}"
        )

        self.btn_orig_vol_lbl = QPushButton("Giọng gốc")
        self.btn_orig_vol_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_orig_vol_lbl.setToolTip("Nhấn để tắt / bật nhanh Giọng gốc")
        self.btn_orig_vol_lbl.setStyleSheet(vol_lbl_qss)
        self.btn_orig_vol_lbl.clicked.connect(self._toggle_orig_mute)
        bl.addWidget(self.btn_orig_vol_lbl)

        btn_orig_dec = QPushButton("−")
        btn_orig_dec.setFixedSize(20, 22)
        btn_orig_dec.setStyleSheet(mini_step_qss)
        btn_orig_dec.setToolTip("Giảm âm lượng giọng gốc (-5%, giữ Shift -1%)")
        btn_orig_dec.clicked.connect(lambda: self._step_volume("orig", -5))
        bl.addWidget(btn_orig_dec)

        self.orig_vol_slider = _ResettableSlider(Qt.Orientation.Horizontal, default_value=100)
        self.orig_vol_slider.setRange(0, 200)
        self.orig_vol_slider.setValue(115)
        self.orig_vol_slider.setFixedWidth(92)
        self.orig_vol_slider.setToolTip("Âm lượng Giọng gốc (0% – 200% · Nhấp đúp về 100%)")
        self.orig_vol_slider.setStyleSheet(purple_slider_qss)
        self.orig_vol_slider.valueChanged.connect(self._on_orig_volume_changed)
        bl.addWidget(self.orig_vol_slider)

        btn_orig_inc = QPushButton("+")
        btn_orig_inc.setFixedSize(20, 22)
        btn_orig_inc.setStyleSheet(mini_step_qss)
        btn_orig_inc.setToolTip("Tăng âm lượng giọng gốc (+5%, giữ Shift +1%)")
        btn_orig_inc.clicked.connect(lambda: self._step_volume("orig", 5))
        bl.addWidget(btn_orig_inc)

        self.lbl_orig_vol_val = QLabel("115%")
        self.lbl_orig_vol_val.setFixedWidth(36)
        self.lbl_orig_vol_val.setStyleSheet(
            f"color: {t['text_primary']}; font-family: 'Consolas', monospace; font-size: 11px; font-weight: 600;"
        )
        bl.addWidget(self.lbl_orig_vol_val)

        bl.addSpacing(8)

        self.btn_dub_vol_lbl = QPushButton("Giọng lồng")
        self.btn_dub_vol_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dub_vol_lbl.setToolTip("Nhấn để tắt / bật nhanh Giọng lồng")
        self.btn_dub_vol_lbl.setStyleSheet(vol_lbl_qss)
        self.btn_dub_vol_lbl.clicked.connect(self._toggle_dub_mute)
        bl.addWidget(self.btn_dub_vol_lbl)

        btn_dub_dec = QPushButton("−")
        btn_dub_dec.setFixedSize(20, 22)
        btn_dub_dec.setStyleSheet(mini_step_qss)
        btn_dub_dec.setToolTip("Giảm âm lượng giọng lồng (-5%, giữ Shift -1%)")
        btn_dub_dec.clicked.connect(lambda: self._step_volume("dub", -5))
        bl.addWidget(btn_dub_dec)

        self.dub_vol_slider = _ResettableSlider(Qt.Orientation.Horizontal, default_value=100)
        self.dub_vol_slider.setRange(0, 200)
        self.dub_vol_slider.setValue(120)
        self.dub_vol_slider.setFixedWidth(92)
        self.dub_vol_slider.setToolTip("Âm lượng Giọng lồng (0% – 200% · Nhấp đúp về 100%)")
        self.dub_vol_slider.setStyleSheet(purple_slider_qss)
        self.dub_vol_slider.valueChanged.connect(self._on_dub_volume_changed)
        bl.addWidget(self.dub_vol_slider)

        btn_dub_inc = QPushButton("+")
        btn_dub_inc.setFixedSize(20, 22)
        btn_dub_inc.setStyleSheet(mini_step_qss)
        btn_dub_inc.setToolTip("Tăng âm lượng giọng lồng (+5%, giữ Shift +1%)")
        btn_dub_inc.clicked.connect(lambda: self._step_volume("dub", 5))
        bl.addWidget(btn_dub_inc)

        self.lbl_dub_vol_val = QLabel("120%")
        self.lbl_dub_vol_val.setFixedWidth(36)
        self.lbl_dub_vol_val.setStyleSheet(
            f"color: {t['text_primary']}; font-family: 'Consolas', monospace; font-size: 11px; font-weight: 600;"
        )
        bl.addWidget(self.lbl_dub_vol_val)

        bl.addStretch()

        # --- I: Cấu hình Tỷ lệ · Độ phân giải · FPS · Áp dụng (Teal-Cyan) ---
        combo_qss = (
            f"QComboBox {{ background-color: {t['track_bg']}; color: {t['text_primary']}; "
            f"border: 1px solid {t['border']}; border-radius: 6px; padding: 2px 8px; font-size: 11px; min-height: 24px; }}"
            f"QComboBox:hover {{ border-color: {t['purple']}; }}"
            "QComboBox::drop-down { border: none; width: 16px; }"
            f"QComboBox QAbstractItemView {{ background-color: {t['timeline_bg']}; color: {t['text_primary']}; "
            f"border: 1px solid {t['border']}; selection-background-color: {t['purple']}; }}"
        )

        self.btn_fmt_settings = QPushButton()
        self.btn_fmt_settings.setIcon(make_svg_icon("settings", t["text_secondary"], 14))
        self.btn_fmt_settings.setIconSize(QSize(14, 14))
        self.btn_fmt_settings.setFixedSize(26, 26)
        self.btn_fmt_settings.setToolTip("Cài đặt cấu hình đầu ra video")
        self.btn_fmt_settings.setStyleSheet(nav_btn_qss)
        self.btn_fmt_settings.clicked.connect(self._apply_project_format)
        bl.addWidget(self.btn_fmt_settings)

        self.cmb_aspect = QComboBox()
        self.cmb_aspect.addItems([
            "Tỷ lệ: Gốc",
            "16:9",
            "9:16",
            "1:1",
            "4:5",
            "4:3",
            "3:4",
            "21:9",
            "Tùy chỉnh",
        ])
        self.cmb_aspect.setFixedWidth(92)
        self.cmb_aspect.setStyleSheet(combo_qss)
        self.cmb_aspect.setToolTip("Tỷ lệ khung hình xuất video")
        bl.addWidget(self.cmb_aspect)

        self.cmb_resolution = QComboBox()
        self.cmb_resolution.addItems([
            "Theo nguồn",
            "480p",
            "720p",
            "1080p",
            "1440p",
            "2160p (4K)",
            "Tùy chỉnh",
        ])
        self.cmb_resolution.setCurrentText("1080p")
        self.cmb_resolution.setFixedWidth(90)
        self.cmb_resolution.setStyleSheet(combo_qss)
        self.cmb_resolution.setToolTip("Độ phân giải xuất video")
        bl.addWidget(self.cmb_resolution)

        self.cmb_fps = QComboBox()
        self.cmb_fps.addItems([
            "Theo nguồn",
            "23.976 FPS",
            "24 FPS",
            "25 FPS",
            "29.97 FPS",
            "30 FPS",
            "50 FPS",
            "60 FPS",
        ])
        self.cmb_fps.setCurrentText("60 FPS")
        self.cmb_fps.setFixedWidth(86)
        self.cmb_fps.setStyleSheet(combo_qss)
        self.cmb_fps.setToolTip("Tốc độ khung hình (FPS)")
        bl.addWidget(self.cmb_fps)

        self.btn_apply_format = QPushButton("✓ Áp dụng")
        self.btn_apply_format.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_format.setFixedHeight(26)
        self.btn_apply_format.setToolTip("Áp dụng tỷ lệ, độ phân giải và FPS cho dự án hiện tại")
        self.btn_apply_format.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #14B8A6, stop:1 #22D3EE); "
            "color: #061316; border: none; border-radius: 6px; padding: 0 12px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2DD4BF, stop:1 #38E8FF); }"
            "QPushButton:pressed { background: #0D9488; color: #FFFFFF; }"
        )
        self.btn_apply_format.clicked.connect(self._apply_project_format)
        bl.addWidget(self.btn_apply_format)

        self._bottom_bar = bottom_bar
        self._bottom_bar_wrap = make_horizontal_scroll_strip(bottom_bar)
        root.addWidget(self._bottom_bar_wrap)

        self._rebuild_headers()
        self._update_timecode_label()
        self.canvas.sync_size()

    def set_bottom_bar_visible(self, visible: bool) -> None:
        if hasattr(self, "_bottom_bar_wrap"):
            self._bottom_bar_wrap.setVisible(bool(visible))

    # ------------------------------------------------------------------
    # Điều khiển Khu vực A, C, H, I & Đồng bộ TimelineController
    # ------------------------------------------------------------------
    def _update_timecode_label(self) -> None:
        cur = self.controller.format_timecode(self.canvas.playhead_ms)
        tot = self.controller.format_timecode(self.canvas.video_duration_ms or self.canvas.duration_ms)
        self.btn_timecode.setText(f"{cur} / {tot}")

    def recompute_sync_warnings(self) -> list[str]:
        """Tính lại cảnh báo đồng bộ thực tế từng track so với video_duration_ms (KHÔNG giấu clip vượt biên)."""
        d_ms = self.canvas.video_duration_ms
        msgs: list[str] = []
        targets: list[int] = []
        max_end = max(self.canvas.duration_ms, d_ms)
        if d_ms > 0:
            for tr in self.tracks:
                if tr.kind == "V":
                    continue
                for c in tr.clips:
                    max_end = max(max_end, c.end_ms)
                    if tr.kind in ("S", "T"):
                        b = sync_bounds(c.start_ms, c.end_ms, d_ms)
                        if b:
                            msgs.append(f"[{tr.track_id}] {c.label}: {b} (+{(c.end_ms - d_ms)/1000:.2f}s)")
                            targets.append(c.start_ms)
                    elif tr.kind == "A":
                        vr = sync_voice_range(c.start_ms, c.duration_ms, d_ms)
                        if vr.after > 0:
                            msgs.append(f"[{tr.track_id}] {c.label}: Giọng lồng vượt cuối video (+{vr.after/1000:.2f}s)")
                            targets.append(c.start_ms)
        self._sync_warning_targets_ms = targets
        if max_end > self.canvas.duration_ms:
            self.canvas.duration_ms = max_end
        if msgs:
            self.btn_sync_warnings.setText(f"⚠ {len(msgs)} cảnh báo")
            self.btn_sync_warnings.setToolTip("\n".join(msgs[:12]))
            self.btn_sync_warnings.setStyleSheet(
                "QPushButton { background: rgba(239, 68, 68, 0.20); border: 1px solid #EF4444; "
                "border-radius: 5px; padding: 0 7px; font-size: 10px; font-weight: 700; color: #FCA5A5; }"
                "QPushButton:hover { background: rgba(239, 68, 68, 0.35); }"
            )
        else:
            self.btn_sync_warnings.setText("✓ 0 cảnh báo")
            self.btn_sync_warnings.setToolTip("Tất cả phụ đề & giọng lồng nằm gọn trong thời lượng video.")
            self.btn_sync_warnings.setStyleSheet(
                "QPushButton { background: rgba(34, 197, 94, 0.14); border: 1px solid rgba(34, 197, 94, 0.45); "
                "border-radius: 5px; padding: 0 7px; font-size: 10px; font-weight: 700; color: #22C55E; }"
            )
        return msgs

    def _jump_to_first_sync_warning(self) -> None:
        if self._sync_warning_targets_ms:
            ms = self._sync_warning_targets_ms[0]
            self.set_playhead_ms(ms)
            self.playhead_seeked.emit(ms)

    def _on_canvas_playhead_moved(self, pos_ms: int) -> None:
        self.controller.current_time_sec = max(0.0, pos_ms / 1000.0)
        self._update_timecode_label()
        self.playhead_seeked.emit(pos_ms)

    def set_playing_state(self, playing: bool) -> None:
        self._is_playing = bool(playing)
        self.btn_play_pause.setIcon(make_svg_icon("pause" if self._is_playing else "play", "#FFFFFF", 13))

    def _on_play_pause_clicked(self) -> None:
        self.play_pause_requested.emit()

    def _step_frame(self, direction: int) -> None:
        step_ms = 33 if direction > 0 else -33
        nxt = max(0, min(self.canvas.duration_ms, self.canvas.playhead_ms + step_ms))
        self.set_playhead_ms(nxt)
        self.playhead_seeked.emit(nxt)
        self.step_frame_requested.emit(1 if direction > 0 else -1)

    def _prompt_jump_to_time(self) -> None:
        cur_txt = self.controller.format_timecode(self.canvas.playhead_ms)
        text, ok = QInputDialog.getText(
            self,
            "Nhảy đến mốc thời gian",
            "Nhập thời gian (SS, MM:SS hoặc HH:MM:SS):",
            text=cur_txt,
        )
        if not ok or not text.strip():
            return
        parts = [p.strip() for p in text.strip().split(":")]
        try:
            if len(parts) == 1:
                sec = float(parts[0])
            elif len(parts) == 2:
                sec = int(parts[0]) * 60 + float(parts[1])
            elif len(parts) == 3:
                sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            else:
                return
        except ValueError:
            return
        ms = max(0, min(self.canvas.duration_ms, int(round(sec * 1000.0))))
        self.set_playhead_ms(ms)
        self.playhead_seeked.emit(ms)

    def _on_expand_toggled(self, checked: bool) -> None:
        self._timeline_expanded = bool(checked)
        self.btn_expand_timeline.setIcon(
            make_svg_icon("minimize" if checked else "maximize", TIMELINE_PURPLE_THEME["cyan"] if checked else TIMELINE_PURPLE_THEME["text_secondary"], 13)
        )
        self.timeline_expand_toggled.emit(checked)

    def _step_preview_speed(self, delta_pct: int) -> None:
        self.speed_slider.setValue(max(25, min(400, self.speed_slider.value() + delta_pct)))

    def _on_preview_speed_changed(self, value: int) -> None:
        spd = round(max(0.25, min(4.0, value / 100.0)), 2)
        self.controller.preview_speed = spd
        self.lbl_speed_val.setText(f"{spd:.2f}x")
        self.preview_speed_changed.emit(spd)

    def _step_volume(self, which: str, step: int) -> None:
        from PySide6.QtWidgets import QApplication
        mods = QApplication.keyboardModifiers()
        eff = (1 if step > 0 else -1) if (mods & Qt.KeyboardModifier.ShiftModifier) else step
        slider = self.orig_vol_slider if which == "orig" else self.dub_vol_slider
        slider.setValue(max(0, min(200, slider.value() + eff)))

    def _on_orig_volume_changed(self, val: int) -> None:
        self.controller.settings.orig_volume_pct = int(val)
        self._orig_muted = val == 0
        if val > 0:
            self._orig_last_vol = val
        self.lbl_orig_vol_val.setText(f"{val}%")
        self.orig_volume_changed.emit(int(val))

    def _on_dub_volume_changed(self, val: int) -> None:
        self.controller.settings.dub_volume_pct = int(val)
        self._dub_muted = val == 0
        if val > 0:
            self._dub_last_vol = val
        self.lbl_dub_vol_val.setText(f"{val}%")
        self.dub_volume_changed.emit(int(val))

    def _toggle_orig_mute(self) -> None:
        if self._orig_muted or self.orig_vol_slider.value() == 0:
            self.orig_vol_slider.setValue(max(50, self._orig_last_vol))
        else:
            self._orig_last_vol = self.orig_vol_slider.value()
            self.orig_vol_slider.setValue(0)

    def _toggle_dub_mute(self) -> None:
        if self._dub_muted or self.dub_vol_slider.value() == 0:
            self.dub_vol_slider.setValue(max(50, self._dub_last_vol))
        else:
            self._dub_last_vol = self.dub_vol_slider.value()
            self.dub_vol_slider.setValue(0)

    def _apply_project_format(self) -> None:
        aspect = self.cmb_aspect.currentText().replace("Tỷ lệ: ", "")
        res = self.cmb_resolution.currentText()
        fps = self.cmb_fps.currentText()
        self.controller.settings.aspect_ratio = aspect
        self.controller.settings.resolution = res
        self.controller.settings.fps = fps
        self.project_format_applied.emit({
            "aspect_ratio": aspect,
            "resolution": res,
            "fps": fps,
            "orig_volume_pct": self.orig_vol_slider.value(),
            "dub_volume_pct": self.dub_vol_slider.value(),
        })

    def _on_hscroll_changed(self, val: int) -> None:
        self.controller.scroll_offset_x = float(max(0, val))

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if hasattr(self, "scroll"):
            vp_w = self.scroll.viewport().width()
            if vp_w > 80:
                self.controller.viewport_width = float(vp_w)
                self.canvas.sync_size()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if hasattr(self, "scroll"):
            vp_w = self.scroll.viewport().width()
            if vp_w > 80:
                self.controller.viewport_width = float(vp_w)
                self.canvas.sync_size()

    def _on_media_ready(self, path_str: str, media: object) -> None:
        if isinstance(media, TimelineMediaData):
            # Giới hạn LRU bộ nhớ Filmstrip/Waveform theo ResourceGovernor chống phình RAM khi đổi 20+ video (§12)
            try:
                from core.resource_manager.resource_governor import get_resource_governor

                max_entries = max(2, int(get_resource_governor().current_policy().timeline_media_cache_entries))
            except Exception:
                max_entries = 4
            store = self.canvas.media_by_path
            if path_str in store:
                store.pop(path_str, None)
            store[path_str] = media
            while len(store) > max_entries:
                old_k = next(iter(store))
                old_m = store.pop(old_k, None)
                if isinstance(old_m, TimelineMediaData):
                    old_m.thumbnails.clear()
                    old_m.waveform_peaks.clear()
            self.canvas.update()

    def set_header_width(self, px: int) -> None:
        w = max(88, min(320, int(px)))
        sizes = self.header_splitter.sizes()
        total = max(400, sum(sizes) if len(sizes) == 2 else 950)
        self.header_splitter.setSizes([w, max(200, total - w)])
        self.header_width_changed.emit(w)

    def header_width(self) -> int:
        sizes = self.header_splitter.sizes()
        return sizes[0] if sizes else 126

    def _on_header_splitter_moved(self, _pos: int, _idx: int) -> None:
        sizes = self.header_splitter.sizes()
        if sizes:
            self.header_width_changed.emit(sizes[0])

    # --- Chiều cao track ---
    def set_track_height(self, px: int) -> None:
        clamped = max(44, min(110, int(px)))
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
        self.controller.project_duration_sec = self.canvas.duration_ms / 1000.0
        self._update_timecode_label()
        self.canvas.sync_size()

    def set_playhead_ms(self, pos_ms: int) -> None:
        old_ms = self.canvas.playhead_ms
        new_ms = max(0, int(pos_ms))
        if old_ms == new_ms:
            return
        old_x = self.canvas._ms_to_x(old_ms)
        self.canvas.playhead_ms = new_ms
        self.controller.current_time_sec = new_ms / 1000.0
        self._update_timecode_label()
        # Chỉ vẽ lại đúng 2 dải dọc hẹp của Playhead cũ & mới (tách lớp Playhead khỏi lớp Clip tĩnh · §09)
        new_x = self.canvas._ms_to_x(new_ms)
        h = self.canvas.height()
        if abs(new_x - old_x) <= 40:
            x0 = max(0, min(old_x, new_x) - 10)
            w = abs(new_x - old_x) + 22
            self.canvas.update(QRect(x0, 0, w, h))
        else:
            self.canvas.update(QRect(max(0, old_x - 10), 0, 22, h))
            self.canvas.update(QRect(max(0, new_x - 10), 0, 22, h))

    def set_video_speed(self, speed: float) -> None:
        spd = max(0.25, min(4.0, float(speed)))
        v1 = self._find_track("V1")
        if v1:
            for c in v1.clips:
                c.speed = spd
            self.canvas.update()

    def load_video_clip(self, name: str, duration_ms: int, video_path: Path | None = None) -> None:
        """Nạp clip Video+Audio hợp nhất lên Track V1 và kích hoạt trích xuất Filmstrip + Waveform nền."""
        dur = max(1000, int(duration_ms))
        self.canvas.video_duration_ms = dur
        self.set_duration_ms(dur)
        v1 = self._find_track("V1")
        if v1 is None:
            v1 = TimelineTrack(track_id="V1", kind="V", name="Video")
            self.tracks.append(v1)
        src_str = str(Path(video_path).resolve()) if video_path and Path(video_path).is_file() else ""
        clip = TimelineClip(
            clip_id=self._next_clip_id(),
            label=name,
            start_ms=0,
            end_ms=dur,
            source_in_ms=0,
            source_out_ms=dur,
            source_path=src_str,
            has_embedded_audio=True,
            volume=1.0,
        )
        v1.clips = [clip]
        self.canvas.selected_clip_id = clip.clip_id
        self.canvas.active_track_id = "V1"
        self._rebuild_headers()
        self.canvas.sync_size()
        if src_str:
            self.media_loader.request_media(Path(src_str))

    def load_subtitle_clips(self, items: list[tuple[int, int, str]]) -> None:
        t1 = self._find_track("T1")
        if not t1:
            return
        t1.clips = [
            TimelineClip(clip_id=self._next_clip_id(), label=lbl[:24], start_ms=s, end_ms=max(s + 300, e))
            for s, e, lbl in items
        ]
        self.canvas.sync_size()

    def load_fx_clips(self, effects: list[object]) -> None:
        """Tạo/cập nhật Track FX trên Timeline khi có hiệu ứng hình ảnh theo thời gian."""
        others = [t for t in self.tracks if t.kind != "F"]
        if not effects:
            if len(others) != len(self.tracks):
                self.tracks = others
                self.canvas.tracks = self.tracks
                self._rebuild_headers()
                self.canvas.sync_size()
            return
        clips = [
            TimelineClip(
                clip_id=str(getattr(fx, "fx_uid", f"fx_{i}")),
                label=str(getattr(fx, "name", f"FX {i + 1}")),
                start_ms=int(getattr(fx, "start_ms", 0)),
                end_ms=max(int(getattr(fx, "start_ms", 0)) + 200, int(getattr(fx, "end_ms", self.canvas.duration_ms))),
                muted=not bool(getattr(fx, "enabled", True)),
            )
            for i, fx in enumerate(effects)
        ]
        fx_track = TimelineTrack(track_id="F1", kind="F", name="FX Hiệu ứng", clips=clips)
        self.tracks = [fx_track] + others
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

    def load_sub_mask_regions(self, regions: list[object]) -> None:
        """Tạo/cập nhật Track độc lập C1 – Che phụ đề gốc (#DC557A) trên Timeline."""
        others = [t for t in self.tracks if t.track_id not in ("C1", "M1") and t.kind not in ("C", "M")]
        clips: list[TimelineClip] = []
        for idx, r in enumerate(regions or []):
            s_ms = 0 if getattr(r, "apply_full_video", True) else int(getattr(r, "start_ms", 0))
            e_ms = self.canvas.duration_ms if getattr(r, "apply_full_video", True) else max(s_ms + 300, int(getattr(r, "end_ms", self.canvas.duration_ms)))
            clips.append(
                TimelineClip(
                    clip_id=str(getattr(r, "region_id", f"mask_{idx}")),
                    label=str(getattr(r, "name", f"Che Sub {idx + 1}")),
                    start_ms=s_ms,
                    end_ms=e_ms,
                    color_hex="#DC557A",
                    muted=not bool(getattr(r, "visible", True)),
                )
            )
        if clips:
            mask_track = TimelineTrack(track_id="C1", kind="C", name="C1 · Che sub", clips=clips, locked=False)
            self.tracks = others + [mask_track]
            self.tracks.sort(key=_track_sort_key)
        else:
            self.tracks = others
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

    def load_overlay_layers(self, overlays: list[object]) -> None:
        """Tạo/cập nhật Track độc lập V2 – Video lớp phủ (#CC8A35) trên Timeline."""
        others = [t for t in self.tracks if t.track_id not in ("V2", "O1") and t.kind != "O"]
        clips: list[TimelineClip] = []
        for idx, ov in enumerate(overlays or []):
            s_ms = int(getattr(ov, "start_ms", 0) or 0)
            e_ms = int(getattr(ov, "end_ms", self.canvas.duration_ms) or self.canvas.duration_ms)
            if e_ms <= s_ms:
                e_ms = max(s_ms + 500, self.canvas.duration_ms)
            lbl = str(getattr(ov, "name", "") or Path(str(getattr(ov, "path", f"Lớp phủ {idx + 1}"))).name)
            clips.append(
                TimelineClip(
                    clip_id=str(getattr(ov, "layer_id", f"ov_{idx}")),
                    label=lbl[:28],
                    start_ms=s_ms,
                    end_ms=e_ms,
                    color_hex="#CC8A35",
                    muted=not bool(getattr(ov, "visible", True)),
                )
            )
        if clips:
            ov_track = TimelineTrack(track_id="V2", kind="O", name="V2 · Lớp phủ", clips=clips, locked=False)
            self.tracks = others + [ov_track]
            self.tracks.sort(key=_track_sort_key)
        else:
            self.tracks = others
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

    def load_color_filters(self, stack: object | None) -> None:
        """Tạo/cập nhật Track độc lập F1 – Bộ lọc và hiệu ứng (#4F78C4) trên Timeline."""
        others = [t for t in self.tracks if t.track_id != "F1" and t.kind != "F"]
        has_active = False
        label = "Bộ lọc màu"
        if stack is not None:
            if hasattr(stack, "is_neutral"):
                has_active = not bool(stack.is_neutral())
            else:
                has_active = True
            preset = str(getattr(stack, "preset_name", "") or "").strip()
            if preset:
                label = f"Bộ lọc · {preset}"
        if has_active:
            f_clip = TimelineClip(
                clip_id="filter_f1_main",
                label=label[:28],
                start_ms=0,
                end_ms=max(1000, self.canvas.duration_ms),
                color_hex="#4F78C4",
            )
            f_track = TimelineTrack(track_id="F1", kind="F", name="F1 · Bộ lọc", clips=[f_clip], locked=False)
            self.tracks = others + [f_track]
            self.tracks.sort(key=_track_sort_key)
        else:
            self.tracks = others
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

    def ensure_10_track_skeleton(self, *, collapse_empty: bool = True) -> list[str]:
        """Bảo đảm Timeline có thể truy cập đủ 10 track độc lập (§02 & §13), thu gọn track trống để không che Preview."""
        specs = (
            ("T1", "T", "T1 · Text"),
            ("SUB_ORIG", "S", "S1 · Phụ đề gốc"),
            ("SUB_VI", "S", "S2 · Phụ đề dịch"),
            ("V1", "V", "V1 · Video gốc"),
            ("V2", "O", "V2 · Lớp phủ"),
            ("C1", "C", "C1 · Che sub"),
            ("F1", "F", "F1 · Bộ lọc"),
            ("DUB_AI", "A", "A1 · Giọng AI"),
            ("A2", "A", "A2 · Âm thanh gốc"),
            ("A3", "A", "A3 · Nhạc nền"),
        )
        existing = {t.track_id: t for t in self.tracks}
        for tid, kind, name in specs:
            if tid not in existing:
                is_opt = tid in ("V2", "C1", "F1", "A2", "A3")
                tr = TimelineTrack(
                    track_id=tid,
                    kind=kind,
                    name=name,
                    locked=False,
                    visible=True,
                    collapsed=(collapse_empty and is_opt),
                )
                self.tracks.append(tr)
                existing[tid] = tr
            else:
                existing[tid].locked = False  # Mặc định mở khóa toàn bộ track (§01)
        self.tracks.sort(key=_track_sort_key)
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()
        return [t.track_id for t in self.tracks]

    def load_text_layers(self, layers: list[object]) -> None:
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
        # Tính mốc source_in/out chính xác để thumbnail & waveform hai nửa khớp tuyệt đối
        delta_ms = int(round((pos - clip.start_ms) * clip.speed))
        mid_src = clip.source_in_ms + delta_ms
        orig_out = clip.source_out_ms if clip.source_out_ms > clip.source_in_ms else (clip.source_in_ms + clip.duration_ms)

        right = TimelineClip(
            clip_id=self._next_clip_id(),
            label=f"{clip.label} (2)",
            start_ms=pos,
            end_ms=clip.end_ms,
            muted=clip.muted,
            group_id=clip.group_id,
            source_in_ms=mid_src,
            source_out_ms=orig_out,
            source_path=clip.source_path,
            has_embedded_audio=clip.has_embedded_audio,
            volume=clip.volume,
            speed=clip.speed,
        )
        clip.end_ms = pos
        clip.source_out_ms = mid_src
        idx = track.clips.index(clip)
        track.clips.insert(idx + 1, right)
        self.canvas.selected_clip_id = right.clip_id
        self.canvas.update()
        self.tracks_changed.emit()
        return True

    def detach_audio_from_selected_clip(self) -> bool:
        """Tách âm thanh gốc khỏi Combined Video Track ra một Audio Track độc lập (A1 Audio)."""
        track, clip = self._selected_track_and_clip()
        if not track or not clip or track.kind != "V" or not clip.has_embedded_audio:
            return False
        self._push_undo()
        clip.has_embedded_audio = False
        a_track = next((t for t in self.tracks if t.kind == "A"), None)
        if a_track is None:
            a_track = TimelineTrack(track_id="A1", kind="A", name="A1 Audio tách")
            self.tracks.append(a_track)
        audio_clip = TimelineClip(
            clip_id=self._next_clip_id(),
            label=f"Audio · {clip.label}",
            start_ms=clip.start_ms,
            end_ms=clip.end_ms,
            muted=clip.muted,
            group_id=clip.group_id,
            source_in_ms=clip.source_in_ms,
            source_out_ms=clip.source_out_ms,
            source_path=clip.source_path,
            has_embedded_audio=False,
            volume=clip.volume,
            speed=clip.speed,
        )
        a_track.clips.append(audio_clip)
        self._rebuild_headers()
        self.canvas.sync_size()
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
            label=f"{clip.label} (copy)",
            start_ms=clip.end_ms,
            end_ms=clip.end_ms + dur,
            muted=clip.muted,
            group_id=clip.group_id,
            source_in_ms=clip.source_in_ms,
            source_out_ms=clip.source_out_ms,
            source_path=clip.source_path,
            has_embedded_audio=clip.has_embedded_audio,
            volume=clip.volume,
            speed=clip.speed,
        )
        track.clips.append(dup)
        self.canvas.selected_clip_id = dup.clip_id
        self.canvas.duration_ms = max(self.canvas.duration_ms, dup.end_ms + 2000)
        self.canvas.sync_size()
        self.tracks_changed.emit()
        return True

    def copy_or_paste_clip(self) -> None:
        track, clip = self._selected_track_and_clip()
        if clip is not None and (self._clipboard is None or self._clipboard.clip_id != clip.clip_id):
            self._clipboard = copy.deepcopy(clip)
            return
        if self._clipboard and track:
            self._push_undo()
            dur = self._clipboard.duration_ms
            pasted = copy.deepcopy(self._clipboard)
            pasted.clip_id = self._next_clip_id()
            pasted.start_ms = self.canvas.playhead_ms
            pasted.end_ms = pasted.start_ms + dur
            track.clips.append(pasted)
            self.canvas.selected_clip_id = pasted.clip_id
            self.canvas.sync_size()
            self.tracks_changed.emit()

    def add_marker_at_playhead(self) -> None:
        if self.canvas.playhead_ms not in self.canvas.markers_ms:
            self.canvas.markers_ms.append(self.canvas.playhead_ms)
            self.canvas.update()

    def group_active_track_clips(self) -> None:
        track = self._find_track(self.canvas.active_track_id)
        if not track or not track.clips:
            return
        self._push_undo()
        gid = f"G{track.track_id}"
        for c in track.clips:
            c.group_id = gid
        self.canvas.update()
        self.tracks_changed.emit()

    def ungroup_active_track_clips(self) -> None:
        track = self._find_track(self.canvas.active_track_id)
        if not track or not track.clips:
            return
        self._push_undo()
        for c in track.clips:
            c.group_id = ""
        self.canvas.update()
        self.tracks_changed.emit()

    def close_gaps_active_track(self) -> None:
        track = self._find_track(self.canvas.active_track_id)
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
        self.canvas.update()
        self.tracks_changed.emit()

    def toggle_mute_selected(self) -> None:
        track, clip = self._selected_track_and_clip()
        if clip:
            self._push_undo()
            clip.muted = not clip.muted
        elif track:
            self._push_undo()
            track.muted = not track.muted
            self._rebuild_headers()
        self.canvas.update()
        self.tracks_changed.emit()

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
        label_map = {"V": "Video", "A": "Audio / BGM", "T": "Văn bản"}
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
            self.canvas.sync_size()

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
        self.controller.snap_enabled = checked

    def _sync_after_zoom(self) -> None:
        pct = max(25, min(500, self.controller.zoom_percent))
        self.lbl_zoom_val.setText(f"{pct}%")
        if self.zoom_slider.value() != pct:
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(pct)
            self.zoom_slider.blockSignals(False)
        self.canvas.sync_size()
        hbar = self.scroll.horizontalScrollBar()
        hbar.blockSignals(True)
        hbar.setValue(int(round(self.controller.scroll_offset_x)))
        hbar.blockSignals(False)

    def set_zoom_percent(self, pct: int, anchor_viewport_x: float | None = None) -> None:
        vp_w = self.scroll.viewport().width()
        if vp_w > 80:
            self.controller.viewport_width = float(vp_w)
        self.controller.scroll_offset_x = float(self.scroll.horizontalScrollBar().value())
        self.controller.current_time_sec = self.canvas.playhead_ms / 1000.0
        clamped_pct = max(25, min(500, int(pct)))
        self.controller.set_zoom_factor(clamped_pct / 100.0, anchor_viewport_x=anchor_viewport_x)
        self._sync_after_zoom()

    def zoom_by_factor(self, multiplier: float, anchor_viewport_x: float | None = None) -> None:
        vp_w = self.scroll.viewport().width()
        if vp_w > 80:
            self.controller.viewport_width = float(vp_w)
        self.controller.scroll_offset_x = float(self.scroll.horizontalScrollBar().value())
        self.controller.current_time_sec = self.canvas.playhead_ms / 1000.0
        self.controller.zoom_by_factor(multiplier, anchor_viewport_x=anchor_viewport_x)
        self._sync_after_zoom()

    def _on_zoom_changed(self, value: int) -> None:
        self.set_zoom_percent(value)

    def _on_wheel_zoom(self, delta: int, anchor_vp_x: float) -> None:
        mult = 1.15 if delta > 0 else (1.0 / 1.15)
        self.zoom_by_factor(mult, anchor_viewport_x=anchor_vp_x)

    def fit_to_view(self) -> None:
        vp_w = max(240, self.scroll.viewport().width())
        self.controller.project_duration_sec = max(1.0, self.canvas.duration_ms / 1000.0)
        self.controller.fit_to_viewport(viewport_width=float(vp_w), horizontal_padding=28.0)
        self._sync_after_zoom()

    def _rebuild_headers(self) -> None:
        while self.headers_layout.count():
            item = self.headers_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        t = TIMELINE_PURPLE_THEME
        hdr_top = QLabel("  Tracks")
        hdr_top.setFixedHeight(_TracksCanvas.RULER_H)
        hdr_top.setStyleSheet(
            f"color: {t['text_secondary']}; background-color: {t['toolbar_bg']}; "
            f"font-weight: 600; font-size: 10.5px; border-bottom: 1px solid {t['border']};"
        )
        self.headers_layout.addWidget(hdr_top)

        for idx, tr in enumerate(self.tracks):
            row = QFrame()
            row.setFixedHeight(self.canvas.row_height_for(tr))
            is_act = tr.track_id == self.canvas.active_track_id
            bg = t["track_hover"] if is_act else t["track_bg"]
            border_l = f"3px solid {t['purple']}" if is_act else "3px solid transparent"
            row.setStyleSheet(
                f"QFrame {{ background-color: {bg}; border-left: {border_l}; border-bottom: 1px solid {t['border']}; }}"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 0, 3, 0)
            rl.setSpacing(2)

            ico_lbl = QLabel()
            ico_kind = "video" if tr.kind == "V" else ("volume_on" if tr.kind == "A" else ("layers" if tr.kind in ("O", "C", "F") else "type"))
            ico_col = TRACK_COLORS.get(tr.track_id) or TRACK_COLORS.get(tr.kind, t["text_primary"])
            ico_lbl.setPixmap(make_svg_icon(ico_kind, ico_col, 13).pixmap(13, 13))
            ico_lbl.setStyleSheet("border: none; background: transparent;")
            rl.addWidget(ico_lbl)

            lbl = QLabel(tr.name)
            lbl.setStyleSheet(
                f"color: {t['text_primary'] if is_act else t['text_secondary']}; "
                "font-size: 11px; font-weight: 600; border: none; background: transparent;"
            )
            rl.addWidget(lbl, 1)

            # Cụm nút gọn gàng theo phong cách tối giản: Khóa · Ẩn/Hiện · Tắt tiếng
            hdr_btn_qss = (
                "QPushButton { border: none; background: transparent; padding: 0; border-radius: 4px; }"
                f"QPushButton:hover {{ background-color: {t['border']}; }}"
            )

            btn_lock = QPushButton()
            btn_lock.setIcon(make_svg_icon("lock" if tr.locked else "lock_open", t["error"] if tr.locked else t["text_secondary"], 11))
            btn_lock.setIconSize(QSize(11, 11))
            btn_lock.setFixedSize(18, 18)
            btn_lock.setToolTip("Mở khóa Track" if tr.locked else "Khóa Track (không cho quét/chỉnh sửa)")
            btn_lock.setStyleSheet(
                f"QPushButton {{ border: none; border-radius: 4px; "
                f"background: {'rgba(239,68,68,0.22)' if tr.locked else 'transparent'}; }}"
                f"QPushButton:hover {{ background-color: {t['border']}; }}"
            )
            btn_lock.clicked.connect(lambda _=False, i=idx: self._toggle_track_lock(i))
            rl.addWidget(btn_lock)

            btn_vis = QPushButton()
            btn_vis.setIcon(make_svg_icon("eye" if tr.visible else "eye_off", t["cyan"] if tr.visible else t["text_disabled"], 11))
            btn_vis.setIconSize(QSize(11, 11))
            btn_vis.setFixedSize(18, 18)
            btn_vis.setToolTip("Ẩn / hiện Track")
            btn_vis.setStyleSheet(hdr_btn_qss)
            btn_vis.clicked.connect(lambda _=False, i=idx: self._toggle_track_visible(i))
            rl.addWidget(btn_vis)

            btn_mute = QPushButton()
            btn_mute.setIcon(make_svg_icon("volume_off" if tr.muted else "volume_on", t["error"] if tr.muted else t["text_secondary"], 11))
            btn_mute.setIconSize(QSize(11, 11))
            btn_mute.setFixedSize(18, 18)
            btn_mute.setToolTip("Tắt/bật tiếng Track")
            btn_mute.setStyleSheet(hdr_btn_qss)
            btn_mute.clicked.connect(lambda _=False, i=idx: self._toggle_track_mute(i))
            rl.addWidget(btn_mute)

            # Menu chuột phải trên Header để Solo / Đổi vị trí / Phóng to chiều cao / Xóa Track
            row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            row.customContextMenuRequested.connect(
                lambda pos, r=row, i=idx: self._open_track_header_menu(i, r.mapToGlobal(pos))
            )

            self.headers_layout.addWidget(row)

        self.headers_layout.addStretch()

    def _open_track_header_menu(self, idx: int, global_pos) -> None:
        if not (0 <= idx < len(self.tracks)):
            return
        tr = self.tracks[idx]
        menu = QMenu(self)
        act_solo = menu.addAction("Tắt Solo Track" if tr.solo else "Solo riêng Track này")
        act_tall = menu.addAction("Phóng to chiều cao Track (+12px)")
        act_col = menu.addAction("Mở rộng Track" if tr.collapsed else "Thu gọn Track")
        menu.addSeparator()
        act_up = menu.addAction("Đưa Track lên")
        act_down = menu.addAction("Đưa Track xuống")
        menu.addSeparator()
        act_del = menu.addAction("Xóa Track")
        act_del.setEnabled(len(self.tracks) > 1)
        chosen = menu.exec(global_pos)
        if chosen == act_solo:
            self._toggle_track_solo(idx)
        elif chosen == act_tall:
            self._adjust_single_track_height(idx, 12)
        elif chosen == act_col:
            self._toggle_track_collapsed(idx)
        elif chosen == act_up:
            self._move_track(idx, -1)
        elif chosen == act_down:
            self._move_track(idx, 1)
        elif chosen == act_del:
            self._remove_track(idx)

    # ------------------------------------------------------------------
    # Auto-Tracks: Đưa từng câu Dịch & Giọng lồng xuống Timeline tăng dần
    # (Sắp xếp đúng thứ tự CapCut PC: T2 -> T1 -> S1 -> S2 -> O1 -> V1 -> A1 -> A2 -> A3)
    # ------------------------------------------------------------------
    def _ensure_auto_track(self, track_id: str, kind: str, name: str) -> TimelineTrack:
        existing = self._find_track(track_id)
        if existing is not None:
            return existing
        tr = TimelineTrack(track_id=track_id, kind=kind, name=name)
        self.tracks.append(tr)
        self.tracks.sort(key=_track_sort_key)
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()
        return tr

    def upsert_subtitle_cue(self, cue: AutoTrackCue, *, defer_redraw: bool = False) -> TimelineClip:
        """Tạo hoặc cập nhật tăng dần Subtitle Clip cho 1 câu dịch (tách riêng S1 Chữ gốc & S2 Bản dịch · §05).
        TUYỆT ĐỐI không sao chép chữ Trung (S1) vào nhãn S2 khi câu chưa được dịch!"""
        tr_vi = self._ensure_auto_track("SUB_VI", "S", "Bản dịch")
        self._ensure_auto_track("DUB_AI", "A", "Giọng lồng AI")
        clip_id = f"sub_{cue.cue_id}"
        tr_clean = (cue.translated_text or "").strip()
        label = tr_clean if tr_clean else "[Chưa dịch]"
        clip = next((c for c in tr_vi.clips if c.clip_id == clip_id), None)
        if clip is None:
            clip = TimelineClip(
                clip_id=clip_id,
                label=label,
                start_ms=cue.sub_start_ms,
                end_ms=max(cue.sub_start_ms + 100, cue.sub_end_ms),
                has_embedded_audio=False,
                cue_id=cue.cue_id,
                video_id=cue.video_id,
                speaker_id=cue.speaker_id,
                source_text=cue.source_text,
                translated_text=cue.translated_text,
                voice_id=cue.voice_id,
                color_hex=cue.color_hex,
                linked=cue.linked,
                dirty_tts=cue.dirty_tts,
                warnings=list(cue.warnings),
                orig_start_ms=cue.orig_start_ms,
                orig_end_ms=cue.orig_end_ms,
            )
            tr_vi.clips.append(clip)
        else:
            clip.label = label
            clip.start_ms = cue.sub_start_ms
            clip.end_ms = max(cue.sub_start_ms + 100, cue.sub_end_ms)
            clip.speaker_id = cue.speaker_id
            clip.source_text = cue.source_text
            clip.translated_text = cue.translated_text
            clip.voice_id = cue.voice_id
            clip.color_hex = cue.color_hex
            clip.linked = cue.linked
            clip.dirty_tts = cue.dirty_tts
            clip.warnings = list(cue.warnings)

        # Tách riêng hàng Chữ gốc (xanh dương) và Bản dịch (tím) trên Timeline để chỉnh sửa độc lập
        if self._show_orig_sub_track and (cue.source_text or "").strip():
            tr_orig = self._ensure_auto_track("SUB_ORIG", "S", "Chữ gốc")
            oid = f"orig_{cue.cue_id}"
            oclip = next((c for c in tr_orig.clips if c.clip_id == oid), None)
            if oclip is None:
                tr_orig.clips.append(
                    TimelineClip(
                        clip_id=oid,
                        label=cue.source_text.strip(),
                        start_ms=cue.orig_start_ms,
                        end_ms=max(cue.orig_start_ms + 100, cue.orig_end_ms),
                        has_embedded_audio=False,
                        cue_id=cue.cue_id,
                        video_id=cue.video_id,
                        speaker_id=cue.speaker_id,
                        source_text=cue.source_text,
                        translated_text=cue.translated_text,
                        color_hex="#2563EB",
                    )
                )
            else:
                oclip.label = cue.source_text.strip()
                oclip.start_ms = cue.orig_start_ms
                oclip.end_ms = max(cue.orig_start_ms + 100, cue.orig_end_ms)
                oclip.source_text = cue.source_text
                oclip.translated_text = cue.translated_text

        if clip.end_ms + 2000 > self.canvas.duration_ms:
            self.canvas.duration_ms = clip.end_ms + 2000
            if not defer_redraw:
                self.canvas.sync_size()
        elif not defer_redraw:
            self.canvas.update()
        return clip

    def upsert_audio_cue(self, cue: AutoTrackCue, *, defer_redraw: bool = False) -> TimelineClip | None:
        """Tạo hoặc cập nhật tăng dần Audio Clip + Waveform thực tế ngay khi TTS tạo xong 1 câu."""
        if not cue.audio_path:
            return None
        tr_dub = self._ensure_auto_track("DUB_AI", "A", "Giọng lồng AI")
        clip_id = f"aud_{cue.cue_id}"
        start_ms = cue.effective_audio_start_ms
        end_ms = cue.effective_audio_end_ms

        peaks = self._waveform_cache.get(cue.audio_path)
        if peaks is None:
            peaks = extract_audio_waveform_peaks(cue.audio_path, num_bars=72)
            if peaks:
                self._waveform_cache[cue.audio_path] = peaks

        clip = next((c for c in tr_dub.clips if c.clip_id == clip_id), None)
        if clip is None:
            clip = TimelineClip(
                clip_id=clip_id,
                label=f"{cue.speaker_id} · #{cue.index}",
                start_ms=start_ms,
                end_ms=max(start_ms + 100, end_ms),
                source_path=cue.audio_path,
                has_embedded_audio=False,
                volume=cue.volume,
                speed=cue.speed,
                cue_id=cue.cue_id,
                video_id=cue.video_id,
                speaker_id=cue.speaker_id,
                source_text=cue.source_text,
                translated_text=cue.translated_text,
                voice_id=cue.voice_id,
                color_hex=cue.color_hex,
                linked=cue.linked,
                dirty_tts=cue.dirty_tts,
                warnings=list(cue.warnings),
                delay_ms=cue.delay_ms,
                orig_start_ms=cue.orig_start_ms,
                orig_end_ms=cue.orig_end_ms,
                waveform_peaks=list(peaks or []),
            )
            tr_dub.clips.append(clip)
        else:
            clip.label = f"{cue.speaker_id} · #{cue.index}"
            clip.start_ms = start_ms
            clip.end_ms = max(start_ms + 100, end_ms)
            clip.source_path = cue.audio_path
            clip.volume = cue.volume
            clip.speed = cue.speed
            clip.speaker_id = cue.speaker_id
            clip.source_text = cue.source_text
            clip.translated_text = cue.translated_text
            clip.voice_id = cue.voice_id
            clip.color_hex = cue.color_hex
            clip.linked = cue.linked
            clip.dirty_tts = cue.dirty_tts
            clip.warnings = list(cue.warnings)
            clip.delay_ms = cue.delay_ms
            if peaks:
                clip.waveform_peaks = list(peaks)

        if clip.end_ms + 2000 > self.canvas.duration_ms:
            self.canvas.duration_ms = clip.end_ms + 2000
            if not defer_redraw:
                self.canvas.sync_size()
        elif not defer_redraw:
            self.canvas.update()
        return clip

    def finish_batch_update(self) -> None:
        """Hoàn tất nạp hàng loạt clip phụ đề/giọng lồng: chỉ tính lại kích thước & vẽ lại 1 lần duy nhất."""
        self.canvas.sync_size()
        self.canvas.update()

    def set_merged_audio_clip(self, wav_path: str | Path | None, duration_ms: int = 0, error_msg: str = "") -> TimelineClip | None:
        """Hiển thị đúng 1 clip WAV tổng trên track A1 (DUB_AI) khi chỉ có file WAV trộn, không tạo giả N clip."""
        tr_dub = self._ensure_auto_track("DUB_AI", "A", "A1 · Giọng lồng tiếng")
        tr_dub.clips = [c for c in tr_dub.clips if c.clip_id != "aud_merged_master"]
        if wav_path and Path(wav_path).is_file():
            p = Path(wav_path)
            peaks = self._waveform_cache.get(str(p))
            if peaks is None:
                peaks = extract_audio_waveform_peaks(str(p), num_bars=120)
                if peaks:
                    self._waveform_cache[str(p)] = peaks
            real_dur = max(1000, int(duration_ms))
            if real_dur <= 1000:
                try:
                    import wave

                    with wave.open(str(p), "rb") as wf:
                        if wf.getframerate() > 0:
                            real_dur = max(1000, int(round((wf.getnframes() / float(wf.getframerate())) * 1000.0)))
                except Exception:
                    pass
            clip = TimelineClip(
                clip_id="aud_merged_master",
                label=f"A1 · {p.name}",
                start_ms=0,
                end_ms=real_dur,
                source_path=str(p),
                has_embedded_audio=False,
                volume=1.0,
                speed=1.0,
                cue_id="aud_merged_master",
                color_hex="#22C55E",
                waveform_peaks=list(peaks or []),
            )
            tr_dub.clips.append(clip)
            if real_dur + 1000 > self.canvas.duration_ms:
                self.canvas.duration_ms = real_dur + 1000
            self.canvas.sync_size()
            self.canvas.update()
            return clip
        if error_msg:
            tr_dub.name = f"A1 · Giọng lồng ({error_msg[:24]})"
        self.canvas.sync_size()
        self.canvas.update()
        return None

    def clear_auto_tracks(self) -> None:
        """Xóa sạch toàn bộ clip phụ đề (SUB_VI, SUB_ORIG) và giọng lồng (DUB_AI) cũ để không lẫn sang video mới."""
        for tid in ("SUB_VI", "SUB_ORIG", "DUB_AI"):
            tr = self._find_track(tid)
            if tr is not None:
                tr.clips.clear()
        self.canvas.linked_cue_id = ""
        self.canvas.selected_clip_id = ""
        self.canvas.selected_clip_ids.clear()
        v_tr = self._find_track("V1")
        if v_tr and v_tr.clips:
            self.canvas.duration_ms = max(1000, max(c.end_ms for c in v_tr.clips))
        self.canvas.sync_size()
        self.canvas.update()

    def remove_cue_clips(self, cue_id: str) -> None:
        for tr in self.tracks:
            tr.clips = [c for c in tr.clips if c.cue_id != cue_id]
        if self.canvas.linked_cue_id == cue_id:
            self.canvas.linked_cue_id = ""
            self.canvas.selected_clip_id = ""
        self.canvas.update()

    def set_show_original_subtitle_track(self, visible: bool, cues: list[AutoTrackCue] | None = None) -> None:
        self._show_orig_sub_track = bool(visible)
        if not visible:
            self.tracks = [t for t in self.tracks if t.track_id != "SUB_ORIG"]
            self.canvas.tracks = self.tracks
            self._rebuild_headers()
            self.canvas.sync_size()
        else:
            self._ensure_auto_track("SUB_ORIG", "S", "Chữ gốc")
            if cues:
                for c in cues:
                    self.upsert_subtitle_cue(c, defer_redraw=True)
                self.finish_batch_update()

    def select_cue(self, cue_id: str, move_playhead: bool = False) -> None:
        self.canvas.linked_cue_id = cue_id
        for tr in self.tracks:
            for c in tr.clips:
                if c.cue_id == cue_id:
                    self.canvas.selected_clip_id = c.clip_id
                    if move_playhead:
                        self.canvas.playhead_ms = c.start_ms
                        self.playhead_seeked.emit(c.start_ms)
                    break
        self.canvas.update()

    def set_solo_speaker(self, speaker_id: str) -> None:
        self.canvas.solo_speaker_id = (speaker_id or "").strip()
        self.canvas.update()

    def _toggle_track_solo(self, idx: int) -> None:
        if 0 <= idx < len(self.tracks):
            self.tracks[idx].solo = not self.tracks[idx].solo
            self._rebuild_headers()
            self.canvas.update()

    def _adjust_single_track_height(self, idx: int, delta: int) -> None:
        if 0 <= idx < len(self.tracks):
            tr = self.tracks[idx]
            cur = self.canvas.row_height_for(tr)
            nxt = cur + delta
            if nxt > 120:
                nxt = 32
            tr.height_override = max(22, nxt)
            self._rebuild_headers()
            self.canvas.sync_size()

    def _find_clip_by_id(self, track_id: str, clip_id: str) -> tuple[TimelineTrack | None, TimelineClip | None]:
        tr = self._find_track(track_id)
        if tr is None:
            return None, None
        for c in tr.clips:
            if c.clip_id == clip_id:
                return tr, c
        return tr, None

    def _on_canvas_clip_selected(self, track_id: str, clip_id: str) -> None:
        tr, clip = self._find_clip_by_id(track_id, clip_id)
        if tr is None or clip is None:
            return
        if clip.cue_id:
            self.canvas.linked_cue_id = clip.cue_id
            kind = "audio" if tr.kind == "A" else "sub"
            self.cue_selected.emit(clip.cue_id, kind)
        elif tr.kind == "T":
            self.text_clip_selected.emit(clip.clip_id)

    def _on_canvas_clip_double_clicked(self, track_id: str, clip_id: str) -> None:
        tr, clip = self._find_clip_by_id(track_id, clip_id)
        if tr is None or clip is None or not clip.cue_id:
            return
        kind = "audio" if tr.kind == "A" else "sub"
        self.cue_double_clicked.emit(clip.cue_id, kind)

    def _on_canvas_clip_timing_changed(self, clip_id: str, start_ms: int, end_ms: int) -> None:
        for tr in self.tracks:
            for c in tr.clips:
                if c.clip_id == clip_id:
                    if c.cue_id:
                        self.cue_timing_edited.emit(c.cue_id, tr.kind == "A", start_ms, end_ms)
                    elif tr.kind == "T":
                        self.text_clip_timing_changed.emit(clip_id, start_ms, end_ms)
                    return

    # ------------------------------------------------------------------
    # CapCut PC: Khóa/Ẩn/Thu gọn Track, Chọn hàng loạt, Xóa/Ripple, Dịch chuyển & Phím tắt
    # ------------------------------------------------------------------
    def _toggle_track_lock(self, idx: int) -> None:
        if 0 <= idx < len(self.tracks):
            self.tracks[idx].locked = not self.tracks[idx].locked
            self._rebuild_headers()
            self.canvas.update()

    def _toggle_track_visible(self, idx: int) -> None:
        if 0 <= idx < len(self.tracks):
            self.tracks[idx].visible = not self.tracks[idx].visible
            self._rebuild_headers()
            self.canvas.update()
            self.tracks_changed.emit()

    def _toggle_track_collapsed(self, idx: int) -> None:
        if 0 <= idx < len(self.tracks):
            self.tracks[idx].collapsed = not self.tracks[idx].collapsed
            self._rebuild_headers()
            self.canvas.sync_size()

    def _on_canvas_selection_changed(self, ids: list[str]) -> None:
        n = len(ids)
        self.lbl_sel_count.setText(f"Đã chọn {n} Clip" if n > 0 else "")
        self.selection_changed.emit(ids)

    def selected_clip_ids(self) -> list[str]:
        if self.canvas.selected_clip_ids:
            return sorted(self.canvas.selected_clip_ids)
        if self.canvas.selected_clip_id:
            return [self.canvas.selected_clip_id]
        return []

    def select_all_editable(self) -> list[str]:
        ids: set[str] = set()
        for tr in self.tracks:
            if tr.locked or not tr.visible:
                continue
            for c in tr.clips:
                ids.add(c.clip_id)
        self.canvas.selected_clip_ids = ids
        self.canvas.selected_clip_id = next(iter(ids), "")
        self.canvas.linked_cue_id = ""
        self._on_canvas_selection_changed(sorted(ids))
        self.canvas.update()
        return sorted(ids)

    def clear_selection(self) -> None:
        self.canvas.selected_clip_ids.clear()
        self.canvas.selected_clip_id = ""
        self.canvas.linked_cue_id = ""
        self._on_canvas_selection_changed([])
        self.canvas.update()

    def delete_selected_clips(self, ripple: bool = False) -> list[tuple[str, str, str]]:
        """Xóa hàng loạt Clip đã chọn trong 1 bước Undo duy nhất.
        Nếu ripple=True: tự động khép khoảng trống trên các Track được phép chỉnh sửa."""
        sel = set(self.selected_clip_ids())
        if not sel:
            return []
        self._push_undo()
        deleted: list[tuple[str, str, str]] = []
        affected_tracks: list[TimelineTrack] = []
        for tr in self.tracks:
            if tr.locked:
                continue
            kept: list[TimelineClip] = []
            removed_any = False
            for c in tr.clips:
                if c.clip_id in sel:
                    deleted.append((tr.track_id, c.clip_id, c.cue_id))
                    removed_any = True
                else:
                    kept.append(c)
            if removed_any:
                tr.clips = kept
                affected_tracks.append(tr)

        if ripple:
            for tr in affected_tracks:
                tr.clips.sort(key=lambda x: x.start_ms)
                cursor = 0
                for c in tr.clips:
                    dur = c.duration_ms
                    c.start_ms = cursor
                    c.end_ms = cursor + dur
                    cursor = c.end_ms

        self.clear_selection()
        self.canvas.update()
        self.tracks_changed.emit()
        if deleted:
            self.batch_deleted.emit(deleted, ripple)
        return deleted

    def batch_shift_clips(self, clip_ids: list[str], delta_ms: int) -> int:
        """Dịch chuyển hàng loạt Clip theo delta_ms (+/-) trong 1 bước Undo, không về thời gian âm."""
        if not clip_ids or delta_ms == 0:
            return 0
        id_set = set(clip_ids)
        targets: list[tuple[TimelineTrack, TimelineClip]] = []
        for tr in self.tracks:
            if tr.locked:
                continue
            for c in tr.clips:
                if c.clip_id in id_set:
                    targets.append((tr, c))
        if not targets:
            return 0
        min_start = min(c.start_ms for _, c in targets)
        eff_delta = max(-min_start, int(delta_ms))
        if eff_delta == 0:
            return 0
        self._push_undo()
        for tr, c in targets:
            c.start_ms = max(0, c.start_ms + eff_delta)
            c.end_ms = max(c.start_ms + 100, c.end_ms + eff_delta)
            if c.cue_id:
                self.cue_timing_edited.emit(c.cue_id, tr.kind == "A", c.start_ms, c.end_ms)
            elif tr.kind == "T":
                self.text_clip_timing_changed.emit(c.clip_id, c.start_ms, c.end_ms)
        self.canvas.update()
        self.tracks_changed.emit()
        return len(targets)

    def group_selected_clips(self) -> None:
        sel = set(self.selected_clip_ids())
        if len(sel) < 2:
            self.group_active_track_clips()
            return
        self._push_undo()
        gid = f"GRP_{len(sel)}_{self._clip_counter}"
        self._clip_counter += 1
        for tr in self.tracks:
            if tr.locked:
                continue
            for c in tr.clips:
                if c.clip_id in sel:
                    c.group_id = gid
        self.canvas.update()
        self.tracks_changed.emit()

    def ungroup_selected_clips(self) -> None:
        sel = set(self.selected_clip_ids())
        if not sel:
            self.ungroup_active_track_clips()
            return
        self._push_undo()
        for tr in self.tracks:
            if tr.locked:
                continue
            for c in tr.clips:
                if c.clip_id in sel:
                    c.group_id = ""
        self.canvas.update()
        self.tracks_changed.emit()

    def toggle_link_selected(self) -> None:
        sel = set(self.selected_clip_ids())
        if not sel:
            return
        cue_ids: set[str] = set()
        new_state: bool | None = None
        for tr in self.tracks:
            for c in tr.clips:
                if c.clip_id in sel and c.cue_id:
                    cue_ids.add(c.cue_id)
                    if new_state is None:
                        new_state = not c.linked
        if not cue_ids or new_state is None:
            return
        self._push_undo()
        for tr in self.tracks:
            for c in tr.clips:
                if c.cue_id in cue_ids:
                    c.linked = new_state
        for cid in sorted(cue_ids):
            self.audio_clip_context_action.emit("toggle_link", cid)
        self.canvas.update()

    def _on_context_menu_action(self, action: str, clip_ids: list[str]) -> None:
        from PySide6.QtWidgets import QInputDialog

        sel_set = set(clip_ids) if clip_ids else set(self.selected_clip_ids())
        if action == "split_at_playhead":
            self.split_selected_clip()
        elif action == "copy_clips":
            self.copy_or_paste_clip()
        elif action == "paste_clips":
            self.copy_or_paste_clip()
        elif action == "duplicate_clips":
            self.duplicate_selected_clip()
        elif action == "delete_clips":
            self.delete_selected_clips(ripple=False)
        elif action == "ripple_delete_clips":
            self.delete_selected_clips(ripple=True)
        elif action == "select_all_in_track":
            tr = self._find_track(self.canvas.active_track_id)
            if tr and not tr.locked:
                self.canvas.selected_clip_ids = {c.clip_id for c in tr.clips}
                self._on_canvas_selection_changed(sorted(self.canvas.selected_clip_ids))
                self.canvas.update()
        elif action == "select_all_same_kind":
            tr0 = self._find_track(self.canvas.active_track_id)
            if tr0:
                ids = {c.clip_id for tr in self.tracks if tr.kind == tr0.kind and not tr.locked for c in tr.clips}
                self.canvas.selected_clip_ids = ids
                self._on_canvas_selection_changed(sorted(ids))
                self.canvas.update()
        elif action in ("select_before", "select_after"):
            tr = self._find_track(self.canvas.active_track_id)
            pivot = self.canvas.playhead_ms
            if tr and not tr.locked:
                for c in tr.clips:
                    if c.clip_id == self.canvas.selected_clip_id:
                        pivot = c.start_ms
                        break
                if action == "select_before":
                    ids = {c.clip_id for c in tr.clips if c.start_ms <= pivot}
                else:
                    ids = {c.clip_id for c in tr.clips if c.start_ms >= pivot}
                self.canvas.selected_clip_ids = ids
                self._on_canvas_selection_changed(sorted(ids))
                self.canvas.update()
        elif action == "group_clips":
            self.group_selected_clips()
        elif action == "ungroup_clips":
            self.ungroup_selected_clips()
        elif action == "toggle_link":
            self.toggle_link_selected()
        elif action == "toggle_lock_track":
            for i, tr in enumerate(self.tracks):
                if tr.track_id == self.canvas.active_track_id:
                    self._toggle_track_lock(i)
                    break
        elif action in ("shift_time_dialog", "batch_shift_ms"):
            ms, ok = QInputDialog.getInt(
                self,
                "Dịch chuyển thời gian hàng loạt",
                "Nhập số mili giây cần dịch (âm = sớm hơn, dương = muộn hơn, VD: -500 hoặc +1000):",
                0,
                -600_000,
                600_000,
                100,
            )
            if ok and ms != 0:
                self.batch_shift_clips(sorted(sel_set), ms)
        elif action in ("batch_resynthesize", "batch_retranslate"):
            cue_ids = sorted({c.cue_id for tr in self.tracks for c in tr.clips if c.clip_id in sel_set and c.cue_id})
            if cue_ids:
                self.batch_cue_action.emit(action, cue_ids)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        """Phím tắt chuẩn CapCut PC (chỉ kích hoạt khi Timeline có Focus, không can thiệp ô nhập chữ)."""
        from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QTextEdit

        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            super().keyPressEvent(event)
            return

        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_F2:
            tr, clip = self._selected_track_and_clip()
            if tr is not None and clip is not None and clip.cue_id and tr.track_id in ("SUB_VI", "SUB_ORIG"):
                self.cue_double_clicked.emit(clip.cue_id, "sub")
                event.accept()
                return
        if key == Qt.Key.Key_Space:
            self.play_pause_requested.emit()
            event.accept()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected_clips(ripple=shift)
            event.accept()
        elif key == Qt.Key.Key_Escape:
            self.clear_selection()
            event.accept()
        elif ctrl and key == Qt.Key.Key_A:
            self.select_all_editable()
            event.accept()
        elif ctrl and key == Qt.Key.Key_C:
            self.copy_or_paste_clip()
            event.accept()
        elif ctrl and key == Qt.Key.Key_V:
            self.copy_or_paste_clip()
            event.accept()
        elif ctrl and key == Qt.Key.Key_X:
            self.copy_or_paste_clip()
            self.delete_selected_clips(ripple=False)
            event.accept()
        elif ctrl and key == Qt.Key.Key_D:
            self.duplicate_selected_clip()
            event.accept()
        elif ctrl and key == Qt.Key.Key_B:
            self.split_selected_clip()
            event.accept()
        elif ctrl and key == Qt.Key.Key_Z:
            self.undo()
            event.accept()
        elif ctrl and key == Qt.Key.Key_Y:
            self.redo()
            event.accept()
        elif ctrl and shift and key == Qt.Key.Key_G:
            self.ungroup_selected_clips()
            event.accept()
        elif ctrl and key == Qt.Key.Key_G:
            self.group_selected_clips()
            event.accept()
        elif ctrl and key == Qt.Key.Key_L:
            self.toggle_link_selected()
            event.accept()
        elif ctrl and key == Qt.Key.Key_S:
            self.save_project_requested.emit()
            event.accept()
        elif key == Qt.Key.Key_Home:
            self.set_playhead_ms(0)
            self.playhead_seeked.emit(0)
            event.accept()
        elif key == Qt.Key.Key_End:
            self.set_playhead_ms(self.canvas.duration_ms)
            self.playhead_seeked.emit(self.canvas.duration_ms)
            event.accept()
        elif ctrl and key == Qt.Key.Key_0:
            self.fit_to_view()
            event.accept()
        elif ctrl and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by_factor(1.2)
            event.accept()
        elif ctrl and key == Qt.Key.Key_Minus:
            self.zoom_by_factor(1.0 / 1.2)
            event.accept()
        elif key == Qt.Key.Key_Left:
            step = 333 if shift else 33  # 10 frame / 1 frame (30fps)
            nxt = max(0, self.canvas.playhead_ms - step)
            self.set_playhead_ms(nxt)
            self.playhead_seeked.emit(nxt)
            event.accept()
        elif key == Qt.Key.Key_Right:
            step = 333 if shift else 33
            nxt = min(self.canvas.duration_ms, self.canvas.playhead_ms + step)
            self.set_playhead_ms(nxt)
            self.playhead_seeked.emit(nxt)
            event.accept()
        else:
            super().keyPressEvent(event)
