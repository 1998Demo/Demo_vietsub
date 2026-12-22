from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QPainter, QPainterPath, QPaintEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.video_queue import (
    STATUS_META,
    QueueThumbnailLoader,
    VideoQueueItem,
    VideoQueueStore,
    format_short_duration,
)
from ui.icons import make_svg_icon

_VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".ts", ".flv"}


class _RoundedThumbWidget(QWidget):
    """Hiển thị ảnh thumbnail 48×64 bo góc 6px + nhãn thời lượng trên góc dưới ảnh."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(48, 64)
        self._pixmap = QPixmap()
        self._duration_text = ""

    def set_data(self, thumb_path: str, duration_ms: int) -> None:
        if thumb_path and Path(thumb_path).is_file():
            pm = QPixmap(thumb_path)
            self._pixmap = pm if not pm.isNull() else QPixmap()
        else:
            self._pixmap = QPixmap()
        self._duration_text = format_short_duration(duration_ms) if duration_ms > 0 else ""
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        r = QRectF(0, 0, self.width(), self.height())

        clip = QPainterPath()
        clip.addRoundedRect(r, 6.0, 6.0)
        p.setClipPath(clip)

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            sx = max(0, (scaled.width() - self.width()) // 2)
            sy = max(0, (scaled.height() - self.height()) // 2)
            p.drawPixmap(0, 0, scaled, sx, sy, self.width(), self.height())
        else:
            p.fillRect(r, QColor("#1c1c24"))
            p.setPen(QColor("#52525b"))
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "VIDEO")

        if self._duration_text:
            badge_r = QRectF(3.0, self.height() - 16.0, self.width() - 6.0, 13.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawRoundedRect(badge_r, 3.0, 3.0)
            p.setPen(QColor("#f4f4f5"))
            p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
            p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, self._duration_text)

        p.end()


class VideoCardWidget(QFrame):
    """Thẻ hiển thị từng video trong Hàng đợi theo đúng ảnh mẫu (Thumbnail 48×64, Badge trạng thái, Xóa & Menu)."""

    delete_clicked = Signal(str)
    menu_clicked = Signal(str, QPoint)

    def __init__(self, item: VideoQueueItem, index_1based: int, selected: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item_id = item.item_id
        self.setObjectName("VideoQueueCard")
        self.setFixedHeight(78)

        root = QHBoxLayout(self)
        root.setContentsMargins(7, 6, 7, 6)
        root.setSpacing(8)

        # Trái: Thumbnail 48×64 bo góc 6px + thời lượng
        self.thumb = _RoundedThumbWidget()
        root.addWidget(self.thumb)

        # Giữa: Tên file + Badge cấu hình + STT & Trạng thái + Tiến trình
        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(3)

        self.lbl_name = QLabel()
        self.lbl_name.setTextFormat(Qt.TextFormat.PlainText)
        mid.addWidget(self.lbl_name)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(4)
        self.lbl_cfg_badge = QLabel()
        badge_row.addWidget(self.lbl_cfg_badge)
        badge_row.addStretch()
        mid.addLayout(badge_row)

        self.lbl_status = QLabel()
        mid.addWidget(self.lbl_status)

        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setTextVisible(False)
        self.prog_bar.setFixedHeight(4)
        self.prog_bar.setStyleSheet(
            "QProgressBar { background-color: #27272a; border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background-color: #FF1744; border-radius: 2px; }"
        )
        mid.addWidget(self.prog_bar)
        root.addLayout(mid, 1)

        # Phải: Nút xóa thùng rác tròn + nút menu ⋮
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(3)

        self.btn_del = QPushButton()
        self.btn_del.setIcon(make_svg_icon("trash", "#FF1744", 13))
        self.btn_del.setIconSize(QSize(13, 13))
        self.btn_del.setFixedSize(26, 26)
        self.btn_del.setToolTip("Xóa khỏi hàng đợi (không xóa file gốc)")
        self.btn_del.setStyleSheet(
            "QPushButton { background-color: rgba(255, 23, 68, 0.12); border: 1px solid rgba(255, 23, 68, 0.45); border-radius: 13px; padding: 0; }"
            "QPushButton:hover { background-color: rgba(255, 23, 68, 0.30); border-color: #FF1744; }"
        )
        self.btn_del.clicked.connect(lambda: self.delete_clicked.emit(self.item_id))

        self.btn_menu = QPushButton("⋮")
        self.btn_menu.setFixedSize(26, 22)
        self.btn_menu.setToolTip("Tùy chọn video")
        self.btn_menu.setStyleSheet(
            "QPushButton { background-color: transparent; border: 1px solid #2e2e36; border-radius: 6px; color: #a1a1aa; font-weight: 700; padding: 0; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; }"
        )
        self.btn_menu.clicked.connect(self._emit_menu)

        right.addWidget(self.btn_del, alignment=Qt.AlignmentFlag.AlignCenter)
        right.addWidget(self.btn_menu, alignment=Qt.AlignmentFlag.AlignCenter)
        root.addLayout(right)

        self.update_view(item, index_1based, selected)

    def _emit_menu(self) -> None:
        self.menu_clicked.emit(self.item_id, self.btn_menu.mapToGlobal(QPoint(0, self.btn_menu.height())))

    def update_view(self, item: VideoQueueItem, index_1based: int, selected: bool) -> None:
        self.thumb.set_data(item.thumb_path, item.duration_ms)

        name = item.display_name or item.path_obj.name
        if len(name) > 22:
            name = name[:20] + "…"
        self.lbl_name.setText(name)
        self.lbl_name.setToolTip(item.video_path)
        self.lbl_name.setStyleSheet(
            f"color: {'#ffffff' if selected else '#d4d4d8'}; font-weight: {'700' if selected else '600'}; font-size: 12px; border: none; background: transparent;"
        )

        # Badge trạng thái cấu hình (Đã lưu cấu hình = xanh ngọc, Chưa cấu hình = xám)
        cfg_key = "saved" if item.config_saved else "unconfigured"
        cfg_lbl, cfg_fg, cfg_bg = STATUS_META[cfg_key]
        self.lbl_cfg_badge.setText(cfg_lbl)
        self.lbl_cfg_badge.setStyleSheet(
            f"QLabel {{ color: {cfg_fg}; background-color: {cfg_bg}; border-radius: 5px; padding: 1px 7px; font-size: 10px; font-weight: 600; }}"
        )

        # Dòng số thứ tự + trạng thái xử lý (8 trạng thái có màu riêng)
        st_lbl, st_fg, _st_bg = STATUS_META.get(item.status, STATUS_META["ready"])
        pct_suffix = f" ({item.progress_pct}%)" if item.status == "processing" else ""
        self.lbl_status.setText(f"{index_1based:02d} · {st_lbl}{pct_suffix}")
        self.lbl_status.setStyleSheet(
            f"color: {st_fg}; font-size: 10px; font-weight: 600; border: none; background: transparent;"
        )

        show_prog = item.status == "processing" or (0 < item.progress_pct < 100)
        self.prog_bar.setVisible(show_prog)
        self.prog_bar.setValue(max(0, min(100, int(item.progress_pct))))

        # Video đang chọn: viền trái đỏ 3px #FF1744 + nền đỏ nhạt trong suốt
        if selected:
            self.setStyleSheet(
                "QFrame#VideoQueueCard { background-color: rgba(255, 23, 68, 0.12); "
                "border: 1px solid rgba(255, 23, 68, 0.35); border-left: 3px solid #FF1744; border-radius: 8px; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#VideoQueueCard { background-color: #18181d; border: 1px solid #26262f; border-radius: 8px; }"
                "QFrame#VideoQueueCard:hover { background-color: #1e1e26; border-color: #3f3f4e; }"
            )


class VideoQueuePanel(QFrame):
    """Module HÀNG ĐỢI chuyên nghiệp theo ảnh mẫu (Dark #111113, bo góc 12px, điểm nhấn đỏ #FF1744)."""

    active_item_changed = Signal(str, str)  # (prev_item_id, new_item_id)
    queue_changed = Signal()
    preview_requested = Signal(str)  # item_id
    reprocess_requested = Signal(str)  # item_id
    batch_start_requested = Signal()
    batch_pause_toggled = Signal(bool)
    batch_cancel_requested = Signal()
    config_pasted_to_active = Signal(str)  # item_id

    def __init__(
        self,
        storage_path: Path | None = None,
        thumb_cache_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("VideoQueuePanel")
        self.setAcceptDrops(True)
        self.setStyleSheet(
            "QFrame#VideoQueuePanel { background-color: #111113; border: 1px solid #26262e; border-radius: 12px; }"
        )

        self.store = VideoQueueStore(storage_path=storage_path)
        self.thumb_loader = QueueThumbnailLoader(cache_root=thumb_cache_dir, parent=self)
        self.thumb_loader.thumbnail_ready.connect(self._on_thumbnail_ready)

        self._active_id: str = ""
        self._collapsed: bool = False
        self._suppress_sel: bool = False
        self._card_widgets: dict[str, VideoCardWidget] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ---- 1. Tiêu đề HÀNG ĐỢI + Badge số lượng + Thu gọn ----
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        ico = QLabel()
        ico.setPixmap(make_svg_icon("sliders", "#FF1744", 16).pixmap(16, 16))
        lbl_title = QLabel("HÀNG ĐỢI")
        lbl_title.setStyleSheet("color: #ffffff; font-weight: 700; font-size: 13px; letter-spacing: 0.4px;")
        self.lbl_count_badge = QLabel("0 video")
        self.lbl_count_badge.setStyleSheet(
            "QLabel { background-color: rgba(255, 23, 68, 0.18); border: 1px solid #FF1744; "
            "border-radius: 10px; padding: 1px 10px; color: #ff6b81; font-weight: 700; font-size: 11px; }"
        )
        self.btn_collapse = QPushButton("▾")
        self.btn_collapse.setToolTip("Thu gọn / Mở rộng danh sách hàng đợi")
        self.btn_collapse.setFixedSize(22, 22)
        self.btn_collapse.setStyleSheet(
            "QPushButton { background: #1c1c22; border: 1px solid #2d2d37; border-radius: 6px; color: #d4d4d8; padding: 0; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; }"
        )
        self.btn_collapse.clicked.connect(self._toggle_collapse)

        hdr.addWidget(ico)
        hdr.addWidget(lbl_title)
        hdr.addStretch()
        hdr.addWidget(self.lbl_count_badge)
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # Container thân có thể thu gọn
        self.body_widget = QWidget()
        body = QVBoxLayout(self.body_widget)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(7)

        # ---- 2. Hàng nút 1: [ + Thêm video ] [ Xóa hết ] ----
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.btn_add = QPushButton(" + Thêm video")
        self.btn_add.setMinimumHeight(33)
        self.btn_add.setToolTip("Thêm một hoặc nhiều video (hoặc kéo thả từ Windows Explorer)")
        self.btn_add.setStyleSheet(
            "QPushButton { background-color: #1c1c24; border: 1px solid #323240; border-radius: 9px; color: #ffffff; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background-color: rgba(255, 23, 68, 0.18); border-color: #FF1744; }"
        )
        self.btn_add.clicked.connect(self.open_add_videos_dialog)

        self.btn_clear = QPushButton(" Xóa hết")
        self.btn_clear.setIcon(make_svg_icon("trash", "#FF1744", 14))
        self.btn_clear.setMinimumHeight(33)
        self.btn_clear.setToolTip("Xóa toàn bộ hàng đợi (có hộp thoại xác nhận, không xóa file gốc)")
        self.btn_clear.setStyleSheet(
            "QPushButton { background-color: rgba(255, 23, 68, 0.14); border: 1px solid rgba(255, 23, 68, 0.55); border-radius: 9px; color: #ff6b81; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background-color: rgba(255, 23, 68, 0.28); border-color: #FF1744; color: #ffffff; }"
        )
        self.btn_clear.clicked.connect(self.confirm_and_clear)
        row1.addWidget(self.btn_add, 1)
        row1.addWidget(self.btn_clear, 1)
        body.addLayout(row1)

        # ---- 3. Hàng nút 2: [ ▲ Lên ] [ ▼ Xuống ] [ ⏫ Đầu ] [ ↕ 1→9 ] ----
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        ord_qss = (
            "QPushButton { background-color: #1a1a22; border: 1px solid #2b2b36; border-radius: 7px; "
            "color: #d4d4d8; padding: 4px 5px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { border-color: #FF1744; color: #ffffff; background-color: rgba(255, 23, 68, 0.14); }"
        )
        for txt, tip, fn in (
            ("▲ Lên", "Di chuyển video đang chọn lên 1 vị trí", self.move_selected_up),
            ("▼ Xuống", "Di chuyển video đang chọn xuống 1 vị trí", self.move_selected_down),
            ("⏫ Đầu", "Đưa video đang chọn lên đầu danh sách", self.move_selected_top),
            ("↕ 1→9", "Sắp xếp tên video theo thứ tự số tự nhiên 1→9", self.sort_natural),
        ):
            b = QPushButton(txt)
            b.setToolTip(tip)
            b.setStyleSheet(ord_qss)
            b.clicked.connect(fn)
            row2.addWidget(b, 1)
        body.addLayout(row2)

        # ---- 4. Danh sách Video Card cuộn dọc riêng + kéo thả đổi thứ tự ----
        self.list_widget = QListWidget()
        self.list_widget.setSpacing(5)
        self.list_widget.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.setStyleSheet(
            "QListWidget { background-color: transparent; border: none; outline: none; }"
            "QListWidget::item { background: transparent; border: none; padding: 0; }"
            "QListWidget::item:selected { background: transparent; }"
        )
        self.list_widget.currentRowChanged.connect(self._on_row_changed)
        self.list_widget.customContextMenuRequested.connect(self._on_context_menu)
        self.list_widget.model().rowsMoved.connect(self._on_rows_reordered)
        body.addWidget(self.list_widget, 1)

        # ---- 5. Thanh tiến trình & điều khiển xử lý hàng loạt ----
        batch_box = QFrame()
        batch_box.setStyleSheet("QFrame { background-color: #16161c; border: 1px solid #262630; border-radius: 8px; padding: 4px; }")
        bl = QVBoxLayout(batch_box)
        bl.setContentsMargins(6, 5, 6, 5)
        bl.setSpacing(4)

        b_top = QHBoxLayout()
        self.lbl_batch_summary = QLabel("Hoàn thành: 0/0 video")
        self.lbl_batch_summary.setStyleSheet("color: #a1a1aa; font-size: 10px; font-weight: 600;")
        b_top.addWidget(self.lbl_batch_summary)
        b_top.addStretch()
        bl.addLayout(b_top)

        self.batch_progress = QProgressBar()
        self.batch_progress.setRange(0, 100)
        self.batch_progress.setValue(0)
        self.batch_progress.setFixedHeight(6)
        self.batch_progress.setTextVisible(False)
        self.batch_progress.setStyleSheet(
            "QProgressBar { background-color: #27272a; border: none; border-radius: 3px; }"
            "QProgressBar::chunk { background-color: #FF1744; border-radius: 3px; }"
        )
        bl.addWidget(self.batch_progress)

        b_btns = QHBoxLayout()
        b_btns.setSpacing(4)
        self.btn_batch_run = QPushButton("▶ Chạy lô")
        self.btn_batch_run.setToolTip("Xử lý hàng loạt lần lượt từng video trong hàng đợi")
        self.btn_batch_run.setStyleSheet(
            "QPushButton { background-color: #FF1744; border: none; border-radius: 6px; color: #ffffff; font-weight: 700; font-size: 10px; padding: 4px 8px; }"
            "QPushButton:hover { background-color: #ff3358; }"
        )
        self.btn_batch_run.clicked.connect(self.batch_start_requested.emit)

        self.btn_batch_pause = QPushButton("⏸ Tạm dừng")
        self.btn_batch_pause.setCheckable(True)
        self.btn_batch_pause.setEnabled(False)
        self.btn_batch_pause.setStyleSheet(ord_qss)
        self.btn_batch_pause.toggled.connect(self._on_pause_toggled)

        self.btn_batch_cancel = QPushButton("✕ Hủy")
        self.btn_batch_cancel.setEnabled(False)
        self.btn_batch_cancel.setStyleSheet(ord_qss)
        self.btn_batch_cancel.clicked.connect(self.batch_cancel_requested.emit)

        b_btns.addWidget(self.btn_batch_run, 1)
        b_btns.addWidget(self.btn_batch_pause)
        b_btns.addWidget(self.btn_batch_cancel)
        bl.addLayout(b_btns)
        body.addWidget(batch_box)

        root.addWidget(self.body_widget, 1)

        # Tự động khôi phục hàng đợi đã lưu
        if self.store.load():
            self._rebuild_cards()
            for it in self.store.items:
                if (not it.thumb_path or not Path(it.thumb_path).is_file()) and it.path_obj.is_file():
                    self.thumb_loader.request(it.item_id, it.path_obj)

    # ==================================================================
    # Public API
    # ==================================================================

    def items(self) -> list[VideoQueueItem]:
        return self.store.items

    def active_item(self) -> VideoQueueItem | None:
        return self.store.get(self._active_id) or (self.store.items[0] if self.store.items else None)

    def active_video_path(self) -> Path | None:
        it = self.active_item()
        return it.path_obj if it else None

    def add_video_paths(self, paths: list[Path], select_first_new: bool = True) -> list[VideoQueueItem]:
        valid = [Path(p) for p in paths if Path(p).suffix.lower() in _VIDEO_EXTS]
        if not valid:
            return []
        added = self.store.add_videos(valid)
        if not added:
            return []
        self._rebuild_cards()
        for it in added:
            if it.path_obj.is_file():
                self.thumb_loader.request(it.item_id, it.path_obj)
        if select_first_new and (not self._active_id or len(self.store.items) == len(added)):
            self.select_item(added[0].item_id)
        self.queue_changed.emit()
        return added

    def select_item(self, item_id: str) -> None:
        idx = self.store.index_of(item_id)
        if idx >= 0:
            self.list_widget.setCurrentRow(idx)

    def update_item_status(self, item_id: str, status: str, progress_pct: int = 0, error_msg: str = "") -> None:
        it = self.store.get(item_id)
        if not it:
            return
        it.status = status
        it.progress_pct = max(0, min(100, int(progress_pct)))
        it.error_message = error_msg
        self._refresh_single_card(item_id)
        self._update_batch_summary()
        self.store.save()

    def mark_item_config_saved(self, item_id: str, saved: bool = True) -> None:
        it = self.store.get(item_id)
        if not it:
            return
        it.config_saved = saved
        self._refresh_single_card(item_id)
        self.store.save()

    def set_batch_running(self, running: bool) -> None:
        self.btn_batch_run.setEnabled(not running)
        self.btn_batch_pause.setEnabled(running)
        self.btn_batch_cancel.setEnabled(running)
        if not running:
            self.btn_batch_pause.blockSignals(True)
            self.btn_batch_pause.setChecked(False)
            self.btn_batch_pause.setText("⏸ Tạm dừng")
            self.btn_batch_pause.blockSignals(False)

    def save_now(self) -> None:
        self.store.save()

    # ==================================================================
    # UI Actions & Drag-Drop
    # ==================================================================

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.body_widget.setVisible(not self._collapsed)
        self.btn_collapse.setText("▸" if self._collapsed else "▾")

    def _on_pause_toggled(self, paused: bool) -> None:
        self.btn_batch_pause.setText("▶ Tiếp tục" if paused else "⏸ Tạm dừng")
        self.batch_pause_toggled.emit(paused)

    def open_add_videos_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Thêm video vào Hàng đợi",
            "",
            "Video (*.mp4 *.mkv *.mov *.avi *.webm *.ts *.flv)",
        )
        if paths:
            self.add_video_paths([Path(p) for p in paths])

    def confirm_and_clear(self) -> None:
        if not self.store.items:
            return
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa hàng đợi",
            f"Bạn có chắc muốn xóa toàn bộ {len(self.store.items)} video khỏi Hàng đợi?\n"
            "(Các tệp video gốc trên ổ cứng sẽ KHÔNG bị xóa.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.clear_all()

    def clear_all(self) -> None:
        prev = self._active_id
        self.store.clear()
        self._active_id = ""
        self._rebuild_cards()
        self.active_item_changed.emit(prev, "")
        self.queue_changed.emit()

    def remove_item(self, item_id: str) -> None:
        was_active = item_id == self._active_id
        if not self.store.remove_item(item_id):
            return
        self._rebuild_cards()
        if was_active:
            nxt = self.store.items[0].item_id if self.store.items else ""
            self._active_id = nxt
            if nxt:
                self.select_item(nxt)
            self.active_item_changed.emit(item_id, nxt)
        self.queue_changed.emit()

    def move_selected_up(self) -> None:
        if self._active_id and self.store.move_up(self._active_id):
            self._rebuild_cards()
            self.select_item(self._active_id)

    def move_selected_down(self) -> None:
        if self._active_id and self.store.move_down(self._active_id):
            self._rebuild_cards()
            self.select_item(self._active_id)

    def move_selected_top(self) -> None:
        if self._active_id and self.store.move_top(self._active_id):
            self._rebuild_cards()
            self.select_item(self._active_id)

    def sort_natural(self) -> None:
        self.store.sort_natural()
        self._rebuild_cards()
        if self._active_id:
            self.select_item(self._active_id)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add_video_paths(paths)
            event.acceptProposedAction()

    # ==================================================================
    # Card Rendering & Context Menu (10 Actions)
    # ==================================================================

    def _rebuild_cards(self) -> None:
        self._suppress_sel = True
        self.list_widget.clear()
        self._card_widgets.clear()
        for idx, it in enumerate(self.store.items, start=1):
            litem = QListWidgetItem()
            litem.setData(Qt.ItemDataRole.UserRole, it.item_id)
            litem.setSizeHint(QSize(240, 82))
            self.list_widget.addItem(litem)
            card = VideoCardWidget(it, idx, selected=(it.item_id == self._active_id))
            card.delete_clicked.connect(self.remove_item)
            card.menu_clicked.connect(self._show_item_menu)
            self.list_widget.setItemWidget(litem, card)
            self._card_widgets[it.item_id] = card
            if it.item_id == self._active_id:
                self.list_widget.setCurrentItem(litem)
        self.lbl_count_badge.setText(f"{len(self.store.items)} video")
        self._update_batch_summary()
        self._suppress_sel = False

    def _refresh_single_card(self, item_id: str) -> None:
        it = self.store.get(item_id)
        card = self._card_widgets.get(item_id)
        idx = self.store.index_of(item_id)
        if it and card and idx >= 0:
            card.update_view(it, idx + 1, selected=(item_id == self._active_id))

    def _update_batch_summary(self) -> None:
        total = len(self.store.items)
        done = sum(1 for it in self.store.items if it.status == "done")
        self.lbl_batch_summary.setText(f"Hoàn thành: {done}/{total} video")
        if total == 0:
            self.batch_progress.setValue(0)
        else:
            agg = sum(100 if it.status == "done" else it.progress_pct for it in self.store.items)
            self.batch_progress.setValue(int(round(agg / total)))

    def _on_thumbnail_ready(self, item_id: str, thumb_path: str, duration_ms: int) -> None:
        it = self.store.get(item_id)
        if not it:
            return
        if thumb_path:
            it.thumb_path = thumb_path
        if duration_ms > 0:
            it.duration_ms = duration_ms
        self._refresh_single_card(item_id)
        self.store.save()

    def _on_row_changed(self, row: int) -> None:
        if self._suppress_sel or row < 0 or row >= self.list_widget.count():
            return
        litem = self.list_widget.item(row)
        new_id = str(litem.data(Qt.ItemDataRole.UserRole) or "")
        if not new_id or new_id == self._active_id:
            return
        prev_id = self._active_id
        self._active_id = new_id
        if prev_id:
            self._refresh_single_card(prev_id)
        self._refresh_single_card(new_id)
        self.active_item_changed.emit(prev_id, new_id)

    def _on_rows_reordered(self, *_args) -> None:
        if self._suppress_sel:
            return
        ordered_ids = [str(self.list_widget.item(i).data(Qt.ItemDataRole.UserRole) or "") for i in range(self.list_widget.count())]
        self.store.reorder_by_ids(ordered_ids)
        self._rebuild_cards()
        self.queue_changed.emit()

    def _on_context_menu(self, pos: QPoint) -> None:
        litem = self.list_widget.itemAt(pos)
        if not litem:
            return
        item_id = str(litem.data(Qt.ItemDataRole.UserRole) or "")
        if item_id:
            self._show_item_menu(item_id, self.list_widget.viewport().mapToGlobal(pos))

    def _show_item_menu(self, item_id: str, global_pos: QPoint) -> None:
        it = self.store.get(item_id)
        if not it:
            return
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background-color: #18181f; border: 1px solid #323240; border-radius: 8px; padding: 4px; color: #f4f4f5; }"
            "QMenu::item { padding: 6px 14px; border-radius: 5px; }"
            "QMenu::item:selected { background-color: rgba(255, 23, 68, 0.25); color: #ffffff; }"
        )

        act_preview = menu.addAction("▶ Xem trước video")
        act_rename = menu.addAction("✎ Đổi tên hiển thị")
        act_open_dir = menu.addAction("📂 Mở thư mục chứa video")
        menu.addSeparator()
        act_copy = menu.addAction("📋 Sao chép cấu hình")
        act_paste = menu.addAction("📥 Dán cấu hình")
        act_paste.setEnabled(self.store.copied_config is not None)
        act_apply_all = menu.addAction("✨ Áp dụng cấu hình cho tất cả video")
        menu.addSeparator()
        act_top = menu.addAction("⏫ Đưa lên đầu danh sách")
        act_bottom = menu.addAction("⏬ Đưa xuống cuối danh sách")
        act_retry = menu.addAction("🔄 Xử lý lại")
        menu.addSeparator()
        act_del = menu.addAction("🗑 Xóa khỏi hàng đợi")

        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen == act_preview:
            self.select_item(item_id)
            self.preview_requested.emit(item_id)
        elif chosen == act_rename:
            new_name, ok = QInputDialog.getText(self, "Đổi tên hiển thị", "Tên mới:", text=it.display_name)
            if ok and new_name.strip():
                it.display_name = new_name.strip()
                self._refresh_single_card(item_id)
                self.store.save()
        elif chosen == act_open_dir:
            folder = it.path_obj.parent
            if folder.exists():
                if os.name == "nt":
                    subprocess.Popen(["explorer", f"/select,{it.path_obj}"])
                else:
                    os.startfile(str(folder))  # type: ignore[attr-defined]
        elif chosen == act_copy:
            self.store.copy_config(item_id)
        elif chosen == act_paste:
            if self.store.paste_config(item_id):
                self._refresh_single_card(item_id)
                if item_id == self._active_id:
                    self.config_pasted_to_active.emit(item_id)
        elif chosen == act_apply_all:
            n = self.store.apply_config_to_all(item_id)
            self._rebuild_cards()
            QMessageBox.information(self, "Đã áp dụng hàng loạt", f"Đã áp dụng cấu hình cho {n} video còn lại trong hàng đợi.")
        elif chosen == act_top:
            self.store.move_top(item_id)
            self._rebuild_cards()
        elif chosen == act_bottom:
            self.store.move_bottom(item_id)
            self._rebuild_cards()
        elif chosen == act_retry:
            self.update_item_status(item_id, "ready", 0, "")
            self.reprocess_requested.emit(item_id)
        elif chosen == act_del:
            self.remove_item(item_id)
