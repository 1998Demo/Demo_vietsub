from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ConfigManager
from core.task_queue import TaskCancelledError, TaskControl
from core.video_merger import (
    MergeClipItem,
    MergeOutputSettings,
    MergeProgressInfo,
    MergeResult,
    analyze_merge_compatibility,
    detect_hardware_h264_encoder,
    extract_audio_waveform_bars,
    extract_clip_thumbnail,
    extract_filmstrip_frames,
    merge_videos_ffmpeg,
    probe_video_clip,
    validate_merge_output_path,
)
from ui.icons import make_svg_icon
from ui.theme import get_theme_manager

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts", ".flv"}

# Bảng màu chuẩn DM Tool (Mục 2 & Mục 12.1)
_C_BG = "#0B0C10"
_C_PANEL = "#121319"
_C_CARD = "#171821"
_C_BORDER = "#262835"
_C_RED = "#FF1744"
_C_RED_HOVER = "#FF335B"
_C_GREEN = "#26D7A0"
_C_WARN = "#FFB84D"
_C_TEXT = "#F5F6FA"
_C_MUTED = "#A9ACB8"
_C_DIM = "#6F7385"


def _natural_key(name: str) -> list[Any]:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, rem = divmod(s, 3600)
    m, ss = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{ss:02d}" if h > 0 else f"{m:02d}:{ss:02d}"


def _fmt_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "0 MB"
    mb = size_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB".replace(".", ",")
    if mb >= 10:
        return f"{mb:.0f} MB"
    return f"{mb:.1f} MB".replace(".", ",")


def _fmt_bitrate(bps: int) -> str:
    if bps <= 0:
        return "Chưa xác định"
    mbps = bps / 1_000_000.0
    if mbps >= 1.0:
        return f"{mbps:.1f} Mbps".replace(".", ",")
    return f"{bps // 1000} kbps"


def _fmt_channels(ch: int, layout: str = "") -> str:
    if ch <= 0:
        return "Không có"
    if ch == 1:
        return "Mono"
    if ch == 2:
        return "Stereo"
    return layout.upper() if layout else f"{ch} kênh"


def _open_in_explorer(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path.resolve())])
            else:
                os.startfile(str(path.resolve()))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path.parent if path.is_file() else path)])
    except Exception:
        pass


def _open_media_file(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path.resolve()))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path.resolve())])
    except Exception:
        pass


# ==============================================================================
# 1. WORKER GHÉP VIDEO NỀN (QThread + TaskControl)
# ==============================================================================
class _MergeWorker(QThread):
    progress_changed = Signal(object)  # MergeProgressInfo
    finished_result = Signal(bool, object, str)  # (ok, MergeResult | None, err_msg)

    def __init__(
        self,
        clips: list[MergeClipItem],
        output_path: Path,
        ffmpeg_path: str,
        mode: str,
        output_settings: MergeOutputSettings,
        control: TaskControl,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.clips = list(clips)
        self.output_path = output_path
        self.ffmpeg_path = ffmpeg_path
        self.mode = mode
        self.output_settings = output_settings
        self.control = control

    def run(self) -> None:
        try:
            res = merge_videos_ffmpeg(
                clips=self.clips,
                output_path=self.output_path,
                ffmpeg_path=self.ffmpeg_path,
                mode=self.mode,
                control=self.control,
                on_progress=self.progress_changed.emit,
                output_settings=self.output_settings,
            )
            self.finished_result.emit(True, res, "")
        except TaskCancelledError as exc:
            self.finished_result.emit(False, None, f"CANCELLED:{exc}")
        except Exception as exc:
            self.finished_result.emit(False, None, str(exc))


# ==============================================================================
# 2. VÒNG TIẾN ĐỘ 48 VẠCH + SÓNG HẠT ĐỎ (Mục 12.6 & 02_dang_ghep.png)
# ==============================================================================
class _MergeProgressRingWidget(QWidget):
    """Vòng tiến độ 48 vạch đỏ kèm nền sóng hạt đỏ nhẹ, chỉ chạy hoạt ảnh khi đang ghép."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(180, 178)
        self.setMaximumHeight(200)
        self._percent: float = 0.0
        self._indeterminate: bool = False
        self._running: bool = False
        self._paused: bool = False
        self._anim_enabled: bool = True
        self._phase: float = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(45)  # ~22 fps nhẹ nhàng
        self._timer.timeout.connect(self._tick)

    def set_state(self, percent: float, *, running: bool, paused: bool = False, indeterminate: bool = False) -> None:
        self._percent = max(0.0, min(100.0, float(percent)))
        self._running = bool(running)
        self._paused = bool(paused)
        self._indeterminate = bool(indeterminate)
        self._sync_timer()
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._anim_enabled = bool(enabled)
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        should_run = self._running and not self._paused and self._anim_enabled and self.isVisible()
        if should_run and not self._timer.isActive():
            self._timer.start()
        elif not should_run and self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.065) % (math.pi * 2.0)
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w * 0.5, h * 0.5

        # 1. Nền sóng hạt đỏ nhẹ (2 dải sin chấm mảnh)
        if w > 120:
            for band in range(2):
                amp = 14.0 if band == 0 else 9.0
                freq = 0.028 if band == 0 else 0.041
                phase_off = self._phase * (1.2 if band == 0 else -0.9) + band * 1.4
                step = 6
                for x in range(8, w - 8, step):
                    norm_x = (x / max(1, w)) * 2.0 - 1.0
                    edge_fade = max(0.0, 1.0 - abs(norm_x) ** 1.6)
                    for row_i in (-1, 0, 1):
                        y = cy + math.sin(x * freq + phase_off + row_i * 0.45) * amp + row_i * 5.0
                        alpha = int((95 if row_i == 0 else 48) * edge_fade)
                        if alpha > 8:
                            p.setPen(Qt.PenStyle.NoPen)
                            p.setBrush(QColor(255, 23, 68, alpha))
                            r_dot = 1.35 if row_i == 0 else 0.95
                            p.drawEllipse(QPointF(x, y), r_dot, r_dot)

        # 2. Vòng nền tối giữa
        outer_r = min(w, h) * 0.42
        inner_r = outer_r * 0.76
        grad_bg = QRadialGradient(cx, cy, outer_r * 1.15)
        grad_bg.setColorAt(0.0, QColor(20, 21, 29, 245))
        grad_bg.setColorAt(0.85, QColor(14, 15, 21, 230))
        grad_bg.setColorAt(1.0, QColor(14, 15, 21, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad_bg)
        p.drawEllipse(QPointF(cx, cy), outer_r * 1.12, outer_r * 1.12)

        # 3. 48 vạch chia đều bắt đầu từ hướng 12 giờ, tăng theo chiều kim đồng hồ
        ticks = 48
        lit_count = int(round((self._percent / 100.0) * ticks)) if not self._indeterminate else 10
        head_idx = (int((self._phase / (math.pi * 2.0)) * ticks) % ticks) if self._indeterminate else max(0, lit_count - 1)

        for i in range(ticks):
            ang = -math.pi / 2.0 + (i / ticks) * (math.pi * 2.0)
            x1 = cx + math.cos(ang) * inner_r
            y1 = cy + math.sin(ang) * inner_r
            x2 = cx + math.cos(ang) * outer_r
            y2 = cy + math.sin(ang) * outer_r

            if self._indeterminate:
                dist = (head_idx - i) % ticks
                is_lit = dist < 10
                is_head = dist == 0
            else:
                is_lit = i < lit_count
                is_head = is_lit and (i == lit_count - 1) and self._running and not self._paused

            if is_head:
                pen = QPen(QColor("#FF6B8A"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            elif is_lit:
                pen = QPen(QColor(_C_RED if not self._paused else _C_WARN), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            else:
                pen = QPen(QColor(56, 59, 74, 175), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # 4. Chữ % ở tâm (số rộng đều)
        p.setPen(QColor(_C_TEXT))
        f = QFont("Segoe UI", 24, QFont.Weight.Bold)
        p.setFont(f)
        txt = "..." if self._indeterminate else f"{int(round(self._percent))}%"
        p.drawText(QRectF(cx - inner_r, cy - 22, inner_r * 2, 44), Qt.AlignmentFlag.AlignCenter, txt)


# ==============================================================================
# 3. TIMELINE THỨ TỰ GHÉP (FILMSTRIP THẬT + WAVEFORM THẬT + PLAYHEAD + MỐC NỐI)
# ==============================================================================
class _MergeTimelineWidget(QWidget):
    """Timeline chung toàn chiều ngang: thước thời gian, dải ảnh thật, sóng âm thật, mốc nối || và vạch phát đỏ."""

    seek_requested = Signal(float)  # global_sec
    clip_selected = Signal(int)  # clip_index
    seam_jump_requested = Signal(float)  # seam_sec

    RULER_H = 22
    VIDEO_H = 44
    AUDIO_H = 26
    LEFT_GUTTER = 38

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(self.RULER_H + self.VIDEO_H + self.AUDIO_H + 14)
        self.setMaximumHeight(self.RULER_H + self.VIDEO_H + self.AUDIO_H + 18)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._clips: list[MergeClipItem] = []
        self._pixmap_cache: dict[str, QPixmap] = {}
        self._selected_idx: int = -1
        self._playhead_sec: float = 0.0
        self._merge_progress_sec: float = -1.0
        self._dragging: bool = False
        self._zoom: float = 1.0

    def set_clips(self, clips: list[MergeClipItem], selected_idx: int = -1) -> None:
        self._clips = list(clips)
        self._selected_idx = selected_idx
        self.update()

    def set_selected_index(self, idx: int) -> None:
        self._selected_idx = idx
        self.update()

    def set_playhead_sec(self, sec: float) -> None:
        self._playhead_sec = max(0.0, float(sec))
        self.update()

    def set_merge_progress_sec(self, sec: float) -> None:
        self._merge_progress_sec = float(sec)
        self.update()

    def total_duration(self) -> float:
        return sum(max(0.05, c.duration_sec) for c in self._clips if c.probe_ok)

    def _get_pixmap(self, path: Path) -> QPixmap | None:
        key = str(path)
        pm = self._pixmap_cache.get(key)
        if pm is not None:
            return pm
        if path.is_file():
            loaded = QPixmap(key)
            if not loaded.isNull():
                self._pixmap_cache[key] = loaded
                return loaded
        return None

    def _sec_to_x(self, sec: float) -> float:
        tot = self.total_duration()
        usable_w = max(40.0, self.width() - self.LEFT_GUTTER - 14.0)
        if tot <= 0:
            return float(self.LEFT_GUTTER)
        return self.LEFT_GUTTER + (max(0.0, min(tot, sec)) / tot) * usable_w

    def _x_to_sec(self, x: float) -> float:
        tot = self.total_duration()
        usable_w = max(40.0, self.width() - self.LEFT_GUTTER - 14.0)
        if tot <= 0:
            return 0.0
        ratio = max(0.0, min(1.0, (x - self.LEFT_GUTTER) / usable_w))
        return ratio * tot

    def _clip_index_at_sec(self, sec: float) -> int:
        acc = 0.0
        for i, c in enumerate(self._clips):
            dur = max(0.05, c.duration_sec) if c.probe_ok else 0.0
            if sec <= acc + dur or i == len(self._clips) - 1:
                return i
            acc += dur
        return -1

    def _seam_at_x(self, x: float) -> float | None:
        acc = 0.0
        valid = [c for c in self._clips if c.probe_ok]
        for c in valid[:-1]:
            acc += max(0.05, c.duration_sec)
            sx = self._sec_to_x(acc)
            if abs(x - sx) <= 7.0:
                return acc
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self.total_duration() > 0:
            x = event.position().x()
            y = event.position().y()
            if x >= self.LEFT_GUTTER - 4:
                seam = self._seam_at_x(x)
                if seam is not None and y >= self.RULER_H:
                    self.seam_jump_requested.emit(seam)
                    return
                self._dragging = True
                sec = self._x_to_sec(x)
                self._playhead_sec = sec
                idx = self._clip_index_at_sec(sec)
                if idx >= 0 and idx != self._selected_idx:
                    self._selected_idx = idx
                    self.clip_selected.emit(idx)
                self.seek_requested.emit(sec)
                self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._dragging and self.total_duration() > 0:
            sec = self._x_to_sec(event.position().x())
            self._playhead_sec = sec
            idx = self._clip_index_at_sec(sec)
            if idx >= 0 and idx != self._selected_idx:
                self._selected_idx = idx
                self.clip_selected.emit(idx)
            self.seek_requested.emit(sec)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#101117"))

        tot = self.total_duration()
        usable_w = max(40.0, w - self.LEFT_GUTTER - 14.0)

        # Icon hàng trái (Video & Audio)
        v_top = self.RULER_H + 4
        a_top = v_top + self.VIDEO_H + 6
        p.setPen(QColor(_C_DIM))
        pm_film = make_svg_icon("film_play", "#8B8FA3", 15).pixmap(15, 15)
        pm_wave = make_svg_icon("audio_waveform", "#8B8FA3", 15).pixmap(15, 15)
        p.drawPixmap(11, int(v_top + (self.VIDEO_H - 15) / 2), pm_film)
        p.drawPixmap(11, int(a_top + (self.AUDIO_H - 15) / 2), pm_wave)

        if tot <= 0:
            p.setPen(QColor(_C_DIM))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(self.LEFT_GUTTER, v_top, usable_w, self.VIDEO_H + self.AUDIO_H), Qt.AlignmentFlag.AlignCenter, "Thêm video để xem thứ tự ghép trên dòng thời gian")
            return

        # 1. Thước thời gian
        p.setFont(QFont("Consolas", 9))
        num_ticks = max(4, min(8, int(usable_w // 120)))
        step_sec = tot / num_ticks
        # Làm tròn bước đẹp (5s / 10s / 15s / 30s / 60s)
        for nice in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if step_sec <= nice:
                step_sec = float(nice)
                break
        t = 0.0
        while t <= tot + 0.001:
            tx = self._sec_to_x(min(t, tot))
            p.setPen(QColor("#343746"))
            p.drawLine(QPointF(tx, self.RULER_H - 5), QPointF(tx, self.RULER_H))
            p.setPen(QColor(_C_MUTED))
            lbl = _fmt_mmss(min(t, tot))
            align_x = tx - 18 if t > 0 and t < tot else (tx if t == 0 else tx - 34)
            p.drawText(QRectF(align_x, 2, 46, 15), Qt.AlignmentFlag.AlignLeft, lbl)
            if t >= tot:
                break
            t = min(tot, t + step_sec) if (t + step_sec < tot * 0.96) else tot

        # Vạch tiến độ ghép nền (nếu đang chạy, tách biệt với vạch phát đỏ!)
        if self._merge_progress_sec > 0:
            mx = self._sec_to_x(self._merge_progress_sec)
            p.fillRect(QRectF(self.LEFT_GUTTER, v_top - 2, max(0.0, mx - self.LEFT_GUTTER), 3), QColor(38, 215, 160, 210))

        # 2. Vẽ từng đoạn Video (Filmstrip) & Audio (Waveform)
        acc = 0.0
        for i, c in enumerate(self._clips):
            if not c.probe_ok:
                continue
            dur = max(0.05, c.duration_sec)
            x0 = self._sec_to_x(acc)
            x1 = self._sec_to_x(acc + dur)
            seg_w = max(4.0, x1 - x0 - 4.0)
            v_rect = QRectF(x0 + 2.0, v_top, seg_w, self.VIDEO_H)
            a_rect = QRectF(x0 + 2.0, a_top, seg_w, self.AUDIO_H)

            # Filmstrip background + tiled real thumbnails
            clip_path = QPainterPath()
            clip_path.addRoundedRect(v_rect, 5, 5)
            p.save()
            p.setClipPath(clip_path)
            p.fillRect(v_rect, QColor("#1A1C26"))
            thumbs = c.filmstrip_thumbs or ([c.thumbnail_path] if c.thumbnail_path else [])
            loaded_pms = [pm for tp in thumbs if tp is not None and (pm := self._get_pixmap(tp)) is not None]
            if loaded_pms:
                tile_w = max(56.0, min(92.0, seg_w / max(1, len(loaded_pms))))
                cur_x = v_rect.left()
                ti = 0
                while cur_x < v_rect.right():
                    pm = loaded_pms[ti % len(loaded_pms)]
                    scaled = pm.scaled(int(tile_w) + 2, int(self.VIDEO_H), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                    p.drawPixmap(QRectF(cur_x, v_rect.top(), min(tile_w, v_rect.right() - cur_x), self.VIDEO_H), scaled, QRectF(0, 0, scaled.width(), scaled.height()))
                    cur_x += tile_w
                    ti += 1
            p.restore()

            # Viền đoạn (đỏ nếu đang chọn, xám mảnh nếu bình thường)
            is_sel = i == self._selected_idx
            p.setPen(QPen(QColor(_C_RED if is_sel else "#2E3142"), 1.8 if is_sel else 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(v_rect, 5, 5)

            # Audio waveform track
            p.fillRect(a_rect, QColor("#14161F"))
            if not c.has_audio:
                p.setPen(QColor(_C_DIM))
                p.setFont(QFont("Segoe UI", 8.5))
                p.drawText(a_rect, Qt.AlignmentFlag.AlignCenter, "Không có âm thanh")
            else:
                peaks = c.waveform_peaks
                mid_y = a_rect.center().y()
                if peaks:
                    n_bars = max(4, int(seg_w // 3.5))
                    p.setPen(QPen(QColor(_C_GREEN), 1.6))
                    for bi in range(n_bars):
                        bx = a_rect.left() + 2.0 + (bi / max(1, n_bars)) * (seg_w - 4.0)
                        pk = peaks[int((bi / max(1, n_bars)) * len(peaks)) % len(peaks)]
                        bh = max(1.5, pk * (self.AUDIO_H * 0.44))
                        p.drawLine(QPointF(bx, mid_y - bh), QPointF(bx, mid_y + bh))
                else:
                    p.setPen(QPen(QColor(38, 215, 160, 120), 1.0))
                    p.drawLine(QPointF(a_rect.left() + 4, mid_y), QPointF(a_rect.right() - 4, mid_y))

            # Mốc nối || giữa các đoạn
            acc += dur
            if i < len(self._clips) - 1:
                sx = self._sec_to_x(acc)
                p.setPen(QPen(QColor("#9EA3B8"), 1.3))
                p.drawLine(QPointF(sx - 1.5, v_top + 14), QPointF(sx - 1.5, v_top + self.VIDEO_H - 14))
                p.drawLine(QPointF(sx + 1.5, v_top + 14), QPointF(sx + 1.5, v_top + self.VIDEO_H - 14))

        # 3. Vạch phát đỏ (Playhead)
        px = self._sec_to_x(self._playhead_sec)
        p.setPen(QPen(QColor(_C_RED), 1.8))
        p.drawLine(QPointF(px, self.RULER_H - 2), QPointF(px, a_top + self.AUDIO_H + 2))
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor(_C_RED), 2.0))
        p.drawEllipse(QPointF(px, self.RULER_H + 1), 4.5, 4.5)


# ==============================================================================
# 4. THẺ ĐOẠN VIDEO TRONG DANH SÁCH TRÁI (Mục 12.2 & 01_san_sang.png)
# ==============================================================================
class _MergeClipCard(QFrame):
    clicked = Signal(str)  # clip_id
    action_requested = Signal(str, str)  # (clip_id, action)

    def __init__(self, index: int, clip: MergeClipItem, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clip = clip
        self.clip_id = clip.clip_id
        self._index = index
        self._selected = False
        self.setObjectName("MergeClipCard")
        self.setFixedHeight(68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(str(clip.path))

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(8)

        # Tay nắm 6 chấm + số thứ tự 01, 02...
        lbl_grip = QLabel("⋮⋮")
        lbl_grip.setStyleSheet(f"color: {_C_DIM}; font-size: 13px; background: transparent; border: none;")
        lbl_grip.setFixedWidth(12)
        self.lbl_idx = QLabel(f"{index + 1:02d}")
        self.lbl_idx.setFixedWidth(22)
        self.lbl_idx.setStyleSheet(f"color: {_C_MUTED}; font-family: Consolas, monospace; font-size: 12px; font-weight: 700; background: transparent; border: none;")

        # Thumbnail 16:9 + nhãn thời lượng góc dưới phải
        self.thumb_box = QFrame()
        self.thumb_box.setFixedSize(76, 46)
        self.thumb_box.setStyleSheet("background-color: #0D0E14; border-radius: 6px; border: 1px solid #282A38;")
        self.lbl_thumb = QLabel(self.thumb_box)
        self.lbl_thumb.setGeometry(0, 0, 76, 46)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet("background: transparent; border: none; border-radius: 6px;")

        self.lbl_dur_badge = QLabel(_fmt_mmss(clip.duration_sec) if clip.probe_ok else "--:--", self.thumb_box)
        self.lbl_dur_badge.setStyleSheet(
            "background-color: rgba(8, 9, 13, 210); color: #FFFFFF; font-family: Consolas, monospace; "
            "font-size: 9.5px; font-weight: 700; border-radius: 3px; padding: 1px 4px; border: none;"
        )
        self.lbl_dur_badge.adjustSize()
        self.lbl_dur_badge.move(76 - self.lbl_dur_badge.width() - 3, 46 - self.lbl_dur_badge.height() - 3)

        # Thông tin 3 dòng: tên tệp, thời lượng · dung lượng, kích thước · FPS
        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        self.lbl_name = QLabel(clip.path.name)
        self.lbl_name.setStyleSheet(f"color: {_C_TEXT}; font-size: 12.5px; font-weight: 700; background: transparent; border: none;")
        self.lbl_meta1 = QLabel()
        self.lbl_meta1.setStyleSheet(f"color: {_C_MUTED}; font-family: Consolas, monospace; font-size: 11px; background: transparent; border: none;")
        self.lbl_meta2 = QLabel()
        self.lbl_meta2.setStyleSheet(f"color: {_C_DIM}; font-family: Consolas, monospace; font-size: 10.5px; background: transparent; border: none;")
        info.addWidget(self.lbl_name)
        info.addWidget(self.lbl_meta1)
        info.addWidget(self.lbl_meta2)

        # Biểu tượng trạng thái + menu 3 chấm
        self.lbl_status = QLabel()
        self.lbl_status.setFixedSize(20, 20)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setStyleSheet("background: transparent; border: none;")

        self.btn_more = QPushButton("⋮")
        self.btn_more.setFixedSize(22, 24)
        self.btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_more.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_MUTED}; border: none; font-size: 15px; font-weight: 700; border-radius: 5px; }}"
            f"QPushButton:hover {{ background: #262838; color: {_C_TEXT}; }}"
        )
        self.btn_more.clicked.connect(self._open_menu)

        lay.addWidget(lbl_grip)
        lay.addWidget(self.lbl_idx)
        lay.addWidget(self.thumb_box)
        lay.addLayout(info, 1)
        lay.addWidget(self.lbl_status)
        lay.addWidget(self.btn_more)

        self.refresh_from_clip()
        self._apply_style()

    def set_index(self, idx: int) -> None:
        self._index = idx
        self.lbl_idx.setText(f"{idx + 1:02d}")

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            self.setStyleSheet(
                f"QFrame#MergeClipCard {{ background-color: rgba(255, 23, 68, 0.09); "
                f"border: 1.5px solid {_C_RED}; border-radius: 10px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#MergeClipCard {{ background-color: {_C_CARD}; "
                f"border: 1px solid {_C_BORDER}; border-radius: 10px; }}"
                f"QFrame#MergeClipCard:hover {{ border-color: #3E4257; background-color: #1B1D27; }}"
            )

    def refresh_from_clip(self) -> None:
        c = self.clip
        self.lbl_name.setText(c.path.name)
        self.setToolTip(f"{c.path}\n{c.probe_error or ''}".strip())
        if c.status == "loading":
            self.lbl_meta1.setText("Đang đọc thông số...")
            self.lbl_meta2.setText(_fmt_size(c.size_bytes))
            self.lbl_dur_badge.setText("...")
            self.lbl_status.setPixmap(make_svg_icon("clock", _C_MUTED, 15).pixmap(15, 15))
            self.lbl_status.setToolTip("Đang phân tích tệp")
        elif not c.probe_ok or c.status == "error":
            self.lbl_meta1.setText("Lỗi đọc tệp")
            self.lbl_meta2.setText((c.probe_error or "Tệp không hợp lệ")[:34])
            self.lbl_dur_badge.setText("LỖI")
            self.lbl_status.setPixmap(make_svg_icon("alert_circle", _C_RED, 16).pixmap(16, 16))
            self.lbl_status.setToolTip(c.probe_error or "Tệp hỏng")
        else:
            self.lbl_meta1.setText(f"{_fmt_mmss(c.duration_sec)}  ·  {_fmt_size(c.size_bytes)}")
            fps_s = f"{c.fps:.0f} FPS" if abs(c.fps - round(c.fps)) < 0.1 else f"{c.fps:.2f} FPS"
            self.lbl_meta2.setText(f"{c.display_width} × {c.display_height}  ·  {fps_s}")
            self.lbl_dur_badge.setText(_fmt_mmss(c.duration_sec))
            if c.status == "warning":
                self.lbl_status.setPixmap(make_svg_icon("alert_triangle", _C_WARN, 16).pixmap(16, 16))
                self.lbl_status.setToolTip("Cần chuẩn hóa khi ghép an toàn")
            else:
                self.lbl_status.setPixmap(make_svg_icon("check", "#0B0C10", 12).pixmap(12, 12))
                self.lbl_status.setStyleSheet(f"background-color: {_C_GREEN}; border-radius: 9px; border: none;")
                self.lbl_status.setToolTip("Hợp lệ")

        self.lbl_dur_badge.adjustSize()
        self.lbl_dur_badge.move(76 - self.lbl_dur_badge.width() - 3, 46 - self.lbl_dur_badge.height() - 3)

        if c.thumbnail_path is not None and c.thumbnail_path.is_file():
            pm = QPixmap(str(c.thumbnail_path))
            if not pm.isNull():
                self.lbl_thumb.setPixmap(
                    pm.scaled(76, 46, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                )

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.clip_id)
        super().mousePressEvent(event)

    def _open_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background-color: #171822; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; border-radius: 8px; padding: 4px; }}"
            f"QMenu::item {{ padding: 6px 14px; border-radius: 5px; }}"
            f"QMenu::item:selected {{ background-color: {_C_RED}; color: #FFFFFF; }}"
        )
        acts = [
            ("up", "Di chuyển lên"),
            ("down", "Di chuyển xuống"),
            ("replace", "Thay tệp khác..."),
            ("retry", "Đọc lại thông số"),
            ("---", ""),
            ("remove", "Xóa khỏi danh sách"),
        ]
        for key, lbl in acts:
            if key == "---":
                menu.addSeparator()
                continue
            a = menu.addAction(lbl)
            a.triggered.connect(lambda _c=False, k=key: self.action_requested.emit(self.clip_id, k))
        menu.exec(self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height())))


class _DropZoneFrame(QFrame):
    files_dropped = Signal(list)
    clicked = Signal()

    def __init__(self, compact: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("MergeDropZone")
        self._compact = compact
        if compact:
            self.setFixedHeight(66)
        else:
            self.setMinimumHeight(240)
        self._apply_idle()

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(6 if compact else 12)

        ic = QLabel()
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(make_svg_icon("cloud_download", _C_MUTED if compact else _C_RED, 20 if compact else 42).pixmap(20 if compact else 42, 20 if compact else 42))
        ic.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(ic)

        if compact:
            lbl = QLabel("Kéo thả video vào đây")
            lbl.setStyleSheet(f"color: {_C_MUTED}; font-size: 12px; font-weight: 600; background: transparent; border: none;")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lbl)
        else:
            lbl_t = QLabel("Kéo thả các video cần ghép vào đây")
            lbl_t.setStyleSheet(f"color: {_C_TEXT}; font-size: 18px; font-weight: 700; background: transparent; border: none;")
            lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_sub = QLabel("Hỗ trợ MP4 · MKV · MOV · WEBM · AVI — Không cần tạo dự án hay bước AI")
            lbl_sub.setStyleSheet(f"color: {_C_MUTED}; font-size: 13px; background: transparent; border: none;")
            lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            btn = QPushButton("  Chọn video")
            btn.setIcon(make_svg_icon("plus", "#FFFFFF", 16))
            btn.setFixedHeight(38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 10px; "
                "padding: 0 22px; font-size: 13.5px; font-weight: 700; }"
                f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
            )
            btn.clicked.connect(self.clicked.emit)
            lay.addWidget(lbl_t)
            lay.addWidget(lbl_sub)
            btn_row = QHBoxLayout()
            btn_row.addStretch()
            btn_row.addWidget(btn)
            btn_row.addStretch()
            lay.addLayout(btn_row)

    def _apply_idle(self) -> None:
        self.setStyleSheet(
            f"QFrame#MergeDropZone {{ background-color: rgba(20, 22, 30, 0.72); "
            f"border: 1.5px dashed #35384A; border-radius: 12px; }}"
            f"QFrame#MergeDropZone:hover {{ border-color: {_C_RED}; background-color: rgba(255, 23, 68, 0.06); }}"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setStyleSheet(
                f"QFrame#MergeDropZone {{ background-color: rgba(255, 23, 68, 0.12); "
                f"border: 2px dashed {_C_RED}; border-radius: 12px; }}"
            )

    def dragLeaveEvent(self, event) -> None:  # type: ignore[override]
        self._apply_idle()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self._apply_idle()
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        vids = [p for p in paths if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
        if vids:
            self.files_dropped.emit(vids)


# ==============================================================================
# 5. MÀN HÌNH GHÉP VIDEO CHÍNH (Mục 12 — 3 CỘT + TIMELINE + THANH TRẠNG THÁI)
# ==============================================================================
class VideoMergeView(QWidget):
    """Màn hình Ghép video DM Tool chuẩn 3 cột (Danh sách · Xem trước · Thiết lập / Tiến độ) + Timeline + 1 thanh trạng thái."""

    _probe_ready_sig = Signal(str, object)  # (clip_id, MergeClipItem)

    def __init__(
        self,
        config: ConfigManager | None = None,
        on_continue_editing: Callable[[Path, MergeResult], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.on_continue_editing = on_continue_editing

        self._clips: list[MergeClipItem] = []
        self._cards: dict[str, _MergeClipCard] = {}
        self._selected_clip_id: str = ""
        self._active_media_clip_id: str = ""
        self._global_playhead_sec: float = 0.0
        self._seek_dragging: bool = False
        self._is_busy: bool = False
        self._is_paused: bool = False
        self._worker: _MergeWorker | None = None
        self._control: TaskControl | None = None
        self._last_result: MergeResult | None = None
        self._thumb_dir = Path(tempfile.gettempdir()) / "dm_tool_merge_thumbs"
        self._thumb_dir.mkdir(parents=True, exist_ok=True)

        default_out_dir = ""
        if self.config is not None:
            default_out_dir = str(self.config.get("final_video_dir", "") or "").strip()
        self._output_dir = Path(default_out_dir) if default_out_dir else (Path.home() / "Videos")

        self.setObjectName("VideoMergeRoot")
        self.setAcceptDrops(True)
        self._probe_ready_sig.connect(self._on_clip_probed, Qt.ConnectionType.QueuedConnection)

        # Trình phát video thật cho khung Xem trước
        self.media_player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.85)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.positionChanged.connect(self._on_player_position_changed)
        self.media_player.playbackStateChanged.connect(self._on_player_state_changed)
        self.media_player.mediaStatusChanged.connect(self._on_media_status_changed)

        self._build_ui()
        self._apply_qss()
        self._sync_ui_state()

    def _ffmpeg_path(self) -> str:
        if self.config is not None:
            return str(self.config.get("ffmpeg_path", "ffmpeg") or "ffmpeg")
        return "ffmpeg"

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 10)
        root.setSpacing(8)

        # ---- 1. THANH TIÊU ĐỀ TRÊN (44px) ----
        hdr = QFrame()
        hdr.setObjectName("MergeTopHeader")
        hdr.setFixedHeight(44)
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.setSpacing(10)

        ic_logo = QLabel()
        ic_logo.setPixmap(make_svg_icon("film_play", _C_RED, 22).pixmap(22, 22))
        ic_logo.setStyleSheet("background: transparent;")
        lbl_title = QLabel("Ghép video")
        lbl_title.setStyleSheet(f"color: {_C_TEXT}; font-size: 18px; font-weight: 800; background: transparent;")
        lbl_sep = QLabel("|")
        lbl_sep.setStyleSheet(f"color: {_C_BORDER}; font-size: 15px; background: transparent;")
        lbl_brand = QLabel("DM Tool")
        lbl_brand.setStyleSheet(f"color: {_C_MUTED}; font-size: 13px; font-weight: 600; background: transparent;")

        lbl_mode = QLabel("Chế độ ghép")
        lbl_mode.setStyleSheet(f"color: {_C_MUTED}; font-size: 12.5px; font-weight: 600; background: transparent;")
        self.cmb_mode = QComboBox()
        self.cmb_mode.setObjectName("MergeModeCombo")
        self.cmb_mode.setFixedHeight(32)
        self.cmb_mode.setMinimumWidth(168)
        self.cmb_mode.addItem("Ghép an toàn", "safe")
        self.cmb_mode.addItem("Ghép tự động", "auto")
        self.cmb_mode.addItem("Ghép nhanh (Copy)", "fast")
        self.cmb_mode.setToolTip(
            "• Ghép an toàn (Mặc định): Chuẩn hóa FPS, độ phân giải, âm thanh — không lệch tiếng.\n"
            "• Ghép tự động: Ghép nhanh nếu tất cả tệp đồng nhất, tự chuyển an toàn nếu khác.\n"
            "• Ghép nhanh (Copy): Không mã hóa lại — chỉ dùng khi mọi thông số trùng khớp."
        )
        self.cmb_mode.currentIndexChanged.connect(lambda _i: self._sync_ui_state())

        hl.addWidget(ic_logo)
        hl.addWidget(lbl_title)
        hl.addWidget(lbl_sep)
        hl.addWidget(lbl_brand)
        hl.addStretch()
        hl.addWidget(lbl_mode)
        hl.addWidget(self.cmb_mode)
        root.addWidget(hdr)

        # ---- 2. VÙNG TRỐNG / WORKSPACE 3 CỘT ----
        self.body_stack = QStackedWidget()
        root.addWidget(self.body_stack, 1)

        # Page 0: Trạng thái trống (chỉ 1 vùng thả lớn ở giữa, không timeline giả)
        empty_page = QWidget()
        el = QVBoxLayout(empty_page)
        el.setContentsMargins(40, 30, 40, 30)
        self.empty_drop = _DropZoneFrame(compact=False)
        self.empty_drop.clicked.connect(self.open_add_videos_dialog)
        self.empty_drop.files_dropped.connect(self.add_video_paths)
        el.addStretch(1)
        el.addWidget(self.empty_drop)
        el.addStretch(1)
        self.body_stack.addWidget(empty_page)

        # Page 1: Workspace chính (3 cột 32% / 43% / 25% + Timeline phía dưới)
        work_page = QWidget()
        wl = QVBoxLayout(work_page)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(8)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setHandleWidth(6)
        self.main_splitter.setChildrenCollapsible(False)

        # === CỘT TRÁI (32%): DANH SÁCH VIDEO ===
        left_panel = QFrame()
        left_panel.setObjectName("MergeColumnCard")
        left_panel.setMinimumWidth(260)
        ll = QVBoxLayout(left_panel)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(8)

        l_hdr = QHBoxLayout()
        l_hdr.setSpacing(6)
        self.lbl_list_title = QLabel("Danh sách video (0)")
        self.lbl_list_title.setStyleSheet(f"color: {_C_TEXT}; font-size: 14px; font-weight: 700; background: transparent;")
        self.btn_add_vid = QPushButton(" Thêm video")
        self.btn_add_vid.setIcon(make_svg_icon("plus", "#FFFFFF", 14))
        self.btn_add_vid.setFixedHeight(28)
        self.btn_add_vid.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_vid.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 7px; "
            "padding: 0 10px; font-size: 12px; font-weight: 700; }"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_add_vid.clicked.connect(self.open_add_videos_dialog)

        self.btn_sort = QPushButton()
        self.btn_sort.setIcon(make_svg_icon("arrow_up_down", _C_MUTED, 14))
        self.btn_sort.setFixedSize(28, 28)
        self.btn_sort.setToolTip("Sắp xếp theo số tự nhiên (1 → 2 → 10)")
        self.btn_sort.setObjectName("MergeIconBtn")
        self.btn_sort.clicked.connect(self.sort_clips_naturally)

        self.btn_clear_all = QPushButton()
        self.btn_clear_all.setIcon(make_svg_icon("trash_2", _C_MUTED, 14))
        self.btn_clear_all.setFixedSize(28, 28)
        self.btn_clear_all.setToolTip("Xóa toàn bộ danh sách (không xóa tệp trên đĩa)")
        self.btn_clear_all.setObjectName("MergeIconBtn")
        self.btn_clear_all.clicked.connect(self.clear_all_clips)

        l_hdr.addWidget(self.lbl_list_title, 1)
        l_hdr.addWidget(self.btn_add_vid)
        l_hdr.addWidget(self.btn_sort)
        l_hdr.addWidget(self.btn_clear_all)
        ll.addLayout(l_hdr)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("MergeClipList")
        self.list_widget.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list_widget.setSpacing(6)
        self.list_widget.model().rowsMoved.connect(self._on_list_rows_moved)
        ll.addWidget(self.list_widget, 1)

        self.compact_drop = _DropZoneFrame(compact=True)
        self.compact_drop.clicked.connect(self.open_add_videos_dialog)
        self.compact_drop.files_dropped.connect(self.add_video_paths)
        ll.addWidget(self.compact_drop)

        # === CỘT GIỮA (43%): XEM TRƯỚC + THÔNG SỐ ĐOẠN ĐANG CHỌN ===
        center_panel = QFrame()
        center_panel.setObjectName("MergeColumnCard")
        center_panel.setMinimumWidth(340)
        cl = QVBoxLayout(center_panel)
        cl.setContentsMargins(10, 10, 10, 10)
        cl.setSpacing(6)

        c_hdr = QHBoxLayout()
        lbl_prev = QLabel("Xem trước")
        lbl_prev.setStyleSheet(f"color: {_C_TEXT}; font-size: 14px; font-weight: 700; background: transparent;")
        self.cmb_aspect = QComboBox()
        self.cmb_aspect.setFixedHeight(26)
        self.cmb_aspect.setFixedWidth(78)
        for label, val in (("Gốc", "source"), ("16:9", "16:9"), ("9:16", "9:16"), ("1:1", "1:1"), ("4:5", "4:5"), ("4:3", "4:3")):
            self.cmb_aspect.addItem(label, val)
        self.cmb_aspect.currentIndexChanged.connect(lambda _i: self._sync_ui_state())
        c_hdr.addWidget(lbl_prev, 1)
        c_hdr.addWidget(self.cmb_aspect)
        cl.addLayout(c_hdr)

        # Khung video player
        video_box = QFrame()
        video_box.setStyleSheet("background-color: #06070A; border-radius: 8px; border: 1px solid #20222E;")
        video_box.setMinimumHeight(180)
        vl = QVBoxLayout(video_box)
        vl.setContentsMargins(0, 0, 0, 0)
        self.video_widget = QVideoWidget()
        self.video_widget.setStyleSheet("background-color: #06070A;")
        self.media_player.setVideoOutput(self.video_widget)
        vl.addWidget(self.video_widget)
        cl.addWidget(video_box, 1)

        # Thanh tua đỏ + timecode tổng
        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setObjectName("MergeSeekSlider")
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)

        self.lbl_timecode = QLabel("00:00 / 00:00")
        self.lbl_timecode.setStyleSheet(f"color: {_C_TEXT}; font-family: Consolas, monospace; font-size: 11.5px; font-weight: 600; background: transparent;")
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.lbl_timecode)
        cl.addLayout(seek_row)

        # Hàng nút điều khiển phát
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        ctrl_row.addStretch(1)
        self.btn_prev_clip = self._mk_ctrl_btn("skip_back", "Đoạn trước / Mốc nối trước", self._jump_prev_clip)
        self.btn_back_5 = self._mk_ctrl_btn("chevron_left", "Lùi 5 giây", lambda: self._step_sec(-5.0))
        self.btn_play = QPushButton()
        self.btn_play.setFixedSize(34, 34)
        self.btn_play.setIcon(make_svg_icon("play", "#FFFFFF", 16))
        self.btn_play.setIconSize(QSize(16, 16))
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setToolTip("Phát / Tạm dừng (Space)")
        self.btn_play.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; border: none; border-radius: 17px; }}"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_fwd_5 = self._mk_ctrl_btn("chevron_right", "Tiến 5 giây", lambda: self._step_sec(5.0))
        self.btn_next_clip = self._mk_ctrl_btn("skip_forward", "Đoạn sau / Mốc nối sau", self._jump_next_clip)

        for b in (self.btn_prev_clip, self.btn_back_5, self.btn_play, self.btn_fwd_5, self.btn_next_clip):
            ctrl_row.addWidget(b)

        ctrl_row.addStretch(1)
        self.btn_mute = self._mk_ctrl_btn("volume_2", "Tắt / Bật âm thanh", self._toggle_mute)
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setObjectName("MergeSeekSlider")
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(85)
        self.vol_slider.setFixedWidth(68)
        self.vol_slider.valueChanged.connect(lambda v: self.audio_output.setVolume(v / 100.0))
        self.btn_full = self._mk_ctrl_btn("maximize", "Xem toàn màn hình", self._toggle_fullscreen_preview)
        ctrl_row.addWidget(self.btn_mute)
        ctrl_row.addWidget(self.vol_slider)
        ctrl_row.addWidget(self.btn_full)
        cl.addLayout(ctrl_row)

        # Khối thông số 2×2 đoạn đang chọn (Mục 12.3 & 01_san_sang.png)
        meta_frame = QFrame()
        meta_frame.setStyleSheet(f"QFrame {{ background-color: #101118; border: 1px solid {_C_BORDER}; border-radius: 8px; }}")
        mg = QGridLayout(meta_frame)
        mg.setContentsMargins(10, 6, 10, 6)
        mg.setHorizontalSpacing(14)
        mg.setVerticalSpacing(4)

        def _mk_meta_pair(r: int, c: int, title: str) -> QLabel:
            lk = QLabel(title)
            lk.setStyleSheet(f"color: {_C_DIM}; font-size: 11.5px; background: transparent; border: none;")
            lv = QLabel("—")
            lv.setStyleSheet(f"color: {_C_TEXT}; font-size: 11.5px; font-weight: 600; font-family: Consolas, monospace; background: transparent; border: none;")
            mg.addWidget(lk, r, c)
            mg.addWidget(lv, r, c + 1)
            return lv

        self.lbl_meta_video = _mk_meta_pair(0, 0, "Video")
        self.lbl_meta_bitrate = _mk_meta_pair(0, 2, "Bitrate")
        self.lbl_meta_audio = _mk_meta_pair(1, 0, "Âm thanh")
        self.lbl_meta_channels = _mk_meta_pair(1, 2, "Kênh")
        self.btn_clip_details = QPushButton("Chi tiết")
        self.btn_clip_details.setObjectName("MergeIconBtn")
        self.btn_clip_details.setFixedHeight(22)
        self.btn_clip_details.clicked.connect(self._show_selected_clip_details)
        mg.addWidget(self.btn_clip_details, 0, 4, 2, 1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        mg.setColumnStretch(1, 1)
        mg.setColumnStretch(3, 1)
        cl.addWidget(meta_frame)

        # === CỘT PHẢI (25%): THIẾT LẬP ĐẦU RA / ĐANG GHÉP / HOÀN TẤT ===
        right_panel = QFrame()
        right_panel.setObjectName("MergeColumnCard")
        right_panel.setMinimumWidth(250)
        rl = QVBoxLayout(right_panel)
        rl.setContentsMargins(10, 10, 10, 10)
        rl.setSpacing(6)

        self.right_stack = QStackedWidget()
        rl.addWidget(self.right_stack, 1)

        # -- Right Page 0: Thiết lập đầu ra (có cuộn khi cửa sổ thấp ~730px) --
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_scroll.setStyleSheet("background: transparent;")
        s_inner = QWidget()
        s_inner.setStyleSheet("background: transparent;")
        sl = QVBoxLayout(s_inner)
        sl.setContentsMargins(2, 0, 4, 4)
        sl.setSpacing(8)

        lbl_out_hdr = QLabel("Thiết lập đầu ra")
        lbl_out_hdr.setStyleSheet(f"color: {_C_TEXT}; font-size: 14px; font-weight: 700;")
        sl.addWidget(lbl_out_hdr)

        # Tên video + đuôi định dạng cố định
        lbl_vn = QLabel("Tên video")
        lbl_vn.setStyleSheet(f"color: {_C_MUTED}; font-size: 12px;")
        sl.addWidget(lbl_vn)
        name_row = QHBoxLayout()
        name_row.setSpacing(0)
        self.edt_output_name = QLineEdit("Video_Da_Ghep")
        self.edt_output_name.setFixedHeight(32)
        self.edt_output_name.setPlaceholderText("Nhập tên video đầu ra...")
        self.edt_output_name.textChanged.connect(lambda _t: self._validate_and_refresh_cta())
        self.lbl_ext_badge = QLabel(".mp4")
        self.lbl_ext_badge.setFixedHeight(32)
        self.lbl_ext_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_ext_badge.setStyleSheet(
            f"background-color: #1F212D; color: {_C_MUTED}; border: 1px solid {_C_BORDER}; "
            "border-left: none; border-top-right-radius: 7px; border-bottom-right-radius: 7px; "
            "padding: 0 10px; font-family: Consolas, monospace; font-size: 12px; font-weight: 700;"
        )
        name_row.addWidget(self.edt_output_name, 1)
        name_row.addWidget(self.lbl_ext_badge)
        sl.addLayout(name_row)

        self.lbl_name_warn = QLabel("")
        self.lbl_name_warn.setWordWrap(True)
        self.lbl_name_warn.setVisible(False)
        self.lbl_name_warn.setStyleSheet(f"color: {_C_WARN}; font-size: 11px;")
        sl.addWidget(self.lbl_name_warn)

        def _mk_form_row(label: str, widget: QWidget) -> None:
            row = QHBoxLayout()
            row.setSpacing(8)
            lb = QLabel(label)
            lb.setStyleSheet(f"color: {_C_MUTED}; font-size: 12px;")
            lb.setFixedWidth(96)
            row.addWidget(lb)
            row.addWidget(widget, 1)
            sl.addLayout(row)

        self.cmb_res = QComboBox()
        for t, v in (("Gốc", "source"), ("1080p", "1080p"), ("720p", "720p"), ("1440p", "1440p"), ("2160p (4K)", "2160p"), ("480p", "480p")):
            self.cmb_res.addItem(t, v)
        self.cmb_res.setFixedHeight(30)
        _mk_form_row("Độ phân giải", self.cmb_res)

        self.cmb_fps = QComboBox()
        for t, v in (("Gốc", "source"), ("30 FPS", "30"), ("24 FPS", "24"), ("25 FPS", "25"), ("50 FPS", "50"), ("60 FPS", "60")):
            self.cmb_fps.addItem(t, v)
        self.cmb_fps.setFixedHeight(30)
        _mk_form_row("Tốc độ khung hình", self.cmb_fps)

        self.cmb_codec = QComboBox()
        self.cmb_codec.addItem("H.264", "h264")
        self.cmb_codec.addItem("H.265 (HEVC)", "h265")
        self.cmb_codec.setFixedHeight(30)
        _mk_form_row("Codec", self.cmb_codec)

        self.cmb_audio_br = QComboBox()
        for t, v in (("AAC 192 kbps", "192k"), ("AAC 128 kbps", "128k"), ("AAC 256 kbps", "256k"), ("AAC 320 kbps", "320k")):
            self.cmb_audio_br.addItem(t, v)
        self.cmb_audio_br.setFixedHeight(30)
        _mk_form_row("Âm thanh", self.cmb_audio_br)

        # Giữ phụ đề + Chi tiết nâng cao
        sub_row = QHBoxLayout()
        self.chk_keep_subs = QCheckBox("Giữ phụ đề")
        self.chk_keep_subs.setStyleSheet(f"color: {_C_TEXT}; font-size: 12.5px; font-weight: 600;")
        self.btn_adv_toggle = QPushButton("Chi tiết ▾")
        self.btn_adv_toggle.setObjectName("MergeIconBtn")
        self.btn_adv_toggle.setCheckable(True)
        self.btn_adv_toggle.setFixedHeight(24)
        self.btn_adv_toggle.toggled.connect(lambda on: (self.adv_box.setVisible(on), self.btn_adv_toggle.setText("Thu gọn ▴" if on else "Chi tiết ▾")))
        sub_row.addWidget(self.chk_keep_subs)
        sub_row.addStretch()
        sub_row.addWidget(self.btn_adv_toggle)
        sl.addLayout(sub_row)

        self.adv_box = QFrame()
        self.adv_box.setVisible(False)
        self.adv_box.setStyleSheet(f"QFrame {{ background-color: #101118; border: 1px solid {_C_BORDER}; border-radius: 8px; }}")
        al = QVBoxLayout(self.adv_box)
        al.setContentsMargins(8, 8, 8, 8)
        al.setSpacing(6)

        self.cmb_container = QComboBox()
        for t, v in (("MP4 (.mp4)", "mp4"), ("MKV (.mkv)", "mkv"), ("MOV (.mov)", "mov")):
            self.cmb_container.addItem(t, v)
        self.cmb_container.currentIndexChanged.connect(self._on_container_changed)
        self.cmb_fit_mode = QComboBox()
        self.cmb_fit_mode.addItem("Vừa khung (giữ toàn ảnh)", "fit")
        self.cmb_fit_mode.addItem("Cắt đầy khung (Crop)", "crop")

        r_c = QHBoxLayout()
        r_c.addWidget(QLabel("Định dạng"))
        r_c.addWidget(self.cmb_container, 1)
        r_f = QHBoxLayout()
        r_f.addWidget(QLabel("Tỷ lệ khung"))
        r_f.addWidget(self.cmb_fit_mode, 1)
        al.addLayout(r_c)
        al.addLayout(r_f)
        sl.addWidget(self.adv_box)

        # Cảnh báo tương thích nếu có
        self.lbl_compat_note = QLabel("")
        self.lbl_compat_note.setWordWrap(True)
        self.lbl_compat_note.setVisible(False)
        self.lbl_compat_note.setStyleSheet(
            f"background-color: rgba(255, 184, 77, 0.10); color: {_C_WARN}; "
            f"border: 1px solid rgba(255, 184, 77, 0.35); border-radius: 7px; padding: 6px 8px; font-size: 11px;"
        )
        sl.addWidget(self.lbl_compat_note)

        # Thư mục xuất
        lbl_dir = QLabel("Thư mục xuất")
        lbl_dir.setStyleSheet(f"color: {_C_MUTED}; font-size: 12px;")
        sl.addWidget(lbl_dir)
        self.btn_out_dir = QPushButton(f"  {self._output_dir}")
        self.btn_out_dir.setIcon(make_svg_icon("folder_open", _C_MUTED, 15))
        self.btn_out_dir.setFixedHeight(32)
        self.btn_out_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_out_dir.setStyleSheet(
            f"QPushButton {{ background-color: #101118; color: {_C_TEXT}; border: 1px solid {_C_BORDER}; "
            "border-radius: 7px; padding: 0 10px; text-align: left; font-size: 11.5px; }"
            f"QPushButton:hover {{ border-color: {_C_RED}; }}"
        )
        self.btn_out_dir.clicked.connect(self._pick_output_dir)
        sl.addWidget(self.btn_out_dir)
        sl.addStretch(1)

        settings_scroll.setWidget(s_inner)
        self.right_stack.addWidget(settings_scroll)

        # -- Right Page 1: Đang ghép video (02_dang_ghep.png) --
        prog_page = QWidget()
        pl = QVBoxLayout(prog_page)
        pl.setContentsMargins(4, 2, 4, 4)
        pl.setSpacing(6)

        lbl_p_title = QLabel("Đang ghép video")
        lbl_p_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_p_title.setStyleSheet(f"color: {_C_TEXT}; font-size: 15px; font-weight: 800;")
        pl.addWidget(lbl_p_title)

        self.progress_ring = _MergeProgressRingWidget()
        pl.addWidget(self.progress_ring)

        self.lbl_cur_clip = QLabel("Đang khởi tạo...")
        self.lbl_cur_clip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_cur_clip.setStyleSheet(f"color: {_C_TEXT}; font-size: 12.5px; font-weight: 700; font-family: Consolas, monospace;")
        pl.addWidget(self.lbl_cur_clip)

        stats_box = QFrame()
        stats_box.setStyleSheet(f"QFrame {{ background-color: #101118; border: 1px solid {_C_BORDER}; border-radius: 9px; }}")
        sg = QGridLayout(stats_box)
        sg.setContentsMargins(10, 8, 10, 8)
        sg.setVerticalSpacing(6)

        def _mk_stat_row(r: int, key: str) -> QLabel:
            lk = QLabel(key)
            lk.setStyleSheet(f"color: {_C_MUTED}; font-size: 11.5px; background: transparent; border: none;")
            lv = QLabel("—")
            lv.setAlignment(Qt.AlignmentFlag.AlignRight)
            lv.setStyleSheet(f"color: {_C_TEXT}; font-size: 11.5px; font-weight: 700; font-family: Consolas, monospace; background: transparent; border: none;")
            sg.addWidget(lk, r, 0)
            sg.addWidget(lv, r, 1)
            return lv

        self.lbl_st_file = _mk_stat_row(0, "Tệp xuất")
        self.lbl_st_img = _mk_stat_row(1, "Hình ảnh")
        self.lbl_st_enc = _mk_stat_row(2, "Bộ mã hóa")
        self.lbl_st_aud = _mk_stat_row(3, "Âm thanh")
        self.lbl_st_written = _mk_stat_row(4, "Đã ghi")
        self.lbl_st_est = _mk_stat_row(5, "Dự kiến")
        pl.addWidget(stats_box)
        pl.addStretch(1)
        self.right_stack.addWidget(prog_page)

        # -- Right Page 2: Hoàn tất ghép (Mục 12.6) --
        done_page = QWidget()
        dl = QVBoxLayout(done_page)
        dl.setContentsMargins(6, 10, 6, 6)
        dl.setSpacing(10)

        ic_ok = QLabel()
        ic_ok.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic_ok.setPixmap(make_svg_icon("check", _C_GREEN, 38).pixmap(38, 38))
        lbl_done_t = QLabel("Ghép video hoàn tất")
        lbl_done_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_done_t.setStyleSheet(f"color: {_C_GREEN}; font-size: 16px; font-weight: 800;")
        self.lbl_done_summary = QLabel("")
        self.lbl_done_summary.setWordWrap(True)
        self.lbl_done_summary.setStyleSheet(
            f"background-color: #101118; border: 1px solid {_C_BORDER}; border-radius: 8px; "
            f"padding: 10px; color: {_C_TEXT}; font-size: 12px; line-height: 1.4;"
        )

        self.btn_done_play = QPushButton("  Phát kết quả")
        self.btn_done_play.setIcon(make_svg_icon("play", "#FFFFFF", 15))
        self.btn_done_play.setFixedHeight(34)
        self.btn_done_play.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 8px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_done_play.clicked.connect(lambda: _open_media_file(self._last_result.output_path) if self._last_result else None)

        self.btn_done_folder = QPushButton("  Mở thư mục")
        self.btn_done_folder.setIcon(make_svg_icon("folder_open", _C_TEXT, 15))
        self.btn_done_folder.setFixedHeight(34)
        self.btn_done_folder.setObjectName("MergeIconBtn")
        self.btn_done_folder.clicked.connect(lambda: _open_in_explorer(self._last_result.output_path) if self._last_result else None)

        self.btn_done_new = QPushButton("  Ghép mới")
        self.btn_done_new.setIcon(make_svg_icon("refresh_cw", _C_TEXT, 15))
        self.btn_done_new.setFixedHeight(34)
        self.btn_done_new.setObjectName("MergeIconBtn")
        self.btn_done_new.clicked.connect(self._reset_to_ready_panel)

        dl.addWidget(ic_ok)
        dl.addWidget(lbl_done_t)
        dl.addWidget(self.lbl_done_summary)
        dl.addWidget(self.btn_done_play)
        dl.addWidget(self.btn_done_folder)
        dl.addWidget(self.btn_done_new)
        dl.addStretch(1)
        self.right_stack.addWidget(done_page)

        self.main_splitter.addWidget(left_panel)
        self.main_splitter.addWidget(center_panel)
        self.main_splitter.addWidget(right_panel)
        self.main_splitter.setStretchFactor(0, 32)
        self.main_splitter.setStretchFactor(1, 43)
        self.main_splitter.setStretchFactor(2, 25)
        self._restore_splitter_sizes()
        self.main_splitter.splitterMoved.connect(self._save_splitter_sizes)
        wl.addWidget(self.main_splitter, 1)

        # === TIMELINE THỨ TỰ GHÉP TOÀN CHIỀU NGANG ===
        tl_card = QFrame()
        tl_card.setObjectName("MergeColumnCard")
        tll = QVBoxLayout(tl_card)
        tll.setContentsMargins(10, 6, 10, 6)
        tll.setSpacing(4)
        tl_hdr = QHBoxLayout()
        lbl_tl = QLabel("Thứ tự ghép")
        lbl_tl.setStyleSheet(f"color: {_C_TEXT}; font-size: 13px; font-weight: 700; background: transparent;")
        lbl_tl_hint = QLabel("Nhấp vào mốc || để xem điểm nối · Kéo vạch đỏ để tua toàn bộ chuỗi ghép")
        lbl_tl_hint.setStyleSheet(f"color: {_C_DIM}; font-size: 11px; background: transparent;")
        tl_hdr.addWidget(lbl_tl)
        tl_hdr.addStretch()
        tl_hdr.addWidget(lbl_tl_hint)
        tll.addLayout(tl_hdr)

        self.timeline = _MergeTimelineWidget()
        self.timeline.seek_requested.connect(self._seek_global_sec)
        self.timeline.clip_selected.connect(self._select_clip_by_index)
        self.timeline.seam_jump_requested.connect(self._jump_to_seam)
        tll.addWidget(self.timeline)
        wl.addWidget(tl_card)

        self.body_stack.addWidget(work_page)

        # ---- 3. THANH TRẠNG THÁI & HÀNH ĐỘNG DUY NHẤT (50px) ----
        self.footer_bar = QFrame()
        self.footer_bar.setObjectName("MergeFooterBar")
        self.footer_bar.setFixedHeight(52)
        fv = QVBoxLayout(self.footer_bar)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(0)

        # Dải tiến độ mảnh 3px phía trên thanh trạng thái khi đang ghép
        self.footer_prog_line = QFrame()
        self.footer_prog_line.setFixedHeight(3)
        self.footer_prog_line.setStyleSheet("background-color: #1F212D; border: none;")
        self.footer_prog_fill = QFrame(self.footer_prog_line)
        self.footer_prog_fill.setGeometry(0, 0, 0, 3)
        self.footer_prog_fill.setStyleSheet(f"background-color: {_C_RED}; border: none;")
        self.footer_prog_line.setVisible(False)
        fv.addWidget(self.footer_prog_line)

        fl = QHBoxLayout()
        fl.setContentsMargins(14, 6, 12, 6)
        fl.setSpacing(14)

        self.lbl_footer_icon = QLabel()
        self.lbl_footer_icon.setFixedSize(18, 18)
        self.lbl_footer_icon.setStyleSheet("background: transparent;")
        self.lbl_footer_status = QLabel("Thêm ít nhất 2 video để bắt đầu ghép")
        self.lbl_footer_status.setStyleSheet(f"color: {_C_TEXT}; font-size: 13px; font-weight: 700; background: transparent;")
        self.lbl_footer_metrics = QLabel("")
        self.lbl_footer_metrics.setStyleSheet(f"color: {_C_MUTED}; font-family: Consolas, monospace; font-size: 12.5px; background: transparent;")

        self.btn_start = QPushButton("  Bắt đầu ghép video")
        self.btn_start.setIcon(make_svg_icon("film_play", "#FFFFFF", 16))
        self.btn_start.setFixedHeight(36)
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 9px; "
            "padding: 0 20px; font-size: 13.5px; font-weight: 700; }"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
            "QPushButton:disabled { background-color: #2A2C38; color: #6E7284; }"
        )
        self.btn_start.clicked.connect(lambda: self.start_merge())

        self.btn_pause_resume = QPushButton("  Tạm dừng")
        self.btn_pause_resume.setIcon(make_svg_icon("pause", "#FFFFFF", 15))
        self.btn_pause_resume.setFixedHeight(34)
        self.btn_pause_resume.setVisible(False)
        self.btn_pause_resume.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause_resume.setStyleSheet(
            f"QPushButton {{ background-color: {_C_RED}; color: #FFFFFF; border: none; border-radius: 8px; "
            "padding: 0 16px; font-size: 13px; font-weight: 700; }"
            f"QPushButton:hover {{ background-color: {_C_RED_HOVER}; }}"
        )
        self.btn_pause_resume.clicked.connect(self._toggle_pause_merge)

        self.btn_cancel_merge = QPushButton("Hủy")
        self.btn_cancel_merge.setFixedHeight(34)
        self.btn_cancel_merge.setVisible(False)
        self.btn_cancel_merge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel_merge.setObjectName("MergeIconBtn")
        self.btn_cancel_merge.setMinimumWidth(68)
        self.btn_cancel_merge.clicked.connect(self._cancel_merge)

        fl.addWidget(self.lbl_footer_icon)
        fl.addWidget(self.lbl_footer_status)
        fl.addWidget(self.lbl_footer_metrics, 1)
        fl.addWidget(self.btn_start)
        fl.addWidget(self.btn_pause_resume)
        fl.addWidget(self.btn_cancel_merge)
        fv.addLayout(fl, 1)
        root.addWidget(self.footer_bar)

    def _mk_ctrl_btn(self, icon_name: str, tip: str, cb: Callable[[], None]) -> QPushButton:
        b = QPushButton()
        b.setFixedSize(28, 28)
        b.setIcon(make_svg_icon(icon_name, _C_TEXT, 15))
        b.setIconSize(QSize(15, 15))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 6px; }"
            "QPushButton:hover { background-color: #262838; }"
        )
        b.clicked.connect(cb)
        return b

    def _apply_qss(self) -> None:
        self.setStyleSheet(
            f"""
            QWidget#VideoMergeRoot {{ background-color: {_C_BG}; color: {_C_TEXT}; }}
            QFrame#MergeTopHeader, QFrame#MergeColumnCard, QFrame#MergeFooterBar {{
                background-color: {_C_PANEL};
                border: 1px solid {_C_BORDER};
                border-radius: 11px;
            }}
            QListWidget#MergeClipList {{
                background: transparent;
                border: none;
                outline: none;
            }}
            QListWidget#MergeClipList::item {{
                background: transparent;
                border: none;
                padding: 0px;
            }}
            QComboBox, QLineEdit {{
                background-color: #101118;
                color: {_C_TEXT};
                border: 1px solid {_C_BORDER};
                border-radius: 7px;
                padding: 2px 10px;
                font-size: 12.5px;
            }}
            QComboBox:hover, QLineEdit:focus {{ border-color: {_C_RED}; }}
            QPushButton#MergeIconBtn {{
                background-color: #1A1C26;
                color: {_C_TEXT};
                border: 1px solid {_C_BORDER};
                border-radius: 7px;
                padding: 0 10px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#MergeIconBtn:hover {{ border-color: {_C_RED}; background-color: #232533; }}
            QSlider#MergeSeekSlider::groove:horizontal {{
                height: 4px;
                background: #2A2D3D;
                border-radius: 2px;
            }}
            QSlider#MergeSeekSlider::sub-page:horizontal {{
                background: {_C_RED};
                border-radius: 2px;
            }}
            QSlider#MergeSeekSlider::handle:horizontal {{
                background: #FFFFFF;
                border: 2px solid {_C_RED};
                width: 12px;
                height: 12px;
                margin: -5px 0;
                border-radius: 7px;
            }}
            """
        )

    def apply_appearance_settings(self) -> None:
        reduced = bool(self.config.get("ui_reduced_motion", False)) if self.config is not None else False
        self.set_animations_enabled(not reduced)

    def set_animations_enabled(self, enabled: bool) -> None:
        self.progress_ring.set_animations_enabled(enabled)

    def _restore_splitter_sizes(self) -> None:
        if self.config is not None:
            saved = self.config.get("video_merge_splitter_sizes")
            if isinstance(saved, list) and len(saved) == 3 and all(isinstance(x, int) and x >= 180 for x in saved):
                self.main_splitter.setSizes(saved)
                return
        self.main_splitter.setSizes([380, 520, 300])

    def _save_splitter_sizes(self, _pos: int, _idx: int) -> None:
        if self.config is not None:
            sizes = self.main_splitter.sizes()
            if len(sizes) == 3 and all(s >= 180 for s in sizes):
                self.config.set("video_merge_splitter_sizes", sizes, save=True)

    # ------------------------------------------------------------------
    # NHẬP, ĐỌC METADATA NỀN, SẮP XẾP & QUẢN LÝ DANH SÁCH (Mục 12.2)
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if not self._is_busy and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        if self._is_busy:
            return
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        vids = [p for p in paths if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
        if vids:
            self.add_video_paths(vids)

    def open_add_videos_dialog(self) -> None:
        if self._is_busy:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn các tệp video cần ghép",
            "",
            "Video (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.ts *.flv)",
        )
        if files:
            self.add_video_paths([Path(f) for f in files])

    def add_video_paths(self, paths: list[Path]) -> None:
        if self._is_busy:
            return
        added_any = False
        for p in paths:
            if not p.is_file():
                continue
            item = MergeClipItem(path=p, size_bytes=p.stat().st_size, status="loading")
            self._clips.append(item)
            self._append_clip_card(item)
            self._start_probe_async(item.clip_id, p)
            added_any = True

        if added_any:
            if not self._selected_clip_id and self._clips:
                self._select_clip_by_id(self._clips[0].clip_id)
            self._sync_ui_state()

    def _append_clip_card(self, clip: MergeClipItem) -> None:
        idx = self.list_widget.count()
        li = QListWidgetItem()
        li.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
        li.setSizeHint(QSize(220, 70))
        card = _MergeClipCard(idx, clip)
        card.clicked.connect(self._select_clip_by_id)
        card.action_requested.connect(self._on_clip_action)
        self.list_widget.addItem(li)
        self.list_widget.setItemWidget(li, card)
        self._cards[clip.clip_id] = card

    def _start_probe_async(self, clip_id: str, path: Path) -> None:
        ffmpeg = self._ffmpeg_path()
        tdir = self._thumb_dir

        def _worker() -> None:
            probed = probe_video_clip(path, ffmpeg_path=ffmpeg)
            probed.clip_id = clip_id
            if probed.probe_ok:
                probed.status = "pending"
                probed.thumbnail_path = extract_clip_thumbnail(path, tdir, ffmpeg_path=ffmpeg, seek_sec=min(1.0, probed.duration_sec * 0.2))
                probed.filmstrip_thumbs = extract_filmstrip_frames(path, tdir, ffmpeg_path=ffmpeg, duration_sec=probed.duration_sec, count=4)
                if probed.has_audio:
                    probed.waveform_peaks = extract_audio_waveform_bars(path, ffmpeg_path=ffmpeg, num_bars=48)
            else:
                probed.status = "error"
            try:
                self._probe_ready_sig.emit(clip_id, probed)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name=f"dm-merge-probe-{clip_id}", daemon=True).start()

    def _on_clip_probed(self, clip_id: str, probed: MergeClipItem) -> None:
        # Bỏ kết quả đến muộn của mục đã bị xóa
        pos = next((i for i, c in enumerate(self._clips) if c.clip_id == clip_id), -1)
        if pos < 0:
            return
        self._clips[pos] = probed
        card = self._cards.get(clip_id)
        if card is not None:
            card.clip = probed
            card.refresh_from_clip()
        if self._selected_clip_id == clip_id:
            self._update_selected_clip_meta()
            if self._active_media_clip_id != clip_id and probed.probe_ok:
                self._load_clip_into_player(probed, seek_local_sec=0.0, autoplay=False)
        self._sync_ui_state()

    def _on_list_rows_moved(self, *_args) -> None:
        # Đồng bộ lại self._clips theo đúng thứ tự mới sau khi kéo thả
        by_id = {c.clip_id: c for c in self._clips}
        new_order: list[MergeClipItem] = []
        for i in range(self.list_widget.count()):
            cid = str(self.list_widget.item(i).data(Qt.ItemDataRole.UserRole) or "")
            if cid in by_id:
                new_order.append(by_id[cid])
                card = self._cards.get(cid)
                if card is not None:
                    card.set_index(i)
        self._clips = new_order
        self._sync_ui_state()

    def _on_clip_action(self, clip_id: str, action: str) -> None:
        if self._is_busy:
            return
        pos = next((i for i, c in enumerate(self._clips) if c.clip_id == clip_id), -1)
        if pos < 0:
            return
        if action == "up" and pos > 0:
            self._clips[pos - 1], self._clips[pos] = self._clips[pos], self._clips[pos - 1]
            self._rebuild_list_widgets()
        elif action == "down" and pos < len(self._clips) - 1:
            self._clips[pos + 1], self._clips[pos] = self._clips[pos], self._clips[pos + 1]
            self._rebuild_list_widgets()
        elif action == "replace":
            f, _ = QFileDialog.getOpenFileName(self, "Chọn tệp video thay thế", "", "Video (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.ts *.flv)")
            if f:
                p = Path(f)
                self._clips[pos] = MergeClipItem(path=p, size_bytes=p.stat().st_size, status="loading", clip_id=clip_id)
                card = self._cards.get(clip_id)
                if card is not None:
                    card.clip = self._clips[pos]
                    card.refresh_from_clip()
                self._start_probe_async(clip_id, p)
        elif action == "retry":
            c = self._clips[pos]
            c.status = "loading"
            card = self._cards.get(clip_id)
            if card is not None:
                card.refresh_from_clip()
            self._start_probe_async(clip_id, c.path)
        elif action == "remove":
            self._clips.pop(pos)
            self._cards.pop(clip_id, None)
            self._rebuild_list_widgets()
            if self._selected_clip_id == clip_id:
                self._selected_clip_id = self._clips[min(pos, len(self._clips) - 1)].clip_id if self._clips else ""
                if self._selected_clip_id:
                    self._select_clip_by_id(self._selected_clip_id)
                else:
                    self.media_player.stop()
                    self._active_media_clip_id = ""
        self._sync_ui_state()

    def sort_clips_naturally(self) -> None:
        if self._is_busy or len(self._clips) < 2:
            return
        self._clips.sort(key=lambda c: _natural_key(c.path.name))
        self._rebuild_list_widgets()
        self._sync_ui_state()

    def clear_all_clips(self) -> None:
        if self._is_busy or not self._clips:
            return
        ans = QMessageBox.question(
            self,
            "Xóa toàn bộ danh sách",
            f"Bạn có chắc muốn bỏ {len(self._clips)} video khỏi danh sách ghép?\n(Các tệp video gốc trên máy vẫn được giữ nguyên.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.media_player.stop()
        self._clips.clear()
        self._cards.clear()
        self.list_widget.clear()
        self._selected_clip_id = ""
        self._active_media_clip_id = ""
        self._global_playhead_sec = 0.0
        self.right_stack.setCurrentIndex(0)
        self._sync_ui_state()

    def _rebuild_list_widgets(self) -> None:
        self.list_widget.clear()
        self._cards.clear()
        for c in self._clips:
            self._append_clip_card(c)
        for cid, card in self._cards.items():
            card.set_selected(cid == self._selected_clip_id)

    # ------------------------------------------------------------------
    # XEM TRƯỚC & TIMELINE ĐỒNG BỘ MỘT TRỤC THỜI GIAN CHUNG (Mục 12.4)
    # ------------------------------------------------------------------
    def _select_clip_by_index(self, idx: int) -> None:
        if 0 <= idx < len(self._clips):
            self._select_clip_by_id(self._clips[idx].clip_id)

    def _select_clip_by_id(self, clip_id: str) -> None:
        self._selected_clip_id = clip_id
        sel_idx = -1
        acc = 0.0
        target_clip: MergeClipItem | None = None
        for i, c in enumerate(self._clips):
            if c.clip_id == clip_id:
                sel_idx = i
                target_clip = c
                break
            if c.probe_ok:
                acc += max(0.05, c.duration_sec)
        for cid, card in self._cards.items():
            card.set_selected(cid == clip_id)
        if sel_idx >= 0:
            self.list_widget.scrollToItem(self.list_widget.item(sel_idx))
            self.timeline.set_selected_index(sel_idx)
        self._update_selected_clip_meta()
        if target_clip is not None and target_clip.probe_ok:
            if self._active_media_clip_id != target_clip.clip_id:
                self._global_playhead_sec = acc
                self._load_clip_into_player(target_clip, seek_local_sec=0.0, autoplay=False)
                self._update_timecode_display()

    def _clip_start_sec(self, clip_id: str) -> float:
        acc = 0.0
        for c in self._clips:
            if c.clip_id == clip_id:
                return acc
            if c.probe_ok:
                acc += max(0.05, c.duration_sec)
        return 0.0

    def _global_sec_to_clip_and_local(self, global_sec: float) -> tuple[int, MergeClipItem | None, float]:
        acc = 0.0
        for i, c in enumerate(self._clips):
            if not c.probe_ok:
                continue
            dur = max(0.05, c.duration_sec)
            if global_sec < acc + dur or i == len(self._clips) - 1:
                return i, c, max(0.0, min(dur, global_sec - acc))
            acc += dur
        return -1, None, 0.0

    def _load_clip_into_player(self, clip: MergeClipItem, *, seek_local_sec: float, autoplay: bool) -> None:
        self._active_media_clip_id = clip.clip_id
        self.media_player.setSource(QUrl.fromLocalFile(str(clip.path.resolve())))
        ms = int(round(seek_local_sec * 1000.0))
        if ms > 0:
            QTimer.singleShot(60, lambda m=ms: self.media_player.setPosition(m))
        if autoplay:
            self.media_player.play()
        else:
            self.media_player.pause()

    def _seek_global_sec(self, global_sec: float) -> None:
        tot = self.timeline.total_duration()
        sec = max(0.0, min(tot, float(global_sec)))
        self._global_playhead_sec = sec
        idx, clip, local_sec = self._global_sec_to_clip_and_local(sec)
        if clip is None:
            return
        was_playing = self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if clip.clip_id != self._selected_clip_id:
            self._selected_clip_id = clip.clip_id
            for cid, card in self._cards.items():
                card.set_selected(cid == clip.clip_id)
            self.timeline.set_selected_index(idx)
            self._update_selected_clip_meta()
        if clip.clip_id != self._active_media_clip_id:
            self._load_clip_into_player(clip, seek_local_sec=local_sec, autoplay=was_playing)
        else:
            self.media_player.setPosition(int(round(local_sec * 1000.0)))
        self._update_timecode_display()

    def _jump_to_seam(self, seam_sec: float) -> None:
        # Nhảy tới 2 giây trước điểm nối để kiểm tra chuyển cảnh hình & tiếng
        self._seek_global_sec(max(0.0, seam_sec - 2.0))
        self.media_player.play()

    def _jump_prev_clip(self) -> None:
        idx = next((i for i, c in enumerate(self._clips) if c.clip_id == self._selected_clip_id), 0)
        if idx > 0:
            self._select_clip_by_index(idx - 1)
            self._seek_global_sec(self._clip_start_sec(self._clips[idx - 1].clip_id))

    def _jump_next_clip(self) -> None:
        idx = next((i for i, c in enumerate(self._clips) if c.clip_id == self._selected_clip_id), -1)
        if 0 <= idx < len(self._clips) - 1:
            self._select_clip_by_index(idx + 1)
            self._seek_global_sec(self._clip_start_sec(self._clips[idx + 1].clip_id))

    def _step_sec(self, delta: float) -> None:
        self._seek_global_sec(self._global_playhead_sec + delta)

    def _toggle_play(self) -> None:
        if not self._clips:
            return
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            if not self._active_media_clip_id:
                first_ok = next((c for c in self._clips if c.probe_ok), None)
                if first_ok is not None:
                    self._load_clip_into_player(first_ok, seek_local_sec=0.0, autoplay=True)
                    return
            self.media_player.play()

    def _toggle_mute(self) -> None:
        muted = not self.audio_output.isMuted()
        self.audio_output.setMuted(muted)
        self.btn_mute.setIcon(make_svg_icon("volume_x" if muted else "volume_2", _C_TEXT, 15))

    def _toggle_fullscreen_preview(self) -> None:
        self.video_widget.setFullScreen(not self.video_widget.isFullScreen())

    def _on_seek_pressed(self) -> None:
        self._seek_dragging = True

    def _on_seek_moved(self, val: int) -> None:
        tot = self.timeline.total_duration()
        if tot > 0:
            self._seek_global_sec((val / 1000.0) * tot)

    def _on_seek_released(self) -> None:
        self._seek_dragging = False
        tot = self.timeline.total_duration()
        if tot > 0:
            self._seek_global_sec((self.seek_slider.value() / 1000.0) * tot)

    def _on_player_position_changed(self, pos_ms: int) -> None:
        if self._seek_dragging or not self._active_media_clip_id:
            return
        base = self._clip_start_sec(self._active_media_clip_id)
        self._global_playhead_sec = base + (pos_ms / 1000.0)
        self._update_timecode_display()

    def _on_player_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setIcon(make_svg_icon("pause" if playing else "play", "#FFFFFF", 16))

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            idx = next((i for i, c in enumerate(self._clips) if c.clip_id == self._active_media_clip_id), -1)
            if 0 <= idx < len(self._clips) - 1:
                nxt = self._clips[idx + 1]
                if nxt.probe_ok:
                    self._selected_clip_id = nxt.clip_id
                    for cid, card in self._cards.items():
                        card.set_selected(cid == nxt.clip_id)
                    self.timeline.set_selected_index(idx + 1)
                    self._update_selected_clip_meta()
                    self._load_clip_into_player(nxt, seek_local_sec=0.0, autoplay=True)

    def _update_timecode_display(self) -> None:
        tot = self.timeline.total_duration()
        cur = max(0.0, min(tot, self._global_playhead_sec))
        self.lbl_timecode.setText(f"{_fmt_mmss(cur)} / {_fmt_mmss(tot)}")
        self.timeline.set_playhead_sec(cur)
        if not self._seek_dragging and tot > 0:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int(round((cur / tot) * 1000)))
            self.seek_slider.blockSignals(False)

    def _update_selected_clip_meta(self) -> None:
        clip = next((c for c in self._clips if c.clip_id == self._selected_clip_id), None)
        if clip is None or not clip.probe_ok:
            self.lbl_meta_video.setText("—")
            self.lbl_meta_bitrate.setText("—")
            self.lbl_meta_audio.setText("—")
            self.lbl_meta_channels.setText("—")
            return
        self.lbl_meta_video.setText(clip.video_codec.upper() or "Chưa xác định")
        self.lbl_meta_bitrate.setText(_fmt_bitrate(clip.video_bitrate_bps))
        if clip.has_audio:
            sr_khz = f"{clip.audio_sample_rate / 1000:.0f} kHz" if clip.audio_sample_rate > 0 else "Chưa rõ"
            self.lbl_meta_audio.setText(f"{clip.audio_codec.upper()} · {sr_khz}")
            self.lbl_meta_channels.setText(_fmt_channels(clip.audio_channels, clip.audio_channel_layout))
        else:
            self.lbl_meta_audio.setText("Không có âm thanh")
            self.lbl_meta_channels.setText("—")

    def _show_selected_clip_details(self) -> None:
        clip = next((c for c in self._clips if c.clip_id == self._selected_clip_id), None)
        if clip is None:
            return
        subs = ", ".join(f"{s.get('codec', '?')} ({s.get('language', 'und')})" for s in clip.subtitle_streams) or "Không có"
        txt = (
            f"Tệp: {clip.path.name}\n"
            f"Đường dẫn: {clip.path}\n"
            f"Container: {clip.container_format or 'Chưa xác định'}\n"
            f"Kích thước hiển thị: {clip.display_width} × {clip.display_height} (Xoay: {clip.rotation}°)\n"
            f"Tỷ lệ khung hình (DAR): {clip.dar or 'Chưa xác định'} · SAR: {clip.sar}\n"
            f"FPS: {clip.fps:.3f} ({'VFR — biến đổi' if clip.is_vfr else 'CFR — cố định'})\n"
            f"Video: {clip.video_codec.upper()} ({clip.video_profile or '—'}) · {clip.pix_fmt or '—'} · Màu: {clip.color_space or 'Chưa xác định'}\n"
            f"Bitrate luồng video: {_fmt_bitrate(clip.video_bitrate_bps)}\n"
            f"Âm thanh: {clip.audio_codec.upper() if clip.has_audio else 'Không có'} · {clip.audio_sample_rate} Hz · {_fmt_channels(clip.audio_channels, clip.audio_channel_layout)}\n"
            f"Luồng phụ đề: {subs}"
        )
        QMessageBox.information(self, "Chi tiết kỹ thuật đoạn video", txt)

    # ------------------------------------------------------------------
    # THIẾT LẬP ĐẦU RA, KIỂM TRA TƯƠNG THÍCH & XÁC THỰC (Mục 12.3 & 12.5)
    # ------------------------------------------------------------------
    def _on_container_changed(self) -> None:
        ext = str(self.cmb_container.currentData() or "mp4")
        self.lbl_ext_badge.setText(f".{ext}")
        self._validate_and_refresh_cta()

    def _pick_output_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu video sau khi ghép", str(self._output_dir))
        if d:
            self._output_dir = Path(d)
            self.btn_out_dir.setText(f"  {self._output_dir}")
            self._validate_and_refresh_cta()

    def _current_output_settings(self) -> MergeOutputSettings:
        return MergeOutputSettings(
            resolution=str(self.cmb_res.currentData() or "source"),
            aspect_ratio=str(self.cmb_aspect.currentData() or "source"),
            fit_mode=str(self.cmb_fit_mode.currentData() or "fit"),
            fps=str(self.cmb_fps.currentData() or "source"),
            video_codec=str(self.cmb_codec.currentData() or "h264"),
            audio_bitrate=str(self.cmb_audio_br.currentData() or "192k"),
            container=str(self.cmb_container.currentData() or "mp4"),
            keep_subtitles=bool(self.chk_keep_subs.isChecked()),
        )

    def _sync_ui_state(self) -> None:
        has_clips = len(self._clips) > 0
        self.body_stack.setCurrentIndex(1 if has_clips else 0)
        self.lbl_list_title.setText(f"Danh sách video ({len(self._clips)})")

        sel_idx = next((i for i, c in enumerate(self._clips) if c.clip_id == self._selected_clip_id), -1)
        self.timeline.set_clips(self._clips, selected_idx=sel_idx)
        self._update_timecode_display()
        self._update_selected_clip_meta()

        # Phân tích tương thích
        compat = analyze_merge_compatibility(self._clips)
        diffs = compat.get("diffs") or []
        mode = str(self.cmb_mode.currentData() or "safe")
        if mode == "fast" and len([c for c in self._clips if c.probe_ok]) >= 2 and not compat["compatible_fast"]:
            self.lbl_compat_note.setText(f"Ghép nhanh không khả dụng: {compat['reason']} → Đề xuất chuyển sang Ghép an toàn.")
            self.lbl_compat_note.setVisible(True)
        elif diffs:
            self.lbl_compat_note.setText("Lưu ý chuẩn hóa: " + " · ".join(diffs[:2]))
            self.lbl_compat_note.setVisible(True)
        else:
            self.lbl_compat_note.setVisible(False)

        self._validate_and_refresh_cta()

    def _validate_and_refresh_cta(self) -> None:
        if self._is_busy:
            return
        loading = any(c.status == "loading" for c in self._clips)
        errors = [c for c in self._clips if not c.probe_ok and c.status != "loading"]
        valid = [c for c in self._clips if c.probe_ok]
        tot_dur = sum(max(0.05, c.duration_sec) for c in valid)
        tot_sz = sum(c.size_bytes for c in valid)

        cfg = self._current_output_settings()
        ok_path, _target, path_msg, _alt = validate_merge_output_path(
            self._output_dir,
            self.edt_output_name.text(),
            cfg.container,
            [c.path for c in self._clips],
        )
        if path_msg:
            self.lbl_name_warn.setText(path_msg)
            self.lbl_name_warn.setStyleSheet(f"color: {_C_RED if not ok_path else _C_WARN}; font-size: 11px;")
            self.lbl_name_warn.setVisible(True)
        else:
            self.lbl_name_warn.setVisible(False)

        mode = str(self.cmb_mode.currentData() or "safe")
        compat = analyze_merge_compatibility(self._clips)
        fast_blocked = (mode == "fast" and len(valid) >= 2 and not compat["compatible_fast"])

        can_start = len(valid) >= 2 and not loading and len(errors) == 0 and ok_path and not fast_blocked
        self.btn_start.setEnabled(can_start)

        if not self._clips:
            self.lbl_footer_icon.setPixmap(make_svg_icon("film_play", _C_MUTED, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Chưa có video")
            self.lbl_footer_metrics.setText("Chọn hoặc kéo thả ít nhất 2 video để ghép")
        elif loading:
            self.lbl_footer_icon.setPixmap(make_svg_icon("clock", _C_WARN, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Đang kiểm tra tệp...")
            self.lbl_footer_metrics.setText(f"{len(self._clips)} video")
        elif errors:
            self.lbl_footer_icon.setPixmap(make_svg_icon("alert_circle", _C_RED, 16).pixmap(16, 16))
            self.lbl_footer_status.setText(f"Có {len(errors)} tệp lỗi cần thay hoặc xóa")
            self.lbl_footer_metrics.setText(f"Hợp lệ: {len(valid)}/{len(self._clips)}")
        elif len(valid) == 1:
            self.lbl_footer_icon.setPixmap(make_svg_icon("alert_triangle", _C_WARN, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Thêm 1 video để ghép")
            self.lbl_footer_metrics.setText(f"1 video  ·  {_fmt_mmss(tot_dur)}  ·  {_fmt_size(tot_sz)}")
        elif fast_blocked:
            self.lbl_footer_icon.setPixmap(make_svg_icon("alert_triangle", _C_WARN, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Không tương thích Ghép nhanh")
            self.lbl_footer_metrics.setText("Hãy chọn Ghép an toàn ở góc trên phải")
        elif not ok_path:
            self.lbl_footer_icon.setPixmap(make_svg_icon("alert_circle", _C_RED, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Kiểm tra lại tên/thư mục xuất")
            self.lbl_footer_metrics.setText(path_msg)
        else:
            self.lbl_footer_icon.setPixmap(make_svg_icon("check", _C_GREEN, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Sẵn sàng ghép")
            self.lbl_footer_metrics.setText(f"{len(valid)} video  ·  {_fmt_mmss(tot_dur)}  ·  {_fmt_size(tot_sz)}")

    # ------------------------------------------------------------------
    # CHẠY GHÉP, TẠM DỪNG / TIẾP TỤC, HỦY & HOÀN TẤT (Mục 12.6)
    # ------------------------------------------------------------------
    def start_merge(self, *, output_path: Path | None = None) -> None:
        if self._is_busy:
            return
        valid = [c for c in self._clips if c.probe_ok]
        if len(valid) < 2:
            QMessageBox.information(self, "Chưa đủ video", "Cần ít nhất 2 video hợp lệ để bắt đầu ghép.")
            return

        cfg = self._current_output_settings()
        if output_path is None:
            ok_p, target, msg, alt = validate_merge_output_path(
                self._output_dir,
                self.edt_output_name.text(),
                cfg.container,
                [c.path for c in valid],
            )
            if not ok_p or target is None:
                QMessageBox.warning(self, "Đường dẫn xuất không hợp lệ", msg)
                return
            if alt is not None and target.exists():
                ans = QMessageBox.question(
                    self,
                    "Tệp đã tồn tại",
                    f"Tệp '{target.name}' đã có sẵn.\nBạn muốn lưu sang tên mới '{alt.name}' (Có) hay ghi đè (Không)?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                )
                if ans == QMessageBox.StandardButton.Cancel:
                    return
                if ans == QMessageBox.StandardButton.Yes:
                    target = alt
            output_path = target

        self.media_player.pause()
        self._is_busy = True
        self._is_paused = False
        self._control = TaskControl()

        # Chụp thông số hiển thị tại thời điểm bắt đầu
        mode = str(self.cmb_mode.currentData() or "safe")
        _, enc_lbl = detect_hardware_h264_encoder(self._ffmpeg_path())
        res_lbl = self.cmb_res.currentText()
        fps_lbl = self.cmb_fps.currentText()
        self.lbl_st_file.setText(output_path.name)
        self.lbl_st_img.setText(f"{res_lbl} · {fps_lbl}")
        self.lbl_st_enc.setText("Stream Copy" if mode == "fast" else f"{self.cmb_codec.currentText()} ({enc_lbl})")
        self.lbl_st_aud.setText(self.cmb_audio_br.currentText())
        self.lbl_st_written.setText("0 MB")
        self.lbl_st_est.setText("Đang ước tính")
        self.lbl_cur_clip.setText(f"{valid[0].path.name}  ·  1 / {len(valid)}")

        self.progress_ring.set_state(0.0, running=True, paused=False, indeterminate=False)
        self.right_stack.setCurrentIndex(1)
        self._set_busy_controls(True)

        self._worker = _MergeWorker(
            clips=valid,
            output_path=output_path,
            ffmpeg_path=self._ffmpeg_path(),
            mode=mode,
            output_settings=cfg,
            control=self._control,
            parent=self,
        )
        self._worker.progress_changed.connect(self._on_merge_progress)
        self._worker.finished_result.connect(self._on_merge_finished)
        self._worker.start()

    def _set_busy_controls(self, busy: bool) -> None:
        self.btn_add_vid.setEnabled(not busy)
        self.btn_sort.setEnabled(not busy)
        self.btn_clear_all.setEnabled(not busy)
        self.cmb_mode.setEnabled(not busy)
        self.list_widget.setDragEnabled(not busy)
        self.btn_start.setVisible(not busy)
        self.btn_pause_resume.setVisible(busy)
        self.btn_cancel_merge.setVisible(busy)
        self.footer_prog_line.setVisible(busy)
        if busy:
            self.btn_pause_resume.setText("  Tạm dừng")
            self.btn_pause_resume.setIcon(make_svg_icon("pause", "#FFFFFF", 15))
            self.lbl_footer_icon.setPixmap(make_svg_icon("film_play", _C_RED, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Đang ghép · 0%")
            self.lbl_footer_metrics.setText("Đang khởi tạo FFmpeg...")

    def _on_merge_progress(self, info: MergeProgressInfo) -> None:
        if not self._is_busy:
            return
        pct = max(0.0, min(100.0, info.percent))
        indet = info.total_duration_sec <= 0
        self.progress_ring.set_state(pct, running=True, paused=self._is_paused, indeterminate=indet)
        self.timeline.set_merge_progress_sec(info.out_time_sec)

        if info.phase == "verifying":
            self.lbl_cur_clip.setText("Đang hậu kiểm đầu ra...")
            self.lbl_footer_status.setText("Đang hậu kiểm...")
        else:
            self.lbl_cur_clip.setText(f"{info.current_name}  ·  {info.current_index + 1} / {info.total_clips}")
            self.lbl_footer_status.setText(f"Đang ghép · {int(round(pct))}%")

        if info.encoder_label:
            self.lbl_st_enc.setText(info.encoder_label)
        self.lbl_st_written.setText(_fmt_size(info.bytes_written))
        if info.bytes_written > 100_000 and pct >= 5.0:
            est_total = int(info.bytes_written / (pct / 100.0))
            self.lbl_st_est.setText(f"≈ {_fmt_size(est_total)}")

        spd_txt = f"Tốc độ {info.speed_x:.1f}×".replace(".", ",") if info.speed_x > 0.05 else "Tốc độ —"
        el_txt = f"Đã chạy {_fmt_mmss(info.elapsed_sec)}"
        eta_txt = f"Còn lại {_fmt_mmss(info.eta_seconds)}" if info.eta_seconds >= 1.0 else "Còn lại Đang ước tính"
        self.lbl_footer_metrics.setText(f"{spd_txt}   |   {el_txt}   |   {eta_txt}")

        fw = int(self.footer_prog_line.width() * (pct / 100.0))
        self.footer_prog_fill.setGeometry(0, 0, max(0, fw), 3)

    def _toggle_pause_merge(self) -> None:
        if not self._is_busy or self._control is None:
            return
        if not self._is_paused:
            self._control.pause()
            self._is_paused = True
            self.btn_pause_resume.setText("  Tiếp tục")
            self.btn_pause_resume.setIcon(make_svg_icon("play", "#FFFFFF", 15))
            self.lbl_footer_status.setText("Đã tạm dừng")
            self.progress_ring.set_state(self.progress_ring._percent, running=True, paused=True)
        else:
            self._control.resume()
            self._is_paused = False
            self.btn_pause_resume.setText("  Tạm dừng")
            self.btn_pause_resume.setIcon(make_svg_icon("pause", "#FFFFFF", 15))
            self.progress_ring.set_state(self.progress_ring._percent, running=True, paused=False)

    def _cancel_merge(self) -> None:
        if not self._is_busy or self._control is None:
            return
        self._control.cancel()
        self.lbl_footer_status.setText("Đang hủy an toàn...")

    def _on_merge_finished(self, ok: bool, res: Any, err: str) -> None:
        self._is_busy = False
        self._is_paused = False
        self.progress_ring.set_state(100.0 if ok else 0.0, running=False, paused=False)
        self.timeline.set_merge_progress_sec(-1.0)
        self._set_busy_controls(False)

        if ok and isinstance(res, MergeResult):
            self._last_result = res
            self.lbl_done_summary.setText(
                f"<b>{res.output_path.name}</b><br>"
                f"Thời lượng: <b>{_fmt_mmss(res.total_duration_sec)}</b> · Dung lượng: <b>{_fmt_size(res.output_size_bytes)}</b><br>"
                f"Chế độ: {res.mode_used.upper()} ({res.encoder_used}) · {res.elapsed_sec:.1f}s<br>"
                f"<span style='color:{_C_GREEN};'>✔ {res.verification.summary}</span>"
            )
            self.right_stack.setCurrentIndex(2)
            self.lbl_footer_icon.setPixmap(make_svg_icon("check", _C_GREEN, 16).pixmap(16, 16))
            self.lbl_footer_status.setText("Hoàn tất ghép video")
            self.lbl_footer_metrics.setText(f"{res.output_path.name}  ·  {_fmt_mmss(res.total_duration_sec)}  ·  {_fmt_size(res.output_size_bytes)}")
        elif err.startswith("CANCELLED:"):
            self.right_stack.setCurrentIndex(0)
            self._sync_ui_state()
            self.lbl_footer_status.setText("Đã hủy ghép — danh sách và thiết lập được giữ nguyên")
        else:
            self.right_stack.setCurrentIndex(0)
            self._sync_ui_state()
            QMessageBox.warning(self, "Ghép video gặp lỗi", err or "Không thể hoàn tất ghép video.")

    def _reset_to_ready_panel(self) -> None:
        self.right_stack.setCurrentIndex(0)
        self._sync_ui_state()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self.media_player.pause()
        super().hideEvent(event)
