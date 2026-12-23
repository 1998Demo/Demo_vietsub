from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.offline_translate_manager import (
    OfflineModelEvaluation,
    OfflineTranslationManager,
)
from core.resource_manager import detect_hardware_profile
from core.task_queue import TaskCancelledError, TaskControl
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager


class _OfflineModelWorker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(bool, str)

    def __init__(self, fn: Any, control: TaskControl) -> None:
        super().__init__()
        self._fn = fn
        self._control = control

    def run(self) -> None:
        try:
            ok, msg = self._fn(self._control, lambda c, t, m: self.progress.emit(c, t, m))
            self.finished.emit(bool(ok), str(msg))
        except TaskCancelledError:
            self.finished.emit(False, "Đã hủy tác vụ theo yêu cầu.")
        except Exception as exc:
            self.finished.emit(False, str(exc))


class OfflineTranslateCenterDialog(QDialog):
    """AI MODEL CENTER — Quản lý 8 Model Dịch thuật AI Offline (Ollama · Hugging Face · GGUF)."""

    _retiring: list[tuple[QThread, QObject]] = []

    def __init__(self, models_root: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mgr = OfflineTranslationManager(models_root=models_root or Path("models"))
        self._hw = detect_hardware_profile()
        self._all_evals: list[OfflineModelEvaluation] = []
        self._visible_evals: list[OfflineModelEvaluation] = []
        self._active_thread: QThread | None = None
        self._control: TaskControl | None = None
        self.selected_ollama_tag: str = ""

        self.setWindowTitle("AI MODEL CENTER — 8 Model Dịch Thuật AI Offline (Demo98 VietSub)")
        self.resize(1220, 640)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        # Header phần cứng thực tế
        top = QHBoxLayout()
        self.lbl_hw = QLabel(
            f"<b>Dịch thuật AI Offline (8 Model)</b> · "
            f"<span style='color:#A1A1AA;'>GPU: {self._hw.gpu_name} ({self._hw.vram_total_gb:.1f} GB VRAM) · "
            f"RAM: {self._hw.ram_available_gb:.1f}/{self._hw.ram_total_gb:.1f} GB</span>"
        )
        top.addWidget(self.lbl_hw, 1)

        self.cmb_filter = QComboBox()
        for code, lbl in (
            ("all", "Tất cả (8 model)"),
            ("installed", "Đã cài đặt"),
            ("not_installed", "Chưa cài đặt"),
            ("recommended", "Phù hợp cấu hình máy"),
            ("ollama", "Backend: Ollama"),
            ("huggingface", "Backend: Hugging Face"),
            ("gguf", "Backend: GGUF"),
        ):
            self.cmb_filter.addItem(lbl, code)
        self.cmb_filter.currentIndexChanged.connect(self._apply_filter)
        top.addWidget(self.cmb_filter)

        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("Tìm theo tên model, nhà phát triển...")
        self.edt_search.setFixedWidth(220)
        self.edt_search.textChanged.connect(self._apply_filter)
        top.addWidget(self.edt_search)
        lay.addLayout(top)

        # Thanh nút thao tác
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.btn_pull = QPushButton(" Tải & Cài đặt (Ollama)")
        self.btn_pull.setProperty("primary", True)
        self.btn_pull.setIcon(make_svg_icon("cloud_download", "#FFFFFF", 15))
        self.btn_pull.clicked.connect(self._download_selected)

        self.btn_bench = QPushButton(" Dịch thử & Benchmark")
        self.btn_bench.setIcon(make_svg_icon("gauge", "#E4E4E7", 15))
        self.btn_bench.clicked.connect(self._benchmark_selected)

        self.btn_import_gguf = QPushButton(" Nhập file GGUF...")
        self.btn_import_gguf.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        self.btn_import_gguf.clicked.connect(self._import_gguf)

        self.btn_rescan = QPushButton(" Quét máy & Làm mới")
        self.btn_rescan.setIcon(make_svg_icon("refresh_cw", "#E4E4E7", 15))
        self.btn_rescan.clicked.connect(self.refresh_list)

        self.btn_cancel = QPushButton(" Hủy tải")
        self.btn_cancel.setProperty("danger", True)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_active)

        self.btn_open_dir = QPushButton(" Mở thư mục")
        self.btn_open_dir.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        self.btn_open_dir.clicked.connect(self._open_dir)

        for b in (self.btn_pull, self.btn_bench, self.btn_import_gguf, self.btn_rescan, self.btn_cancel, self.btn_open_dir):
            b.setFixedHeight(34)
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)

        # Thanh tiến trình tải thực tế
        prog_row = QHBoxLayout()
        self.lbl_prog = QLabel("Sẵn sàng.")
        self.lbl_prog.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setFixedWidth(280)
        self.prog_bar.setVisible(False)
        prog_row.addWidget(self.lbl_prog, 1)
        prog_row.addWidget(self.prog_bar)
        lay.addLayout(prog_row)

        # Bảng 12 cột
        self.table = QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels([
            "STT",
            "Tên model",
            "Nhà phát triển",
            "Backend",
            "Phiên bản",
            "Quant",
            "Dung lượng",
            "RAM",
            "VRAM",
            "Trạng thái",
            "Tương thích máy",
            "Mô tả chức năng",
        ])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 38)
        self.table.setColumnWidth(1, 200)
        self.table.setColumnWidth(2, 115)
        self.table.setColumnWidth(3, 85)
        self.table.setColumnWidth(4, 65)
        self.table.setColumnWidth(5, 85)
        self.table.setColumnWidth(6, 78)
        self.table.setColumnWidth(7, 52)
        self.table.setColumnWidth(8, 56)
        self.table.setColumnWidth(9, 130)
        self.table.setColumnWidth(10, 185)
        apply_dark_table_theme(self.table, get_theme_manager().tokens())
        lay.addWidget(self.table, 1)

        bot = QHBoxLayout()
        btn_use = QPushButton(" Chọn sử dụng model này")
        btn_use.setProperty("primary", True)
        btn_use.setFixedHeight(34)
        btn_use.clicked.connect(self._use_selected)
        btn_close = QPushButton("Đóng")
        btn_close.setFixedHeight(34)
        btn_close.clicked.connect(self.close)
        bot.addStretch(1)
        bot.addWidget(btn_use)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self.refresh_list()

    def refresh_list(self) -> None:
        self._all_evals = self.mgr.list_evaluations(
            vram_gb=self._hw.vram_total_gb,
            ram_gb=self._hw.ram_total_gb,
        )
        self._apply_filter()

    def _apply_filter(self) -> None:
        fcode = str(self.cmb_filter.currentData() or "all")
        q = self.edt_search.text().strip().lower()
        out: list[OfflineModelEvaluation] = []
        for ev in self._all_evals:
            s = ev.spec
            if fcode == "installed" and not ev.installed:
                continue
            elif fcode == "not_installed" and ev.installed:
                continue
            elif fcode == "recommended" and not ev.compat_label.startswith("✓"):
                continue
            elif fcode in ("ollama", "huggingface", "gguf") and s.backend != fcode:
                continue
            if q and q not in f"{s.name} {s.developer} {s.tag_or_repo} {s.description}".lower():
                continue
            out.append(ev)

        dot_map = {"gray": "⚪", "blue": "🔵", "yellow": "🟡", "green": "🟢", "orange": "🟠", "red": "🔴"}
        self._visible_evals = out
        self.table.setRowCount(0)
        for idx, ev in enumerate(out, start=1):
            r = self.table.rowCount()
            self.table.insertRow(r)
            s = ev.spec
            sz = f"{s.size_mb:.0f} MB" if s.size_mb > 0 else "Chưa xác minh"
            vals = (
                str(idx),
                s.name,
                s.developer,
                s.backend.upper(),
                s.version,
                s.quantization,
                sz,
                f"{s.min_ram_gb:.0f}GB",
                f"{s.min_vram_gb:.1f}GB",
                f"{dot_map.get(ev.status_dot, '⚪')} {ev.status_label}",
                ev.compat_label,
                f"{s.description} [{ev.note}]",
            )
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(f"{s.name} ({s.tag_or_repo})\nGiấy phép: {s.license_name}\n{s.description}\n{ev.note}")
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, it)

    def _selected_eval(self) -> OfflineModelEvaluation | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._visible_evals):
            return self._visible_evals[row]
        return None

    def _run_bg_task(self, title: str, fn: Any) -> None:
        if self._active_thread is not None and self._active_thread.isRunning():
            QMessageBox.information(self, "Đang xử lý", "Đang có tác vụ chạy nền. Vui lòng chờ hoàn tất.")
            return
        self._control = TaskControl()
        self.btn_pull.setEnabled(False)
        self.btn_bench.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.prog_bar.setVisible(True)
        self.prog_bar.setValue(0)
        self.lbl_prog.setText(title)

        th = QThread()
        worker = _OfflineModelWorker(fn, self._control)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        holder: list[tuple[bool, str]] = []
        worker.progress.connect(lambda c, t, m: (self.prog_bar.setValue(max(0, min(100, int(c)))), self.lbl_prog.setText(m)))

        def _w_done(ok: bool, msg: str) -> None:
            holder.append((ok, msg))
            if th.isRunning():
                th.quit()

        def _t_done() -> None:
            pair = (th, worker)
            if pair in OfflineTranslateCenterDialog._retiring:
                OfflineTranslateCenterDialog._retiring.remove(pair)
            if self._active_thread is th:
                self._active_thread = None
                self._control = None
            worker.deleteLater()
            th.deleteLater()
            self.btn_pull.setEnabled(True)
            self.btn_bench.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.prog_bar.setVisible(False)
            ok, msg = holder[0] if holder else (False, "Tác vụ đã dừng.")
            self.lbl_prog.setText(msg)
            self.refresh_list()
            QMessageBox.information(self, "Hoàn tất", msg) if ok else QMessageBox.warning(self, "Thông báo", msg)

        worker.finished.connect(_w_done)
        th.finished.connect(_t_done)
        OfflineTranslateCenterDialog._retiring.append((th, worker))
        self._active_thread = th
        th.start()

    def _download_selected(self) -> None:
        ev = self._selected_eval()
        if ev is None:
            QMessageBox.information(self, "Chưa chọn model", "Vui lòng chọn một model trong bảng.")
            return
        s = ev.spec
        if not s.source_verified:
            QMessageBox.warning(
                self,
                "Chưa xác minh nguồn tải",
                f"Model '{s.name}' chưa xác minh nguồn tải tự động.\nBạn có thể bấm 'Nhập file GGUF...' nếu đã tải file trọng số từ nguồn chính thức.",
            )
            return
        if s.backend != "ollama":
            QMessageBox.information(
                self,
                f"Backend {s.backend.upper()}",
                f"Model '{s.name}' ({s.tag_or_repo}) sử dụng Hugging Face Transformers.\n"
                "Hãy đảm bảo đã cài `torch` + `transformers` và tải repo chính thức từ Hugging Face.",
            )
            return
        cli_ok, api_ok, _ = self.mgr.check_ollama_status()
        if not api_ok:
            QMessageBox.warning(
                self,
                "Ollama chưa chạy",
                "Không kết nối được dịch vụ Ollama cục bộ (127.0.0.1:11434).\n"
                "Hãy cài đặt Ollama từ https://ollama.com hoặc khởi động Ollama trong mục 'Kết nối nhà cung cấp'.",
            )
            return
        self._run_bg_task(
            f"Đang tải {s.tag_or_repo} qua Ollama...",
            lambda ctrl, prog: self.mgr.pull_ollama_model(s.tag_or_repo, control=ctrl, on_progress=prog),
        )

    def _benchmark_selected(self) -> None:
        ev = self._selected_eval()
        if ev is None:
            return
        if not ev.installed or ev.spec.backend != "ollama":
            QMessageBox.information(self, "Benchmark Model", "Hãy chọn một model Ollama đã cài đặt để chạy dịch thử & Benchmark.")
            return

        def _work(_ctrl, prog):
            prog(25, 100, f"Đang chạy dịch thử 2 câu mẫu với {ev.spec.tag_or_repo}...")
            res = self.mgr.benchmark_ollama_model(ev.spec.tag_or_repo, strip_think=ev.spec.strip_think)
            prog(100, 100, "Hoàn tất Benchmark.")
            if not res.ok:
                return False, f"Benchmark lỗi: {res.error}"
            return True, (
                f"Model: {res.model_name}\n"
                f"• Khởi tạo: {res.init_sec}s · Thời gian dịch: {res.translate_sec}s\n"
                f"• Tốc độ: {res.lines_per_min} câu/phút · Thành công: {res.success_rate_pct:.0f}%\n\n"
                f"Bản dịch mẫu:\n{res.sample_output}"
            )

        self._run_bg_task(f"Đang Benchmark {ev.spec.tag_or_repo}...", _work)

    def _import_gguf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file trọng số GGUF", "", "GGUF Model (*.gguf)")
        if not path:
            return
        ev = self._selected_eval()
        mid = ev.spec.id if ev else "hy-mt3-7b"
        try:
            dest = self.mgr.import_gguf_file(Path(path), model_id=mid)
            self.refresh_list()
            QMessageBox.information(self, "Đã nhập GGUF", f"Đã lưu trọng số GGUF tại:\n{dest}")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập GGUF", str(exc))

    def _cancel_active(self) -> None:
        if self._control is not None:
            self._control.request_cancel()

    def _open_dir(self) -> None:
        d = self.mgr.models_root / "translation"
        d.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(d))  # type: ignore[attr-defined]

    def _use_selected(self) -> None:
        ev = self._selected_eval()
        if ev is None:
            return
        if not ev.installed:
            QMessageBox.warning(self, "Chưa cài đặt", f"Model '{ev.spec.name}' chưa được cài đặt trên máy.")
            return
        self.selected_ollama_tag = ev.spec.tag_or_repo
        self.accept()
