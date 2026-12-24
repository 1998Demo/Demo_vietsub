from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.subprocess_utils import no_window_kwargs
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager
from ui.widgets.premium_ui_kit import GradientProgressBar, show_toast


class _YtDlpWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(bool, str, str)  # ok, output_path, message

    def __init__(self, url: str, quality: str, out_dir: Path) -> None:
        super().__init__()
        self._url = url
        self._quality = quality
        self._out_dir = out_dir

    def run(self) -> None:
        ytdlp = shutil.which("yt-dlp")
        if not ytdlp:
            self.finished.emit(False, "", "Chưa cài đặt 'yt-dlp' trên máy. Bạn có thể chọn tệp video trực tiếp từ máy tính hoặc cài yt-dlp.")
            return
        self._out_dir.mkdir(parents=True, exist_ok=True)
        fmt_map = {
            "best": "bestvideo+bestaudio/best",
            "2160p": "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
            "1440p": "bestvideo[height<=1440]+bestaudio/best[height<=1440]",
            "1080p": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
            "720p": "bestvideo[height<=720]+bestaudio/best[height<=720]",
            "480p": "bestvideo[height<=480]+bestaudio/best[height<=480]",
            "audio": "bestaudio/best",
        }
        fmt = fmt_map.get(self._quality, "bestvideo+bestaudio/best")
        tpl = str(self._out_dir / "%(title)s.%(ext)s")
        self.progress.emit(15, "Đang kết nối & phân tích luồng video...")
        proc = subprocess.run(
            [ytdlp, "-f", fmt, "--merge-output-format", "mp4", "-o", tpl, "--print", "after_move:filepath", self._url],
            capture_output=True,
            text=True,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0:
            self.finished.emit(False, "", f"Tải video thất bại: {(proc.stderr or proc.stdout or '')[-260:]}")
            return
        out_path = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout.strip() else ""
        self.progress.emit(100, "Tải video hoàn tất!")
        self.finished.emit(True, out_path, f"Đã tải xong: {Path(out_path).name if out_path else self._url}")


class VideoDownloadView(QWidget):
    """Module Tải Video tinh gọn — hỗ trợ dán link, chọn chất lượng, chọn file từ máy tính & chuyển sang Dịch/Lồng tiếng."""

    send_video_to_dubbing = Signal(str)

    def __init__(self, download_dir: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.download_dir = Path(download_dir or "exports/downloads")
        self._live_threads: list[tuple[QThread, QObject]] = []
        self._items: list[dict[str, str]] = []

        self.setObjectName("VideoDownloadRoot")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(14)

        lbl_t = QLabel("Tải Video & Nhập nguồn")
        lbl_t.setStyleSheet("font-size: 22px; font-weight: 700;")
        lbl_s = QLabel("Nhập đường dẫn video được phép truy cập hoặc chọn video trực tiếp từ máy tính để đưa vào Dịch & Lồng tiếng.")
        lbl_s.setStyleSheet("color: #A6B0C3; font-size: 13px;")
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_s)

        # Thanh nhập URL + Dán + Chất lượng + Tải + Chọn file máy tính
        card = QFrame()
        card.setProperty("class", "Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.edt_url = QLineEdit()
        self.edt_url.setFixedHeight(38)
        self.edt_url.setPlaceholderText("Dán đường dẫn video (YouTube, TikTok, nguồn công khai hợp lệ)...")

        btn_paste = QPushButton("Dán")
        btn_paste.setFixedHeight(38)
        btn_paste.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_paste.clicked.connect(lambda: self.edt_url.setText(QApplication.clipboard().text().strip()))

        self.cmb_quality = QComboBox()
        self.cmb_quality.setFixedHeight(38)
        for lbl, code in [
            ("Chất lượng tốt nhất", "best"),
            ("4K (2160p)", "2160p"),
            ("2K (1440p)", "1440p"),
            ("Full HD (1080p)", "1080p"),
            ("HD (720p)", "720p"),
            ("SD (480p)", "480p"),
            ("Chỉ âm thanh", "audio"),
        ]:
            self.cmb_quality.addItem(lbl, code)

        self.btn_download = QPushButton("  Tải video")
        self.btn_download.setProperty("primary", True)
        self.btn_download.setIcon(make_svg_icon("download", "#FFFFFF", 16))
        self.btn_download.setFixedHeight(38)
        self.btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download.clicked.connect(self._start_download)

        btn_local = QPushButton("  Chọn file máy tính")
        btn_local.setIcon(make_svg_icon("folder_open", "#F3F5F9", 16))
        btn_local.setFixedHeight(38)
        btn_local.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_local.clicked.connect(self._pick_local_video)

        for w in (self.edt_url, btn_paste, self.cmb_quality, self.btn_download, btn_local):
            row1.addWidget(w, 1 if w is self.edt_url else 0)
        cl.addLayout(row1)

        self.bar_dl = GradientProgressBar("#3478F6", "#22C7D9", height=6)
        self.bar_dl.setVisible(False)
        self.lbl_dl_status = QLabel("Sẵn sàng.")
        self.lbl_dl_status.setStyleSheet("color: #A6B0C3; font-size: 12px;")
        cl.addWidget(self.bar_dl)
        cl.addWidget(self.lbl_dl_status)
        lay.addWidget(card)

        # Bảng danh sách video đã tải / đã thêm
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tên video", "Chất lượng", "Trạng thái", "Đường dẫn"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setColumnWidth(0, 260)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(2, 130)
        apply_dark_table_theme(self.table)
        lay.addWidget(self.table, 1)

        # Nút thao tác dưới bảng
        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_open_dir = QPushButton("Mở thư mục tải về")
        btn_open_dir.setFixedHeight(36)
        btn_open_dir.clicked.connect(self._open_dir)

        btn_send = QPushButton("  Chuyển sang Dịch & Lồng tiếng →")
        btn_send.setProperty("primary", True)
        btn_send.setIcon(make_svg_icon("mic", "#FFFFFF", 16))
        btn_send.setFixedHeight(36)
        btn_send.clicked.connect(self._send_selected_to_dubbing)

        foot.addWidget(btn_open_dir)
        foot.addStretch(1)
        foot.addWidget(btn_send)
        lay.addLayout(foot)

        get_theme_manager().theme_changed.connect(lambda t: apply_dark_table_theme(self.table, t))

    def _add_row(self, title: str, quality: str, status: str, path: str) -> None:
        self._items.append({"title": title, "quality": quality, "status": status, "path": path})
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, val in enumerate((title, quality, status, path)):
            it = QTableWidgetItem(val)
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, c, it)

    def _pick_local_video(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Chọn video từ máy tính", "", "Video (*.mp4 *.mkv *.mov *.webm *.avi)")
        for p in paths:
            fp = Path(p)
            self._add_row(fp.name, "Gốc", "Sẵn sàng", str(fp))
        if paths:
            show_toast(self, f"Đã thêm {len(paths)} video từ máy tính.", "success")

    def _start_download(self) -> None:
        url = self.edt_url.text().strip()
        if not url:
            show_toast(self, "Vui lòng nhập hoặc dán đường dẫn video trước.", "warning")
            return
        q = str(self.cmb_quality.currentData() or "best")
        self.btn_download.setEnabled(False)
        self.bar_dl.setVisible(True)
        self.bar_dl.set_value(10.0)
        self.bar_dl.set_shimmer(True)
        self.lbl_dl_status.setText("Đang phân tích & tải video...")

        th = QThread()
        worker = _YtDlpWorker(url, q, self.download_dir)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[tuple[bool, str, str]] = []

        def _prog(pct: int, msg: str) -> None:
            self.bar_dl.set_value(float(pct))
            self.lbl_dl_status.setText(msg)

        def _done(ok: bool, out_p: str, msg: str) -> None:
            holder.append((ok, out_p, msg))
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [x for x in self._live_threads if x[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_download.setEnabled(True)
            self.bar_dl.set_shimmer(False)
            ok, out_p, msg = holder[0] if holder else (False, "", "Tác vụ tải đã dừng.")
            self.lbl_dl_status.setText(msg)
            if ok and out_p:
                self._add_row(Path(out_p).name, self.cmb_quality.currentText(), "Đã tải", out_p)
                show_toast(self, msg, "success")
            else:
                show_toast(self, msg, "error")

        worker.progress.connect(_prog)
        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()

    def _open_dir(self) -> None:
        self.download_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(self.download_dir.resolve()))  # type: ignore[attr-defined]

    def _send_selected_to_dubbing(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._items):
            p = self._items[row].get("path", "")
            if p and Path(p).exists():
                self.send_video_to_dubbing.emit(p)
                return
        show_toast(self, "Hãy chọn một video đã sẵn sàng trong danh sách.", "warning")
