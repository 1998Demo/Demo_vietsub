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
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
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
from core.timeline_media import TimelineMediaData, TimelineMediaLoader
from ui.icons import make_svg_icon
from ui.theme import get_theme_manager
from ui.widgets.resizable_panels import ProSplitter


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
    linked: bool = True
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
    kind: str  # "T" | "V" | "A"
    name: str
    muted: bool = False
    solo: bool = False
    height_override: int = 0
    clips: list[TimelineClip] = field(default_factory=list)


def _fmt_ruler_sec(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m:02d}:{s:02d}"


class _TracksCanvas(QWidget):
    """Vùng vẽ thước thời gian (ruler), Combined Video+Audio Track (75% Filmstrip + 25% Cyan Waveform),
    Text Track, Audio Track, viền đỏ #FF1744, và Playhead tam giác đỏ."""

    playhead_moved = Signal(int)
    clip_selected = Signal(str, str)
    clip_double_clicked = Signal(str, str)
    clip_timing_changed = Signal(str, int, int)  # (clip_id, start_ms, end_ms)
    clip_volume_changed = Signal(str, float)  # (clip_id, volume 0..2)
    track_selected = Signal(str)
    audio_clip_action = Signal(str, str)  # (action_code, cue_id)

    RULER_H = 20

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks: list[TimelineTrack] = []
        self.duration_ms: int = 30_000
        self.playhead_ms: int = 0
        self.px_per_sec: float = 42.0
        self.track_h: int = 68  # Chiều cao Track Video+Audio hợp nhất mặc định 68px (60–80px)
        self.snap_enabled: bool = True
        self.markers_ms: list[int] = []
        self.active_track_id: str = "V1"
        self.selected_clip_id: str = ""
        self.linked_cue_id: str = ""
        self.solo_speaker_id: str = ""
        self.media_by_path: dict[str, TimelineMediaData] = {}
        self._dragging_playhead = False
        self._dragging_clip: tuple[TimelineTrack, TimelineClip, int] | None = None
        self._resizing_clip: tuple[TimelineTrack, TimelineClip, str] | None = None
        self._dragging_volume: tuple[TimelineClip, QRectF] | None = None
        self._snap_guide_ms: int | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(self.RULER_H + self.track_h + 24)

    def row_height_for(self, track: TimelineTrack) -> int:
        if track.height_override >= 20:
            return track.height_override
        if track.kind == "V":
            return max(44, self.track_h)
        if track.kind == "A":
            return max(32, min(58, int(round(self.track_h * 0.56))))
        return max(22, min(42, int(round(self.track_h * 0.40))))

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

    def sync_size(self) -> None:
        total_sec = max(30, int(self.duration_ms / 1000) + 5)
        w = max(680, int(total_sec * self.px_per_sec) + 40)
        total_h = self.RULER_H + sum(self.row_height_for(t) for t in self.tracks) + 4
        self.setMinimumSize(w, max(44, total_h))
        self.resize(w, max(44, total_h))
        self.update()

    def _ms_to_x(self, ms: int) -> int:
        return int(round((ms / 1000.0) * self.px_per_sec))

    def _x_to_ms(self, x: float) -> int:
        return max(0, int(round((x / max(1.0, self.px_per_sec)) * 1000.0)))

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

        # Nền Dark Mode đen-đỏ
        p.fillRect(vis_rect, QColor("#0d0d12"))

        # 1. Thước thời gian phía trên thumbnail (Ruler)
        p.fillRect(QRect(vis_left, 0, max(1, vis_right - vis_left), self.RULER_H), QColor("#101118"))
        p.setPen(QColor("#232533"))
        p.drawLine(vis_left, self.RULER_H - 1, vis_right, self.RULER_H - 1)

        step_sec = 1 if self.px_per_sec >= 50 else (5 if self.px_per_sec >= 14 else 10)
        sub_step = 1 if step_sec == 5 else 0
        start_sec = max(0, (self._x_to_ms(vis_left) // 1000) - step_sec)
        end_sec = min(max(30, int(self.duration_ms / 1000) + 5), (self._x_to_ms(vis_right) // 1000) + step_sec)

        p.setFont(QFont("Consolas", 8))
        for sec in range(start_sec, end_sec + 1):
            x = self._ms_to_x(sec * 1000)
            if sec % step_sec == 0:
                p.setPen(QColor("#484c61"))
                p.drawLine(x, self.RULER_H - 6, x, self.RULER_H - 1)
                p.setPen(QColor("#9ea4bb"))
                p.drawText(x + 3, 12, _fmt_ruler_sec(sec))
            elif sub_step and sec % sub_step == 0:
                p.setPen(QColor("#2d3040"))
                p.drawLine(x, self.RULER_H - 3, x, self.RULER_H - 1)

        for m_ms in self.markers_ms:
            mx = self._ms_to_x(m_ms)
            if vis_left <= mx <= vis_right:
                p.setBrush(QColor("#f59e0b"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(mx - 3, self.RULER_H - 8, 6, 6)

        # 2. Vẽ từng làn Track & Clip (chỉ vẽ vùng đang hiển thị trên viewport)
        any_solo = any(t.solo for t in self.tracks)
        cur_y = self.RULER_H
        for track in self.tracks:
            rh = self.row_height_for(track)
            row_bg = QColor("#14151d") if track.track_id == self.active_track_id else QColor("#101118")
            p.fillRect(QRect(vis_left, cur_y, max(1, vis_right - vis_left), rh), row_bg)
            p.setPen(QColor("#20222f"))
            p.drawLine(vis_left, cur_y + rh - 1, vis_right, cur_y + rh - 1)

            pad_y = 3 if track.kind == "V" else 2
            track_eff_muted = track.muted or (any_solo and not track.solo)
            for clip in track.clips:
                x1 = self._ms_to_x(clip.start_ms)
                x2 = max(x1 + 14, self._ms_to_x(clip.end_ms))
                if x2 < vis_left or x1 > vis_right:
                    continue

                rect = QRectF(float(x1), float(cur_y + pad_y), float(x2 - x1), float(max(12, rh - pad_y * 2)))
                is_sel = (clip.clip_id == self.selected_clip_id) or (
                    bool(self.linked_cue_id) and clip.cue_id == self.linked_cue_id
                )
                speaker_muted = bool(self.solo_speaker_id) and bool(clip.speaker_id) and (clip.speaker_id != self.solo_speaker_id)
                is_muted = clip.muted or track_eff_muted or speaker_muted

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

        # 3. Playhead theo màu điểm nhấn Theme hiện tại có đầu kéo hình tam giác ngược
        accent_c = QColor(get_theme_manager().tokens().accent)
        px = float(self._ms_to_x(self.playhead_ms))
        if vis_left - 12 <= px <= vis_right + 12:
            p.setPen(QPen(accent_c, 1.8))
            p.drawLine(QPointF(px, 8.0), QPointF(px, float(h)))
            tri = QPolygonF([
                QPointF(px - 6.5, 1.0),
                QPointF(px + 6.5, 1.0),
                QPointF(px, 12.0),
            ])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent_c)
            p.drawPolygon(tri)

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

        # Viền clip: màu điểm nhấn Theme khi được chọn, xám tối khi bình thường, bo góc 4px
        border_col = QColor(get_theme_manager().tokens().accent) if is_sel else QColor("#383b4d")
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
            base_wave = QColor(clip.color_hex) if clip.color_hex else QColor("#22D3EE")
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

        fill = QColor("#363345") if is_muted else (QColor("#b91c1c") if clip.clip_id.startswith("mask_") else QColor("#7c3aed"))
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

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        x, y = pos.x(), pos.y()
        if y <= self.RULER_H:
            self._dragging_playhead = True
            self.playhead_ms = self._x_to_ms(x)
            self.playhead_moved.emit(self.playhead_ms)
            self.update()
            return

        track_idx = self.track_at_y(y)
        if 0 <= track_idx < len(self.tracks):
            track, hit_clip, edge = self._hit_test_clip(x, y)
            assert track is not None
            ty, rh = self.track_y_bounds(track_idx)
            self.active_track_id = track.track_id
            self.track_selected.emit(track.track_id)
            click_ms = self._x_to_ms(x)

            if hit_clip is not None:
                self.selected_clip_id = hit_clip.clip_id
                self.linked_cue_id = hit_clip.cue_id
                self.clip_selected.emit(track.track_id, hit_clip.clip_id)

                if event.button() == Qt.MouseButton.RightButton:
                    self.update()
                    return

                if edge in ("left", "right"):
                    self._resizing_clip = (track, hit_clip, edge)
                else:
                    pad_y = 3 if track.kind == "V" else 2
                    clip_h = max(12, rh - pad_y * 2)
                    wave_top = ty + pad_y + (clip_h * 0.75 if (track.kind == "V" and hit_clip.has_embedded_audio) else 0.0)
                    if (track.kind == "A" or (track.kind == "V" and hit_clip.has_embedded_audio)) and y >= wave_top and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                        wrect = QRectF(0.0, wave_top, float(self.width()), max(8.0, (ty + rh - pad_y) - wave_top))
                        self._dragging_volume = (hit_clip, wrect)
                        self._apply_volume_from_y(hit_clip, wrect, y)
                    else:
                        self._dragging_clip = (track, hit_clip, click_ms - hit_clip.start_ms)
            else:
                self.selected_clip_id = ""
                self.linked_cue_id = ""
                self.playhead_ms = click_ms
                self.playhead_moved.emit(self.playhead_ms)
            self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        track, hit_clip, _edge = self._hit_test_clip(pos.x(), pos.y())
        if track is not None and hit_clip is not None:
            self.selected_clip_id = hit_clip.clip_id
            self.linked_cue_id = hit_clip.cue_id
            self.clip_double_clicked.emit(track.track_id, hit_clip.clip_id)
            self.update()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # type: ignore[override]
        pos = event.pos()
        track, hit_clip, _edge = self._hit_test_clip(float(pos.x()), float(pos.y()))
        if track is None or hit_clip is None or not hit_clip.cue_id or track.kind != "A":
            return
        self.selected_clip_id = hit_clip.clip_id
        self.linked_cue_id = hit_clip.cue_id
        self.clip_selected.emit(track.track_id, hit_clip.clip_id)
        self.update()

        menu = QMenu(self)
        link_lbl = "Tách liên kết phụ đề & audio" if hit_clip.linked else "Liên kết lại phụ đề & audio"
        actions = [
            ("preview_cue", "Nghe thử câu này"),
            ("loop_cue", "Phát lặp câu này"),
            ("show_source", "Xem lời thoại gốc"),
            ("edit_translation", "Chỉnh sửa bản dịch"),
            ("retranslate_cue", "Dịch lại câu này"),
            ("resynthesize_cue", "Tạo lại giọng câu này"),
            ("---", ""),
            ("change_speaker", "Thay đổi nhân vật"),
            ("change_voice", "Thay đổi giọng đọc"),
            ("adjust_speed", "Điều chỉnh tốc độ"),
            ("adjust_volume", "Điều chỉnh âm lượng"),
            ("adjust_delay", "Điều chỉnh độ trễ (ms)"),
            ("fit_to_sub", "Khớp thời gian với phụ đề"),
            ("toggle_link", link_lbl),
            ("restore_pos", "Khôi phục vị trí ban đầu"),
            ("---", ""),
            ("delete_clip", "Xóa Clip"),
        ]
        for code, title in actions:
            if code == "---":
                menu.addSeparator()
                continue
            act = QAction(title, menu)
            act.triggered.connect(lambda _=False, c=code, cid=hit_clip.cue_id: self.audio_clip_action.emit(c, cid))
            menu.addAction(act)
        menu.exec(event.globalPos())

    def _apply_volume_from_y(self, clip: TimelineClip, wrect: QRectF, y: float) -> None:
        ratio = 1.0 - max(0.0, min(1.0, (y - wrect.top()) / max(1.0, wrect.height())))
        clip.volume = round(ratio * 2.0, 2)
        self.clip_volume_changed.emit(clip.clip_id, clip.volume)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        x, y = event.position().x(), event.position().y()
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
        if self._resizing_clip is not None:
            track, clip, edge = self._resizing_clip
            target_ms = max(0, self._x_to_ms(x))
            self._snap_guide_ms = None
            if self.snap_enabled:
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
            track, clip, grab_offset = self._dragging_clip
            dur = clip.duration_ms
            new_start = max(0, self._x_to_ms(x) - grab_offset)
            self._snap_guide_ms = None
            if self.snap_enabled:
                snap_targets = [0, self.playhead_ms]
                for other in track.clips:
                    if other.clip_id != clip.clip_id:
                        snap_targets.extend([other.start_ms, other.end_ms])
                for t in snap_targets:
                    if abs(new_start - t) <= 250:
                        new_start = t
                        self._snap_guide_ms = t
                        break
            clip.start_ms = new_start
            clip.end_ms = new_start + dur
            self.clip_timing_changed.emit(clip.clip_id, clip.start_ms, clip.end_ms)
            self.update()
            return

        # Hover: đổi con trỏ khi chạm cạnh trái/phải Clip + Tooltip lời gốc/bản dịch/cảnh báo
        track, hit_clip, edge = self._hit_test_clip(x, y)
        if hit_clip is not None and edge in ("left", "right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        if hit_clip is not None and hit_clip.cue_id:
            parts = []
            if hit_clip.speaker_id:
                parts.append(f"[{hit_clip.speaker_id}] {hit_clip.start_ms/1000:.2f}s → {hit_clip.end_ms/1000:.2f}s ({hit_clip.duration_ms/1000:.2f}s)")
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

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging_playhead = False
        self._dragging_clip = None
        self._resizing_clip = None
        self._dragging_volume = None
        if self._snap_guide_ms is not None:
            self._snap_guide_ms = None
            self.update()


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

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._undo_stack: list[list[TimelineTrack]] = []
        self._redo_stack: list[list[TimelineTrack]] = []
        self._clipboard: TimelineClip | None = None
        self._clip_counter = 1

        self.media_loader = TimelineMediaLoader(parent=self)
        self.media_loader.media_ready.connect(self._on_media_ready)

        # Mặc định gộp Video + Audio gốc thành 1 Track V1 duy nhất (không hiện A1 riêng trừ khi Tách âm thanh)
        self.tracks: list[TimelineTrack] = [
            TimelineTrack(track_id="T1", kind="T", name="T1 Văn bản"),
            TimelineTrack(track_id="V1", kind="V", name="Video"),
        ]

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)

        # ===== THANH CÔNG CỤ DARK MODE ĐEN-ĐỎ =====
        tb_frame = QFrame()
        tb_frame.setObjectName("TracksToolbar")
        tb_frame.setFixedHeight(26)
        tb_frame.setStyleSheet(
            "QFrame#TracksToolbar { background-color: #101118; border: 1px solid #242636; border-radius: 6px; }"
            "QPushButton { background-color: #191b26; border: 1px solid #2b2e40; border-radius: 4px; "
            "padding: 1px 5px; font-size: 10px; color: #d5d8e8; min-height: 17px; max-height: 18px; }"
            "QPushButton:hover { background-color: #26293a; border-color: #FF1744; color: #ffffff; }"
            "QPushButton:checked { background-color: rgba(255, 23, 68, 0.22); border-color: #FF1744; color: #ffffff; }"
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
            color: str = "#D4D4DC",
            tip: str = "",
            checkable: bool = False,
            checked: bool = False,
            danger: bool = False,
            slot=None,
        ) -> QPushButton:
            b = QPushButton(f" {text}" if (text and icon_name) else text)
            if icon_name:
                b.setIcon(make_svg_icon(icon_name, color, 16))
                b.setIconSize(QSize(16, 16))
            if not text:
                b.setFixedSize(28, 28)
            else:
                b.setMinimumHeight(28)
            if tip:
                b.setToolTip(tip)
            if checkable:
                b.setCheckable(True)
                b.setChecked(checked)
            if danger:
                b.setStyleSheet(
                    "QPushButton { background-color: rgba(239, 68, 68, 0.16); border: 1px solid #EF4444; "
                    "border-radius: 6px; padding: 2px 6px; min-height: 26px; max-height: 28px; }"
                    "QPushButton:hover { background-color: rgba(239, 68, 68, 0.34); }"
                )
            if slot is not None:
                if checkable:
                    b.toggled.connect(slot)
                else:
                    b.clicked.connect(slot)
            return b

        tb.addWidget(_btn("", "undo_2", "#D4D4DC", "Hoàn tác (Undo)", slot=self.undo))
        tb.addWidget(_btn("", "redo_2", "#D4D4DC", "Làm lại (Redo)", slot=self.redo))
        tb.addWidget(_div())

        tb.addWidget(_btn("Tách", "scissors", "#D4D4DC", "Tách clip tại đầu phát (Video & Audio cùng tách)", slot=self.split_selected_clip))
        tb.addWidget(_btn("Nhân đôi", "copy", "#D4D4DC", "Nhân đôi clip đang chọn", slot=self.duplicate_selected_clip))
        tb.addWidget(_btn("", "clipboard", "#D4D4DC", "Sao chép / Dán clip tại đầu phát", slot=self.copy_or_paste_clip))
        tb.addWidget(_btn("", "pin", "#F59E0B", "Đánh dấu mốc tại đầu phát", slot=self.add_marker_at_playhead))
        tb.addWidget(_btn("Gộp", "combine", "#D4D4DC", "Gộp các clip trên track", slot=self.group_active_track_clips))
        tb.addWidget(_btn("Tách nhóm", "ungroup", "#D4D4DC", "Tách nhóm clip", slot=self.ungroup_active_track_clips))
        tb.addWidget(_btn("Khép trống", "close_gaps", "#22D3EE", "Khép toàn bộ khoảng trống giữa clip", slot=self.close_gaps_active_track))
        tb.addWidget(_btn("Tách âm", "audio_lines", "#22D3EE", "Tách âm thanh gốc ra Track Audio độc lập", slot=self.detach_audio_from_selected_clip))
        tb.addWidget(_btn("Tắt âm", "volume_x", "#D4D4DC", "Tắt / bật âm thanh clip", slot=self.toggle_mute_selected))
        tb.addWidget(_btn("", "trash_2", "#EF4444", "Xóa clip đang chọn", danger=True, slot=self.delete_selected_clip))
        tb.addWidget(_div())

        tb.addWidget(_btn("+V", "video", "#D4D4DC", tip="Thêm track Video", slot=lambda: self.add_track("V")))
        tb.addWidget(_btn("+A", "music", "#D4D4DC", tip="Thêm track Nhạc nền / Giọng AI", slot=lambda: self.add_track("A")))
        tb.addWidget(_btn("+T", "type", "#D4D4DC", tip="Thêm track Văn bản / Phụ đề", slot=lambda: self.add_track("T")))
        self.btn_snap = _btn("", "magnet", "#FF8500", "Bật/tắt bám dính từ tính", checkable=True, checked=True, slot=self._on_snap_toggled)
        tb.addWidget(self.btn_snap)

        tb.addStretch()

        # Điều chỉnh chiều cao Track Video+Audio (44px – 110px, mặc định 68px)
        tb.addWidget(_btn("", "move_vertical", "#D4D4DC", "Thu nhỏ chiều cao Track", slot=lambda: self.adjust_track_height(-6)))
        self.height_slider = QSlider(Qt.Orientation.Horizontal)
        self.height_slider.setRange(44, 110)
        self.height_slider.setValue(68)
        self.height_slider.setFixedWidth(54)
        self.height_slider.setToolTip("Chiều cao Track Video+Audio (mặc định 68px)")
        self.height_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 3px; background: #2c2f40; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #FF8500; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #FF8500; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }"
        )
        self.height_slider.valueChanged.connect(self.set_track_height)
        tb.addWidget(self.height_slider)
        tb.addWidget(_div())

        # Fit & Zoom ngang
        tb.addWidget(_btn("Fit", "scan", "#D4D4DC", "Thu gọn vừa khung nhìn Timeline", slot=self.fit_to_view))
        btn_z_out = _btn("", "zoom_out", "#D4D4DC", tip="Thu nhỏ timeline", slot=lambda: self.zoom_slider.setValue(max(8, self.zoom_slider.value() - 8)))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(8, 160)
        self.zoom_slider.setValue(42)
        self.zoom_slider.setFixedWidth(74)
        self.zoom_slider.setToolTip("Phóng to / Thu nhỏ Timeline (tự điều chỉnh mật độ thumbnail)")
        self.zoom_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 3px; background: #2c2f40; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #FF8500; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #FF8500; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }"
        )
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        btn_z_in = _btn("", "zoom_in", "#D4D4DC", tip="Phóng to timeline", slot=lambda: self.zoom_slider.setValue(min(160, self.zoom_slider.value() + 8)))

        tb.addWidget(btn_z_out)
        tb.addWidget(self.zoom_slider)
        tb.addWidget(btn_z_in)
        root.addWidget(tb_frame)

        # ===== KHU VỰC TRACK HEADERS (TRÁI, KÉO ĐỔI RỘNG) + TIMELINE CANVAS (PHẢI) =====
        self.header_splitter = ProSplitter(Qt.Orientation.Horizontal)
        self.header_splitter.setHandleWidth(6)

        self.headers_panel = QFrame()
        self.headers_panel.setMinimumWidth(88)
        self.headers_panel.setMaximumWidth(320)
        self.headers_panel.setStyleSheet("QFrame { background-color: #101118; border: 1px solid #232533; }")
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

        self.canvas = _TracksCanvas()
        self.canvas.tracks = self.tracks
        self.canvas.active_track_id = "V1"
        self.canvas.playhead_moved.connect(self.playhead_seeked.emit)
        self.canvas.track_selected.connect(lambda _: self._rebuild_headers())
        self.canvas.clip_volume_changed.connect(lambda _cid, vol: self.clip_volume_changed.emit(vol))
        self.canvas.clip_selected.connect(self._on_canvas_clip_selected)
        self.canvas.clip_double_clicked.connect(self._on_canvas_clip_double_clicked)
        self.canvas.clip_timing_changed.connect(self._on_canvas_clip_timing_changed)
        self.canvas.audio_clip_action.connect(self.audio_clip_context_action.emit)
        self._show_orig_sub_track = False
        self._waveform_cache: dict[str, list[float]] = {}

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setMinimumHeight(44)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scroll.setWidget(self.canvas)
        self.scroll.setStyleSheet("QScrollArea { border: 1px solid #232533; background-color: #0d0d12; }")

        self.scroll.verticalScrollBar().valueChanged.connect(self.headers_scroll.verticalScrollBar().setValue)
        self.headers_scroll.verticalScrollBar().valueChanged.connect(self.scroll.verticalScrollBar().setValue)

        self.header_splitter.addWidget(self.headers_scroll)
        self.header_splitter.addWidget(self.scroll)
        self.header_splitter.setStretchFactor(0, 0)
        self.header_splitter.setStretchFactor(1, 1)
        self.header_splitter.setSizes([130, 820])
        self.header_splitter.splitterMoved.connect(self._on_header_splitter_moved)
        self.header_splitter.handle_double_clicked.connect(lambda: self.set_header_width(130))
        root.addWidget(self.header_splitter, 1)

        self._rebuild_headers()
        self.canvas.sync_size()

    def _on_media_ready(self, path_str: str, media: object) -> None:
        if isinstance(media, TimelineMediaData):
            self.canvas.media_by_path[path_str] = media
            self.canvas.update()

    def set_header_width(self, px: int) -> None:
        w = max(88, min(320, int(px)))
        sizes = self.header_splitter.sizes()
        total = max(400, sum(sizes) if len(sizes) == 2 else 950)
        self.header_splitter.setSizes([w, max(200, total - w)])
        self.header_width_changed.emit(w)

    def header_width(self) -> int:
        sizes = self.header_splitter.sizes()
        return sizes[0] if sizes else 130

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
        self.canvas.sync_size()

    def set_playhead_ms(self, pos_ms: int) -> None:
        self.canvas.playhead_ms = max(0, int(pos_ms))
        self.canvas.update()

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
        """Tạo/cập nhật Track riêng tên CHE SUB trên Timeline khi có vùng che phụ đề."""
        others = [t for t in self.tracks if t.kind != "M"]
        if not regions:
            if len(others) != len(self.tracks):
                self.tracks = others
                self.canvas.tracks = self.tracks
                self._rebuild_headers()
                self.canvas.sync_size()
            return
        clips: list[TimelineClip] = []
        for idx, r in enumerate(regions):
            s_ms = 0 if getattr(r, "apply_full_video", True) else int(getattr(r, "start_ms", 0))
            e_ms = self.canvas.duration_ms if getattr(r, "apply_full_video", True) else max(s_ms + 300, int(getattr(r, "end_ms", self.canvas.duration_ms)))
            clips.append(
                TimelineClip(
                    clip_id=str(getattr(r, "region_id", f"mask_{idx}")),
                    label=str(getattr(r, "name", f"Che Sub {idx + 1}")),
                    start_ms=s_ms,
                    end_ms=e_ms,
                    muted=not bool(getattr(r, "visible", True)),
                )
            )
        mask_track = TimelineTrack(track_id="M1", kind="M", name="CHE SUB", clips=clips)
        self.tracks = [mask_track] + others
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()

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

    def _on_zoom_changed(self, value: int) -> None:
        self.canvas.px_per_sec = float(value)
        self.canvas.sync_size()

    def fit_to_view(self) -> None:
        vw = max(400, self.scroll.viewport().width() - 30)
        total_sec = max(5.0, self.canvas.duration_ms / 1000.0)
        px_per_sec = max(8, min(160, int(vw / total_sec)))
        self.zoom_slider.setValue(px_per_sec)

    def _rebuild_headers(self) -> None:
        while self.headers_layout.count():
            item = self.headers_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        hdr_top = QLabel("  Tracks")
        hdr_top.setFixedHeight(_TracksCanvas.RULER_H)
        hdr_top.setStyleSheet("color: #8e95ab; font-weight: 600; font-size: 11px; border-bottom: 1px solid #232533;")
        self.headers_layout.addWidget(hdr_top)

        for idx, tr in enumerate(self.tracks):
            row = QFrame()
            row.setFixedHeight(self.canvas.row_height_for(tr))
            is_act = tr.track_id == self.canvas.active_track_id
            bg = "rgba(255, 23, 68, 0.14)" if is_act else "#12131a"
            border_l = "3px solid #FF1744" if is_act else "3px solid transparent"
            row.setStyleSheet(
                f"QFrame {{ background-color: {bg}; border-left: {border_l}; border-bottom: 1px solid #232533; }}"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 0, 3, 0)
            rl.setSpacing(2)

            ico_lbl = QLabel()
            ico_kind = "video_srt" if tr.kind == "V" else ("volume_on" if tr.kind == "A" else "text_box")
            ico_col = "#e2e8f0" if tr.kind == "V" else ("#22D3EE" if tr.kind == "A" else "#c084fc")
            ico_lbl.setPixmap(make_svg_icon(ico_kind, ico_col, 13).pixmap(13, 13))
            ico_lbl.setStyleSheet("border: none; background: transparent;")
            rl.addWidget(ico_lbl)

            lbl = QLabel(tr.name)
            lbl.setStyleSheet(
                f"color: {'#ffffff' if tr.kind == 'V' else ('#22D3EE' if tr.kind == 'A' else '#d8b4fe')}; "
                "font-size: 11px; font-weight: 600; border: none; background: transparent;"
            )
            rl.addWidget(lbl, 1)

            # Nút Solo (S) và phóng to/thu nhỏ chiều cao riêng từng Track
            btn_solo = QPushButton("S")
            btn_solo.setFixedSize(16, 16)
            btn_solo.setToolTip("Solo riêng Track này")
            btn_solo.setStyleSheet(
                f"QPushButton {{ border: none; border-radius: 3px; font-size: 9px; font-weight: 700; "
                f"background: {'#F59E0B' if tr.solo else 'transparent'}; color: {'#111' if tr.solo else '#8e95ab'}; }}"
                "QPushButton:hover { background-color: #26293a; color: #fff; }"
            )
            btn_solo.clicked.connect(lambda _=False, i=idx: self._toggle_track_solo(i))
            rl.addWidget(btn_solo)

            btn_tall = QPushButton("+")
            btn_tall.setFixedSize(14, 16)
            btn_tall.setToolTip("Phóng to chiều cao Track này")
            btn_tall.setStyleSheet("QPushButton { border: none; background: transparent; color: #8e95ab; font-size: 10px; } QPushButton:hover { color: #fff; }")
            btn_tall.clicked.connect(lambda _=False, i=idx: self._adjust_single_track_height(i, 12))
            rl.addWidget(btn_tall)

            for ico_name, ico_col_b, tip, fn in [
                ("volume_off" if tr.muted else "volume_on", "#FF1744" if tr.muted else "#8e95ab", "Tắt/bật tiếng track", lambda _=False, i=idx: self._toggle_track_mute(i)),
                ("arrow_up", "#8e95ab", "Đưa track lên", lambda _=False, i=idx: self._move_track(i, -1)),
                ("arrow_down", "#8e95ab", "Đưa track xuống", lambda _=False, i=idx: self._move_track(i, 1)),
                ("close_x", "#8e95ab", "Xóa track", lambda _=False, i=idx: self._remove_track(i)),
            ]:
                b = QPushButton()
                b.setIcon(make_svg_icon(ico_name, ico_col_b, 11))
                b.setIconSize(QSize(11, 11))
                b.setToolTip(tip)
                b.setFixedSize(17, 17)
                b.setStyleSheet(
                    "QPushButton { border: none; background: transparent; padding: 0; border-radius: 3px; }"
                    "QPushButton:hover { background-color: #26293a; }"
                )
                b.clicked.connect(fn)
                rl.addWidget(b)

            self.headers_layout.addWidget(row)

        self.headers_layout.addStretch()

    # ------------------------------------------------------------------
    # Auto-Tracks: Đưa từng câu Dịch & Giọng lồng xuống Timeline tăng dần
    # (Không render lại toàn bộ Timeline, không đổi vị trí Playhead)
    # ------------------------------------------------------------------
    def _ensure_auto_track(self, track_id: str, kind: str, name: str) -> TimelineTrack:
        existing = self._find_track(track_id)
        if existing is not None:
            return existing
        tr = TimelineTrack(track_id=track_id, kind=kind, name=name)
        self.tracks.append(tr)
        self.canvas.tracks = self.tracks
        self._rebuild_headers()
        self.canvas.sync_size()
        return tr

    def upsert_subtitle_cue(self, cue: AutoTrackCue) -> TimelineClip:
        """Tạo hoặc cập nhật tăng dần Subtitle Clip cho 1 câu dịch ngay khi dịch xong."""
        tr_vi = self._ensure_auto_track("SUB_VI", "T", "Phụ đề Việt")
        clip_id = f"sub_{cue.cue_id}"
        label = (cue.translated_text or cue.source_text or f"Câu #{cue.index}").strip()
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

        # Nếu đang bật Track phụ đề gốc để đối chiếu -> đồng bộ luôn câu gốc
        if self._show_orig_sub_track and (cue.source_text or "").strip():
            tr_orig = self._ensure_auto_track("SUB_ORIG", "T", "Phụ đề gốc")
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
                        color_hex="#64748B",
                    )
                )
            else:
                oclip.label = cue.source_text.strip()

        if clip.end_ms + 2000 > self.canvas.duration_ms:
            self.canvas.duration_ms = clip.end_ms + 2000
            self.canvas.sync_size()
        else:
            self.canvas.update()
        return clip

    def upsert_audio_cue(self, cue: AutoTrackCue) -> TimelineClip | None:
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
            self.canvas.sync_size()
        else:
            self.canvas.update()
        return clip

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
            self._ensure_auto_track("SUB_ORIG", "T", "Phụ đề gốc")
            for c in cues or []:
                self.upsert_subtitle_cue(c)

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
