from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.manual_ai_engine import (
    ManualAIController,
    ManualDubbingConfig,
    ManualErrorItem,
    ManualExtractConfig,
    ManualReviewConfig,
    ManualRunReport,
    ManualTranslateConfig,
    REVIEW_CRITERIA_OPTIONS,
    ReviewSuggestion,
    SOURCE_LANGUAGES,
    TARGET_LANGUAGES,
    TRANSLATE_ADVANCED_OPTIONS,
    TRANSLATION_STYLES,
    format_ms_compact,
    resolve_scope_indices,
)
from core.models import CharacterVoiceConfig, Segment
from core.task_queue import TaskCancelledError, TaskControl

_DIALOG_QSS = """
QDialog {
    background-color: #0D0E13;
    color: #F5F6FA;
}
QGroupBox {
    background-color: #13151C;
    border: 1px solid #262936;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 12px 10px 12px;
    font-weight: 700;
    font-size: 12px;
    color: #F5F6FA;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #FF486D;
}
QLabel {
    color: #E4E4EE;
    background: transparent;
}
QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
    background-color: #181A22;
    border: 1px solid #2C3040;
    border-radius: 7px;
    color: #F5F6FA;
    padding: 4px 8px;
    font-size: 12px;
}
QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #FF1744;
}
QCheckBox, QRadioButton {
    color: #E4E4EE;
    font-size: 12px;
    spacing: 6px;
    background: transparent;
}
QPushButton {
    background-color: #1A1D27;
    border: 1px solid #2E3242;
    border-radius: 8px;
    color: #F5F6FA;
    font-size: 12px;
    font-weight: 600;
    padding: 6px 14px;
    min-height: 28px;
}
QPushButton:hover {
    background-color: #252938;
    border-color: #FF486D;
}
QPushButton[primary="true"] {
    background-color: #FF1744;
    border: 1px solid #FF486D;
    color: #FFFFFF;
    font-weight: 700;
}
QPushButton[primary="true"]:hover {
    background-color: #FF335B;
}
QPushButton[danger="true"] {
    background-color: #2A1219;
    border: 1px solid #FF465D;
    color: #FFE4E6;
}
QTableWidget {
    background-color: #12141B;
    alternate-background-color: #161822;
    border: 1px solid #262936;
    border-radius: 8px;
    gridline-color: #222532;
    color: #F5F6FA;
    font-size: 11.5px;
}
QHeaderView::section {
    background-color: #1A1C26;
    color: #A5A8B8;
    font-weight: 700;
    font-size: 11px;
    padding: 5px 6px;
    border: none;
    border-bottom: 1px solid #2C3040;
}
QProgressBar {
    background-color: #23131A;
    border: none;
    border-radius: 5px;
    height: 10px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF1744, stop:1 #FF486D);
    border-radius: 5px;
}
"""


class _FnWorker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(bool, object, str)  # (ok, payload, error_msg)

    def __init__(self, fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.control = TaskControl()

    def run(self) -> None:
        try:
            res = self._fn(self.control, lambda c, t, m: self.progress.emit(int(c), max(1, int(t)), str(m)))
            self.finished.emit(True, res, "")
        except TaskCancelledError:
            self.finished.emit(False, None, "Đã hủy xử lý theo yêu cầu người dùng.")
        except Exception as exc:
            self.finished.emit(False, None, str(exc))


class ManualReportWidget(QFrame):
    """Thanh tiến trình màu đỏ + Bảng Tổng hợp thời gian chạy 4 cột (Bước · Trạng thái · Thời gian · Tỉ lệ) (§07)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("QFrame { background-color: #12131A; border: 1px solid #282B38; border-radius: 10px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        self.lbl_banner = QLabel("Sẵn sàng xử lý thủ công")
        self.lbl_banner.setStyleSheet("color: #F5F6FA; font-size: 12.5px; font-weight: 700; border: none;")
        self.lbl_pct = QLabel("0%")
        self.lbl_pct.setStyleSheet("color: #FF486D; font-family: Consolas, monospace; font-size: 12.5px; font-weight: 700; border: none;")
        hdr.addWidget(self.lbl_banner, 1)
        hdr.addWidget(self.lbl_pct)
        lay.addLayout(hdr)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(9)
        lay.addWidget(self.bar)

        self.lbl_stats = QLabel("")
        self.lbl_stats.setWordWrap(True)
        self.lbl_stats.setStyleSheet("color: #A5A8B8; font-size: 11px; border: none;")
        self.lbl_stats.setVisible(False)
        lay.addWidget(self.lbl_stats)

        self.tbl_steps = QTableWidget(0, 4)
        self.tbl_steps.setHorizontalHeaderLabels(["Bước", "Trạng thái", "Thời gian", "Tỉ lệ"])
        self.tbl_steps.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tbl_steps.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_steps.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_steps.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_steps.verticalHeader().setVisible(False)
        self.tbl_steps.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_steps.setMaximumHeight(185)
        self.tbl_steps.setVisible(False)
        lay.addWidget(self.tbl_steps)

    def set_running(self, cur: int, tot: int, msg: str) -> None:
        pct = int(round((max(0, cur) / max(1, tot)) * 100.0))
        self.bar.setValue(max(0, min(100, pct)))
        self.lbl_pct.setText(f"{pct}%")
        self.lbl_banner.setStyleSheet("color: #F5F6FA; font-size: 12.5px; font-weight: 700; border: none;")
        self.lbl_banner.setText(msg or "Đang xử lý...")

    def show_report(self, report: ManualRunReport) -> None:
        if report.state == "completed":
            self.bar.setValue(100)
            self.lbl_pct.setText("100%")
            self.lbl_banner.setStyleSheet("color: #26D7A0; font-size: 12.5px; font-weight: 700; border: none;")
            self.lbl_banner.setText("HOÀN TẤT – 100%")
        elif report.state == "partial":
            pct = int(round((report.success_count / max(1, report.total_selected)) * 100.0))
            self.bar.setValue(max(1, min(99, pct)))
            self.lbl_pct.setText(f"{pct}%")
            self.lbl_banner.setStyleSheet("color: #FFB648; font-size: 12.5px; font-weight: 700; border: none;")
            self.lbl_banner.setText("Hoàn thành một phần – Còn câu cần kiểm tra.")
        elif report.state == "cancelled":
            self.lbl_banner.setStyleSheet("color: #FFB648; font-size: 12.5px; font-weight: 700; border: none;")
            self.lbl_banner.setText("Đã hủy xử lý — Dữ liệu trước đó được bảo toàn.")
        else:
            self.lbl_banner.setStyleSheet("color: #FF465D; font-size: 12.5px; font-weight: 700; border: none;")
            self.lbl_banner.setText(report.summary_text or "Xử lý thất bại.")

        parts = [
            f"Đầu vào: {report.total_input}",
            f"Đã chọn: {report.total_selected}",
            f"Thành công: {report.success_count}",
            f"Lỗi: {report.error_count}",
            f"Bỏ qua: {report.skipped_count}",
            f"Model: {report.model_used or report.provider_used or '—'}",
            f"Thời gian: {report.elapsed_sec:.2f}s",
        ]
        if report.api_calls > 0:
            parts.append(f"Gọi API: {report.api_calls} lần")
        self.lbl_stats.setText("  ·  ".join(parts))
        self.lbl_stats.setVisible(True)

        if report.steps:
            self.tbl_steps.setRowCount(len(report.steps))
            for r, st in enumerate(report.steps):
                self.tbl_steps.setItem(r, 0, QTableWidgetItem(f"{r + 1}. {st.step_name}"))
                st_txt = f"{st.status}" + (f" ({st.detail})" if st.detail else "")
                self.tbl_steps.setItem(r, 1, QTableWidgetItem(st_txt))
                self.tbl_steps.setItem(r, 2, QTableWidgetItem(f"{st.duration_sec:.2f}s"))
                self.tbl_steps.setItem(r, 3, QTableWidgetItem(f"{st.ratio_pct:.1f}%"))
            self.tbl_steps.setVisible(True)


class _ManualBaseDialog(QDialog):
    """Khung chung quản lý trạng thái nút 6 chế độ (§15) và luồng nền non-blocking cho 5 cửa sổ AI thủ công."""

    def __init__(self, title: str, start_label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setStyleSheet(_DIALOG_QSS)
        self.setMinimumWidth(680)
        self._start_label = start_label
        self._ui_state = "idle"  # idle | running | paused | completed | partial | failed
        self._worker_thread: QThread | None = None
        self._worker: _FnWorker | None = None
        self._last_report: ManualRunReport | None = None

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(16, 14, 16, 14)
        self._root_layout.setSpacing(10)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 4, 0)
        self._body_layout.setSpacing(10)
        self._scroll.setWidget(self._body)
        self._root_layout.addWidget(self._scroll, 1)

        self.report_widget = ManualReportWidget()
        self._root_layout.addWidget(self.report_widget)

        # Hàng tùy chọn lưu mặc định + các nút điều khiển đúng trạng thái (§15)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.chk_save_default = QCheckBox("Lưu cấu hình làm mặc định")
        foot.addWidget(self.chk_save_default)
        foot.addStretch(1)

        self.btn_close = QPushButton("Đóng")
        self.btn_close.clicked.connect(self._on_close_clicked)

        self.btn_view_errors = QPushButton("Xem lỗi")
        self.btn_view_errors.setVisible(False)
        self.btn_view_errors.clicked.connect(self._show_error_details)

        self.btn_retry_failed = QPushButton("Chạy lại câu lỗi")
        self.btn_retry_failed.setVisible(False)
        self.btn_retry_failed.clicked.connect(self._on_retry_failed_clicked)

        self.btn_pause = QPushButton("Tạm dừng")
        self.btn_pause.setVisible(False)
        self.btn_pause.clicked.connect(self._on_pause_resume_clicked)

        self.btn_cancel = QPushButton("Hủy xử lý")
        self.btn_cancel.setProperty("danger", True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)

        self.btn_start = QPushButton(self._start_label)
        self.btn_start.setProperty("primary", True)
        self.btn_start.clicked.connect(self._on_start_clicked)

        for b in (self.btn_close, self.btn_view_errors, self.btn_retry_failed, self.btn_pause, self.btn_cancel, self.btn_start):
            foot.addWidget(b)
        self._root_layout.addLayout(foot)

    @property
    def ui_state(self) -> str:
        return self._ui_state

    def _set_button_state(self, state: str) -> None:
        self._ui_state = state
        self.btn_close.setVisible(state in ("idle", "completed", "partial", "failed"))
        self.btn_pause.setVisible(state in ("running", "paused"))
        self.btn_cancel.setVisible(state in ("running", "paused"))
        self.btn_view_errors.setVisible(state in ("partial", "failed"))
        self.btn_retry_failed.setVisible(state == "partial")
        self.btn_start.setVisible(state in ("idle", "completed", "partial", "failed"))

        if state == "running":
            self.btn_pause.setText("Tạm dừng")
        elif state == "paused":
            self.btn_pause.setText("Tiếp tục")
        elif state == "completed":
            self.btn_start.setText("Chạy lại")
        elif state == "failed":
            self.btn_view_errors.setText("Xem chi tiết")
            self.btn_start.setText("Thử lại")
        elif state == "partial":
            self.btn_view_errors.setText("Xem lỗi")
            self.btn_start.setText(self._start_label)
        else:
            self.btn_start.setText(self._start_label)

    def _start_background(
        self,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        on_done: Callable[[bool, Any, str], None],
    ) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        self._set_button_state("running")
        self.report_widget.set_running(1, 100, "Đang khởi tạo tác vụ...")
        th = QThread(self)
        wk = _FnWorker(fn)
        wk.moveToThread(th)
        th.started.connect(wk.run)
        wk.progress.connect(self.report_widget.set_running)

        def _fin(ok: bool, payload: Any, err: str) -> None:
            th.quit()
            th.wait(1500)
            wk.deleteLater()
            th.deleteLater()
            self._worker_thread = None
            self._worker = None
            on_done(ok, payload, err)

        wk.finished.connect(_fin)
        self._worker_thread = th
        self._worker = wk
        th.start()

    def _on_pause_resume_clicked(self) -> None:
        if self._worker is None:
            return
        if self._ui_state == "running":
            self._worker.control.pause()
            self._set_button_state("paused")
            self.report_widget.lbl_banner.setText("Đang tạm dừng — Nhấn Tiếp tục hoặc Hủy xử lý.")
        elif self._ui_state == "paused":
            self._worker.control.resume()
            self._set_button_state("running")

    def _on_cancel_clicked(self) -> None:
        if self._worker is not None:
            self._worker.control.cancel()
            self.report_widget.lbl_banner.setText("Đang hủy tác vụ an toàn...")

    def _on_close_clicked(self) -> None:
        # Đóng cửa sổ KHÔNG xóa kết quả đã xử lý, KHÔNG reset Timeline (§06 & §15)
        self.accept()

    def _show_error_details(self) -> None:
        if self._last_report is None:
            return
        lines = list(self._last_report.errors) + list(self._last_report.warnings)
        txt = "\n".join(lines[:40]) if lines else self._last_report.summary_text
        QMessageBox.information(self, "Chi tiết lỗi & cảnh báo", txt or "Không có lỗi nào.")

    def _on_start_clicked(self) -> None:
        raise NotImplementedError

    def _on_retry_failed_clicked(self) -> None:
        self._on_start_clicked()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker is not None and self._worker_thread is not None and self._worker_thread.isRunning():
            self._worker.control.cancel()
            self._worker_thread.quit()
            self._worker_thread.wait(1500)
        super().closeEvent(event)


# ======================================================================
# 1. CỬA SỔ TÁCH PHỤ ĐỀ THỦ CÔNG (§03)
# ======================================================================
class ManualExtractSubtitleDialog(_ManualBaseDialog):
    """Cửa sổ cấu hình Tách phụ đề thủ công — CHỈ đưa kết quả vào track S1, KHÔNG tự dịch."""

    def __init__(
        self,
        *,
        controller: ManualAIController,
        video_path: Path | None,
        output_dir: Path,
        video_duration_ms: int = 0,
        trim_range_ms: tuple[int, int] = (0, 0),
        config_manager: Any = None,
        on_result_committed: Callable[[list[Segment], ManualRunReport], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Tách phụ đề thủ công", "Bắt đầu tách phụ đề", parent)
        self.controller = controller
        self.video_path = Path(video_path) if video_path else None
        self.output_dir = Path(output_dir)
        self.video_duration_ms = max(0, int(video_duration_ms))
        self.trim_range_ms = trim_range_ms
        self.config_manager = config_manager
        self.on_result_committed = on_result_committed
        self.resize(700, 620)
        self._build_form()

    def _build_form(self) -> None:
        # Nhóm 1 — Nguồn dữ liệu
        g1 = QGroupBox("Nhóm 1 — Nguồn dữ liệu")
        f1 = QFormLayout(g1)
        self.cmb_source = QComboBox()
        vname = self.video_path.name if self.video_path else "Chưa chọn video"
        self.cmb_source.addItem(f"Video đang chọn ({vname})", "video")
        self.cmb_source.addItem("Track video (V1)", "video_track")
        self.cmb_source.addItem("Track âm thanh (A2)", "audio_track")
        f1.addRow("Nguồn:", self.cmb_source)

        rng_row = QHBoxLayout()
        self.rb_all = QRadioButton("Toàn bộ video")
        self.rb_sel = QRadioButton("Đoạn đang chọn")
        self.rb_time = QRadioButton("Khoảng thời gian")
        self.rb_all.setChecked(True)
        self._rng_grp = QButtonGroup(self)
        for rb in (self.rb_all, self.rb_sel, self.rb_time):
            self._rng_grp.addButton(rb)
            rng_row.addWidget(rb)
        f1.addRow("Phạm vi:", rng_row)

        t_row = QHBoxLayout()
        self.spn_start_s = QDoubleSpinBox()
        self.spn_start_s.setRange(0.0, max(3600.0, self.video_duration_ms / 1000.0))
        self.spn_start_s.setSuffix(" giây")
        self.spn_end_s = QDoubleSpinBox()
        self.spn_end_s.setRange(0.0, max(3600.0, self.video_duration_ms / 1000.0))
        self.spn_end_s.setValue(self.video_duration_ms / 1000.0 if self.video_duration_ms else 0.0)
        self.spn_end_s.setSuffix(" giây")
        t_row.addWidget(QLabel("Từ:"))
        t_row.addWidget(self.spn_start_s)
        t_row.addWidget(QLabel("Đến:"))
        t_row.addWidget(self.spn_end_s)
        f1.addRow("Từ / Đến:", t_row)
        self._body_layout.addWidget(g1)

        # Nhóm 2 — Phương pháp
        g2 = QGroupBox("Nhóm 2 — Phương pháp tách phụ đề")
        f2 = QFormLayout(g2)
        self.cmb_method = QComboBox()
        for code, lbl in (
            ("asr", "Nhận diện âm thanh ASR (Giọng nói)"),
            ("ocr", "Nhận diện chữ OCR trên khung hình"),
            ("embedded", "Đọc subtitle track có sẵn trong video"),
            ("import_srt", "Nhập tệp SRT có sẵn"),
            ("import_ass", "Nhập tệp ASS có sẵn"),
            ("asr_ocr", "Kết hợp ASR và OCR"),
        ):
            self.cmb_method.addItem(lbl, code)
        self.cmb_method.currentIndexChanged.connect(self._on_method_changed)
        f2.addRow("Phương pháp:", self.cmb_method)

        imp_row = QHBoxLayout()
        self.edt_import_file = QLineEdit()
        self.edt_import_file.setPlaceholderText("Chọn tệp .srt hoặc .ass...")
        self.btn_pick_file = QPushButton("Chọn tệp...")
        self.btn_pick_file.clicked.connect(self._pick_sub_file)
        imp_row.addWidget(self.edt_import_file, 1)
        imp_row.addWidget(self.btn_pick_file)
        self._imp_wrap = QWidget()
        self._imp_wrap.setLayout(imp_row)
        self._imp_wrap.setVisible(False)
        f2.addRow("Tệp phụ đề:", self._imp_wrap)
        self._body_layout.addWidget(g2)

        # Nhóm 3 — Model & Thiết bị
        g3 = QGroupBox("Nhóm 3 — Model nhận dạng thực tế && Thiết bị")
        f3 = QFormLayout(g3)
        self.cmb_model = QComboBox()
        for mid, mlbl in (
            ("faster-whisper:large-v3-turbo", "Faster-Whisper · large-v3-turbo (Tối ưu RTX / Đa ngôn ngữ)"),
            ("faster-whisper:medium", "Faster-Whisper · medium (Cân bằng)"),
            ("faster-whisper:base", "Faster-Whisper · base (Nhanh)"),
            ("faster-whisper:small", "Faster-Whisper · small"),
            ("whisper:large-v3", "Whisper · large-v3"),
            ("whisperx:large-v3", "WhisperX (Căn chỉnh từng từ)"),
            ("rapidocr:multilingual", "RapidOCR / PaddleOCR (Chữ cứng trên video)"),
            ("gemini:audio", "Google Gemini (nếu đã cấu hình API Key)"),
        ):
            self.cmb_model.addItem(mlbl, mid)
        f3.addRow("Model:", self.cmb_model)

        dev_row = QHBoxLayout()
        self.cmb_device = QComboBox()
        self.cmb_device.addItem("GPU (CUDA / DirectML — khuyên dùng)", "gpu")
        self.cmb_device.addItem("CPU (Ổn định mọi máy)", "cpu")
        self.cmb_device.addItem("Tự động chọn thiết bị khả dụng", "auto")
        self.cmb_lang = QComboBox()
        for code, lbl in SOURCE_LANGUAGES:
            self.cmb_lang.addItem(lbl, code)
        dev_row.addWidget(self.cmb_device, 1)
        dev_row.addWidget(QLabel("Ngôn ngữ:"))
        dev_row.addWidget(self.cmb_lang, 1)
        f3.addRow("Thiết bị:", dev_row)
        self._body_layout.addWidget(g3)

        # Nhóm 4 — 6 Tùy chọn (§03)
        g4 = QGroupBox("Nhóm 4 — Tùy chọn nâng cao")
        gl4 = QGridLayout(g4)
        self.chk_speakers = QCheckBox("Nhận diện nhân vật")
        self.chk_speakers.setChecked(True)
        self.chk_missing = QCheckBox("Quét câu bị bỏ sót")
        self.chk_missing.setChecked(True)
        self.chk_words = QCheckBox("Nhận diện từng từ")
        self.chk_clean = QCheckBox("Làm sạch phụ đề")
        self.chk_clean.setChecked(True)
        self.chk_short = QCheckBox("Giữ câu thoại ngắn")
        self.chk_short.setChecked(True)
        self.chk_av = QCheckBox("Đối chiếu âm thanh và hình ảnh")
        for idx, chk in enumerate((self.chk_speakers, self.chk_missing, self.chk_words, self.chk_clean, self.chk_short, self.chk_av)):
            gl4.addWidget(chk, idx // 2, idx % 2)
        self._body_layout.addWidget(g4)

    def _on_method_changed(self) -> None:
        m = str(self.cmb_method.currentData() or "asr")
        self._imp_wrap.setVisible(m in ("import_srt", "import_ass"))

    def _pick_sub_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn tệp phụ đề", "", "Phụ đề (*.srt *.ass *.ssa *.txt);;Tất cả (*.*)")
        if p:
            self.edt_import_file.setText(p)

    def build_config(self) -> ManualExtractConfig:
        rng = "all"
        s_ms, e_ms = 0, self.video_duration_ms
        if self.rb_sel.isChecked():
            rng = "selected_range"
            s_ms, e_ms = self.trim_range_ms
        elif self.rb_time.isChecked():
            rng = "time_range"
            s_ms = int(self.spn_start_s.value() * 1000)
            e_ms = int(self.spn_end_s.value() * 1000)
        return ManualExtractConfig(
            source_kind=str(self.cmb_source.currentData() or "video"),
            range_mode=rng,
            start_ms=s_ms,
            end_ms=e_ms,
            method=str(self.cmb_method.currentData() or "asr"),
            import_file_path=self.edt_import_file.text().strip(),
            model_id=str(self.cmb_model.currentData() or "faster-whisper:base"),
            device=str(self.cmb_device.currentData() or "auto"),
            language=str(self.cmb_lang.currentData() or "auto"),
            detect_speakers=self.chk_speakers.isChecked(),
            scan_missing=self.chk_missing.isChecked(),
            word_timestamps=self.chk_words.isChecked(),
            clean_subtitles=self.chk_clean.isChecked(),
            keep_short_lines=self.chk_short.isChecked(),
            cross_check_av=self.chk_av.isChecked(),
            save_default=self.chk_save_default.isChecked(),
        )

    def _on_start_clicked(self) -> None:
        cfg = self.build_config()
        if cfg.save_default and self.config_manager is not None:
            self.config_manager.set("manual_extract_method", cfg.method, save=False)
            self.config_manager.set("manual_extract_model", cfg.model_id, save=True)

        def _work(control: TaskControl, progress: Callable[[int, int, str], None]):
            return self.controller.run_extract_subtitles(
                cfg,
                video_path=self.video_path,
                output_dir=self.output_dir,
                control=control,
                on_progress=progress,
            )

        def _done(ok: bool, payload: Any, err: str) -> None:
            if not ok or payload is None:
                rep = ManualRunReport(task_kind="extract", state="cancelled" if "hủy" in err.lower() else "failed", summary_text=err, errors=[err])
                self._last_report = rep
                self.report_widget.show_report(rep)
                self._set_button_state("failed" if rep.state == "failed" else "idle")
                return
            segs, rep = payload
            self._last_report = rep
            # CẬP NHẬT NGAY TRACK S1 VÀO EDITOR TRƯỚC KHI HIỆN HOÀN TẤT (§06)
            if segs and self.on_result_committed is not None:
                self.on_result_committed(segs, rep)
            self.report_widget.show_report(rep)
            self._set_button_state(rep.state if rep.state in ("completed", "partial", "failed") else "completed")

        self._start_background(_work, _done)


# ======================================================================
# 2. CỬA SỔ DỊCH PHỤ ĐỀ THỦ CÔNG (§04, §05, §06, §07 — BÁM SÁT ẢNH 01)
# ======================================================================
class ManualTranslateSubtitleDialog(_ManualBaseDialog):
    """Cửa sổ Dịch phụ đề thủ công bám sát Ảnh 01:
    - Không tự dịch khi mở, không gọi API khi đổi model hay gõ prompt.
    - Khóa cứng đúng Nhà cung cấp & Model người dùng chọn (không tự xoay model khác).
    - Phạm vi chính xác tới từng dòng (chọn 68/69 dòng -> tuyệt đối không đụng dòng 69).
    - Truyền nguyên vẹn Prompt bổ sung + Phong cách dịch + 11 tùy chọn nâng cao vào model thật.
    - Cập nhật S2 vào Timeline & Preview trước khi báo HOÀN TẤT – 100%, KHÔNG tự tạo giọng!
    """

    def __init__(
        self,
        *,
        controller: ManualAIController,
        registry: Any,
        segments: list[Segment],
        selected_indices: list[int] | None = None,
        config_manager: Any = None,
        on_result_committed: Callable[[list[Segment], ManualRunReport], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Dịch phụ đề thủ công", "Bắt đầu dịch", parent)
        self.controller = controller
        self.registry = registry
        self._segments = list(segments)
        self._selected_indices = sorted({int(i) for i in (selected_indices or []) if 0 <= int(i) < len(self._segments)})
        self.config_manager = config_manager
        self.on_result_committed = on_result_committed
        self._model_probe_thread: QThread | None = None
        self._adv_checks: dict[str, QCheckBox] = {}
        self.resize(760, 760)
        self._build_form()
        self._populate_models_local_only()

    def _build_form(self) -> None:
        n_total = len(self._segments)
        n_sel = len(self._selected_indices)
        untr_idx, _ = resolve_scope_indices(self._segments, "untranslated")
        fail_idx, _ = resolve_scope_indices(self._segments, "failed")
        speakers = sorted({(s.speaker_id or "NV1") for s in self._segments})

        # --- KHU VỰC 1: TRACK NGUỒN, TRACK ĐÍCH & PHẠM VI DỊCH ---
        g_scope = QGroupBox("Phạm vi && Cấu hình Track phụ đề")
        gs_lay = QVBoxLayout(g_scope)
        gs_lay.setSpacing(6)

        tr_row = QHBoxLayout()
        self.cmb_src_track = QComboBox()
        self.cmb_src_track.addItem(f"S1 — Phụ đề gốc ({n_total} dòng)", "S1")
        self.cmb_src_track.addItem(f"S2 — Phụ đề dịch hiện có ({n_total} dòng)", "S2")

        self.cmb_dst_track = QComboBox()
        self.cmb_dst_track.addItem("Tạo track bản dịch S2 (không ghi đè S1)", "create_s2")
        self.cmb_dst_track.addItem("Cập nhật track dịch S2 hiện có", "update_s2")
        self.cmb_dst_track.addItem("Tạo track dịch mới", "new_track")
        tr_row.addWidget(QLabel("Track nguồn:"))
        tr_row.addWidget(self.cmb_src_track, 1)
        tr_row.addWidget(QLabel("Track đích:"))
        tr_row.addWidget(self.cmb_dst_track, 1)
        gs_lay.addLayout(tr_row)

        # 6 Radio phạm vi kèm số lượng câu thực tế (§04)
        sc_grid = QGridLayout()
        self._scope_grp = QButtonGroup(self)
        self.rb_scope_all = QRadioButton(f"Toàn bộ S1 ({n_total} dòng)")
        self.rb_scope_sel = QRadioButton(f"Chỉ {n_sel} dòng đang chọn")
        self.rb_scope_untr = QRadioButton(f"Chỉ những câu chưa dịch ({len(untr_idx)} dòng)")
        self.rb_scope_fail = QRadioButton(f"Chỉ những câu bị lỗi ({len(fail_idx)} dòng)")
        self.rb_scope_time = QRadioButton("Theo khoảng thời gian")
        self.rb_scope_spk = QRadioButton("Theo nhân vật")
        self.rb_scope_sel.setEnabled(n_sel > 0)
        if n_sel > 0 and n_sel < n_total:
            self.rb_scope_sel.setChecked(True)
        else:
            self.rb_scope_all.setChecked(True)
        for idx, rb in enumerate((self.rb_scope_all, self.rb_scope_sel, self.rb_scope_untr, self.rb_scope_fail, self.rb_scope_time, self.rb_scope_spk)):
            self._scope_grp.addButton(rb)
            sc_grid.addWidget(rb, idx // 2, idx % 2)
        gs_lay.addLayout(sc_grid)

        extra_sc = QHBoxLayout()
        self.spn_t0 = QDoubleSpinBox()
        self.spn_t0.setRange(0.0, 36000.0)
        self.spn_t0.setSuffix("s")
        self.spn_t1 = QDoubleSpinBox()
        self.spn_t1.setRange(0.0, 36000.0)
        self.spn_t1.setSuffix("s")
        self.cmb_spk_filter = QComboBox()
        for spk in speakers or ["NV1"]:
            cnt = sum(1 for s in self._segments if (s.speaker_id or "NV1") == spk)
            self.cmb_spk_filter.addItem(f"{spk} ({cnt} câu)", spk)
        extra_sc.addWidget(QLabel("Từ:"))
        extra_sc.addWidget(self.spn_t0)
        extra_sc.addWidget(QLabel("Đến:"))
        extra_sc.addWidget(self.spn_t1)
        extra_sc.addWidget(QLabel("Nhân vật:"))
        extra_sc.addWidget(self.cmb_spk_filter, 1)
        gs_lay.addLayout(extra_sc)
        self._body_layout.addWidget(g_scope)

        # --- KHU VỰC 2: NGÔN NGỮ, NHÀ CUNG CẤP AI, MODEL THẬT & PHONG CÁCH DỊCH ---
        g_ai = QGroupBox("Nhà cung cấp AI, Model thực tế && Phong cách dịch")
        ai_form = QFormLayout(g_ai)
        ai_form.setSpacing(7)

        lang_row = QHBoxLayout()
        self.cmb_src_lang = QComboBox()
        for code, lbl in SOURCE_LANGUAGES:
            self.cmb_src_lang.addItem(lbl, code)
        self.cmb_dst_lang = QComboBox()
        for code, lbl in TARGET_LANGUAGES:
            self.cmb_dst_lang.addItem(lbl, code)
        lang_row.addWidget(QLabel("Nguồn:"))
        lang_row.addWidget(self.cmb_src_lang, 1)
        lang_row.addWidget(QLabel("Đích:"))
        lang_row.addWidget(self.cmb_dst_lang, 1)
        ai_form.addRow("Ngôn ngữ:", lang_row)

        self.cmb_provider = QComboBox()
        specs = self.registry.list_specs(kind="translate", only_implemented=True)
        for sp in specs:
            self.cmb_provider.addItem(sp.name, sp.id)
        # Mặc định theo cấu hình hiện tại (không tự nhảy lung tung)
        def_pid = str(self.config_manager.get("default_translate_provider", "gemini") if self.config_manager else "gemini")
        idx_p = self.cmb_provider.findData(def_pid)
        if idx_p >= 0:
            self.cmb_provider.setCurrentIndex(idx_p)
        self.cmb_provider.currentIndexChanged.connect(self._populate_models_local_only)
        ai_form.addRow("Nhà cung cấp AI:", self.cmb_provider)

        mod_row = QHBoxLayout()
        self.cmb_model = QComboBox()
        self.cmb_model.setEditable(True)
        self.btn_refresh_models = QPushButton("Làm mới danh sách")
        self.btn_refresh_models.clicked.connect(self._refresh_models_async)
        self.btn_test_conn = QPushButton("Kiểm tra kết nối")
        self.btn_test_conn.clicked.connect(self._test_connection_async)
        mod_row.addWidget(self.cmb_model, 1)
        mod_row.addWidget(self.btn_refresh_models)
        mod_row.addWidget(self.btn_test_conn)
        ai_form.addRow("Model dịch:", mod_row)

        self.lbl_model_meta = QLabel("Chọn model thủ công — hệ thống không tự đổi model hay tự chuyển nhà cung cấp.")
        self.lbl_model_meta.setWordWrap(True)
        self.lbl_model_meta.setStyleSheet("color: #26D7A0; font-size: 11px;")
        ai_form.addRow("Trạng thái:", self.lbl_model_meta)

        self.cmb_style = QComboBox()
        for sid, slbl in TRANSLATION_STYLES:
            self.cmb_style.addItem(slbl, sid)
        idx_st = self.cmb_style.findData("cinematic_pro")
        if idx_st >= 0:
            self.cmb_style.setCurrentIndex(idx_st)
        ai_form.addRow("Phong cách dịch:", self.cmb_style)
        self._body_layout.addWidget(g_ai)

        # --- KHU VỰC 3: 11 TÙY CHỌN NÂNG CAO (§04) ---
        g_adv = QGroupBox("Tùy chọn nâng cao (11 tùy chọn)")
        adv_grid = QGridLayout(g_adv)
        for idx, (key, lbl, default_on) in enumerate(TRANSLATE_ADVANCED_OPTIONS):
            chk = QCheckBox(lbl)
            chk.setChecked(default_on)
            self._adv_checks[key] = chk
            adv_grid.addWidget(chk, idx // 3, idx % 3)
        self._body_layout.addWidget(g_adv)

        # --- KHU VỰC 4: PROMPT BỔ SUNG (ĐƯA THẬT VÀO MODEL · §04) ---
        g_pr = QGroupBox("Prompt bổ sung (gửi trực tiếp kèm yêu cầu dịch)")
        pr_lay = QVBoxLayout(g_pr)
        self.edt_custom_prompt = QPlainTextEdit()
        self.edt_custom_prompt.setPlaceholderText(
            "Nhập tên nhân vật, quan hệ xưng hô, thuật ngữ chuyên ngành, phong cách dịch hoặc yêu cầu đặc biệt..."
        )
        self.edt_custom_prompt.setFixedHeight(74)
        pr_lay.addWidget(self.edt_custom_prompt)
        self._body_layout.addWidget(g_pr)

    def _populate_models_local_only(self) -> None:
        """Nạp danh sách model đã lưu/cục bộ KHÔNG gọi API mạng khi người dùng chỉ đổi dropdown (§05)."""
        pid = str(self.cmb_provider.currentData() or "")
        self.cmb_model.clear()
        saved_mid = ""
        if self.config_manager is not None:
            saved_mid = str(self.config_manager.get(f"manual_model_{pid}", "") or self.config_manager.get("default_translate_model", "") or "")

        # Không gọi API mạng tự động — chỉ liệt kê các model khả dụng đã biết / cục bộ, hoặc mời bấm 'Làm mới danh sách'
        known_by_provider: dict[str, list[tuple[str, str]]] = {
            "gemini": [
                ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite (gemini-3.5-flash-lite)"),
                ("gemini-flash-lite-latest", "Gemini Flash Lite Latest (gemini-flash-lite-latest)"),
                ("gemini-2.5-flash", "Gemini 2.5 Flash (gemini-2.5-flash)"),
                ("gemini-2.5-pro", "Gemini 2.5 Pro (gemini-2.5-pro)"),
            ],
            "openai": [
                ("gpt-4.1", "GPT-4.1 (gpt-4.1)"),
                ("gpt-4.1-mini", "GPT-4.1 Mini (gpt-4.1-mini)"),
                ("gpt-4o", "GPT-4o (gpt-4o)"),
                ("gpt-4o-mini", "GPT-4o Mini (gpt-4o-mini)"),
            ],
            "google_translate": [("google-translate-free", "Google Translate (google-translate-free)")],
            "mock_translate": [("mock-v1", "Mock Translate (mock-v1)")],
            "gemini_web": [("gemini-web-active", "Gemini Web Active (gemini-web-active)")],
        }
        items = known_by_provider.get(pid, [])
        if saved_mid and all(mid != saved_mid for mid, _ in items):
            items = [(saved_mid, f"{saved_mid} (đã lưu)")] + items
        for mid, lbl in items:
            self.cmb_model.addItem(lbl, mid)
        if not items:
            self.cmb_model.addItem("(Nhấn 'Làm mới danh sách' để tải model thật từ nhà cung cấp)", "")
        spec = self.registry.get_spec(pid) if pid else None
        pname = spec.name if spec else pid
        self.lbl_model_meta.setText(f"Nhà cung cấp: {pname} · Nhấn 'Làm mới danh sách' để lấy model thật hoặc 'Kiểm tra kết nối'.")

    def _refresh_models_async(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        self.lbl_model_meta.setText(f"Đang tải danh sách model thật từ {pid}...")

        def _job(_ctl, _prog):
            prov = self.registry.get_translate_provider(pid)
            return prov.list_models()

        def _done(ok: bool, models: Any, err: str) -> None:
            if not ok:
                self.lbl_model_meta.setStyleSheet("color: #FF465D; font-size: 11px;")
                self.lbl_model_meta.setText(f"Không thể tải danh sách model: {err}")
                return
            self.cmb_model.clear()
            for m in models or []:
                self.cmb_model.addItem(f"{m.name} [{m.id}]", m.id)
            self.lbl_model_meta.setStyleSheet("color: #26D7A0; font-size: 11px;")
            self.lbl_model_meta.setText(f"Đã nạp {len(models or [])} model thật từ {pid} · Sẵn sàng dịch.")

        self._run_aux_probe(_job, _done)

    def _test_connection_async(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        self.lbl_model_meta.setText(f"Đang kiểm tra kết nối tới {pid}...")

        def _job(_ctl, _prog):
            prov = self.registry.get_translate_provider(pid)
            return prov.check_connection()

        def _done(ok: bool, res: Any, err: str) -> None:
            if not ok or res is None:
                self.lbl_model_meta.setStyleSheet("color: #FF465D; font-size: 11px;")
                self.lbl_model_meta.setText(f"Lỗi kiểm tra kết nối: {err}")
                return
            col = "#26D7A0" if res.ok else "#FF465D"
            self.lbl_model_meta.setStyleSheet(f"color: {col}; font-size: 11px;")
            self.lbl_model_meta.setText(f"[{res.status.value}] {res.message}")

        self._run_aux_probe(_job, _done)

    def _run_aux_probe(self, fn, on_done) -> None:
        th = QThread(self)
        wk = _FnWorker(fn)
        wk.moveToThread(th)
        th.started.connect(wk.run)

        def _fin(ok: bool, payload: Any, err: str) -> None:
            th.quit()
            th.wait(1000)
            wk.deleteLater()
            th.deleteLater()
            self._model_probe_thread = None
            on_done(ok, payload, err)

        wk.finished.connect(_fin)
        self._model_probe_thread = th
        th.start()

    def build_config(self, *, override_scope: str | None = None, override_indices: list[int] | None = None) -> ManualTranslateConfig:
        if override_scope:
            scope = override_scope
        elif self.rb_scope_sel.isChecked():
            scope = "selected"
        elif self.rb_scope_untr.isChecked():
            scope = "untranslated"
        elif self.rb_scope_fail.isChecked():
            scope = "failed"
        elif self.rb_scope_time.isChecked():
            scope = "time_range"
        elif self.rb_scope_spk.isChecked():
            scope = "speaker"
        else:
            scope = "all"

        mid = str(self.cmb_model.currentData() or self.cmb_model.currentText() or "").strip()
        if mid.startswith("("):
            mid = ""
        adv = {k: chk.isChecked() for k, chk in self._adv_checks.items()}
        return ManualTranslateConfig(
            source_track=str(self.cmb_src_track.currentData() or "S1"),
            target_track_mode=str(self.cmb_dst_track.currentData() or "create_s2"),
            scope_mode=scope,
            selected_indices=list(override_indices if override_indices is not None else self._selected_indices),
            start_ms=int(self.spn_t0.value() * 1000),
            end_ms=int(self.spn_t1.value() * 1000),
            speaker_filter=str(self.cmb_spk_filter.currentData() or ""),
            source_lang=str(self.cmb_src_lang.currentData() or "auto"),
            target_lang=str(self.cmb_dst_lang.currentData() or "vi"),
            provider_id=str(self.cmb_provider.currentData() or "gemini"),
            model_id=mid,
            style_id=str(self.cmb_style.currentData() or "cinematic_pro"),
            advanced_options=adv,
            custom_prompt=self.edt_custom_prompt.toPlainText().strip(),
            overwrite_manual=(not adv.get("protect_manual_edits", True)),
            save_default=self.chk_save_default.isChecked(),
        )

    def _execute_cfg(self, cfg: ManualTranslateConfig) -> None:
        if cfg.save_default and self.config_manager is not None:
            self.config_manager.set("default_translate_provider", cfg.provider_id, save=False)
            self.config_manager.set(f"manual_model_{cfg.provider_id}", cfg.model_id, save=True)

        def _work(control: TaskControl, progress: Callable[[int, int, str], None]):
            return self.controller.run_translate_subtitles(
                self._segments,
                cfg,
                control=control,
                on_progress=progress,
            )

        def _done(ok: bool, payload: Any, err: str) -> None:
            if not ok or payload is None:
                rep = ManualRunReport(task_kind="translate", state="cancelled" if "hủy" in err.lower() else "failed", summary_text=err, errors=[err])
                self._last_report = rep
                self.report_widget.show_report(rep)
                self._set_button_state("failed" if rep.state == "failed" else "idle")
                return
            new_segs, rep = payload
            self._segments = list(new_segs)
            self._last_report = rep
            # ĐƯA NGAY KẾT QUẢ S2 VỀ EDITOR CHÍNH TRƯỚC KHI HIỆN HOÀN TẤT – 100% (§06)
            if self.on_result_committed is not None:
                self.on_result_committed(new_segs, rep)
            self.report_widget.show_report(rep)
            self._set_button_state(rep.state if rep.state in ("completed", "partial", "failed") else "completed")

        self._start_background(_work, _done)

    def _on_start_clicked(self) -> None:
        self._execute_cfg(self.build_config())

    def _on_retry_failed_clicked(self) -> None:
        if self._last_report and self._last_report.failed_indices:
            cfg = self.build_config(override_scope="selected", override_indices=self._last_report.failed_indices)
            self._execute_cfg(cfg)


# ======================================================================
# 3. CỬA SỔ KIỂM DUYỆT BẢN DỊCH THỦ CÔNG (§08)
# ======================================================================
class ManualReviewTranslationDialog(_ManualBaseDialog):
    """Kiểm duyệt bản dịch độc lập — người dùng tự so sánh & chấp nhận từng câu hoặc hàng loạt, có Hoàn tác."""

    def __init__(
        self,
        *,
        controller: ManualAIController,
        registry: Any,
        segments: list[Segment],
        selected_indices: list[int] | None = None,
        on_segments_updated: Callable[[list[Segment], str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Kiểm duyệt bản dịch", "Bắt đầu kiểm duyệt", parent)
        self.controller = controller
        self.registry = registry
        self._segments = copy.deepcopy(segments)
        self._selected_indices = list(selected_indices or [])
        self.on_segments_updated = on_segments_updated
        self._suggestions: list[ReviewSuggestion] = []
        self._undo_snapshots: list[list[Segment]] = []
        self._crit_checks: dict[str, QCheckBox] = {}
        self.resize(860, 720)
        self._build_form()

    def _build_form(self) -> None:
        g1 = QGroupBox("Cấu hình phạm vi && Tiêu chí kiểm duyệt (12 tiêu chí)")
        gl = QVBoxLayout(g1)
        row1 = QHBoxLayout()
        self.cmb_src = QComboBox()
        self.cmb_src.addItem(f"S1 — Phụ đề gốc ({len(self._segments)} câu)", "S1")
        self.cmb_dst = QComboBox()
        self.cmb_dst.addItem(f"S2 — Phụ đề dịch ({len(self._segments)} câu)", "S2")
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem(f"Toàn bộ ({len(self._segments)} câu)", "all")
        if self._selected_indices:
            self.cmb_scope.addItem(f"Chỉ các câu đang chọn ({len(self._selected_indices)} câu)", "selected")
        self.cmb_scope.addItem("Chỉ câu bị lỗi / cảnh báo", "failed")
        row1.addWidget(QLabel("Gốc:"))
        row1.addWidget(self.cmb_src)
        row1.addWidget(QLabel("Dịch:"))
        row1.addWidget(self.cmb_dst)
        row1.addWidget(QLabel("Phạm vi:"))
        row1.addWidget(self.cmb_scope, 1)
        gl.addLayout(row1)

        row2 = QHBoxLayout()
        self.cmb_prov = QComboBox()
        self.cmb_prov.addItem("Bộ kiểm định chuẩn cục bộ (Miễn phí · Tức thì)", "local_rule")
        for sp in self.registry.list_specs(kind="translate", only_implemented=True):
            self.cmb_prov.addItem(sp.name, sp.id)
        self.edt_model = QLineEdit()
        self.edt_model.setPlaceholderText("Model kiểm duyệt (để trống nếu dùng bộ cục bộ)...")
        row2.addWidget(QLabel("Nhà cung cấp:"))
        row2.addWidget(self.cmb_prov, 1)
        row2.addWidget(QLabel("Model:"))
        row2.addWidget(self.edt_model, 1)
        gl.addLayout(row2)

        cgrid = QGridLayout()
        for idx, (k, lbl, d) in enumerate(REVIEW_CRITERIA_OPTIONS):
            chk = QCheckBox(lbl)
            chk.setChecked(d)
            self._crit_checks[k] = chk
            cgrid.addWidget(chk, idx // 4, idx % 4)
        gl.addLayout(cgrid)

        self.edt_prompt = QPlainTextEdit()
        self.edt_prompt.setPlaceholderText("Prompt bổ sung cho bước kiểm duyệt (tùy chọn)...")
        self.edt_prompt.setFixedHeight(48)
        gl.addWidget(self.edt_prompt)
        self._body_layout.addWidget(g1)

        # Bảng so sánh 5 cột (§08)
        g2 = QGroupBox("Danh sách so sánh && Đề xuất chỉnh sửa")
        gl2 = QVBoxLayout(g2)
        self.tbl_cmp = QTableWidget(0, 6)
        self.tbl_cmp.setHorizontalHeaderLabels(["✓", "Thời gian", "Câu gốc (S1)", "Bản dịch hiện tại (S2)", "Bản dịch đề xuất", "Lý do chỉnh sửa"])
        self.tbl_cmp.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_cmp.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for col in (2, 3, 4, 5):
            self.tbl_cmp.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.tbl_cmp.verticalHeader().setVisible(False)
        self.tbl_cmp.setMinimumHeight(210)
        gl2.addWidget(self.tbl_cmp)

        act_row = QHBoxLayout()
        self.btn_acc_one = QPushButton("Chấp nhận câu này")
        self.btn_acc_one.clicked.connect(self._accept_current_row)
        self.btn_ign_one = QPushButton("Bỏ qua")
        self.btn_ign_one.clicked.connect(self._ignore_current_row)
        self.btn_acc_sel = QPushButton("Chấp nhận các câu được chọn")
        self.btn_acc_sel.clicked.connect(self._accept_checked_rows)
        self.btn_acc_all = QPushButton("Chấp nhận toàn bộ")
        self.btn_acc_all.clicked.connect(self._accept_all_rows)
        self.btn_undo = QPushButton("Hoàn tác")
        self.btn_undo.clicked.connect(self._undo_accept)
        for b in (self.btn_acc_one, self.btn_ign_one, self.btn_acc_sel, self.btn_acc_all, self.btn_undo):
            act_row.addWidget(b)
        gl2.addLayout(act_row)
        self._body_layout.addWidget(g2)

    def _on_start_clicked(self) -> None:
        cfg = ManualReviewConfig(
            source_track=str(self.cmb_src.currentData() or "S1"),
            target_track=str(self.cmb_dst.currentData() or "S2"),
            scope_mode=str(self.cmb_scope.currentData() or "all"),
            selected_indices=list(self._selected_indices),
            provider_id=str(self.cmb_prov.currentData() or "local_rule"),
            model_id=self.edt_model.text().strip(),
            custom_prompt=self.edt_prompt.toPlainText().strip(),
            criteria={k: c.isChecked() for k, c in self._crit_checks.items()},
        )

        def _work(control, progress):
            return self.controller.run_review_translation(self._segments, cfg, control=control, on_progress=progress)

        def _done(ok: bool, payload: Any, err: str) -> None:
            if not ok or payload is None:
                rep = ManualRunReport(task_kind="review", state="failed", summary_text=err, errors=[err])
                self._last_report = rep
                self.report_widget.show_report(rep)
                self._set_button_state("failed")
                return
            sugs, rep = payload
            self._suggestions = list(sugs)
            self._last_report = rep
            self._populate_table()
            self.report_widget.show_report(rep)
            self._set_button_state("completed")

        self._start_background(_work, _done)

    def _populate_table(self) -> None:
        self.tbl_cmp.setRowCount(len(self._suggestions))
        for r, sg in enumerate(self._suggestions):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if sg.suggested_translation and sg.suggested_translation != sg.current_translation else Qt.CheckState.Unchecked)
            self.tbl_cmp.setItem(r, 0, chk)
            self.tbl_cmp.setItem(r, 1, QTableWidgetItem(format_ms_compact(sg.start_ms)))
            self.tbl_cmp.setItem(r, 2, QTableWidgetItem(sg.source_text))
            self.tbl_cmp.setItem(r, 3, QTableWidgetItem(sg.current_translation))
            self.tbl_cmp.setItem(r, 4, QTableWidgetItem(sg.suggested_translation))
            self.tbl_cmp.setItem(r, 5, QTableWidgetItem(sg.reason))

    def _apply_rows(self, rows: list[int]) -> None:
        if not rows:
            return
        self._undo_snapshots.append(copy.deepcopy(self._segments))
        applied = 0
        for r in rows:
            if not (0 <= r < len(self._suggestions)):
                continue
            sg = self._suggestions[r]
            item_prop = self.tbl_cmp.item(r, 4)
            new_txt = (item_prop.text() if item_prop else sg.suggested_translation).strip()
            if not new_txt:
                continue
            self._segments[sg.index].translated_text = new_txt
            self._segments[sg.index].review_status = "approved"
            sg.accepted = True
            self.tbl_cmp.setItem(r, 3, QTableWidgetItem(new_txt))
            applied += 1
        if applied and self.on_segments_updated is not None:
            self.on_segments_updated(copy.deepcopy(self._segments), f"Đã áp dụng {applied} chỉnh sửa từ Kiểm duyệt bản dịch.")

    def _accept_current_row(self) -> None:
        r = self.tbl_cmp.currentRow()
        if r >= 0:
            self._apply_rows([r])

    def _ignore_current_row(self) -> None:
        r = self.tbl_cmp.currentRow()
        if 0 <= r < len(self._suggestions):
            self._suggestions[r].ignored = True
            self.tbl_cmp.setItem(r, 5, QTableWidgetItem("Đã bỏ qua"))

    def _accept_checked_rows(self) -> None:
        rows = [r for r in range(self.tbl_cmp.rowCount()) if self.tbl_cmp.item(r, 0) and self.tbl_cmp.item(r, 0).checkState() == Qt.CheckState.Checked]
        self._apply_rows(rows)

    def _accept_all_rows(self) -> None:
        self._apply_rows(list(range(len(self._suggestions))))

    def _undo_accept(self) -> None:
        if not self._undo_snapshots:
            return
        self._segments = self._undo_snapshots.pop()
        if self.on_segments_updated is not None:
            self.on_segments_updated(copy.deepcopy(self._segments), "Đã hoàn tác chỉnh sửa kiểm duyệt.")


# ======================================================================
# 4. CỬA SỔ LỒNG TIẾNG THỦ CÔNG (§09)
# ======================================================================
class ManualDubbingDialog(_ManualBaseDialog):
    """Cửa sổ Lồng tiếng thủ công độc lập — trả từng clip về A1, KHÔNG tự gọi dịch thuật hay Render."""

    def __init__(
        self,
        *,
        controller: ManualAIController,
        registry: Any,
        segments: list[Segment],
        voice_map: dict[str, CharacterVoiceConfig],
        output_dir: Path,
        video_duration_ms: int = 0,
        selected_indices: list[int] | None = None,
        config_manager: Any = None,
        on_preview_audio: Callable[[Path], None] | None = None,
        on_result_committed: Callable[[list[Segment], ManualRunReport], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Lồng tiếng thủ công", "Bắt đầu lồng tiếng", parent)
        self.controller = controller
        self.registry = registry
        self._segments = list(segments)
        self._voice_map = dict(voice_map)
        self.output_dir = Path(output_dir)
        self.video_duration_ms = max(0, int(video_duration_ms))
        self._selected_indices = sorted({int(i) for i in (selected_indices or []) if 0 <= int(i) < len(self._segments)})
        self.config_manager = config_manager
        self.on_preview_audio = on_preview_audio
        self.on_result_committed = on_result_committed
        self.resize(740, 720)
        self._build_form()
        self._reload_voices()

    def _build_form(self) -> None:
        n_total = len(self._segments)
        n_sel = len(self._selected_indices)
        miss_idx, _ = resolve_scope_indices(self._segments, "missing_voice", for_tts=True)
        fail_idx, _ = resolve_scope_indices(self._segments, "failed", for_tts=True)
        speakers = sorted({(s.speaker_id or "NV1") for s in self._segments})

        # Track nguồn & Phạm vi
        g1 = QGroupBox("Track nguồn && Phạm vi tạo giọng")
        gl1 = QVBoxLayout(g1)
        r_src = QHBoxLayout()
        self.cmb_src_track = QComboBox()
        self.cmb_src_track.addItem("S2 — Phụ đề dịch (Khuyên dùng)", "S2")
        self.cmb_src_track.addItem("S1 — Phụ đề gốc", "S1")
        self.cmb_src_track.addItem("Nội dung nhập thủ công", "custom")
        r_src.addWidget(QLabel("Track nguồn:"))
        r_src.addWidget(self.cmb_src_track, 1)
        gl1.addLayout(r_src)

        sc_grid = QGridLayout()
        self._sc_grp = QButtonGroup(self)
        self.rb_all = QRadioButton(f"Toàn bộ track ({n_total} câu)")
        self.rb_sel = QRadioButton(f"Chỉ câu đang chọn ({n_sel} câu)")
        self.rb_miss = QRadioButton(f"Chỉ câu chưa có giọng ({len(miss_idx)} câu)")
        self.rb_fail = QRadioButton(f"Chỉ câu lỗi ({len(fail_idx)} câu)")
        self.rb_spk = QRadioButton("Theo nhân vật")
        self.rb_time = QRadioButton("Theo thời gian")
        self.rb_sel.setEnabled(n_sel > 0)
        if n_sel > 0 and n_sel < n_total:
            self.rb_sel.setChecked(True)
        else:
            self.rb_all.setChecked(True)
        for idx, rb in enumerate((self.rb_all, self.rb_sel, self.rb_miss, self.rb_fail, self.rb_spk, self.rb_time)):
            self._sc_grp.addButton(rb)
            sc_grid.addWidget(rb, idx // 2, idx % 2)
        gl1.addLayout(sc_grid)

        r_sub = QHBoxLayout()
        self.cmb_spk = QComboBox()
        for spk in speakers or ["NV1"]:
            self.cmb_spk.addItem(spk, spk)
        self.spn_t0 = QDoubleSpinBox()
        self.spn_t0.setRange(0.0, 36000.0)
        self.spn_t0.setSuffix("s")
        self.spn_t1 = QDoubleSpinBox()
        self.spn_t1.setRange(0.0, 36000.0)
        self.spn_t1.setSuffix("s")
        r_sub.addWidget(QLabel("Nhân vật:"))
        r_sub.addWidget(self.cmb_spk)
        r_sub.addWidget(QLabel("Từ:"))
        r_sub.addWidget(self.spn_t0)
        r_sub.addWidget(QLabel("Đến:"))
        r_sub.addWidget(self.spn_t1)
        gl1.addLayout(r_sub)
        self._body_layout.addWidget(g1)

        # Engine & Thông số giọng
        g2 = QGroupBox("Engine lồng tiếng thực tế && Thông số giọng")
        f2 = QFormLayout(g2)
        self.cmb_engine = QComboBox()
        for sp in self.registry.list_specs(kind="tts", only_implemented=True):
            self.cmb_engine.addItem(sp.name, sp.id)
        for pref in ("local_v1", "piper", "vieneu_v3", "kokoro", "edge_tts", "mock_tts"):
            ix = self.cmb_engine.findData(pref)
            if ix >= 0:
                self.cmb_engine.setCurrentIndex(ix)
                break
        self.cmb_engine.currentIndexChanged.connect(self._reload_voices)
        f2.addRow("Engine TTS:", self.cmb_engine)

        v_row = QHBoxLayout()
        self.cmb_voice = QComboBox()
        self.btn_preview_voice = QPushButton("Nghe thử")
        self.btn_preview_voice.clicked.connect(self._preview_single_voice)
        v_row.addWidget(self.cmb_voice, 1)
        v_row.addWidget(self.btn_preview_voice)
        f2.addRow("Giọng đọc:", v_row)

        p_row = QHBoxLayout()
        self.spn_speed = QDoubleSpinBox()
        self.spn_speed.setRange(0.5, 2.0)
        self.spn_speed.setSingleStep(0.05)
        self.spn_speed.setValue(1.0)
        self.spn_speed.setSuffix("x")
        self.spn_pitch = QDoubleSpinBox()
        self.spn_pitch.setRange(-12.0, 12.0)
        self.spn_pitch.setValue(0.0)
        self.spn_pitch.setSuffix(" st")
        self.spn_vol = QSpinBox()
        self.spn_vol.setRange(10, 200)
        self.spn_vol.setValue(100)
        self.spn_vol.setSuffix("%")
        self.spn_pause = QSpinBox()
        self.spn_pause.setRange(0, 1000)
        self.spn_pause.setValue(80)
        self.spn_pause.setSuffix(" ms")
        self.cmb_dev = QComboBox()
        self.cmb_dev.addItem("GPU/Tự động", "auto")
        self.cmb_dev.addItem("CPU", "cpu")
        for lbl, w in (("Tốc độ:", self.spn_speed), ("Cao độ:", self.spn_pitch), ("Âm lượng:", self.spn_vol), ("Nghỉ:", self.spn_pause), ("Thiết bị:", self.cmb_dev)):
            p_row.addWidget(QLabel(lbl))
            p_row.addWidget(w)
        f2.addRow("Thông số:", p_row)
        self._body_layout.addWidget(g2)

        # 7 tùy chọn TTS (§09)
        g3 = QGroupBox("Tùy chọn lồng tiếng")
        g3l = QGridLayout(g3)
        self.chk_fit = QCheckBox("Khớp thời gian phụ đề")
        self.chk_fit.setChecked(True)
        self.chk_pitch = QCheckBox("Giữ cao độ")
        self.chk_pitch.setChecked(True)
        self.chk_pause = QCheckBox("Căn chỉnh khoảng nghỉ")
        self.chk_pause.setChecked(True)
        self.chk_overlap = QCheckBox("Kiểm tra chồng tiếng")
        self.chk_overlap.setChecked(True)
        self.chk_opt_dur = QCheckBox("Tối ưu thời lượng")
        self.chk_opt_dur.setChecked(True)
        self.chk_cache = QCheckBox("Sử dụng audio cache")
        self.chk_cache.setChecked(True)
        self.chk_keep_old = QCheckBox("Giữ nguyên câu đã có giọng")
        self.chk_keep_old.setChecked(True)
        for idx, c in enumerate((self.chk_fit, self.chk_pitch, self.chk_pause, self.chk_overlap, self.chk_opt_dur, self.chk_cache, self.chk_keep_old)):
            g3l.addWidget(c, idx // 2, idx % 2)
        self._body_layout.addWidget(g3)

    def _reload_voices(self) -> None:
        pid = str(self.cmb_engine.currentData() or "")
        self.cmb_voice.clear()
        try:
            prov = self.registry.get_tts_provider(pid)
            voices = prov.list_voices() or []
            for v in voices:
                self.cmb_voice.addItem(f"{v.name} ({v.gender})", v.id)
        except Exception:
            pass
        if self.cmb_voice.count() == 0:
            self.cmb_voice.addItem("Giọng mặc định của engine", "")

    def _preview_single_voice(self) -> None:
        if not self._segments:
            return
        idx = self._selected_indices[0] if self._selected_indices else 0
        cfg = self.build_config(override_scope="selected", override_indices=[idx])
        cfg.keep_existing_voice = False

        def _work(control, progress):
            return self.controller.run_manual_dubbing(
                self._segments,
                self._voice_map,
                cfg,
                output_dir=self.output_dir / "preview",
                video_duration_ms=self.video_duration_ms,
                control=control,
                on_progress=progress,
            )

        def _done(ok: bool, payload: Any, err: str) -> None:
            if ok and payload:
                segs, _rep = payload
                p = Path(segs[idx].tts_audio_path) if segs[idx].tts_audio_path else None
                if p and p.is_file() and self.on_preview_audio is not None:
                    self.on_preview_audio(p)
            self._set_button_state("idle")

        self._start_background(_work, _done)

    def build_config(self, *, override_scope: str | None = None, override_indices: list[int] | None = None) -> ManualDubbingConfig:
        if override_scope:
            sc = override_scope
        elif self.rb_sel.isChecked():
            sc = "selected"
        elif self.rb_miss.isChecked():
            sc = "missing_voice"
        elif self.rb_fail.isChecked():
            sc = "failed"
        elif self.rb_spk.isChecked():
            sc = "speaker"
        elif self.rb_time.isChecked():
            sc = "time_range"
        else:
            sc = "all"
        return ManualDubbingConfig(
            source_track=str(self.cmb_src_track.currentData() or "S2"),
            scope_mode=sc,
            selected_indices=list(override_indices if override_indices is not None else self._selected_indices),
            speaker_filter=str(self.cmb_spk.currentData() or ""),
            start_ms=int(self.spn_t0.value() * 1000),
            end_ms=int(self.spn_t1.value() * 1000),
            provider_id=str(self.cmb_engine.currentData() or "local_v1"),
            voice_id=str(self.cmb_voice.currentData() or ""),
            speed=float(self.spn_speed.value()),
            pitch=float(self.spn_pitch.value()),
            volume_pct=int(self.spn_vol.value()),
            pause_ms=int(self.spn_pause.value()),
            device=str(self.cmb_dev.currentData() or "auto"),
            fit_subtitle_duration=self.chk_fit.isChecked(),
            preserve_pitch=self.chk_pitch.isChecked(),
            align_pauses=self.chk_pause.isChecked(),
            check_overlap=self.chk_overlap.isChecked(),
            optimize_duration=self.chk_opt_dur.isChecked(),
            use_cache=self.chk_cache.isChecked(),
            keep_existing_voice=self.chk_keep_old.isChecked(),
            save_default=self.chk_save_default.isChecked(),
        )

    def _execute_cfg(self, cfg: ManualDubbingConfig) -> None:
        def _work(control, progress):
            return self.controller.run_manual_dubbing(
                self._segments,
                self._voice_map,
                cfg,
                output_dir=self.output_dir,
                video_duration_ms=self.video_duration_ms,
                control=control,
                on_progress=progress,
            )

        def _done(ok: bool, payload: Any, err: str) -> None:
            if not ok or payload is None:
                rep = ManualRunReport(task_kind="dubbing", state="cancelled" if "hủy" in err.lower() else "failed", summary_text=err, errors=[err])
                self._last_report = rep
                self.report_widget.show_report(rep)
                self._set_button_state("failed" if rep.state == "failed" else "idle")
                return
            new_segs, rep = payload
            self._segments = list(new_segs)
            self._last_report = rep
            if self.on_result_committed is not None:
                self.on_result_committed(new_segs, rep)
            self.report_widget.show_report(rep)
            self._set_button_state(rep.state if rep.state in ("completed", "partial", "failed") else "completed")

        self._start_background(_work, _done)

    def _on_start_clicked(self) -> None:
        self._execute_cfg(self.build_config())

    def _on_retry_failed_clicked(self) -> None:
        if self._last_report and self._last_report.failed_indices:
            self._execute_cfg(self.build_config(override_scope="selected", override_indices=self._last_report.failed_indices))


# ======================================================================
# 5. CỬA SỔ KIỂM TRA VÀ XỬ LÝ LỖI THỦ CÔNG (§10)
# ======================================================================
class ManualErrorFixDialog(_ManualBaseDialog):
    """Quét 7 nhóm lỗi và CHỈ chạy lại đúng những ID được người dùng tích chọn."""

    goto_cue_requested = Signal(int, int)  # (index, start_ms)

    def __init__(
        self,
        *,
        controller: ManualAIController,
        segments: list[Segment],
        video_duration_ms: int = 0,
        on_retry_indices: Callable[[list[int], str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Kiểm tra và xử lý lỗi", "Chạy lại câu đã chọn", parent)
        self.controller = controller
        self._segments = list(segments)
        self.video_duration_ms = max(0, int(video_duration_ms))
        self.on_retry_indices = on_retry_indices
        self._items: list[ManualErrorItem] = []
        self._filter_checks: dict[str, QCheckBox] = {}
        self.resize(860, 660)
        self._build_form()
        self.scan_now()

    def _build_form(self) -> None:
        g1 = QGroupBox("Chọn loại lỗi cần quét")
        gl = QGridLayout(g1)
        specs = (
            ("subtitle", "Lỗi phụ đề gốc (S1)"),
            ("translate", "Lỗi dịch thuật (S2)"),
            ("json", "Lỗi JSON / ký tự kỹ thuật"),
            ("voice", "Lỗi giọng đọc AI"),
            ("timing", "Lỗi thời gian / quá dài"),
            ("overlap", "Lỗi chồng tiếng"),
            ("missing_audio", "Thiếu âm thanh lồng tiếng"),
        )
        for idx, (k, lbl) in enumerate(specs):
            c = QCheckBox(lbl)
            c.setChecked(True)
            self._filter_checks[k] = c
            gl.addWidget(c, idx // 4, idx % 4)
        btn_scan = QPushButton("Quét lỗi ngay")
        btn_scan.clicked.connect(self.scan_now)
        gl.addWidget(btn_scan, 1, 3)
        self._body_layout.addWidget(g1)

        g2 = QGroupBox("Danh sách câu lỗi — Tích chọn đúng câu cần chạy lại")
        gl2 = QVBoxLayout(g2)
        self.tbl = QTableWidget(0, 8)
        self.tbl.setHorizontalHeaderLabels(["✓", "ID", "Timestamp", "Nhân vật", "Nội dung", "Loại lỗi", "Đề xuất xử lý", "Trạng thái"])
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        for col in (4, 5, 6, 7):
            self.tbl.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setMinimumHeight(240)
        gl2.addWidget(self.tbl)

        row_b = QHBoxLayout()
        btn_all = QPushButton("Chọn tất cả")
        btn_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_none = QPushButton("Bỏ chọn")
        btn_none.clicked.connect(lambda: self._set_all_checked(False))
        btn_goto = QPushButton("Chuyển đến câu")
        btn_goto.clicked.connect(self._goto_selected)
        row_b.addWidget(btn_all)
        row_b.addWidget(btn_none)
        row_b.addWidget(btn_goto)
        row_b.addStretch(1)
        gl2.addLayout(row_b)
        self._body_layout.addWidget(g2)

    def scan_now(self) -> None:
        fl = {k: c.isChecked() for k, c in self._filter_checks.items()}
        self._items = self.controller.scan_all_errors(self._segments, filters=fl, video_duration_ms=self.video_duration_ms)
        self.tbl.setRowCount(len(self._items))
        for r, it in enumerate(self._items):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked)
            self.tbl.setItem(r, 0, chk)
            self.tbl.setItem(r, 1, QTableWidgetItem(it.cue_id))
            self.tbl.setItem(r, 2, QTableWidgetItem(f"{format_ms_compact(it.start_ms)} → {format_ms_compact(it.end_ms)}"))
            self.tbl.setItem(r, 3, QTableWidgetItem(it.speaker_id))
            self.tbl.setItem(r, 4, QTableWidgetItem(it.content))
            self.tbl.setItem(r, 5, QTableWidgetItem(it.error_label))
            self.tbl.setItem(r, 6, QTableWidgetItem(it.suggestion))
            self.tbl.setItem(r, 7, QTableWidgetItem(it.status))
        self.report_widget.lbl_banner.setText(f"Đã quét {len(self._segments)} câu — Phát hiện {len(self._items)} vấn đề.")

    def _set_all_checked(self, checked: bool) -> None:
        st = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for r in range(self.tbl.rowCount()):
            it = self.tbl.item(r, 0)
            if it is not None:
                it.setCheckState(st)

    def _goto_selected(self) -> None:
        r = self.tbl.currentRow()
        if 0 <= r < len(self._items):
            it = self._items[r]
            self.goto_cue_requested.emit(it.index, it.start_ms)

    def selected_error_indices_and_kind(self) -> tuple[list[int], str]:
        idxs: list[int] = []
        has_tr = False
        has_tts = False
        for r in range(self.tbl.rowCount()):
            it_c = self.tbl.item(r, 0)
            if it_c is not None and it_c.checkState() == Qt.CheckState.Checked and r < len(self._items):
                err_it = self._items[r]
                idxs.append(err_it.index)
                if err_it.error_type in ("translate", "json"):
                    has_tr = True
                elif err_it.error_type in ("voice", "missing_audio", "timing", "overlap"):
                    has_tts = True
        kind = "translate" if has_tr else ("dubbing" if has_tts else "translate")
        return sorted(set(idxs)), kind

    def _on_start_clicked(self) -> None:
        idxs, kind = self.selected_error_indices_and_kind()
        if not idxs:
            QMessageBox.information(self, "Chưa chọn câu lỗi", "Vui lòng tích chọn ít nhất một câu lỗi để chạy lại.")
            return
        if self.on_retry_indices is not None:
            self.on_retry_indices(idxs, kind)
        self.accept()
