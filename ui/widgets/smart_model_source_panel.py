from __future__ import annotations

import threading
import webbrowser
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.auto_source_manager import ModelSourceManager, OllamaProvider, SmartModelRecord
from core.resource_manager.hardware import HARDWARE_COMPAT_LABELS
from core.task_queue import TaskCancelledError, TaskControl
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme


class SmartModelSourcePanel(QWidget):
    """Bảng 9 cột chuẩn Demo98 VietSub (Đen – Đỏ – Trắng) kết nối trực tiếp Ollama / Hugging Face / GitHub."""

    model_selected_for_use = Signal(str, str)  # (provider, model_id)
    models_updated = Signal()
    # Signal nội bộ đảm bảo 100% cập nhật giao diện trên GUI Main Thread (QueuedConnection)
    _bg_progress_sig = Signal(float, int, int, float, str)
    _bg_done_sig = Signal(int, bool, object, str)

    def __init__(self, source_mgr: ModelSourceManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mgr = source_mgr
        self._bg_callbacks: dict[int, Any] = {}
        self._bg_seq: int = 0
        self._active_control: TaskControl | None = None
        self._selected_model_id: str = ""

        queued = Qt.ConnectionType.QueuedConnection
        self._bg_progress_sig.connect(self._on_progress_event, queued)
        self._bg_done_sig.connect(self._on_bg_done, queued)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # Thanh trên: Trạng thái kết nối các nguồn & nút thao tác
        top = QFrame()
        top.setStyleSheet("QFrame { background-color: #14141A; border: 1px solid #2A2A34; border-radius: 10px; }")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(8)

        self.lbl_source_status = QLabel("Sẵn sàng kết nối nguồn chính thức (Ollama · Hugging Face · GitHub).")
        self.lbl_source_status.setStyleSheet("color: #D4D4D8; font-size: 11.5px; border: none; background: transparent;")
        tl.addWidget(self.lbl_source_status, 1)

        self.btn_check_sources = QPushButton(" Kiểm tra nguồn & Phiên bản")
        self.btn_check_sources.setIcon(make_svg_icon("refresh_cw", "#FFFFFF", 14))
        self.btn_check_sources.setStyleSheet(
            "QPushButton { background-color: #FF0033; color: #FFFFFF; border: none; border-radius: 7px; "
            "padding: 6px 12px; font-size: 11.5px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FF2A55; }"
        )
        self.btn_check_sources.clicked.connect(self.check_sources_async)
        tl.addWidget(self.btn_check_sources)

        self.btn_install_ollama = QPushButton(" Cài Ollama")
        self.btn_install_ollama.setIcon(make_svg_icon("download", "#D4D4D8", 14))
        self.btn_install_ollama.setStyleSheet(
            "QPushButton { background-color: #1E1E28; color: #F5F5F7; border: 1px solid #30303D; "
            "border-radius: 7px; padding: 6px 10px; font-size: 11.5px; font-weight: 600; }"
            "QPushButton:hover { border-color: #FF0033; }"
        )
        self.btn_install_ollama.clicked.connect(self._confirm_install_ollama)
        tl.addWidget(self.btn_install_ollama)

        root.addWidget(top)

        # Thanh tiến trình tải thực tế
        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.setVisible(False)
        self.lbl_prog_detail = QLabel("")
        self.lbl_prog_detail.setStyleSheet("color: #22D3EE; font-size: 11px;")
        self.btn_cancel_dl = QPushButton("Hủy tải")
        self.btn_cancel_dl.setVisible(False)
        self.btn_cancel_dl.setStyleSheet(
            "QPushButton { background: rgba(239,68,68,0.2); color: #FCA5A5; border: 1px solid #EF4444; border-radius: 5px; padding: 2px 8px; font-size: 11px; }"
        )
        self.btn_cancel_dl.clicked.connect(self._cancel_active_download)
        prog_row.addWidget(self.progress_bar, 1)
        prog_row.addWidget(self.lbl_prog_detail)
        prog_row.addWidget(self.btn_cancel_dl)
        root.addLayout(prog_row)

        # Bố cục chính: Bảng 9 cột (trái) + Bảng chi tiết trượt bên phải
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(5)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "Chọn",
            "Tên tài nguyên",
            "Nhà cung cấp",
            "Phiên bản hiện tại",
            "Phiên bản khả dụng",
            "Dung lượng",
            "RAM / VRAM",
            "Trạng thái",
            "Thao tác",
        ])
        apply_dark_table_theme(self.table)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 44)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col, w in ((2, 108), (3, 108), (4, 118), (5, 86), (6, 124), (7, 132), (8, 220)):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(col, w)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        splitter.addWidget(self.table)

        # Bảng chi tiết bên phải
        detail_box = QFrame()
        detail_box.setMinimumWidth(260)
        detail_box.setMaximumWidth(360)
        detail_box.setStyleSheet("QFrame { background-color: #131319; border: 1px solid #2A2A34; border-radius: 10px; }")
        dl = QVBoxLayout(detail_box)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(8)
        self.lbl_detail_title = QLabel("<b>Chi tiết Model</b>")
        self.lbl_detail_title.setStyleSheet("font-size: 13px; color: #FFFFFF; border: none;")
        dl.addWidget(self.lbl_detail_title)
        self.txt_detail = QTextEdit()
        self.txt_detail.setReadOnly(True)
        self.txt_detail.setStyleSheet(
            "QTextEdit { background-color: #0B0B0F; color: #D4D4D8; border: 1px solid #252530; border-radius: 7px; font-size: 11.5px; padding: 6px; }"
        )
        dl.addWidget(self.txt_detail, 1)

        btn_open_url = QPushButton(" Mở nguồn chính thức")
        btn_open_url.setIcon(make_svg_icon("link", "#22D3EE", 14))
        btn_open_url.setStyleSheet(
            "QPushButton { background-color: #1A1A24; color: #22D3EE; border: 1px solid #2A2A38; border-radius: 6px; padding: 6px; font-size: 11.5px; }"
            "QPushButton:hover { border-color: #22D3EE; }"
        )
        btn_open_url.clicked.connect(self._open_selected_official_url)
        dl.addWidget(btn_open_url)
        splitter.addWidget(detail_box)
        splitter.setSizes([900, 300])
        root.addWidget(splitter, 1)

        self.refresh_table()

    def _run_bg(self, fn, on_done) -> None:
        """Chạy tác vụ mạng/tải model trên daemon thread và luôn trả kết quả về GUI Main Thread qua QueuedConnection."""
        self._bg_seq += 1
        tid = self._bg_seq
        self._bg_callbacks[tid] = on_done

        def _worker() -> None:
            try:
                res = fn(lambda pct, dl, tot, spd, msg: self._bg_progress_sig.emit(float(pct), int(dl), int(tot), float(spd), str(msg)))
                self._bg_done_sig.emit(tid, True, res, "")
            except TaskCancelledError:
                self._bg_done_sig.emit(tid, False, None, "Đã hủy tác vụ.")
            except Exception as exc:
                self._bg_done_sig.emit(tid, False, None, str(exc))

        threading.Thread(target=_worker, name=f"d98-source-bg-{tid}", daemon=True).start()

    def _on_bg_done(self, tid: int, ok: bool, res: object, err: str) -> None:
        cb = self._bg_callbacks.pop(tid, None)
        if cb is not None:
            try:
                cb(ok, res, err)
            except Exception as exc:
                self.lbl_prog_detail.setText(f"Lỗi cập nhật giao diện: {exc}")

    def _on_progress_event(self, pct: float, dl_bytes: int, tot_bytes: int, spd_mbps: float, msg: str) -> None:
        self.progress_bar.setVisible(True)
        self.btn_cancel_dl.setVisible(True)
        self.progress_bar.setValue(max(0, min(100, int(round(pct)))))
        dl_mb = dl_bytes / (1024 * 1024)
        tot_mb = tot_bytes / (1024 * 1024)
        size_txt = f"{dl_mb:.1f}/{tot_mb:.1f} MB" if tot_mb > 0 else f"{dl_mb:.1f} MB"
        spd_txt = f" · {spd_mbps:.1f} MB/s" if spd_mbps > 0 else ""
        self.lbl_prog_detail.setText(f"{msg} ({size_txt}{spd_txt})")

    def _cancel_active_download(self) -> None:
        if self._active_control is not None:
            self._active_control.cancel()

    def check_sources_async(self) -> None:
        self.btn_check_sources.setEnabled(False)
        self.lbl_source_status.setText("Đang kết nối Ollama local · Hugging Face API · GitHub API...")

        def _task(_prog):
            return self.mgr.check_all_sources(check_remote_hf=True, check_github_uvr=True)

        def _done(ok: bool, res: object, err: str) -> None:
            self.btn_check_sources.setEnabled(True)
            if ok and isinstance(res, dict):
                srcs = res.get("sources") or {}
                parts = []
                for k, v in srcs.items():
                    icon = "🟢" if v.get("ok") else "🔴"
                    parts.append(f"{icon} {k}: {v.get('message', '')}")
                self.lbl_source_status.setText("  |  ".join(parts))
            else:
                self.lbl_source_status.setText(f"🔴 Lỗi kiểm tra nguồn: {err}")
            self.refresh_table()

        self._run_bg(_task, _done)

    def refresh_table(self) -> None:
        records = list(self.mgr.records.values())
        self.table.setRowCount(len(records))
        for row, rec in enumerate(records):
            self.table.setRowHeight(row, 38)
            chk_wrap = QWidget()
            cl = QHBoxLayout(chk_wrap)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chk = QCheckBox()
            chk.setProperty("model_id", rec.id)
            cl.addWidget(chk)
            self.table.setCellWidget(row, 0, chk_wrap)

            it_name = QTableWidgetItem(rec.name)
            it_name.setData(Qt.ItemDataRole.UserRole, rec.id)
            self.table.setItem(row, 1, it_name)

            prov_label = {"ollama": "Ollama", "huggingface": "Hugging Face", "github": "GitHub"}.get(rec.provider, rec.provider)
            self.table.setItem(row, 2, QTableWidgetItem(prov_label))
            self.table.setItem(row, 3, QTableWidgetItem(rec.current_version))
            self.table.setItem(row, 4, QTableWidgetItem(rec.available_version))
            size_str = f"{rec.size_mb / 1024:.2f} GB" if rec.size_mb >= 1024 else f"{rec.size_mb:.0f} MB"
            self.table.setItem(row, 5, QTableWidgetItem(size_str))

            compat_lbl, compat_col = HARDWARE_COMPAT_LABELS.get(rec.compat_code, ("Chưa kiểm tra", "#94A3B8"))
            it_hw = QTableWidgetItem(f"{rec.min_ram_gb:.0f}G/{rec.min_vram_gb:.1f}G · {compat_lbl}")
            it_hw.setForeground(QColor(compat_col))
            it_hw.setToolTip(rec.compat_detail)
            self.table.setItem(row, 6, it_hw)

            st_map = {
                "ready": ("🟢 Sẵn sàng", "#22C55E"),
                "update_available": ("🟠 Có bản mới", "#F59E0B"),
                "downloading": ("🔵 Đang tải...", "#38BDF8"),
                "error": ("🔴 Lỗi", "#EF4444"),
                "not_installed": ("⚪ Chưa cài", "#94A3B8"),
            }
            st_txt, st_col = st_map.get(rec.status, ("Chưa kiểm tra", "#94A3B8"))
            it_st = QTableWidgetItem(st_txt)
            it_st.setForeground(QColor(st_col))
            self.table.setItem(row, 7, it_st)

            # Cột 9: Nút thao tác trực tiếp theo trạng thái thực tế
            act_box = QWidget()
            al = QHBoxLayout(act_box)
            al.setContentsMargins(2, 2, 2, 2)
            al.setSpacing(4)
            btn_qss = (
                "QPushButton { background-color: #1F1F2A; color: #F5F5F7; border: 1px solid #323242; "
                "border-radius: 5px; padding: 2px 7px; font-size: 10.5px; font-weight: 600; }"
                "QPushButton:hover { border-color: #FF0033; background-color: #2A1620; }"
            )
            if not rec.installed:
                b_dl = QPushButton("Tải xuống")
                b_dl.setStyleSheet(
                    "QPushButton { background-color: #FF0033; color: #FFFFFF; border: none; border-radius: 5px; padding: 2px 8px; font-size: 10.5px; font-weight: 700; }"
                    "QPushButton:hover { background-color: #FF2A55; }"
                )
                b_dl.clicked.connect(lambda _=False, mid=rec.id: self._download_one(mid))
                al.addWidget(b_dl)
            else:
                if rec.status == "update_available":
                    b_up = QPushButton("Cập nhật")
                    b_up.setStyleSheet(btn_qss)
                    b_up.clicked.connect(lambda _=False, mid=rec.id: self._download_one(mid))
                    al.addWidget(b_up)
                b_test = QPushButton("Dịch thử")
                b_test.setStyleSheet(btn_qss)
                b_test.clicked.connect(lambda _=False, mid=rec.id: self._test_translate_one(mid))
                al.addWidget(b_test)

                b_use = QPushButton("Sử dụng")
                b_use.setStyleSheet(
                    "QPushButton { background-color: rgba(34,197,94,0.2); color: #4ADE80; border: 1px solid #22C55E; border-radius: 5px; padding: 2px 7px; font-size: 10.5px; font-weight: 700; }"
                )
                b_use.clicked.connect(lambda _=False, r=rec: self.model_selected_for_use.emit(r.provider, r.id))
                al.addWidget(b_use)

            b_det = QPushButton("Chi tiết")
            b_det.setStyleSheet(btn_qss)
            b_det.clicked.connect(lambda _=False, r=rec: self._show_record_detail(r))
            al.addWidget(b_det)
            self.table.setCellWidget(row, 8, act_box)

    def _on_row_selected(self) -> None:
        items = self.table.selectedItems()
        if not items:
            return
        row = items[0].row()
        it = self.table.item(row, 1)
        if it:
            mid = str(it.data(Qt.ItemDataRole.UserRole) or "")
            rec = self.mgr.records.get(mid)
            if rec:
                self._show_record_detail(rec)

    def _show_record_detail(self, rec: SmartModelRecord) -> None:
        self._selected_model_id = rec.id
        self.lbl_detail_title.setText(f"<b>{rec.name}</b>")
        lines = [
            f"• Model ID / Tag: {rec.repo_or_tag}",
            f"• Nhà cung cấp: {rec.provider.upper()}",
            f"• Quantization: {rec.quantization or '—'}",
            f"• Phiên bản hiện tại: {rec.current_version}",
            f"• Phiên bản khả dụng: {rec.available_version}",
            f"• Giấy phép: {rec.license or 'Xem tại nguồn chính thức'}",
            f"• Tương thích phần cứng: {rec.compat_label}",
            f"  ({rec.compat_detail})",
            f"• Mô tả: {rec.description}",
            f"• Nguồn chính thức: {rec.official_url}",
        ]
        if rec.local_path:
            lines.append(f"• Thư mục cục bộ: {rec.local_path}")
        if rec.error_message:
            lines.append(f"• Lỗi gần nhất: {rec.error_message}")
        self.txt_detail.setPlainText("\n".join(lines))

    def _open_selected_official_url(self) -> None:
        rec = self.mgr.records.get(self._selected_model_id)
        if rec and rec.official_url:
            webbrowser.open(rec.official_url)

    def _confirm_install_ollama(self) -> None:
        ans = QMessageBox.question(
            self,
            "Cài đặt Ollama Runtime",
            "Bạn có muốn mở trang tải chính thức của Ollama cho Windows để cài đặt runtime chạy model Offline (Qwen, Gemma, Llama, DeepSeek) không?\n\n"
            f"Nguồn chính thức: {OllamaProvider.OFFICIAL_DOWNLOAD_URL}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            webbrowser.open(OllamaProvider.OFFICIAL_DOWNLOAD_URL)

    def _download_one(self, model_id: str) -> None:
        control = TaskControl()
        self._active_control = control
        self.progress_bar.setVisible(True)
        self.btn_cancel_dl.setVisible(True)
        self.progress_bar.setValue(0)
        self.lbl_prog_detail.setText(f"Đang kết nối tải {model_id}...")

        def _task(prog_cb):
            return self.mgr.download_model(model_id, on_progress=prog_cb, control=control)

        def _done(ok: bool, res: object, err: str) -> None:
            self._active_control = None
            self.btn_cancel_dl.setVisible(False)
            if ok:
                self.progress_bar.setValue(100)
                self.lbl_prog_detail.setText(f"Đã cài đặt & xác minh {model_id} thành công!")
                self.models_updated.emit()
            else:
                self.lbl_prog_detail.setText(f"Lỗi: {err}")
                QMessageBox.warning(self, "Không thể tải model", err)
            self.refresh_table()

        self._run_bg(_task, _done)

    def _test_translate_one(self, model_id: str) -> None:
        self.lbl_prog_detail.setText(f"Đang chạy dịch thử Offline bằng {model_id}...")

        def _task(_prog):
            return self.mgr.test_translate(model_id)

        def _done(ok: bool, res: object, err: str) -> None:
            if ok and isinstance(res, dict) and res.get("ok"):
                self.lbl_prog_detail.setText(f"Dịch thử OK ({res.get('latency_ms', 0):.0f}ms)")
                QMessageBox.information(
                    self,
                    f"Dịch thử thành công — {model_id}",
                    f"Câu gốc: Hello, welcome to Demo98 VietSub.\n"
                    f"Bản dịch Offline: {res.get('output', '')}\n"
                    f"Thời gian phản hồi: {res.get('latency_ms', 0):.0f} ms",
                )
            else:
                msg = res.get("message", err) if isinstance(res, dict) else err
                self.lbl_prog_detail.setText(f"Dịch thử lỗi: {msg}")
                QMessageBox.warning(self, "Dịch thử thất bại", str(msg))

        self._run_bg(_task, _done)
