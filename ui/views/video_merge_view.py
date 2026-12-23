from __future__ import annotations

import logging
import os
import re
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

_logger = logging.getLogger("demo98.video_merge")

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QPalette, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ConfigManager
from core.provider_setup import format_bytes
from core.task_queue import TaskCancelledError, TaskControl
from core.video_merger import (
    MergeClipItem,
    MergeProgressInfo,
    MergeResult,
    extract_clip_thumbnail,
    merge_videos_ffmpeg,
    probe_video_clip,
)
from ui.icons import make_svg_icon
from ui.theme import build_app_palette, get_theme_manager
from ui.widgets.merge_animations import (
    AnimatedDropZoneWidget,
    AnimatedMergeIconWidget,
    AnimatedPushButton,
    MergeFilmstripPreviewWidget,
    ShimmerProgressBar,
)


def _natural_key(name: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", name)]


def _fmt_duration(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class _MergeWorker(QObject):
    """Worker chạy FFmpeg ghép video trên luồng nền, phát tiến trình thật về UI."""

    progress = Signal(object)  # MergeProgressInfo
    finished = Signal(bool, object, str)  # ok, MergeResult | None, err

    def __init__(
        self,
        clips: list[MergeClipItem],
        output_path: Path,
        ffmpeg_path: str,
        mode: str,
        control: TaskControl,
    ) -> None:
        super().__init__()
        self._clips = clips
        self._output_path = output_path
        self._ffmpeg_path = ffmpeg_path
        self._mode = mode
        self._control = control

    def run(self) -> None:
        try:
            res = merge_videos_ffmpeg(
                clips=self._clips,
                output_path=self._output_path,
                ffmpeg_path=self._ffmpeg_path,
                mode=self._mode,
                control=self._control,
                on_progress=lambda info: self.progress.emit(info),
            )
            self.finished.emit(True, res, "")
        except TaskCancelledError:
            self.finished.emit(False, None, "Đã hủy ghép video theo yêu cầu.")
        except Exception as exc:
            tb = traceback.format_exc()
            _logger.error("Lỗi ghép video trong _MergeWorker:\n%s", tb)
            try:
                log_dir = Path("logs")
                log_dir.mkdir(parents=True, exist_ok=True)
                with (log_dir / "video_merge_error.log").open("a", encoding="utf-8") as fh:
                    fh.write(f"\n--- Lỗi ghép video ---\n{tb}\n")
            except OSError:
                pass
            self.finished.emit(False, None, str(exc))


class _MergeClipRowWidget(QFrame):
    """Thẻ hiển thị một tập video trong danh sách ghép, hỗ trợ Fade/Slide In & Fade/Collapse Out."""

    move_up_clicked = Signal(object)
    move_down_clicked = Signal(object)
    remove_clicked = Signal(object)

    def __init__(self, index: int, clip: MergeClipItem, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clip = clip
        self.setObjectName("MergeClipRow")
        self.setFixedHeight(64)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(10)

        self.lbl_idx = QLabel(f"{index + 1:02d}")
        self.lbl_idx.setObjectName("MergeClipIdx")
        self.lbl_idx.setFixedWidth(24)
        self.lbl_idx.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lbl_idx)

        self.lbl_thumb = QLabel()
        self.lbl_thumb.setObjectName("MergeClipThumb")
        self.lbl_thumb.setFixedSize(64, 42)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_thumb()
        lay.addWidget(self.lbl_thumb)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(2)
        self.lbl_name = QLabel(clip.path.name)
        self.lbl_name.setObjectName("MergeClipName")
        self.lbl_meta = QLabel(self._meta_text())
        self.lbl_meta.setObjectName("MergeClipMeta")
        info_col.addWidget(self.lbl_name)
        info_col.addWidget(self.lbl_meta)
        lay.addLayout(info_col, 1)

        self.lbl_status = QLabel("Chờ ghép")
        self.lbl_status.setObjectName("MergeClipBadge")
        lay.addWidget(self.lbl_status)

        self.btn_up = AnimatedPushButton("")
        self.btn_up.setObjectName("MergeRowIconBtn")
        self.btn_up.setFixedSize(28, 28)
        self.btn_up.setToolTip("Di chuyển lên")
        self.btn_up.setIcon(make_svg_icon("chevron_left", "#D4D4D8", 15))
        self.btn_up.clicked.connect(lambda _checked=False: self.move_up_clicked.emit(self))

        self.btn_down = AnimatedPushButton("")
        self.btn_down.setObjectName("MergeRowIconBtn")
        self.btn_down.setFixedSize(28, 28)
        self.btn_down.setToolTip("Di chuyển xuống")
        self.btn_down.setIcon(make_svg_icon("chevron_right", "#D4D4D8", 15))
        self.btn_down.clicked.connect(lambda _checked=False: self.move_down_clicked.emit(self))

        self.btn_del = AnimatedPushButton("")
        self.btn_del.setObjectName("MergeRowDelBtn")
        self.btn_del.setFixedSize(28, 28)
        self.btn_del.setToolTip("Xóa khỏi danh sách")
        self.btn_del.setIcon(make_svg_icon("trash_2", "#FF4D6D", 15))
        self.btn_del.clicked.connect(lambda _checked=False: self.remove_clicked.emit(self))

        lay.addWidget(self.btn_up)
        lay.addWidget(self.btn_down)
        lay.addWidget(self.btn_del)

    def _meta_text(self) -> str:
        c = self.clip
        dim = f"{c.width}x{c.height}" if c.width > 0 else "—"
        dur = _fmt_duration(c.duration_sec) if c.duration_sec > 0 else "—"
        sz = format_bytes(c.size_bytes) if c.size_bytes > 0 else "—"
        return f"{dim} · {dur} · {sz}"

    def _update_thumb(self) -> None:
        if self.clip.thumbnail_path and self.clip.thumbnail_path.exists():
            pm = QPixmap(str(self.clip.thumbnail_path))
            if not pm.isNull():
                self.lbl_thumb.setPixmap(
                    pm.scaled(64, 42, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                )
                return
        self.lbl_thumb.setPixmap(make_svg_icon("film", "#71717A", 20).pixmap(QSize(20, 20)))

    def set_index(self, idx: int) -> None:
        self.lbl_idx.setText(f"{idx + 1:02d}")

    def set_status(self, status: str) -> None:
        self.clip.status = status
        label_map = {
            "pending": ("Chờ ghép", "pending"),
            "processing": ("Đang ghép", "processing"),
            "done": ("Hoàn thành", "done"),
            "error": ("Lỗi", "error"),
        }
        txt, prop = label_map.get(status, ("Chờ ghép", "pending"))
        self.lbl_status.setText(txt)
        self.lbl_status.setProperty("state", prop)
        self.lbl_status.style().unpolish(self.lbl_status)
        self.lbl_status.style().polish(self.lbl_status)


class VideoMergeView(QWidget):
    """Module Ghép video 2D hiện đại, trực quan, đồng bộ theme Đen – Trắng – Đỏ của Demo98 VietSub."""

    continue_editing_requested = Signal(str)  # Path tới video thành phẩm

    def __init__(
        self,
        config: ConfigManager,
        on_continue_editing: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.on_continue_editing = on_continue_editing

        self._clips: list[MergeClipItem] = []
        self._row_widgets: list[_MergeClipRowWidget] = []
        self._worker_thread: QThread | None = None
        self._worker: _MergeWorker | None = None
        self._control: TaskControl | None = None
        self._last_result: MergeResult | None = None
        self._busy: bool = False
        self._animations_enabled: bool = True
        self._active_anims: list[Any] = []

        self.setObjectName("VideoMergeRoot")
        self.setAutoFillBackground(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)

        # ===== 1. HEADER + ICON GHÉP VIDEO ĐỘNG =====
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        self.anim_icon = AnimatedMergeIconWidget(size=54, accent_hex="#FF0033")
        hdr.addWidget(self.anim_icon)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.lbl_title = QLabel("Ghép video")
        self.lbl_title.setObjectName("MergeTitle")
        self.lbl_subtitle = QLabel("Kết nối nhiều đoạn phim thành một video hoàn chỉnh — giữ nguyên âm thanh, phụ đề và chất lượng gốc.")
        self.lbl_subtitle.setObjectName("MergeSubtitle")
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_subtitle)
        hdr.addLayout(title_col, 1)

        lbl_mode = QLabel("Chế độ ghép:")
        lbl_mode.setObjectName("MergeFieldLabel")
        self.cmb_mode = QComboBox()
        self.cmb_mode.setObjectName("MergeCombo")
        self.cmb_mode.setFixedHeight(36)
        self.cmb_mode.setMinimumWidth(260)
        self.cmb_mode.addItem("Ghép An Toàn (Mặc định · Khuyên dùng)", "safe")
        self.cmb_mode.addItem("Ghép Tự Động (Nhanh nếu tương thích)", "auto")
        self.cmb_mode.addItem("Ghép Nhanh (Stream Copy · Cùng thông số)", "fast")
        hdr.addWidget(lbl_mode)
        hdr.addWidget(self.cmb_mode)
        root.addLayout(hdr)

        # ===== 2. KHU VỰC NHẬP VIDEO ĐỘNG =====
        self.drop_zone = AnimatedDropZoneWidget(accent_hex="#FF0033")
        self.drop_zone.clicked.connect(self.open_add_videos_dialog)
        self.drop_zone.files_dropped.connect(self.add_video_paths)
        root.addWidget(self.drop_zone)

        # ===== 3. THÂN CHÍNH 2 CỘT (DANH SÁCH TẬP · MÔ PHỎNG & TIẾN TRÌNH) =====
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("MergeSplitter")
        splitter.setHandleWidth(6)

        # --- Cột trái: Danh sách tập ---
        left_card = QFrame()
        left_card.setObjectName("MergePanelCard")
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(12, 10, 12, 10)
        left_lay.setSpacing(8)

        list_hdr = QHBoxLayout()
        list_hdr.setSpacing(6)
        self.lbl_list_title = QLabel("Danh sách tập video (0)")
        self.lbl_list_title.setObjectName("MergeSectionTitle")
        list_hdr.addWidget(self.lbl_list_title, 1)

        self.btn_add = AnimatedPushButton("  Thêm video")
        self.btn_add.setObjectName("MergeBtnSecondary")
        self.btn_add.setFixedHeight(32)
        self.btn_add.clicked.connect(self.open_add_videos_dialog)

        self.btn_sort = AnimatedPushButton("  1→9")
        self.btn_sort.setObjectName("MergeBtnSecondary")
        self.btn_sort.setFixedHeight(32)
        self.btn_sort.setToolTip("Sắp xếp tên video theo thứ tự số tự nhiên")
        self.btn_sort.clicked.connect(self.sort_clips_naturally)

        self.btn_clear = AnimatedPushButton("  Xóa hết")
        self.btn_clear.setObjectName("MergeBtnDanger")
        self.btn_clear.setFixedHeight(32)
        self.btn_clear.clicked.connect(self.clear_all_clips)

        list_hdr.addWidget(self.btn_add)
        list_hdr.addWidget(self.btn_sort)
        list_hdr.addWidget(self.btn_clear)
        left_lay.addLayout(list_hdr)

        self.list_scroll = QScrollArea()
        self.list_scroll.setObjectName("MergeScroll")
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_container = QWidget()
        self.list_container.setAutoFillBackground(False)
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 2, 2, 2)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch(1)
        self.list_scroll.setWidget(self.list_container)
        left_lay.addWidget(self.list_scroll, 1)

        self.lbl_list_summary = QLabel("Tổng: 0 tập · Thời lượng: 00:00 · Dung lượng: 0 B")
        self.lbl_list_summary.setObjectName("MergeFieldLabel")
        left_lay.addWidget(self.lbl_list_summary)

        # --- Cột phải: Animation Preview + Tiến trình + Hoàn thành ---
        right_card = QFrame()
        right_card.setObjectName("MergePanelCard")
        right_lay = QVBoxLayout(right_card)
        right_lay.setContentsMargins(12, 10, 12, 10)
        right_lay.setSpacing(10)

        self.preview_widget = MergeFilmstripPreviewWidget(accent_hex="#FF0033")
        right_lay.addWidget(self.preview_widget, 1)

        # Khu vực Thanh tiến trình động & Thông số FFmpeg thực tế
        prog_card = QFrame()
        prog_card.setObjectName("MergeSubCard")
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(12, 10, 12, 10)
        prog_lay.setSpacing(6)

        stat_row = QHBoxLayout()
        self.lbl_prog_clip = QLabel("Sẵn sàng ghép video")
        self.lbl_prog_clip.setObjectName("MergeProgMain")
        self.lbl_prog_pct = QLabel("0%")
        self.lbl_prog_pct.setObjectName("MergeProgPct")
        stat_row.addWidget(self.lbl_prog_clip, 1)
        stat_row.addWidget(self.lbl_prog_pct)
        prog_lay.addLayout(stat_row)

        self.progress_bar = ShimmerProgressBar(accent_hex="#FF0033")
        prog_lay.addWidget(self.progress_bar)

        meta_row = QHBoxLayout()
        self.lbl_prog_count = QLabel("Tập: 0 / 0")
        self.lbl_prog_count.setObjectName("MergeFieldLabel")
        self.lbl_prog_speed = QLabel("Tốc độ: —")
        self.lbl_prog_speed.setObjectName("MergeFieldLabel")
        self.lbl_prog_eta = QLabel("Còn lại: —")
        self.lbl_prog_eta.setObjectName("MergeFieldLabel")
        meta_row.addWidget(self.lbl_prog_count)
        meta_row.addStretch(1)
        meta_row.addWidget(self.lbl_prog_speed)
        meta_row.addSpacing(14)
        meta_row.addWidget(self.lbl_prog_eta)
        prog_lay.addLayout(meta_row)
        right_lay.addWidget(prog_card)

        # Hàng nút điều khiển ghép
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        self.btn_start_merge = AnimatedPushButton("  Bắt đầu ghép video")
        self.btn_start_merge.setObjectName("MergeBtnPrimary")
        self.btn_start_merge.setFixedHeight(40)
        self.btn_start_merge.clicked.connect(self._on_start_merge_clicked)

        self.btn_pause = AnimatedPushButton("  Tạm dừng")
        self.btn_pause.setObjectName("MergeBtnSecondary")
        self.btn_pause.setFixedHeight(40)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self.pause_merge)

        self.btn_resume = AnimatedPushButton("  Tiếp tục")
        self.btn_resume.setObjectName("MergeBtnSecondary")
        self.btn_resume.setFixedHeight(40)
        self.btn_resume.setEnabled(False)
        self.btn_resume.clicked.connect(self.resume_merge)

        self.btn_cancel = AnimatedPushButton("  Hủy")
        self.btn_cancel.setObjectName("MergeBtnDanger")
        self.btn_cancel.setFixedHeight(40)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_merge)

        ctrl_row.addWidget(self.btn_start_merge, 2)
        ctrl_row.addWidget(self.btn_pause, 1)
        ctrl_row.addWidget(self.btn_resume, 1)
        ctrl_row.addWidget(self.btn_cancel, 1)
        right_lay.addLayout(ctrl_row)

        # Khung thông báo hoàn thành (ẩn mặc định, hiện mượt mà khi xong)
        self.completion_card = QFrame()
        self.completion_card.setObjectName("MergeDoneCard")
        self.completion_card.setVisible(False)
        done_lay = QHBoxLayout(self.completion_card)
        done_lay.setContentsMargins(12, 10, 12, 10)
        done_lay.setSpacing(10)

        done_info = QVBoxLayout()
        done_info.setSpacing(2)
        self.lbl_done_title = QLabel("Ghép video thành công")
        self.lbl_done_title.setObjectName("MergeDoneTitle")
        self.lbl_done_meta = QLabel("Tổng thời lượng: — · Dung lượng: —")
        self.lbl_done_meta.setObjectName("MergeFieldLabel")
        done_info.addWidget(self.lbl_done_title)
        done_info.addWidget(self.lbl_done_meta)
        done_lay.addLayout(done_info, 1)

        self.btn_play_out = AnimatedPushButton("  Phát video")
        self.btn_play_out.setObjectName("MergeBtnPrimary")
        self.btn_play_out.setFixedHeight(34)
        self.btn_play_out.clicked.connect(self._play_output_video)

        self.btn_open_dir = AnimatedPushButton("  Mở thư mục")
        self.btn_open_dir.setObjectName("MergeBtnSecondary")
        self.btn_open_dir.setFixedHeight(34)
        self.btn_open_dir.clicked.connect(self._open_output_folder)

        self.btn_continue_edit = AnimatedPushButton("  Tiếp tục chỉnh sửa")
        self.btn_continue_edit.setObjectName("MergeBtnSecondary")
        self.btn_continue_edit.setFixedHeight(34)
        self.btn_continue_edit.clicked.connect(self._continue_editing)

        done_lay.addWidget(self.btn_play_out)
        done_lay.addWidget(self.btn_open_dir)
        done_lay.addWidget(self.btn_continue_edit)
        right_lay.addWidget(self.completion_card)

        splitter.addWidget(left_card)
        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        splitter.setSizes([430, 650])
        root.addWidget(splitter, 1)

        tm = get_theme_manager()
        tm.theme_changed.connect(self._apply_module_theme)
        self._apply_module_theme(tm.tokens())
        self.apply_appearance_settings()

    # ------------------------------------------------------------------
    # Theme & Settings (Bật/Tắt hiệu ứng)
    # ------------------------------------------------------------------
    def apply_appearance_settings(self) -> None:
        ap = get_theme_manager().appearance()
        enabled = bool(ap.bg_motion_enabled and (not ap.reduced_motion))
        self.set_animations_enabled(enabled)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self.anim_icon.set_animations_enabled(enabled)
        self.drop_zone.set_animations_enabled(enabled)
        self.preview_widget.set_animations_enabled(enabled)
        self.progress_bar.set_animations_enabled(enabled)
        for btn in (
            self.btn_add,
            self.btn_sort,
            self.btn_clear,
            self.btn_start_merge,
            self.btn_pause,
            self.btn_resume,
            self.btn_cancel,
            self.btn_play_out,
            self.btn_open_dir,
            self.btn_continue_edit,
        ):
            btn.set_animations_enabled(enabled)

    def _apply_module_theme(self, tokens) -> None:
        is_dark = bool(getattr(tokens, "is_dark", True))
        accent = getattr(tokens, "accent", "#FF0033") if is_dark else "#FF0033"
        accent_hover = getattr(tokens, "accent_hover", "#FF2851") if is_dark else "#FF2851"
        accent_pressed = getattr(tokens, "accent_active", getattr(tokens, "btn_grad_end", "#CC0029")) if is_dark else "#CC0029"

        bg_panel = "#151518" if is_dark else getattr(tokens, "surface", "#FFFFFF")
        bg_card = "#1B1B20" if is_dark else getattr(tokens, "surface_alt", "#F4F4F5")
        bg_btn = "#202026" if is_dark else getattr(tokens, "surface_alt", "#F4F4F5")
        bg_hover = "#292930" if is_dark else getattr(tokens, "hover_bg", "#E4E4E7")
        border = "#303036" if is_dark else getattr(tokens, "border", "#D4D4D8")
        text_main = "#FFFFFF" if is_dark else getattr(tokens, "text_primary", "#18181B")
        text_sec = "#A1A1AA" if is_dark else getattr(tokens, "text_secondary", "#52525B")
        selected_bg = "#450019" if accent.upper() in ("#FF0033", "#FF1744") else getattr(tokens, "selection_bg", "#450019")

        pal = build_app_palette(tokens)
        self.setPalette(pal)
        cmb_view = self.cmb_mode.view()
        if cmb_view is not None:
            c_pal = QPalette(pal)
            c_pal.setColor(QPalette.ColorRole.Base, QColor(bg_card))
            c_pal.setColor(QPalette.ColorRole.Text, QColor(text_main))
            c_pal.setColor(QPalette.ColorRole.Highlight, QColor(selected_bg))
            self.cmb_mode.setPalette(c_pal)
            cmb_view.setPalette(c_pal)

        self.anim_icon.set_accent(accent)
        self.drop_zone.set_accent(accent)
        self.preview_widget.set_accent(accent)
        self.progress_bar.set_accent(accent)

        ico_sec = "#E4E4E7" if is_dark else "#27272A"
        self.btn_add.setIcon(make_svg_icon("plus", ico_sec, 16))
        self.btn_sort.setIcon(make_svg_icon("list_ordered", ico_sec, 16))
        self.btn_clear.setIcon(make_svg_icon("trash_2", "#FF4D6D", 16))
        self.btn_start_merge.setIcon(make_svg_icon("film_merge", "#FFFFFF", 18))
        self.btn_pause.setIcon(make_svg_icon("pause", ico_sec, 16))
        self.btn_resume.setIcon(make_svg_icon("play", ico_sec, 16))
        self.btn_cancel.setIcon(make_svg_icon("x_circle", "#FF4D6D", 16))
        self.btn_play_out.setIcon(make_svg_icon("play", "#FFFFFF", 16))
        self.btn_open_dir.setIcon(make_svg_icon("folder_open", ico_sec, 16))
        self.btn_continue_edit.setIcon(make_svg_icon("clapperboard", ico_sec, 16))

        self.setStyleSheet(
            f"""
            QWidget#VideoMergeRoot {{
                background: transparent;
                color: {text_main};
            }}
            QLabel#MergeTitle {{
                font-size: 20px;
                font-weight: 700;
                color: {text_main};
                background: transparent;
            }}
            QLabel#MergeSubtitle, QLabel#MergeFieldLabel, QLabel#MergeClipMeta {{
                font-size: 12px;
                color: {text_sec};
                background: transparent;
            }}
            QLabel#MergeSectionTitle, QLabel#MergeProgMain, QLabel#MergeDoneTitle {{
                font-size: 13px;
                font-weight: 700;
                color: {text_main};
                background: transparent;
            }}
            QLabel#MergeProgPct {{
                font-size: 13px;
                font-weight: 700;
                color: {accent};
                background: transparent;
            }}
            QFrame#MergePanelCard {{
                background-color: {bg_panel};
                border: 1px solid {border};
                border-radius: 12px;
            }}
            QFrame#MergeSubCard {{
                background-color: {bg_card};
                border: 1px solid {border};
                border-radius: 10px;
            }}
            QFrame#MergeDoneCard {{
                background-color: #191216;
                border: 1px solid {accent};
                border-radius: 10px;
            }}
            QFrame#MergeClipRow {{
                background-color: {bg_card};
                border: 1px solid {border};
                border-radius: 9px;
            }}
            QFrame#MergeClipRow:hover {{
                border-color: {accent};
                background-color: #212128;
            }}
            QLabel#MergeClipIdx {{
                font-size: 12px;
                font-weight: 700;
                color: {accent};
                background: transparent;
            }}
            QLabel#MergeClipThumb {{
                background-color: #111115;
                border: 1px solid {border};
                border-radius: 6px;
            }}
            QLabel#MergeClipName {{
                font-size: 12px;
                font-weight: 600;
                color: {text_main};
                background: transparent;
            }}
            QLabel#MergeClipBadge {{
                font-size: 11px;
                font-weight: 600;
                padding: 3px 8px;
                border-radius: 6px;
                background-color: #26262E;
                color: {text_sec};
            }}
            QLabel#MergeClipBadge[state="processing"] {{
                background-color: {selected_bg};
                color: #FFFFFF;
                border: 1px solid {accent};
            }}
            QLabel#MergeClipBadge[state="done"] {{
                background-color: #12291B;
                color: #4ADE80;
                border: 1px solid #22C55E;
            }}
            QPushButton#MergeBtnPrimary {{
                background-color: {accent};
                color: #FFFFFF;
                border: 1px solid {accent};
                border-radius: 8px;
                padding: 0 14px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton#MergeBtnPrimary:hover {{
                background-color: {accent_hover};
                border-color: {accent_hover};
            }}
            QPushButton#MergeBtnPrimary:pressed {{
                background-color: {accent_pressed};
            }}
            QPushButton#MergeBtnPrimary:disabled {{
                background-color: #2A161B;
                color: #666670;
                border-color: #3A2228;
            }}
            QPushButton#MergeBtnSecondary {{
                background-color: {bg_btn};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#MergeBtnSecondary:hover {{
                background-color: {bg_hover};
                border-color: #484854;
            }}
            QPushButton#MergeBtnSecondary:disabled {{
                background-color: #16161A;
                color: #666670;
                border-color: #25252B;
            }}
            QPushButton#MergeBtnDanger {{
                background-color: transparent;
                color: #FF4D6D;
                border: 1px solid {accent};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#MergeBtnDanger:hover {{
                background-color: {accent};
                color: #FFFFFF;
            }}
            QPushButton#MergeBtnDanger:disabled {{
                color: #666670;
                border-color: #3A2228;
            }}
            QPushButton#MergeRowIconBtn, QPushButton#MergeRowDelBtn {{
                background-color: #26262E;
                border: 1px solid {border};
                border-radius: 6px;
            }}
            QPushButton#MergeRowIconBtn:hover {{
                background-color: {bg_hover};
                border-color: {accent};
            }}
            QPushButton#MergeRowDelBtn:hover {{
                background-color: {accent};
                border-color: {accent};
            }}
            QComboBox#MergeCombo {{
                background-color: {bg_card};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 8px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QComboBox#MergeCombo:hover, QComboBox#MergeCombo:focus {{
                border-color: {accent};
            }}
            QComboBox#MergeCombo QAbstractItemView {{
                background-color: {bg_card};
                color: {text_main};
                border: 1px solid {border};
                selection-background-color: {selected_bg};
                selection-color: #FFFFFF;
            }}
            QScrollArea#MergeScroll {{
                background: transparent;
                border: none;
            }}
            """
        )

    def hideEvent(self, event) -> None:
        # Tự động dừng toàn bộ animation khi chuyển sang module khác
        self.anim_icon.hideEvent(event)
        self.drop_zone.hideEvent(event)
        self.preview_widget.hideEvent(event)
        self.progress_bar.hideEvent(event)
        super().hideEvent(event)

    # ------------------------------------------------------------------
    # Quản lý danh sách tập & Hiệu ứng tương tác
    # ------------------------------------------------------------------
    def _ffmpeg_path(self) -> str:
        return str(self.config.get("ffmpeg_path", "ffmpeg") or "ffmpeg")

    def open_add_videos_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn các tập video cần ghép",
            "",
            "Video (*.mp4 *.mkv *.mov *.avi *.webm *.ts *.m4v);;Tất cả (*.*)",
        )
        if files:
            self.drop_zone.trigger_drop_feedback()
            self.add_video_paths([Path(f) for f in files])

    def add_video_paths(self, paths: list[Path]) -> None:
        if self._busy:
            return
        thumb_dir = self.config.resolve_path("export_dir") / ".merge_thumbs"
        ffmpeg = self._ffmpeg_path()
        added_rows: list[_MergeClipRowWidget] = []

        for p in paths:
            if not p.exists() or not p.is_file():
                continue
            item = probe_video_clip(p, ffmpeg_path=ffmpeg)
            item.thumbnail_path = extract_clip_thumbnail(p, thumb_dir, ffmpeg_path=ffmpeg)
            self._clips.append(item)
            row = _MergeClipRowWidget(len(self._clips) - 1, item)
            row.move_up_clicked.connect(self._move_row_up)
            row.move_down_clicked.connect(self._move_row_down)
            row.remove_clicked.connect(self._remove_row_animated)
            self._row_widgets.append(row)
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
            added_rows.append(row)

        if added_rows:
            self.completion_card.setVisible(False)
            self._sync_summary_and_preview()
            if self._animations_enabled:
                for idx, row in enumerate(added_rows):
                    self._animate_row_enter(row, delay_ms=idx * 45)

    def _animate_row_enter(self, row: QWidget, delay_ms: int = 0) -> None:
        """Fade In + Slide Up nhẹ nhàng cho từng video mới thêm."""
        eff = QGraphicsOpacityEffect(row)
        eff.setOpacity(0.0)
        row.setGraphicsEffect(eff)

        def _start() -> None:
            grp = QParallelAnimationGroup(self)
            a_op = QPropertyAnimation(eff, b"opacity", grp)
            a_op.setDuration(220)
            a_op.setStartValue(0.0)
            a_op.setEndValue(1.0)
            a_op.setEasingCurve(QEasingCurve.Type.OutCubic)
            grp.addAnimation(a_op)

            end_pos = row.pos()
            start_pos = QPoint(end_pos.x(), end_pos.y() + 14)
            a_pos = QPropertyAnimation(row, b"pos", grp)
            a_pos.setDuration(220)
            a_pos.setStartValue(start_pos)
            a_pos.setEndValue(end_pos)
            a_pos.setEasingCurve(QEasingCurve.Type.OutCubic)
            grp.addAnimation(a_pos)

            def _cleanup() -> None:
                row.setGraphicsEffect(None)
                if grp in self._active_anims:
                    self._active_anims.remove(grp)

            grp.finished.connect(_cleanup)
            self._active_anims.append(grp)
            grp.start()

        if delay_ms > 0:
            QTimer.singleShot(delay_ms, _start)
        else:
            _start()

    def _remove_row_animated(self, row: _MergeClipRowWidget) -> None:
        """Fade Out + Collapse khi xóa video."""
        if self._busy or row not in self._row_widgets:
            return
        idx = self._row_widgets.index(row)
        self._row_widgets.pop(idx)
        self._clips.pop(idx)
        self._reindex_rows()
        self._sync_summary_and_preview()

        if not self._animations_enabled:
            self.list_layout.removeWidget(row)
            row.deleteLater()
            return

        eff = QGraphicsOpacityEffect(row)
        eff.setOpacity(1.0)
        row.setGraphicsEffect(eff)
        grp = QParallelAnimationGroup(self)

        a_op = QPropertyAnimation(eff, b"opacity", grp)
        a_op.setDuration(180)
        a_op.setStartValue(1.0)
        a_op.setEndValue(0.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutCubic)
        grp.addAnimation(a_op)

        a_h = QPropertyAnimation(row, b"maximumHeight", grp)
        a_h.setDuration(190)
        a_h.setStartValue(row.height())
        a_h.setEndValue(0)
        a_h.setEasingCurve(QEasingCurve.Type.OutCubic)
        grp.addAnimation(a_h)

        def _done() -> None:
            self.list_layout.removeWidget(row)
            row.deleteLater()
            if grp in self._active_anims:
                self._active_anims.remove(grp)

        grp.finished.connect(_done)
        self._active_anims.append(grp)
        grp.start()

    def _move_row_up(self, row: _MergeClipRowWidget) -> None:
        if self._busy or row not in self._row_widgets:
            return
        idx = self._row_widgets.index(row)
        if idx <= 0:
            return
        self._swap_rows(idx, idx - 1)

    def _move_row_down(self, row: _MergeClipRowWidget) -> None:
        if self._busy or row not in self._row_widgets:
            return
        idx = self._row_widgets.index(row)
        if idx >= len(self._row_widgets) - 1:
            return
        self._swap_rows(idx, idx + 1)

    def _swap_rows(self, i: int, j: int) -> None:
        self._clips[i], self._clips[j] = self._clips[j], self._clips[i]
        self._row_widgets[i], self._row_widgets[j] = self._row_widgets[j], self._row_widgets[i]
        self._rebuild_list_order(highlight_row=self._row_widgets[j])

    def sort_clips_naturally(self) -> None:
        if self._busy or len(self._clips) < 2:
            return
        paired = list(zip(self._clips, self._row_widgets))
        paired.sort(key=lambda pair: _natural_key(pair[0].path.name))
        self._clips = [p[0] for p in paired]
        self._row_widgets = [p[1] for p in paired]
        self._rebuild_list_order()

    def _rebuild_list_order(self, highlight_row: QWidget | None = None) -> None:
        for row in self._row_widgets:
            self.list_layout.removeWidget(row)
        for idx, row in enumerate(self._row_widgets):
            row.set_index(idx)
            self.list_layout.insertWidget(idx, row)
        self._sync_summary_and_preview()
        if highlight_row is not None and self._animations_enabled:
            self._animate_row_enter(highlight_row, delay_ms=0)

    def clear_all_clips(self) -> None:
        if self._busy or not self._clips:
            return
        for row in list(self._row_widgets):
            self.list_layout.removeWidget(row)
            row.deleteLater()
        self._row_widgets.clear()
        self._clips.clear()
        self.completion_card.setVisible(False)
        self.progress_bar.set_value(0)
        self.lbl_prog_pct.setText("0%")
        self.lbl_prog_clip.setText("Sẵn sàng ghép video")
        self.lbl_prog_count.setText("Tập: 0 / 0")
        self.lbl_prog_speed.setText("Tốc độ: —")
        self.lbl_prog_eta.setText("Còn lại: —")
        self._sync_summary_and_preview()

    def _reindex_rows(self) -> None:
        for idx, row in enumerate(self._row_widgets):
            row.set_index(idx)

    def _sync_summary_and_preview(self) -> None:
        n = len(self._clips)
        tot_dur = sum(c.duration_sec for c in self._clips)
        tot_sz = sum(c.size_bytes for c in self._clips)
        self.lbl_list_title.setText(f"Danh sách tập video ({n})")
        self.lbl_list_summary.setText(
            f"Tổng: {n} tập · Thời lượng: {_fmt_duration(tot_dur)} · Dung lượng: {format_bytes(tot_sz)}"
        )
        self.lbl_prog_count.setText(f"Tập: 0 / {n}")
        self.preview_widget.set_clips([
            {
                "name": c.path.name,
                "duration": c.duration_sec,
                "thumb_path": str(c.thumbnail_path) if c.thumbnail_path else "",
                "status": c.status,
            }
            for c in self._clips
        ])

    # ------------------------------------------------------------------
    # Ghép video thực tế với FFmpeg & Tiến trình trực tiếp
    # ------------------------------------------------------------------
    def _set_busy(self, busy: bool, paused: bool = False) -> None:
        self._busy = busy
        self.btn_start_merge.setEnabled(not busy)
        self.btn_add.setEnabled(not busy)
        self.btn_sort.setEnabled(not busy)
        self.btn_clear.setEnabled(not busy)
        self.cmb_mode.setEnabled(not busy)
        self.btn_pause.setEnabled(busy and (not paused))
        self.btn_resume.setEnabled(busy and paused)
        self.btn_cancel.setEnabled(busy)

        # Giảm tải animation phụ khi FFmpeg đang xử lý nặng
        self.anim_icon.set_heavy_mode(busy)
        self.drop_zone.set_heavy_mode(busy)
        self.preview_widget.set_heavy_mode(busy)
        self.progress_bar.set_running(busy, paused=paused)

    def _on_start_merge_clicked(self, _checked: bool = False) -> None:
        self.start_merge(output_path=None)

    def start_merge(self, *, output_path: Path | None = None) -> None:
        if self._busy:
            return
        if len(self._clips) < 2:
            QMessageBox.information(self, "Cần thêm video", "Vui lòng chọn ít nhất 2 tập video để ghép.")
            return

        if output_path is None:
            default_dir = self.config.resolve_path("export_dir")
            default_dir.mkdir(parents=True, exist_ok=True)
            default_name = default_dir / f"{self._clips[0].path.stem}_merged.mp4"
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "Lưu video sau khi ghép",
                str(default_name),
                "MP4 Video (*.mp4);;MKV Video (*.mkv)",
            )
            if not chosen:
                return
            output_path = Path(chosen)
        elif not isinstance(output_path, Path):
            output_path = Path(output_path)

        for row in self._row_widgets:
            row.set_status("pending")
        self.completion_card.setVisible(False)
        self.progress_bar.set_value(0.0)
        self.lbl_prog_pct.setText("0%")
        self.lbl_prog_clip.setText(f"Đang khởi tạo ghép {len(self._clips)} tập...")
        self.preview_widget.set_merge_state("merging", 0.0, 0)

        self._control = TaskControl()
        self._set_busy(True, paused=False)

        mode = str(self.cmb_mode.currentData() or "safe")
        th = QThread(self)
        worker = _MergeWorker(
            clips=list(self._clips),
            output_path=output_path,
            ffmpeg_path=self._ffmpeg_path(),
            mode=mode,
            control=self._control,
        )
        worker.moveToThread(th)
        th.started.connect(worker.run)
        worker.progress.connect(self._on_merge_progress)
        worker.finished.connect(self._on_merge_finished)
        self._worker_thread = th
        self._worker = worker
        th.start()

    def _on_merge_progress(self, info: MergeProgressInfo) -> None:
        self.progress_bar.set_value(info.percent)
        self.lbl_prog_pct.setText(f"{info.percent:.1f}%")
        mode_prefix = f"[{info.active_mode_label}] " if info.active_mode_label else ""
        if info.phase == "verifying":
            self.lbl_prog_clip.setText(f"{mode_prefix}Đang kiểm tra thời lượng, âm thanh & giải mã...")
        else:
            self.lbl_prog_clip.setText(f"{mode_prefix}Đang xử lý: {info.current_name}")
        self.lbl_prog_count.setText(f"Tập: {info.current_index + 1} / {info.total_clips}")
        self.lbl_prog_speed.setText(f"Tốc độ: {info.speed_x:.2f}x" if info.speed_x > 0 else "Tốc độ: —")
        self.lbl_prog_eta.setText(f"Còn lại: {_fmt_duration(info.eta_seconds)}" if info.eta_seconds > 0 else "Còn lại: —")

        for i, row in enumerate(self._row_widgets):
            if i < info.current_index:
                row.set_status("done")
            elif i == info.current_index:
                row.set_status("processing")

        self.preview_widget.set_merge_state("merging", info.percent, info.current_index)

    def _on_merge_finished(self, ok: bool, res: Any, err: str) -> None:
        if self._worker_thread is not None:
            self._worker_thread.quit()
            if self._worker is not None:
                self._worker.deleteLater()
            self._worker_thread.deleteLater()
            self._worker_thread = None
            self._worker = None
        self._control = None
        self._set_busy(False, paused=False)

        if ok and isinstance(res, MergeResult):
            self._last_result = res
            for row in self._row_widgets:
                row.set_status("done")
            self.progress_bar.set_value(100.0)
            self.lbl_prog_pct.setText("100%")
            self.lbl_prog_clip.setText(f"Ghép video thành công: {res.output_path.name}")
            self.lbl_prog_count.setText(f"Tập: {res.clip_count} / {res.clip_count}")
            self.lbl_prog_eta.setText("Còn lại: 00:00")
            self.preview_widget.set_merge_state("completed", 100.0, res.clip_count - 1)

            mode_txt = "Ghép An Toàn" if res.mode_used == "safe" else "Ghép Nhanh (Stream Copy)"
            self.lbl_done_meta.setText(
                f"Tổng thời lượng: {_fmt_duration(res.total_duration_sec)} · "
                f"Dung lượng: {format_bytes(res.output_size_bytes)} · "
                f"{mode_txt} ({res.encoder_used}) · Đạt hậu kiểm"
            )
            self._show_completion_card_smooth()
        else:
            self.preview_widget.set_merge_state("ready" if len(self._clips) >= 2 else "idle", 0.0, -1)
            self.lbl_prog_clip.setText(err or "Ghép video đã dừng.")
            if err and "hủy" not in err.lower():
                QMessageBox.warning(self, "Lỗi ghép video", err)

    def _show_completion_card_smooth(self) -> None:
        self.completion_card.setVisible(True)
        if not self._animations_enabled:
            return
        eff = QGraphicsOpacityEffect(self.completion_card)
        eff.setOpacity(0.0)
        self.completion_card.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", self)
        anim.setDuration(260)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _done() -> None:
            self.completion_card.setGraphicsEffect(None)
            if anim in self._active_anims:
                self._active_anims.remove(anim)

        anim.finished.connect(_done)
        self._active_anims.append(anim)
        anim.start()

    def pause_merge(self) -> None:
        if self._control is not None and self._busy:
            self._control.request_pause()
            self._set_busy(True, paused=True)
            self.lbl_prog_clip.setText("Đã tạm dừng ghép video...")
            self.preview_widget.set_merge_state("paused", self.progress_bar.value(), -1)

    def resume_merge(self) -> None:
        if self._control is not None and self._busy:
            self._control.resume()
            self._set_busy(True, paused=False)
            self.lbl_prog_clip.setText("Đang tiếp tục ghép video...")
            self.preview_widget.set_merge_state("merging", self.progress_bar.value(), -1)

    def cancel_merge(self) -> None:
        if self._control is not None and self._busy:
            self._control.request_cancel()
            self.lbl_prog_clip.setText("Đang hủy ghép video...")

    # ------------------------------------------------------------------
    # Hành động sau khi hoàn thành
    # ------------------------------------------------------------------
    def _play_output_video(self) -> None:
        if self._last_result and self._last_result.output_path.exists():
            if hasattr(os, "startfile"):
                os.startfile(str(self._last_result.output_path))  # type: ignore[attr-defined]

    def _open_output_folder(self) -> None:
        if self._last_result and self._last_result.output_path.parent.exists():
            if hasattr(os, "startfile"):
                os.startfile(str(self._last_result.output_path.parent))  # type: ignore[attr-defined]

    def _continue_editing(self) -> None:
        if self._last_result and self._last_result.output_path.exists():
            self.continue_editing_requested.emit(str(self._last_result.output_path))
            if self.on_continue_editing is not None:
                self.on_continue_editing(self._last_result.output_path)
