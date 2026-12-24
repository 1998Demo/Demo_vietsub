from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.models import Segment
from core.task_queue import TaskCancelledError, TaskControl
from core.video_cut_service import (
    SHORT_VIDEO_PRESETS,
    CutRange,
    ShortEpisodePlan,
    cut_video_segments_ffmpeg,
    export_episodes_seo_csv,
    format_sec_hms,
    generate_episode_seo,
    invert_cut_ranges,
    parse_hms_to_sec,
    parse_timestamp_ranges,
    plan_cut_by_duration,
    plan_cut_by_parts,
    plan_short_episodes,
    render_short_episodes_ffmpeg,
)
from core.video_merger import probe_video_clip
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme
from ui.widgets.premium_ui_kit import show_toast

_PURPLE_DESIGN = {
    "bg": "#0D0A14",
    "panel": "#171320",
    "elevated": "#1E182B",
    "input": "#110E1B",
    "border": "#30263C",
    "primary": "#9333EA",
    "hover": "#A855F7",
    "accent": "#EC4899",
    "cyan": "#22D3EE",
    "success": "#14B8A6",
    "text": "#F8F7FB",
    "muted": "#AAA3B8",
}

_COMMON_QSS = f"""
QWidget#CutStudioRoot {{ background-color: {_PURPLE_DESIGN['bg']}; color: {_PURPLE_DESIGN['text']}; }}
QWidget#CutStudioRoot QLabel {{ color: {_PURPLE_DESIGN['muted']}; font-size: 12px; background: transparent; }}
QFrame#StudioCard {{ background-color: {_PURPLE_DESIGN['panel']}; border: 1px solid {_PURPLE_DESIGN['border']}; border-radius: 12px; }}
QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {_PURPLE_DESIGN['input']}; color: {_PURPLE_DESIGN['text']};
    border: 1px solid {_PURPLE_DESIGN['border']}; border-radius: 8px; padding: 5px 9px; font-size: 12px;
}}
QComboBox:hover, QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {_PURPLE_DESIGN['primary']}; }}
QPushButton#BtnPrimary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9333EA, stop:1 #EC4899);
    color: #FFFFFF; border: none; border-radius: 9px; padding: 0 18px; font-size: 13px; font-weight: 700; min-height: 38px;
}}
QPushButton#BtnPrimary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #A855F7, stop:1 #F472B6); }}
QPushButton#BtnPrimary:disabled {{ background: #2D243C; color: #7E7690; }}
QPushButton#BtnSec {{
    background-color: {_PURPLE_DESIGN['elevated']}; color: {_PURPLE_DESIGN['text']};
    border: 1px solid {_PURPLE_DESIGN['border']}; border-radius: 8px; padding: 5px 12px; font-size: 12px; font-weight: 600;
}}
QPushButton#BtnSec:hover {{ border-color: {_PURPLE_DESIGN['primary']}; }}
QPushButton#BtnCyan {{
    background-color: {_PURPLE_DESIGN['cyan']}; color: #061418; border: none;
    border-radius: 8px; padding: 5px 12px; font-size: 12px; font-weight: 700;
}}
QSplitter::handle {{ background-color: #241D33; border-radius: 2px; }}
QSplitter::handle:hover {{ background-color: {_PURPLE_DESIGN['primary']}; }}
"""


# ==============================================================================
# 02. CẮT VIDEO — MODULE CHUYÊN DỤNG 5 CHẾ ĐỘ CẮT NHANH & CHÍNH XÁC
# ==============================================================================
class VideoCutView(QWidget):
    """02. Cắt video: Thủ công · Theo thời lượng · Theo số phần · Theo mốc · Loại bỏ đoạn thừa."""

    _prog_sig = Signal(int, int, str)
    _done_sig = Signal(bool, list, str)

    def __init__(self, audio_engine: AudioEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.audio_engine = audio_engine
        self._video_path: Path | None = None
        self._duration_sec: float = 0.0
        self._ranges: list[CutRange] = []
        self._out_dir: Path | None = None
        self._control: TaskControl | None = None

        self._prog_sig.connect(self._on_prog, Qt.ConnectionType.QueuedConnection)
        self._done_sig.connect(self._on_done, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("CutStudioRoot")
        self.setStyleSheet(_COMMON_QSS)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # Header
        hdr = QFrame()
        hdr.setObjectName("StudioCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        lbl_t = QLabel("<b style='font-size:18px; color:#F8F7FB;'>Cắt video chuyên dụng</b> · <span style='color:#AAA3B8;'>5 chế độ cắt · Cắt nhanh Stream Copy hoặc Chính xác từng frame</span>")
        hl.addWidget(lbl_t, 1)

        btn_pick = QPushButton(" Chọn video nguồn")
        btn_pick.setObjectName("BtnCyan")
        btn_pick.setIcon(make_svg_icon("video", "#061418", 15))
        btn_pick.clicked.connect(self._pick_video)
        hl.addWidget(btn_pick)

        btn_out = QPushButton(" Thư mục xuất")
        btn_out.setObjectName("BtnSec")
        btn_out.setIcon(make_svg_icon("folder_open", "#F8F7FB", 14))
        btn_out.clicked.connect(self._pick_out_dir)
        hl.addWidget(btn_out)

        self.btn_start_cut = QPushButton(" Bắt đầu cắt")
        self.btn_start_cut.setObjectName("BtnPrimary")
        self.btn_start_cut.setIcon(make_svg_icon("scissors", "#FFFFFF", 16))
        self.btn_start_cut.clicked.connect(self._start_cut)
        hl.addWidget(self.btn_start_cut)
        root.addWidget(hdr)

        # Body: Trái (Thông tin nguồn + Thiết lập 5 chế độ) | Phải (Danh sách đoạn cắt)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(6)

        left = QFrame()
        left.setObjectName("StudioCard")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(10)

        self.lbl_video_info = QLabel("Chưa chọn video nguồn. Nhấn 'Chọn video nguồn' để bắt đầu.")
        self.lbl_video_info.setStyleSheet("color: #22D3EE; font-size: 12.5px; font-weight: 600;")
        ll.addWidget(self.lbl_video_info)

        ll.addWidget(QLabel("<b style='color:#F8F7FB;'>Chế độ cắt video</b>"))
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems([
            "1. Cắt thủ công (nhập khoảng bắt đầu – kết thúc)",
            "2. Cắt theo thời lượng cố định (15s / 30s / 60s / 3p / 5p / 10p / Tùy chỉnh)",
            "3. Cắt đều theo số phần",
            "4. Cắt theo danh sách mốc thời gian",
            "5. Loại bỏ đoạn không cần thiết (giữ & nối phần còn lại)",
        ])
        self.cmb_mode.currentIndexChanged.connect(lambda idx: self.mode_stack.setCurrentIndex(idx))
        ll.addWidget(self.cmb_mode)

        self.mode_stack = QStackedWidget()
        # Page 0: Thủ công
        p0 = QWidget()
        p0l = QGridLayout(p0)
        self.edt_man_start = QLineEdit("00:00:00")
        self.edt_man_end = QLineEdit("00:00:30")
        btn_add_man = QPushButton("+ Thêm đoạn vào danh sách")
        btn_add_man.setObjectName("BtnSec")
        btn_add_man.clicked.connect(self._add_manual_range)
        p0l.addWidget(QLabel("Bắt đầu:"), 0, 0)
        p0l.addWidget(self.edt_man_start, 0, 1)
        p0l.addWidget(QLabel("Kết thúc:"), 1, 0)
        p0l.addWidget(self.edt_man_end, 1, 1)
        p0l.addWidget(btn_add_man, 2, 0, 1, 2)
        self.mode_stack.addWidget(p0)

        # Page 1: Theo thời lượng
        p1 = QWidget()
        p1l = QVBoxLayout(p1)
        self.spn_chunk_sec = QDoubleSpinBox()
        self.spn_chunk_sec.setRange(2.0, 7200.0)
        self.spn_chunk_sec.setValue(60.0)
        self.spn_chunk_sec.setSuffix(" giây / đoạn")
        quick_durs = QHBoxLayout()
        for lbl, sec in (("15s", 15), ("30s", 30), ("60s", 60), ("3p", 180), ("5p", 300), ("10p", 600)):
            b = QPushButton(lbl)
            b.setObjectName("BtnSec")
            b.clicked.connect(lambda _=False, s=sec: self.spn_chunk_sec.setValue(float(s)))
            quick_durs.addWidget(b)
        btn_gen_dur = QPushButton("Tạo danh sách đoạn theo thời lượng")
        btn_gen_dur.setObjectName("BtnSec")
        btn_gen_dur.clicked.connect(self._apply_duration_mode)
        p1l.addLayout(quick_durs)
        p1l.addWidget(self.spn_chunk_sec)
        p1l.addWidget(btn_gen_dur)
        self.mode_stack.addWidget(p1)

        # Page 2: Theo số phần
        p2 = QWidget()
        p2l = QVBoxLayout(p2)
        self.spn_parts = QSpinBox()
        self.spn_parts.setRange(2, 200)
        self.spn_parts.setValue(4)
        self.spn_parts.setSuffix(" phần đều nhau")
        btn_gen_parts = QPushButton("Chia đều thành N phần")
        btn_gen_parts.setObjectName("BtnSec")
        btn_gen_parts.clicked.connect(self._apply_parts_mode)
        p2l.addWidget(self.spn_parts)
        p2l.addWidget(btn_gen_parts)
        self.mode_stack.addWidget(p2)

        # Page 3: Danh sách mốc
        p3 = QWidget()
        p3l = QVBoxLayout(p3)
        self.txt_timestamps = QPlainTextEdit()
        self.txt_timestamps.setPlaceholderText("00:00:00 - 00:02:30\n00:03:00 - 00:05:20\n00:06:00 - 00:09:30")
        btn_gen_ts = QPushButton("Phân tích danh sách mốc")
        btn_gen_ts.setObjectName("BtnSec")
        btn_gen_ts.clicked.connect(self._apply_timestamps_mode)
        p3l.addWidget(self.txt_timestamps, 1)
        p3l.addWidget(btn_gen_ts)
        self.mode_stack.addWidget(p3)

        # Page 4: Loại bỏ đoạn không cần thiết
        p4 = QWidget()
        p4l = QVBoxLayout(p4)
        self.txt_remove = QPlainTextEdit()
        self.txt_remove.setPlaceholderText("Nhập các đoạn cần XÓA (phần còn lại sẽ tự động giữ & nối liền):\n00:00:10 - 00:00:25")
        btn_gen_rem = QPushButton("Tính các phần giữ lại để nối")
        btn_gen_rem.setObjectName("BtnSec")
        btn_gen_rem.clicked.connect(self._apply_remove_mode)
        p4l.addWidget(self.txt_remove, 1)
        p4l.addWidget(btn_gen_rem)
        self.mode_stack.addWidget(p4)

        ll.addWidget(self.mode_stack)

        # Tùy chọn xuất
        self.chk_fast_copy = QCheckBox("Cắt nhanh không encode lại (Stream Copy — lưu ý giới hạn keyframe)")
        self.chk_fast_copy.setChecked(True)
        self.chk_fast_copy.setStyleSheet("color: #F8F7FB; font-size: 12px;")
        ll.addWidget(self.chk_fast_copy)
        ll.addStretch()
        split.addWidget(left)

        # Phải: Bảng danh sách đoạn cắt
        right = QFrame()
        right.setObjectName("StudioCard")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)
        rh = QHBoxLayout()
        self.lbl_cut_list = QLabel("<b style='color:#F8F7FB;'>Danh sách đoạn sẽ xuất (0)</b>")
        btn_clr = QPushButton("Xóa danh sách")
        btn_clr.setObjectName("BtnSec")
        btn_clr.clicked.connect(self._clear_ranges)
        rh.addWidget(self.lbl_cut_list, 1)
        rh.addWidget(btn_clr)
        rl.addLayout(rh)

        self.tbl_ranges = QTableWidget(0, 4)
        self.tbl_ranges.setHorizontalHeaderLabels(["#", "Bắt đầu", "Kết thúc", "Thời lượng"])
        apply_dark_table_theme(self.tbl_ranges)
        self.tbl_ranges.verticalHeader().setVisible(False)
        self.tbl_ranges.horizontalHeader().setStretchLastSection(True)
        rl.addWidget(self.tbl_ranges, 1)
        split.addWidget(right)
        split.setSizes([520, 560])
        root.addWidget(split, 1)

        # Progress bar
        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setFixedHeight(10)
        self.prog.setTextVisible(False)
        self.lbl_status = QLabel("Sẵn sàng.")
        root.addWidget(self.prog)
        root.addWidget(self.lbl_status)

    def load_video(self, path: Path) -> None:
        ff = str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")
        info = probe_video_clip(path, ffmpeg_path=ff)
        if not info.probe_ok:
            QMessageBox.warning(self, "Video lỗi", info.probe_error or "Không đọc được metadata video.")
            return
        self._video_path = path
        self._duration_sec = info.duration_sec
        self.lbl_video_info.setText(
            f"Video: {path.name} · {format_sec_hms(info.duration_sec)} · {info.width}×{info.height} · {info.fps:.2f} FPS · {info.video_codec}"
        )
        self.edt_man_end.setText(format_sec_hms(min(30.0, info.duration_sec)))

    def _pick_video(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn video để cắt", "", "Video (*.mp4 *.mkv *.mov *.avi *.webm)")
        if p:
            self.load_video(Path(p))

    def _pick_out_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu đoạn video đã cắt")
        if d:
            self._out_dir = Path(d)
            show_toast(self, f"Thư mục xuất: {Path(d).name}", "info")

    def _refresh_table(self) -> None:
        self.tbl_ranges.setRowCount(len(self._ranges))
        for i, r in enumerate(self._ranges):
            self.tbl_ranges.setItem(i, 0, QTableWidgetItem(f"{r.index:03d}"))
            self.tbl_ranges.setItem(i, 1, QTableWidgetItem(format_sec_hms(r.start_sec)))
            self.tbl_ranges.setItem(i, 2, QTableWidgetItem(format_sec_hms(r.end_sec)))
            self.tbl_ranges.setItem(i, 3, QTableWidgetItem(f"{r.duration_sec:.1f}s"))
        self.lbl_cut_list.setText(f"<b style='color:#F8F7FB;'>Danh sách đoạn sẽ xuất ({len(self._ranges)})</b>")

    def _clear_ranges(self) -> None:
        self._ranges.clear()
        self._refresh_table()

    def _add_manual_range(self) -> None:
        try:
            st = parse_hms_to_sec(self.edt_man_start.text())
            en = parse_hms_to_sec(self.edt_man_end.text())
            if self._duration_sec > 0:
                en = min(self._duration_sec, en)
            if en <= st:
                raise ValueError("Kết thúc phải lớn hơn bắt đầu.")
            self._ranges.append(CutRange(len(self._ranges) + 1, st, en, f"Đoạn {len(self._ranges) + 1:03d}"))
            self._refresh_table()
        except Exception as exc:
            QMessageBox.warning(self, "Mốc không hợp lệ", str(exc))

    def _apply_duration_mode(self) -> None:
        if self._duration_sec <= 0:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước.")
            return
        self._ranges = plan_cut_by_duration(self._duration_sec, self.spn_chunk_sec.value())
        self._refresh_table()

    def _apply_parts_mode(self) -> None:
        if self._duration_sec <= 0:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước.")
            return
        self._ranges = plan_cut_by_parts(self._duration_sec, self.spn_parts.value())
        self._refresh_table()

    def _apply_timestamps_mode(self) -> None:
        try:
            self._ranges = parse_timestamp_ranges(self.txt_timestamps.toPlainText(), self._duration_sec)
            self._refresh_table()
        except Exception as exc:
            QMessageBox.warning(self, "Sai danh sách mốc", str(exc))

    def _apply_remove_mode(self) -> None:
        if self._duration_sec <= 0:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước.")
            return
        try:
            rm = parse_timestamp_ranges(self.txt_remove.toPlainText(), self._duration_sec)
            self._ranges = invert_cut_ranges(rm, self._duration_sec)
            self._refresh_table()
        except Exception as exc:
            QMessageBox.warning(self, "Sai vùng loại bỏ", str(exc))

    def _start_cut(self) -> None:
        if not self._video_path or not self._video_path.is_file():
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước.")
            return
        if not self._ranges:
            QMessageBox.information(self, "Chưa có đoạn cắt", "Vui lòng tạo ít nhất 1 đoạn cắt trước khi bắt đầu.")
            return
        out_dir = self._out_dir or (self._video_path.parent / f"{self._video_path.stem}_cut")
        ff = str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")
        fast_copy = self.chk_fast_copy.isChecked()
        join_kept = self.cmb_mode.currentIndex() == 4
        ranges = list(self._ranges)
        vid = self._video_path
        ctrl = TaskControl()
        self._control = ctrl
        self.btn_start_cut.setEnabled(False)

        def _worker() -> None:
            try:
                files = cut_video_segments_ffmpeg(
                    vid,
                    ranges,
                    out_dir,
                    ffmpeg_path=ff,
                    fast_copy=fast_copy,
                    join_kept_segments=join_kept,
                    control=ctrl,
                    on_progress=lambda c, t, m: self._prog_sig.emit(c, t, m),
                )
                self._done_sig.emit(True, [str(f) for f in files], f"Đã cắt thành công {len(files)} tệp vào {out_dir}")
            except TaskCancelledError:
                self._done_sig.emit(False, [], "Đã hủy cắt video.")
            except Exception as exc:
                self._done_sig.emit(False, [], str(exc))

        threading.Thread(target=_worker, name="d98-video-cut", daemon=True).start()

    def _on_prog(self, cur: int, tot: int, msg: str) -> None:
        pct = int(round(cur * 100 / max(1, tot)))
        self.prog.setValue(max(0, min(100, pct)))
        self.lbl_status.setText(msg)

    def _on_done(self, ok: bool, files: list, msg: str) -> None:
        self.btn_start_cut.setEnabled(True)
        self.lbl_status.setText(msg)
        if ok:
            self.prog.setValue(100)
            show_toast(self, msg, "success")
        else:
            QMessageBox.warning(self, "Lỗi cắt video", msg)


# ==============================================================================
# 03. CẮT TẬP NGẮN & SEO — CHIA TẬP THÔNG MINH · 9:16 TIKTOK/SHORTS · AI SEO
# ==============================================================================
class ShortClipSEOView(QWidget):
    """03. Cắt tập ngắn & SEO: 3 khu vực (Nguồn | Thiết lập chia tập & 9:16 | Danh sách tập & SEO)."""

    _prog_sig = Signal(int, int, str)
    _done_sig = Signal(bool, str)

    def __init__(
        self,
        audio_engine: AudioEngine,
        get_project_segments_fn: Callable[[], list[Segment]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.audio_engine = audio_engine
        self.get_project_segments_fn = get_project_segments_fn
        self._video_path: Path | None = None
        self._duration_sec: float = 0.0
        self._episodes: list[ShortEpisodePlan] = []
        self._out_dir: Path | None = None

        self._prog_sig.connect(self._on_prog, Qt.ConnectionType.QueuedConnection)
        self._done_sig.connect(self._on_done, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("CutStudioRoot")
        self.setStyleSheet(_COMMON_QSS)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # Header
        hdr = QFrame()
        hdr.setObjectName("StudioCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.addWidget(QLabel("<b style='font-size:18px; color:#F8F7FB;'>Cắt tập ngắn & SEO</b> · <span style='color:#AAA3B8;'>TikTok · YouTube Shorts · Reels 9:16 · Tự động chia tập theo câu thoại & xuất SEO</span>"), 1)

        btn_pick = QPushButton(" Chọn video")
        btn_pick.setObjectName("BtnCyan")
        btn_pick.setIcon(make_svg_icon("video", "#061418", 15))
        btn_pick.clicked.connect(self._pick_video)
        hl.addWidget(btn_pick)

        self.btn_create_all = QPushButton(" Tạo tập && SEO")
        self.btn_create_all.setObjectName("BtnPrimary")
        self.btn_create_all.setIcon(make_svg_icon("sparkles", "#FFFFFF", 15))
        self.btn_create_all.clicked.connect(self._start_render_episodes)
        hl.addWidget(self.btn_create_all)
        root.addWidget(hdr)

        # 3 khu vực: Trái (Thiết lập chia tập & Preset 9:16) | Giữa (Bảng tập phim) | Phải (Chi tiết SEO)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(6)

        # Khu vực 1: Thiết lập chia tập & Preset
        c1 = QFrame()
        c1.setObjectName("StudioCard")
        l1 = QVBoxLayout(c1)
        l1.setContentsMargins(12, 12, 12, 12)
        l1.setSpacing(8)
        self.lbl_src = QLabel("Chưa chọn video nguồn")
        self.lbl_src.setStyleSheet("color: #22D3EE; font-weight: 600;")
        l1.addWidget(self.lbl_src)

        self.edt_series = QLineEdit("TenPhim")
        l1.addWidget(QLabel("Tên mẫu tập (VD: TenPhim_Tap001.mp4)"))
        l1.addWidget(self.edt_series)

        self.cmb_preset = QComboBox()
        for pid, meta in SHORT_VIDEO_PRESETS.items():
            self.cmb_preset.addItem(meta["label"], pid)
        l1.addWidget(QLabel("Preset nền tảng & Tỷ lệ"))
        l1.addWidget(self.cmb_preset)

        self.cmb_fit = QComboBox()
        self.cmb_fit.addItem("Nền mờ chuyên nghiệp (Khuyên dùng)", "blur_bg")
        self.cmb_fit.addItem("Crop lấp đầy khung hình", "crop")
        self.cmb_fit.addItem("Fit giữ nguyên khung (viền đen)", "fit")
        l1.addWidget(QLabel("Chế độ chuyển khung hình"))
        l1.addWidget(self.cmb_fit)

        self.spn_target = QSpinBox()
        self.spn_target.setRange(10, 600)
        self.spn_target.setValue(60)
        self.spn_target.setSuffix(" giây / tập")
        l1.addWidget(QLabel("Thời lượng mục tiêu"))
        l1.addWidget(self.spn_target)

        self.cmb_seo_style = QComboBox()
        self.cmb_seo_style.addItems(["Review phim", "Tóm tắt phim", "Phim cổ trang", "Phim hiện đại", "Hoạt hình", "Giải trí", "Chia sẻ kiến thức"])
        l1.addWidget(QLabel("Phong cách nội dung SEO"))
        l1.addWidget(self.cmb_seo_style)

        btn_plan = QPushButton("Phân tích chia tập && Tạo SEO")
        btn_plan.setObjectName("BtnSec")
        btn_plan.clicked.connect(self._plan_and_generate_seo)
        l1.addWidget(btn_plan)
        l1.addStretch()
        split.addWidget(c1)

        # Khu vực 2: Bảng danh sách tập
        c2 = QFrame()
        c2.setObjectName("StudioCard")
        l2 = QVBoxLayout(c2)
        l2.setContentsMargins(12, 12, 12, 12)
        l2.addWidget(QLabel("<b style='color:#F8F7FB;'>Danh sách tập đã chia</b>"))
        self.tbl_eps = QTableWidget(0, 6)
        self.tbl_eps.setHorizontalHeaderLabels(["Tập", "Bắt đầu", "Kết thúc", "Thời lượng", "Tiêu đề SEO", "Trạng thái"])
        apply_dark_table_theme(self.tbl_eps)
        self.tbl_eps.verticalHeader().setVisible(False)
        self.tbl_eps.horizontalHeader().setStretchLastSection(True)
        self.tbl_eps.itemSelectionChanged.connect(self._on_ep_selected)
        l2.addWidget(self.tbl_eps, 1)
        split.addWidget(c2)

        # Khu vực 3: Chi tiết SEO từng tập
        c3 = QFrame()
        c3.setObjectName("StudioCard")
        l3 = QVBoxLayout(c3)
        l3.setContentsMargins(12, 12, 12, 12)
        l3.addWidget(QLabel("<b style='color:#F8F7FB;'>Nội dung SEO từng tập (chỉnh sửa trực tiếp)</b>"))
        self.txt_seo = QPlainTextEdit()
        self.txt_seo.setPlaceholderText("Chọn một tập ở bảng giữa để xem/sửa Tiêu đề, Mô tả, Hashtag, Câu mở đầu...")
        l3.addWidget(self.txt_seo, 1)
        split.addWidget(c3)
        split.setSizes([290, 520, 340])
        root.addWidget(split, 1)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setFixedHeight(10)
        self.prog.setTextVisible(False)
        self.lbl_status = QLabel("Sẵn sàng.")
        root.addWidget(self.prog)
        root.addWidget(self.lbl_status)

    def _pick_video(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn video dài để chia tập ngắn", "", "Video (*.mp4 *.mkv *.mov *.avi *.webm)")
        if not p:
            return
        path = Path(p)
        ff = str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")
        info = probe_video_clip(path, ffmpeg_path=ff)
        if not info.probe_ok:
            QMessageBox.warning(self, "Video lỗi", info.probe_error or "Không đọc được video.")
            return
        self._video_path = path
        self._duration_sec = info.duration_sec
        self.edt_series.setText(path.stem[:24])
        self.lbl_src.setText(f"{path.name} ({format_sec_hms(info.duration_sec)} · {info.width}×{info.height})")
        self._plan_and_generate_seo()

    def _plan_and_generate_seo(self) -> None:
        if self._duration_sec <= 0:
            QMessageBox.information(self, "Chưa chọn video", "Vui lòng chọn video nguồn trước.")
            return
        segs = self.get_project_segments_fn() if self.get_project_segments_fn else []
        series = self.edt_series.text().strip() or "TenPhim"
        style = self.cmb_seo_style.currentText()
        self._episodes = plan_short_episodes(
            self._duration_sec,
            target_sec=float(self.spn_target.value()),
            segments=segs,
            series_name=series,
        )
        for ep in self._episodes:
            generate_episode_seo(ep, series_name=series, style=style)
        self._refresh_ep_table()

    def _refresh_ep_table(self) -> None:
        self.tbl_eps.setRowCount(len(self._episodes))
        for i, ep in enumerate(self._episodes):
            self.tbl_eps.setItem(i, 0, QTableWidgetItem(f"Tập {ep.episode_num:03d}"))
            self.tbl_eps.setItem(i, 1, QTableWidgetItem(format_sec_hms(ep.start_sec)))
            self.tbl_eps.setItem(i, 2, QTableWidgetItem(format_sec_hms(ep.end_sec)))
            self.tbl_eps.setItem(i, 3, QTableWidgetItem(f"{ep.duration_sec:.1f}s"))
            self.tbl_eps.setItem(i, 4, QTableWidgetItem(ep.seo.main_title or ep.title))
            self.tbl_eps.setItem(i, 5, QTableWidgetItem(ep.render_status))

    def _on_ep_selected(self) -> None:
        items = self.tbl_eps.selectedItems()
        if not items:
            return
        r = items[0].row()
        if 0 <= r < len(self._episodes):
            ep = self._episodes[r]
            s = ep.seo
            self.txt_seo.setPlainText(
                f"TIÊU ĐỀ CHÍNH:\n{s.main_title}\n\n"
                f"TIÊU ĐỀ THAY THẾ:\n" + "\n".join(f"- {x}" for x in s.alt_titles) + "\n\n"
                f"MÔ TẢ:\n{s.description}\n\n"
                f"HASHTAG:\n{' '.join(s.hashtags)}\n\n"
                f"CÂU MỞ ĐẦU:\n{s.hook_line}\n\n"
                f"BÌNH LUẬN GHIM:\n{s.pinned_comment}"
            )

    def _start_render_episodes(self) -> None:
        if not self._video_path or not self._episodes:
            QMessageBox.information(self, "Chưa có tập", "Vui lòng chọn video và nhấn 'Phân tích chia tập & Tạo SEO' trước.")
            return
        out_dir = self._out_dir or (self._video_path.parent / f"{self._video_path.stem}_shorts")
        ff = str(self.audio_engine._resolve_ffmpeg() or "ffmpeg")
        preset_id = str(self.cmb_preset.currentData() or "tiktok")
        fit_mode = str(self.cmb_fit.currentData() or "blur_bg")
        series = self.edt_series.text().strip() or self._video_path.stem
        eps = list(self._episodes)
        vid = self._video_path
        self.btn_create_all.setEnabled(False)

        def _worker() -> None:
            try:
                render_short_episodes_ffmpeg(
                    vid,
                    eps,
                    out_dir,
                    preset_id=preset_id,
                    fit_mode=fit_mode,
                    series_name=series,
                    ffmpeg_path=ff,
                    on_progress=lambda c, t, m: self._prog_sig.emit(c, t, m),
                )
                self._done_sig.emit(True, f"Hoàn tất tạo {len(eps)} tập ngắn & SEO CSV/TXT tại {out_dir}")
            except Exception as exc:
                self._done_sig.emit(False, str(exc))

        threading.Thread(target=_worker, name="d98-short-seo", daemon=True).start()

    def _on_prog(self, cur: int, tot: int, msg: str) -> None:
        self.prog.setValue(max(0, min(100, int(round(cur * 100 / max(1, tot))))))
        self.lbl_status.setText(msg)

    def _on_done(self, ok: bool, msg: str) -> None:
        self.btn_create_all.setEnabled(True)
        self.lbl_status.setText(msg)
        self._refresh_ep_table()
        if ok:
            self.prog.setValue(100)
            show_toast(self, msg, "success")
        else:
            QMessageBox.warning(self, "Lỗi tạo tập ngắn", msg)
