from __future__ import annotations

import os
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPropertyAnimation, QEasingCurve, QSize, Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.auto_model_center import AutoModelCenter, DownloadProgressEvent, ModelInstallResult
from core.task_queue import TaskControl
from ui.icons import make_svg_icon
from ui.widgets.premium_ui_kit import (
    PREMIUM_PALETTE,
    GradientProgressBar,
    is_reduced_motion,
    show_toast,
)


class _DownloadQueueWorker(QObject):
    progress = Signal(object)  # DownloadProgressEvent
    finished = Signal(object)  # ModelInstallResult

    def __init__(
        self,
        center: AutoModelCenter,
        model_id: str,
        hf_token: str,
        force_update: bool,
        control: TaskControl,
    ) -> None:
        super().__init__()
        self._center = center
        self._model_id = model_id
        self._hf_token = hf_token
        self._force_update = force_update
        self._control = control

    def run(self) -> None:
        res = self._center.install_model(
            self._model_id,
            hf_token=self._hf_token,
            force_update=self._force_update,
            control=self._control,
            on_progress=lambda ev: self.progress.emit(ev),
        )
        self.finished.emit(res)


class DownloadManagerDrawer(QFrame):
    """Trình quản lý tải xuống Model AI trượt từ cạnh phải — Hàng đợi, Tạm dừng/Tiếp tục/Hủy, MB/s, ETA."""

    model_progress = Signal(object)  # DownloadProgressEvent
    model_finished = Signal(object)  # ModelInstallResult
    queue_changed = Signal(int)      # total active + queued count

    def __init__(self, center: AutoModelCenter, parent: QWidget) -> None:
        super().__init__(parent)
        self.center = center
        self._drawer_w = 430
        self._is_open = False
        self._queue: list[tuple[str, str, bool]] = []  # (model_id, hf_token, force_update)
        self._active_id: str = ""
        self._last_failed: tuple[str, str, bool] | None = None
        self._control: TaskControl | None = None
        self._live_threads: list[tuple[QThread, _DownloadQueueWorker]] = []

        self.setObjectName("DownloadMgrDrawer")
        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QFrame#DownloadMgrDrawer {{
                background-color: {p['bg_card']};
                border-left: 1px solid {p['border']};
                border-top-left-radius: 14px;
                border-bottom-left-radius: 14px;
            }}
            QFrame#DlSubCard {{
                background-color: {p['bg_nav']};
                border: 1px solid #252834;
                border-radius: 10px;
            }}
            QListWidget#DlList {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid #252834;
                border-radius: 10px;
                padding: 4px;
                font-size: 12px;
            }}
            QListWidget#DlList::item {{
                padding: 6px 8px;
                border-radius: 6px;
            }}
            QListWidget#DlList::item:selected {{
                background-color: rgba(255, 0, 60, 0.16);
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # ---- HEADER ----
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(make_svg_icon("cloud_download", p["accent_red"], 20).pixmap(QSize(20, 20)))
        lbl_t = QLabel("Trình tải xuống Model AI")
        lbl_t.setStyleSheet("color: #F5F6FA; font-size: 16px; font-weight: 700; background: transparent;")
        self.btn_collapse = QPushButton("Thu gọn")
        self.btn_collapse.setObjectName("ModelsBtn_secondary")
        self.btn_collapse.setFixedHeight(30)
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.clicked.connect(self.close_drawer)
        hdr.addWidget(ico)
        hdr.addWidget(lbl_t, 1)
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # ---- THẺ TÁC VỤ ĐANG TẢI ----
        active_card = QFrame()
        active_card.setObjectName("DlSubCard")
        ac_lay = QVBoxLayout(active_card)
        ac_lay.setContentsMargins(14, 12, 14, 12)
        ac_lay.setSpacing(8)

        self.lbl_active_name = QLabel("Chưa có model nào đang tải")
        self.lbl_active_name.setStyleSheet("color: #F5F6FA; font-size: 14px; font-weight: 700; background: transparent;")
        self.lbl_active_meta = QLabel("Chọn bất kỳ model nào và nhấn 'Tải xuống' để bắt đầu tự động.")
        self.lbl_active_meta.setWordWrap(True)
        self.lbl_active_meta.setStyleSheet("color: #A0A6B8; font-size: 12px; background: transparent;")

        self.bar_progress = GradientProgressBar("#FF003C", "#FF365D", height=10)
        self.lbl_speed_eta = QLabel("0% · 0.0 MB/s · ETA: —")
        self.lbl_speed_eta.setStyleSheet("color: #F5F6FA; font-size: 12px; font-weight: 600; background: transparent;")

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self.btn_pause = QPushButton("Tạm dừng")
        self.btn_pause.setObjectName("ModelsBtn_secondary")
        self.btn_pause.setFixedHeight(30)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self.pause_current)

        self.btn_resume = QPushButton("Tiếp tục")
        self.btn_resume.setObjectName("ModelsBtn_secondary")
        self.btn_resume.setFixedHeight(30)
        self.btn_resume.setEnabled(False)
        self.btn_resume.clicked.connect(self.resume_current)

        self.btn_cancel = QPushButton("Hủy tải")
        self.btn_cancel.setObjectName("ModelsBtn_danger")
        self.btn_cancel.setFixedHeight(30)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_current)

        self.btn_retry = QPushButton("Thử lại")
        self.btn_retry.setObjectName("ModelsBtn_primary")
        self.btn_retry.setFixedHeight(30)
        self.btn_retry.setEnabled(False)
        self.btn_retry.clicked.connect(self.retry_last_failed)

        for b in (self.btn_pause, self.btn_resume, self.btn_cancel, self.btn_retry):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            ctrl_row.addWidget(b)

        ac_lay.addWidget(self.lbl_active_name)
        ac_lay.addWidget(self.lbl_active_meta)
        ac_lay.addWidget(self.bar_progress)
        ac_lay.addWidget(self.lbl_speed_eta)
        ac_lay.addLayout(ctrl_row)
        root.addWidget(active_card)

        # ---- THÔNG TIN HÀNG ĐỢI & Ổ CỨNG TRỐNG ----
        info_row = QHBoxLayout()
        self.lbl_queue_cnt = QLabel("Đang chờ: 0 model")
        self.lbl_queue_cnt.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 600;")
        self.lbl_disk_free = QLabel("")
        self.lbl_disk_free.setStyleSheet("color: #25D695; font-size: 12px; font-weight: 600;")
        info_row.addWidget(self.lbl_queue_cnt, 1)
        info_row.addWidget(self.lbl_disk_free)
        root.addLayout(info_row)

        lbl_q = QLabel("Hàng đợi tải xuống")
        lbl_q.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 700;")
        root.addWidget(lbl_q)
        self.list_queue = QListWidget()
        self.list_queue.setObjectName("DlList")
        self.list_queue.setMaximumHeight(130)
        root.addWidget(self.list_queue)

        lbl_h = QLabel("Lịch sử tải gần đây")
        lbl_h.setStyleSheet("color: #F5F6FA; font-size: 13px; font-weight: 700;")
        root.addWidget(lbl_h)
        self.list_history = QListWidget()
        self.list_history.setObjectName("DlList")
        root.addWidget(self.list_history, 1)

        # ---- FOOTER ----
        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_dir = QPushButton("  Mở thư mục")
        btn_dir.setObjectName("ModelsBtn_secondary")
        btn_dir.setIcon(make_svg_icon("folder_open", "#F5F6FA", 14))
        btn_dir.setFixedHeight(34)
        btn_dir.clicked.connect(self._open_models_dir)

        btn_clr = QPushButton("Xóa lịch sử")
        btn_clr.setObjectName("ModelsBtn_secondary")
        btn_clr.setFixedHeight(34)
        btn_clr.clicked.connect(self._clear_history)

        foot.addWidget(btn_dir, 1)
        foot.addWidget(btn_clr)
        root.addLayout(foot)

        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(250)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc.activated.connect(self.close_drawer)

        self._refresh_disk_and_history()
        self.hide()

    # ------------------------------------------------------------------
    # HÀNG ĐỢI TẢI XUỐNG TỰ ĐỘNG
    # ------------------------------------------------------------------
    def enqueue(self, model_id: str, hf_token: str = "", force_update: bool = False) -> None:
        if model_id == self._active_id or any(mid == model_id for mid, _, _ in self._queue):
            show_toast(self.parentWidget(), f"Model '{model_id}' đã có trong hàng đợi tải.", "info")
            return
        self._queue.append((model_id, hf_token, force_update))
        self._persist_queue()
        self._refresh_queue_ui()
        if not self._active_id:
            self._start_next()

    def enqueue_many(self, model_ids: list[str], force_update: bool = False) -> None:
        for mid in model_ids:
            if mid != self._active_id and not any(x == mid for x, _, _ in self._queue):
                self._queue.append((mid, "", force_update))
        self._persist_queue()
        self._refresh_queue_ui()
        if not self._active_id and self._queue:
            self._start_next()

    def _persist_queue(self) -> None:
        ids = ([self._active_id] if self._active_id else []) + [m for m, _, _ in self._queue]
        self.center.save_pending_queue(ids)
        self.queue_changed.emit(len(ids))

    def _start_next(self) -> None:
        if self._active_id or not self._queue:
            self._refresh_queue_ui()
            return
        model_id, hf_token, force_update = self._queue.pop(0)
        self._active_id = model_id
        self._control = TaskControl()
        entry = self.center.get_model(model_id)
        name = entry.name if entry else model_id
        src = entry.source if entry else "Official"
        ver = entry.version if entry else "1.0"

        self.lbl_active_name.setText(name)
        self.lbl_active_meta.setText(f"Nguồn: {src} · Phiên bản: {ver} · Đang kết nối...")
        self.bar_progress.set_value(2.0)
        self.bar_progress.set_shimmer(True)
        self.btn_pause.setEnabled(True)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.btn_retry.setEnabled(False)
        self._persist_queue()
        self._refresh_queue_ui()

        th = QThread()
        worker = _DownloadQueueWorker(self.center, model_id, hf_token, force_update, self._control)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        result_holder: list[ModelInstallResult] = []

        def _on_prog(ev: DownloadProgressEvent) -> None:
            self.bar_progress.set_value(ev.percent)
            dl_mb = ev.downloaded_bytes / (1024 * 1024)
            tot_mb = ev.total_bytes / (1024 * 1024)
            eta_txt = f"{int(ev.eta_seconds)}s" if ev.eta_seconds > 0 else "—"
            self.lbl_active_meta.setText(ev.message)
            self.lbl_speed_eta.setText(f"{ev.percent:.0f}% · {dl_mb:.1f}/{tot_mb:.1f} MB · {ev.speed_mbps:.1f} MB/s · ETA: {eta_txt}")
            self.model_progress.emit(ev)

        def _on_worker_done(res: ModelInstallResult) -> None:
            result_holder.append(res)
            if th.isRunning():
                th.quit()

        def _on_thread_done() -> None:
            pair = (th, worker)
            if pair in self._live_threads:
                self._live_threads.remove(pair)
            worker.deleteLater()
            th.deleteLater()

            self._active_id = ""
            self._control = None
            self.bar_progress.set_shimmer(False)
            self.btn_pause.setEnabled(False)
            self.btn_resume.setEnabled(False)
            self.btn_cancel.setEnabled(False)

            res = result_holder[0] if result_holder else ModelInstallResult(False, model_id, "failed", message="Tác vụ đã dừng.")
            if res.ok:
                self.bar_progress.set_value(100.0)
                self.lbl_active_meta.setText(res.message)
                self.lbl_speed_eta.setText("100% · Hoàn tất & Đã xác minh")
                show_toast(self.parentWidget(), res.message, "success")
            else:
                self._last_failed = (model_id, hf_token, force_update)
                self.btn_retry.setEnabled(True)
                self.lbl_active_meta.setText(res.message)
                show_toast(self.parentWidget(), res.message, "error")

            self._persist_queue()
            self._refresh_disk_and_history()
            self.model_finished.emit(res)
            self._start_next()

        worker.progress.connect(_on_prog)
        worker.finished.connect(_on_worker_done)
        th.finished.connect(_on_thread_done)
        self._live_threads.append((th, worker))
        th.start()

    def pause_current(self) -> None:
        if self._control is not None:
            self._control.request_pause()
            self.btn_pause.setEnabled(False)
            self.btn_resume.setEnabled(True)
            self.bar_progress.set_shimmer(False)
            self.lbl_active_meta.setText("Đã tạm dừng tải xuống...")

    def resume_current(self) -> None:
        if self._control is not None:
            self._control.resume()
            self.btn_pause.setEnabled(True)
            self.btn_resume.setEnabled(False)
            self.bar_progress.set_shimmer(True)
            self.lbl_active_meta.setText("Tiếp tục tải xuống...")

    def cancel_current(self) -> None:
        if self._control is not None:
            self._control.request_cancel()
            self.lbl_active_meta.setText("Đang hủy tải...")

    def retry_last_failed(self) -> None:
        if self._last_failed is not None:
            mid, tok, force = self._last_failed
            self._last_failed = None
            self.btn_retry.setEnabled(False)
            self.enqueue(mid, hf_token=tok, force_update=force)

    def _refresh_queue_ui(self) -> None:
        self.lbl_queue_cnt.setText(f"Đang chờ: {len(self._queue)} model")
        self.list_queue.clear()
        for mid, _, _ in self._queue:
            e = self.center.get_model(mid)
            txt = f"{e.name} (~{e.size_mb:.0f} MB)" if e else mid
            self.list_queue.addItem(QListWidgetItem(txt))
        self._refresh_disk_and_history()

    def _refresh_disk_and_history(self) -> None:
        try:
            du = shutil.disk_usage(str(self.center.models_root))
            self.lbl_disk_free.setText(f"Ổ đĩa trống: {du.free / (1024**3):.1f} GB")
        except Exception:
            self.lbl_disk_free.setText("")

        self.list_history.clear()
        for h in self.center.load_history()[:15]:
            st = h.get("status", "")
            mark = "✓" if "thành" in st.lower() else "✗"
            self.list_history.addItem(QListWidgetItem(f"{mark} {h.get('model_name', '')} · {h.get('action', '')}"))

    def _open_models_dir(self) -> None:
        self.center.models_root.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(self.center.models_root.resolve()))  # type: ignore[attr-defined]

    def _clear_history(self) -> None:
        self.center.clear_history()
        self._refresh_disk_and_history()

    # ------------------------------------------------------------------
    # SLIDE ANIMATION 250ms
    # ------------------------------------------------------------------
    def open_drawer(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self._refresh_disk_and_history()
        pw, ph = parent.width(), parent.height()
        dw = min(self._drawer_w, max(320, int(pw * 0.46)))
        self.setFixedSize(dw, max(260, ph))
        self.raise_()
        self.show()
        self._is_open = True
        end_pos = QPoint(pw - dw, 0)
        if is_reduced_motion():
            self.move(end_pos)
            return
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.setStartValue(QPoint(pw + 12, 0))
        self._anim.setEndValue(end_pos)
        self._anim.start()

    def close_drawer(self) -> None:
        if not self._is_open:
            return
        self._is_open = False
        parent = self.parentWidget()
        if parent is None or is_reduced_motion():
            self.hide()
            return
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(parent.width() + 16, 0))
        self._anim.finished.connect(self.hide)
        self._anim.start()

    def sync_geometry(self) -> None:
        parent = self.parentWidget()
        if parent is None or not self._is_open:
            return
        pw, ph = parent.width(), parent.height()
        dw = min(self._drawer_w, max(320, int(pw * 0.46)))
        self.setFixedSize(dw, max(260, ph))
        self.move(pw - dw, 0)
