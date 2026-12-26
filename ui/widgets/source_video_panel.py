from __future__ import annotations

import json
import math
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPaintEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.subprocess_utils import no_window_kwargs
from ui.icons import make_svg_icon

_C_BG = "#101117"
_C_CARD = "#15161E"
_C_BORDER = "#252734"
_C_RED = "#FF1744"
_C_TEXT = "#F5F6FA"
_C_MUTED = "#A9ACB8"
_C_DIM = "#707488"


def _fmt_hms(ms: int) -> str:
    total_s = max(0, int(ms // 1000))
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _fmt_size_bytes(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "Chưa xác định"
    mb = size_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    if mb >= 10:
        return f"{mb:.0f} MB"
    return f"{mb:.1f} MB"


def _parse_ratio_float(val: str) -> float:
    if not val:
        return 0.0
    if "/" in val:
        a, b = val.split("/", 1)
        try:
            den = float(b)
            return float(a) / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    if ":" in val:
        a, b = val.split(":", 1)
        try:
            den = float(b)
            return float(a) / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def _simplify_aspect(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return "Chưa xác định"
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    # Chuẩn hóa tỷ lệ phổ biến gần đúng (vd: 16:9, 9:16, 4:3, 1:1, 4:5)
    r = w / h
    for label, target in (("16:9", 16 / 9), ("9:16", 9 / 16), ("4:3", 4 / 3), ("3:4", 3 / 4), ("1:1", 1.0), ("4:5", 0.8), ("21:9", 21 / 9)):
        if abs(r - target) < 0.025:
            return label
    if rw <= 32 and rh <= 32:
        return f"{rw}:{rh}"
    return f"{r:.2f}:1"


@dataclass
class SourceVideoMetadata:
    """Thông số kỹ thuật thực tế của video gốc đọc bất đồng bộ từ ffprobe."""

    path: Path
    ok: bool = False
    error: str = ""
    duration_ms: int = 0
    display_width: int = 0
    display_height: int = 0
    aspect_label: str = "Chưa xác định"
    fps_label: str = "Chưa xác định"
    is_vfr: bool = False
    video_codec: str = "Chưa xác định"
    audio_codec: str = "Chưa xác định"
    sample_rate_hz: int = 0
    channels: int = 0
    channel_layout: str = ""
    has_audio: bool = False
    size_bytes: int = 0


def probe_source_video_metadata(path: Path, ffmpeg_path: str = "ffmpeg") -> SourceVideoMetadata:
    """Đọc metadata nguồn bằng ffprobe (tính đúng xoay 90/270°, SAR/DAR và VFR; thiếu ghi 'Chưa xác định')."""
    meta = SourceVideoMetadata(path=path)
    if not path.is_file():
        meta.error = "Không tìm thấy tệp video nguồn."
        return meta
    try:
        meta.size_bytes = path.stat().st_size
    except OSError:
        meta.size_bytes = 0

    ffp = Path(ffmpeg_path)
    if ffp.name.lower() == "ffmpeg.exe":
        cand = ffp.with_name("ffprobe.exe")
        ffprobe = str(cand) if cand.exists() else "ffprobe"
    elif ffp.name.lower() == "ffmpeg":
        cand = ffp.with_name("ffprobe")
        ffprobe = str(cand) if cand.exists() else "ffprobe"
    else:
        ffprobe = "ffprobe"

    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            meta.error = "Không đọc được metadata tệp video."
            return meta
        data: dict[str, Any] = json.loads(proc.stdout)
        fmt = data.get("format") or {}
        streams = data.get("streams") or []

        dur_s = float(fmt.get("duration") or 0.0)
        v_found = False
        for st in streams:
            ctype = st.get("codec_type")
            if ctype == "video" and not v_found:
                v_found = True
                w = int(st.get("width") or 0)
                h = int(st.get("height") or 0)
                rot = 0
                tags = st.get("tags") or {}
                if tags.get("rotate") is not None:
                    try:
                        rot = int(float(tags["rotate"])) % 360
                    except ValueError:
                        rot = 0
                for sd in st.get("side_data_list") or []:
                    if "rotation" in sd:
                        try:
                            rot = int(float(sd["rotation"])) % 360
                        except ValueError:
                            pass

                # Tính SAR (tỷ lệ điểm ảnh) + xoay hiển thị
                sar = _parse_ratio_float(str(st.get("sample_aspect_ratio") or "1:1"))
                if sar <= 0 or abs(sar - 1.0) < 0.01:
                    eff_w, eff_h = w, h
                else:
                    eff_w, eff_h = int(round(w * sar)), h
                if rot in (90, 270):
                    eff_w, eff_h = eff_h, eff_w

                meta.display_width = eff_w
                meta.display_height = eff_h
                meta.aspect_label = _simplify_aspect(eff_w, eff_h)

                vcodec = str(st.get("codec_name") or "").strip().upper()
                meta.video_codec = vcodec if vcodec else "Chưa xác định"

                avg_f = _parse_ratio_float(str(st.get("avg_frame_rate") or ""))
                r_f = _parse_ratio_float(str(st.get("r_frame_rate") or ""))
                fps = avg_f if avg_f > 0 else r_f
                if avg_f > 0 and r_f > 0 and (abs(avg_f - r_f) / max(avg_f, r_f)) > 0.025:
                    meta.is_vfr = True
                if fps > 0:
                    fps_txt = f"{fps:.0f} FPS" if abs(fps - round(fps)) < 0.08 else f"{fps:.2f} FPS"
                    meta.fps_label = f"{fps_txt} (VFR)" if meta.is_vfr else fps_txt

                if st.get("duration"):
                    try:
                        sdur = float(st["duration"])
                        if sdur > 0:
                            dur_s = sdur
                    except ValueError:
                        pass

            elif ctype == "audio" and not meta.has_audio:
                meta.has_audio = True
                acodec = str(st.get("codec_name") or "").strip().upper()
                meta.audio_codec = acodec if acodec else "Chưa xác định"
                meta.sample_rate_hz = int(st.get("sample_rate") or 0)
                meta.channels = int(st.get("channels") or 0)
                meta.channel_layout = str(st.get("channel_layout") or "")

        meta.duration_ms = int(round(max(0.0, dur_s) * 1000.0))
        meta.ok = v_found and meta.display_width > 0 and meta.display_height > 0
        if not meta.ok:
            meta.error = "Tệp không có luồng hình hợp lệ."
    except Exception as exc:
        meta.error = f"Lỗi đọc metadata: {exc}"
    return meta


class _ToggleSwitch(QPushButton):
    """Nút gạt bật/tắt tròn chuẩn DM Tool cho 'Đồng bộ Preview'."""

    def __init__(self, checked: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        bg = QColor(_C_RED) if self.isChecked() else QColor("#2D3040")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(0, 0, w, h, h / 2.0, h / 2.0)
        knob_d = h - 6
        kx = (w - knob_d - 3) if self.isChecked() else 3
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(kx, 3, knob_d, knob_d)


class SafeSinkVideoWidget(QWidget):
    """Khung hiển thị video thuần QVideoSink + QPainter (giữ trọn tỷ lệ, không cắt video dọc).
    Thay thế hoàn toàn QVideoWidget để loại bỏ lỗi deadlock C++ của Qt6 FFmpeg khi widget bị ẩn trong QStackedWidget!
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.video_sink = QVideoSink(self)
        self.video_sink.videoFrameChanged.connect(self._on_frame_changed)
        self._frame_image: QImage = QImage()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def clear_frame(self) -> None:
        self._frame_image = QImage()
        self.update()

    def set_shared_image(self, img: QImage) -> None:
        """Hiển thị khung hình thô chia sẻ trực tiếp từ Preview chính (không cần bộ giải mã thứ 2)."""
        if img is not None and not img.isNull():
            self._frame_image = img
            if self.isVisible():
                self.update()

    def _on_frame_changed(self, frame: QVideoFrame) -> None:
        if not frame.isValid():
            return
        img = frame.toImage()
        if not img.isNull():
            self._frame_image = img
            if self.isVisible():
                self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#06070A"))
        if not self._frame_image.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            iw, ih = self._frame_image.width(), self._frame_image.height()
            ww, wh = max(1, self.width()), max(1, self.height())
            if iw > 0 and ih > 0:
                scale = min(ww / float(iw), wh / float(ih))
                dw, dh = iw * scale, ih * scale
                dx = (ww - dw) * 0.5
                dy = (wh - dh) * 0.5
                p.drawImage(QRectF(dx, dy, dw, dh), self._frame_image)
        p.end()


class SourceVideoComparisonPanel(QFrame):
    """Khung đối chiếu Video gốc bên trái (~18–20% chiều rộng), hiển thị hình gốc thuần túy không áp hiệu ứng/phụ đề mới."""

    collapse_requested = Signal()
    sync_toggled = Signal(bool)
    source_seek_requested = Signal(int)  # ms (phát ra khi người dùng kéo thanh tua nguồn lúc đang bật Đồng bộ)
    source_play_toggled = Signal(bool)  # playing
    source_audio_activated = Signal()  # phát ra khi người dùng mở loa Video gốc -> để tắt loa Preview

    _meta_ready_sig = Signal(int, object)  # (generation, SourceVideoMetadata)

    def __init__(self, ffmpeg_path: str = "ffmpeg", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ffmpeg_path = ffmpeg_path
        self._video_path: Path | None = None
        self._generation: int = 0
        self._duration_ms: int = 0
        self._seeking: bool = False
        self._sync_enabled: bool = True
        self._internal_sync_guard: bool = False

        self.setObjectName("SourceVideoComparisonPanel")
        self.setMinimumWidth(220)
        self.setMaximumWidth(340)
        self.setStyleSheet(
            f"QFrame#SourceVideoComparisonPanel {{ background-color: {_C_BG}; "
            f"border: 1px solid {_C_BORDER}; border-radius: 12px; }}"
        )

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        # Mặc định TÁCH hoàn toàn QAudioOutput khỏi Video gốc (chỉ gắn khi bật loa)
        # để Qt6 FFmpeg không mở thêm luồng WASAPI bị khóa chết khi pause/stop/chuyển tab trên Windows!
        self.audio_output.setMuted(True)
        self.audio_output.setVolume(0.85)
        self.player.setAudioOutput(None)
        self.player.positionChanged.connect(self._on_player_pos)
        self.player.durationChanged.connect(self._on_player_dur)
        self.player.playbackStateChanged.connect(self._on_player_state)

        self._meta_ready_sig.connect(self._apply_metadata, Qt.ConnectionType.QueuedConnection)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        # 1. Header: Video gốc + nút thu gọn «
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        lbl_h = QLabel("Video gốc")
        lbl_h.setStyleSheet(f"color: {_C_TEXT}; font-size: 14px; font-weight: 700; background: transparent; border: none;")
        self.btn_collapse = QPushButton("«")
        self.btn_collapse.setFixedSize(26, 26)
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.setToolTip("Thu gọn khung Video gốc để mở rộng Preview")
        self.btn_collapse.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {_C_MUTED}; border: none; font-size: 16px; font-weight: 700; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: #232534; color: {_C_TEXT}; }}"
        )
        self.btn_collapse.clicked.connect(self.collapse_requested.emit)
        hdr.addWidget(lbl_h, 1)
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # 2. Khung phát nhỏ (hiển thị trọn khung, giữ tỷ lệ, không cắt video dọc)
        self.video_frame = QFrame()
        self.video_frame.setFixedHeight(165)
        self.video_frame.setStyleSheet("QFrame { background-color: #06070A; border: 1px solid #232534; border-radius: 8px; }")
        vl = QVBoxLayout(self.video_frame)
        vl.setContentsMargins(2, 2, 2, 2)
        self.video_widget = SafeSinkVideoWidget(self.video_frame)
        self.player.setVideoSink(self.video_widget.video_sink)
        vl.addWidget(self.video_widget)
        root.addWidget(self.video_frame)

        # 3. Thanh điều khiển: Play/Pause · Timecode · Thanh tua · Loa
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self.btn_play = QPushButton()
        self.btn_play.setFixedSize(26, 26)
        self.btn_play.setIcon(make_svg_icon("play", _C_TEXT, 14))
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setToolTip("Phát / Dừng Video gốc")
        self.btn_play.setStyleSheet(
            "QPushButton { background: #1B1D28; border: 1px solid #2A2D3E; border-radius: 13px; }"
            f"QPushButton:hover {{ border-color: {_C_RED}; }}"
        )
        self.btn_play.clicked.connect(self._on_play_clicked)

        mid_col = QVBoxLayout()
        mid_col.setContentsMargins(0, 0, 0, 0)
        mid_col.setSpacing(2)
        self.lbl_time = QLabel("00:00:00 / 00:00:00")
        self.lbl_time.setStyleSheet(
            f"color: {_C_TEXT}; font-family: Consolas, monospace; font-size: 10.5px; font-weight: 600; background: transparent; border: none;"
        )
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #2A2D3D; border-radius: 2px; }"
            f"QSlider::sub-page:horizontal {{ background: {_C_RED}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: #FFFFFF; border: 2px solid {_C_RED}; width: 10px; height: 10px; margin: -4px 0; border-radius: 6px; }}"
        )
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        mid_col.addWidget(self.lbl_time)
        mid_col.addWidget(self.seek_slider)

        self.btn_mute = QPushButton()
        self.btn_mute.setFixedSize(26, 26)
        self.btn_mute.setIcon(make_svg_icon("volume_x", _C_MUTED, 14))
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mute.setToolTip("Bật / Tắt loa Video gốc (tự tắt loa Preview để chỉ phát 1 đường tiếng)")
        self.btn_mute.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 6px; }"
            "QPushButton:hover { background-color: #232534; }"
        )
        self.btn_mute.clicked.connect(self._toggle_mute)

        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addLayout(mid_col, 1)
        ctrl_row.addWidget(self.btn_mute)
        root.addLayout(ctrl_row)

        # 4. Tên tệp nguồn
        file_pill = QFrame()
        file_pill.setStyleSheet(f"QFrame {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 7px; }}")
        fpl = QHBoxLayout(file_pill)
        fpl.setContentsMargins(8, 5, 8, 5)
        fpl.setSpacing(6)
        ic_f = QLabel()
        ic_f.setPixmap(make_svg_icon("file_video", _C_MUTED, 14).pixmap(14, 14))
        ic_f.setStyleSheet("background: transparent; border: none;")
        self.lbl_filename = QLabel("Chưa chọn video")
        self.lbl_filename.setStyleSheet(f"color: {_C_TEXT}; font-size: 12px; font-weight: 700; background: transparent; border: none;")
        fpl.addWidget(ic_f)
        fpl.addWidget(self.lbl_filename, 1)
        root.addWidget(file_pill)

        # 5. Bảng thông số kỹ thuật thực tế (cuộn gọn nếu cửa sổ thấp)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        meta_wrap = QWidget()
        meta_wrap.setStyleSheet("background: transparent;")
        mg = QGridLayout(meta_wrap)
        mg.setContentsMargins(2, 2, 2, 2)
        mg.setVerticalSpacing(6)
        mg.setHorizontalSpacing(8)

        self._meta_labels: dict[str, QLabel] = {}
        fields = [
            ("duration", "Thời lượng"),
            ("resolution", "Độ phân giải"),
            ("aspect", "Tỷ lệ"),
            ("fps", "Tốc độ khung hình"),
            ("video", "Video"),
            ("audio", "Âm thanh"),
            ("channels", "Số kênh"),
            ("size", "Dung lượng"),
        ]
        for row_i, (key, title) in enumerate(fields):
            lk = QLabel(title)
            lk.setStyleSheet(f"color: {_C_MUTED}; font-size: 11.5px; background: transparent;")
            lv = QLabel("—")
            lv.setAlignment(Qt.AlignmentFlag.AlignRight)
            lv.setStyleSheet(
                f"color: {_C_TEXT}; font-size: 11.5px; font-weight: 600; font-family: Consolas, monospace; background: transparent;"
            )
            mg.addWidget(lk, row_i, 0)
            mg.addWidget(lv, row_i, 1)
            self._meta_labels[key] = lv
        mg.setRowStretch(len(fields), 1)
        scroll.setWidget(meta_wrap)
        root.addWidget(scroll, 1)

        # 6. Công tắc Đồng bộ Preview ở đáy
        sync_box = QFrame()
        sync_box.setStyleSheet(f"QFrame {{ background-color: {_C_CARD}; border: 1px solid {_C_BORDER}; border-radius: 8px; }}")
        sl = QHBoxLayout(sync_box)
        sl.setContentsMargins(10, 7, 10, 7)
        lbl_sync = QLabel("Đồng bộ Preview")
        lbl_sync.setStyleSheet(f"color: {_C_TEXT}; font-size: 12px; font-weight: 700; background: transparent; border: none;")
        self.sw_sync = _ToggleSwitch(checked=True)
        self.sw_sync.toggled.connect(self._on_sync_switch_toggled)
        sl.addWidget(lbl_sync, 1)
        sl.addWidget(self.sw_sync)
        root.addWidget(sync_box)

    # ------------------------------------------------------------------
    # API CÔNG KHAI
    # ------------------------------------------------------------------
    @property
    def is_sync_enabled(self) -> bool:
        return self._sync_enabled

    def set_ffmpeg_path(self, ffmpeg_path: str) -> None:
        self._ffmpeg_path = ffmpeg_path or "ffmpeg"

    def load_video(self, path: Path | None) -> None:
        self._generation += 1
        gen = self._generation
        self._video_path = Path(path) if path is not None else None
        self._duration_ms = 0

        if self._video_path is None or not self._video_path.is_file():
            self.player.stop()
            if hasattr(self.video_widget, "clear_frame"):
                self.video_widget.clear_frame()
            self.lbl_filename.setText("Chưa chọn video")
            self.lbl_filename.setToolTip("")
            self.lbl_time.setText("00:00:00 / 00:00:00")
            for lv in self._meta_labels.values():
                lv.setText("—")
            return

        self.lbl_filename.setText(self._video_path.name)
        self.lbl_filename.setToolTip(str(self._video_path))
        for lv in self._meta_labels.values():
            lv.setText("Đang đọc...")

        # Tối ưu bộ giải mã (§08 & §12): Khi đang bật Đồng bộ Preview (mặc định), KHÔNG mở QMediaPlayer thứ 2
        # giải mã trùng 1080p/4K HEVC; chỉ giải phóng decoder cũ và dùng trực tiếp khung hình thô chia sẻ từ Preview!
        self._secondary_player_loaded = False
        if self._sync_enabled and self.audio_output.isMuted():
            if self.player.source().isValid():
                self.player.stop()
                self.player.setSource(QUrl())
            if hasattr(self.video_widget, "clear_frame"):
                self.video_widget.clear_frame()
        else:
            self.player.setSource(QUrl.fromLocalFile(str(self._video_path.resolve())))
            self.player.pause()
            self._secondary_player_loaded = True

        # Đọc metadata bằng ffprobe bất đồng bộ (có cache theo tệp + bỏ qua kết quả cũ nếu đổi tệp liên tiếp)
        target = self._video_path
        ff = self._ffmpeg_path

        def _worker() -> None:
            meta = probe_source_video_metadata(target, ffmpeg_path=ff)
            try:
                self._meta_ready_sig.emit(gen, meta)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name=f"dm-src-probe-{gen}", daemon=True).start()

    def display_shared_frame(self, img: Any, pos_ms: int = -1, dur_ms: int = -1) -> None:
        """Nhận trực tiếp khung hình gốc (trước hiệu ứng) từ Preview chính khi đang Đồng bộ -> 0 giải mã thừa."""
        if not self._sync_enabled or not self.isVisible():
            return
        if img is not None and hasattr(self.video_widget, "set_shared_image"):
            self.video_widget.set_shared_image(img)
        if pos_ms >= 0 and not self._seeking:
            dur = max(self._duration_ms, dur_ms)
            self.lbl_time.setText(f"{_fmt_hms(pos_ms)} / {_fmt_hms(dur)}")
            if dur > 0:
                self.seek_slider.blockSignals(True)
                self.seek_slider.setValue(int(round((pos_ms / dur) * 1000)))
                self.seek_slider.blockSignals(False)

    def _ensure_secondary_player_loaded(self) -> None:
        if self._video_path is not None and self._video_path.is_file() and not getattr(self, "_secondary_player_loaded", False):
            self.player.setSource(QUrl.fromLocalFile(str(self._video_path.resolve())))
            self.player.pause()
            self._secondary_player_loaded = True

    def _apply_metadata(self, gen: int, meta: SourceVideoMetadata) -> None:
        if gen != self._generation:
            return  # Bỏ qua kết quả đọc cũ khi người dùng đã đổi tệp
        if not meta.ok:
            self._meta_labels["duration"].setText("Chưa xác định")
            self._meta_labels["resolution"].setText("Lỗi tệp")
            self._meta_labels["aspect"].setText("Chưa xác định")
            self._meta_labels["fps"].setText("Chưa xác định")
            self._meta_labels["video"].setText("Chưa xác định")
            self._meta_labels["audio"].setText("Chưa xác định")
            self._meta_labels["channels"].setText("Chưa xác định")
            self._meta_labels["size"].setText(_fmt_size_bytes(meta.size_bytes))
            return

        self._duration_ms = meta.duration_ms
        self._meta_labels["duration"].setText(_fmt_hms(meta.duration_ms) if meta.duration_ms > 0 else "Chưa xác định")
        self._meta_labels["resolution"].setText(
            f"{meta.display_width} × {meta.display_height}" if (meta.display_width > 0 and meta.display_height > 0) else "Chưa xác định"
        )
        self._meta_labels["aspect"].setText(meta.aspect_label)
        self._meta_labels["fps"].setText(meta.fps_label)
        self._meta_labels["video"].setText(meta.video_codec)
        if meta.has_audio:
            sr_txt = f" {meta.sample_rate_hz / 1000:.0f} kHz" if meta.sample_rate_hz > 0 else ""
            self._meta_labels["audio"].setText(f"{meta.audio_codec}{sr_txt}")
            ch_txt = "Mono (1)" if meta.channels == 1 else ("Stereo (2)" if meta.channels == 2 else (f"{meta.channels} kênh" if meta.channels > 0 else "Chưa xác định"))
            self._meta_labels["channels"].setText(ch_txt)
        else:
            self._meta_labels["audio"].setText("Không có âm thanh")
            self._meta_labels["channels"].setText("0")
        self._meta_labels["size"].setText(_fmt_size_bytes(meta.size_bytes))
        self.lbl_time.setText(f"{_fmt_hms(self.player.position())} / {_fmt_hms(self._duration_ms)}")

    def pause(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def safe_stop(self) -> None:
        """Dừng an toàn không gây khóa luồng C++ Qt6 FFmpeg/WASAPI khi đóng cửa sổ."""
        self.audio_output.setMuted(True)
        self.player.setAudioOutput(None)
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def sync_from_preview(self, preview_pos_ms: int, is_playing: bool | None = None, *, force_seek: bool = False) -> None:
        """Đồng bộ vị trí & trạng thái phát từ Preview chính sang khung Video gốc (có tiết lưu tránh khóa decoder)."""
        if not self._sync_enabled or self._video_path is None:
            return
        if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            return
        self._internal_sync_guard = True
        try:
            now = time.monotonic()
            last_seek = getattr(self, "_last_sync_seek_ts", 0.0)
            cur = self.player.position()
            drift_limit = 180 if force_seek else 420
            if force_seek or (abs(cur - preview_pos_ms) > drift_limit and (now - last_seek) >= 0.35):
                self._last_sync_seek_ts = now
                self.player.setPosition(max(0, int(preview_pos_ms)))
            if is_playing is not None:
                want = QMediaPlayer.PlaybackState.PlayingState if is_playing else QMediaPlayer.PlaybackState.PausedState
                if self.player.playbackState() != want:
                    if is_playing:
                        self.player.play()
                    else:
                        self.player.pause()
        finally:
            self._internal_sync_guard = False

    def set_muted_silent(self, muted: bool) -> None:
        self.audio_output.setMuted(muted)
        self.player.setAudioOutput(None if muted else self.audio_output)
        self.btn_mute.setIcon(make_svg_icon("volume_x" if muted else "volume_2", _C_MUTED if muted else _C_RED, 14))

    # ------------------------------------------------------------------
    # SỰ KIỆN NỘI BỘ
    # ------------------------------------------------------------------
    def _on_sync_switch_toggled(self, checked: bool) -> None:
        self._sync_enabled = bool(checked)
        if not self._sync_enabled:
            self._ensure_secondary_player_loaded()
        elif self.audio_output.isMuted() and self.player.source().isValid():
            self.player.stop()
            self.player.setSource(QUrl())
            self._secondary_player_loaded = False
        self.sync_toggled.emit(self._sync_enabled)

    def _on_play_clicked(self) -> None:
        if self._video_path is None:
            return
        if self._sync_enabled:
            want_play = not getattr(self, "_shared_playing", False)
            self._shared_playing = want_play
            self.btn_play.setIcon(make_svg_icon("pause" if want_play else "play", _C_TEXT, 14))
            self.source_play_toggled.emit(want_play)
        else:
            self._ensure_secondary_player_loaded()
            want_play = self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
            if want_play:
                self.player.play()
            else:
                self.player.pause()

    def _toggle_mute(self) -> None:
        new_muted = not self.audio_output.isMuted()
        if not new_muted:
            self._ensure_secondary_player_loaded()
        self.set_muted_silent(new_muted)
        if not new_muted:
            self.source_audio_activated.emit()

    def _on_player_pos(self, pos_ms: int) -> None:
        if not self._seeking:
            dur = max(self._duration_ms, self.player.duration())
            self.lbl_time.setText(f"{_fmt_hms(pos_ms)} / {_fmt_hms(dur)}")
            if dur > 0:
                self.seek_slider.blockSignals(True)
                self.seek_slider.setValue(int(round((pos_ms / dur) * 1000)))
                self.seek_slider.blockSignals(False)

    def _on_player_dur(self, dur_ms: int) -> None:
        if dur_ms > 0 and self._duration_ms <= 0:
            self._duration_ms = dur_ms
            self.lbl_time.setText(f"{_fmt_hms(self.player.position())} / {_fmt_hms(dur_ms)}")

    def _on_player_state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setIcon(make_svg_icon("pause" if playing else "play", _C_TEXT, 14))

    def _on_slider_moved(self, val: int) -> None:
        dur = max(self._duration_ms, self.player.duration())
        if dur <= 0:
            return
        ms = int(round((val / 1000.0) * dur))
        self.lbl_time.setText(f"{_fmt_hms(ms)} / {_fmt_hms(dur)}")
        self.player.setPosition(ms)
        if self._sync_enabled and not self._internal_sync_guard:
            self.source_seek_requested.emit(ms)

    def _on_slider_released(self) -> None:
        self._seeking = False
        self._on_slider_moved(self.seek_slider.value())
