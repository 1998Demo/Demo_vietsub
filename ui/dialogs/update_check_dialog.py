from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.update_service import (
    ModelCatalogCheckResult,
    SoftwareUpdateCheckResult,
    check_model_catalog_update_safe,
    check_software_update_safe,
    write_structured_log,
)
from ui.icons import make_svg_icon


class _SafeUpdateCheckWorker(QObject):
    """Worker chạy nền tách biệt hoàn toàn với luồng UI, không bao giờ ném ngoại lệ chưa xử lý."""

    stage_changed = Signal(str)
    completed = Signal(object, object)  # (SoftwareUpdateCheckResult, ModelCatalogCheckResult)

    def __init__(self, models_root: Path, version_json: Path | None = None) -> None:
        super().__init__()
        self._models_root = Path(models_root)
        self._version_json = version_json
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            self.stage_changed.emit("Đang kiểm tra phiên bản mới...")
            if self._cancelled:
                return
            self.stage_changed.emit("Đang kết nối máy chủ...")
            sw_res = check_software_update_safe(self._version_json)
            if self._cancelled:
                return
            self.stage_changed.emit("Đang kiểm tra danh sách Model AI...")
            mod_res = check_model_catalog_update_safe(self._models_root, app_version=sw_res.current_version)
            if not self._cancelled:
                self.completed.emit(sw_res, mod_res)
        except Exception as exc:
            write_structured_log("crash.log", "update_worker_unhandled", str(exc), exc=exc)
            sw_err = SoftwareUpdateCheckResult(
                ok=False,
                status="data_error",
                current_version="2.4.0",
                latest_version="2.4.0",
                user_message="Dữ liệu cập nhật không hợp lệ.\nPhiên bản hiện tại vẫn có thể tiếp tục sử dụng.",
                error_detail=str(exc),
            )
            mod_err = ModelCatalogCheckResult(ok=False, user_message="Không thể kiểm tra danh sách Model AI.", error_detail=str(exc))
            if not self._cancelled:
                self.completed.emit(sw_err, mod_err)


class UpdateCheckDialog(QDialog):
    """Popup Kiểm tra cập nhật hiện đại, quản lý vòng đời QThread an toàn tuyệt đối (không văng app)."""

    # Giữ các thread đang thoát nhẹ nhàng ở cấp class để KHÔNG BAO GIỜ bị GC khi người dùng đóng popup sớm!
    _retiring_threads: list[tuple[QThread, QObject]] = []

    def __init__(
        self,
        models_root: Path,
        version_json: Path | None = None,
        on_update_now: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._models_root = Path(models_root)
        self._version_json = version_json
        self._on_update_now = on_update_now
        self._thread: QThread | None = None
        self._worker: _SafeUpdateCheckWorker | None = None
        self._last_error_text: str = ""
        self._last_sw_result: SoftwareUpdateCheckResult | None = None

        self.setWindowTitle("Kiểm tra cập nhật — Demo98 VietSub")
        self.setMinimumWidth(520)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        self.setStyleSheet(
            """
            QDialog { background-color: #111114; color: #FFFFFF; }
            QFrame#UpdateCard { background-color: #18181D; border: 1px solid #303038; border-radius: 10px; }
            QLabel { color: #EAEAEA; background: transparent; }
            QLabel#UpdateTitle { font-size: 16px; font-weight: 700; color: #FFFFFF; }
            QLabel#UpdateSub { font-size: 12px; color: #A1A1AA; }
            QProgressBar { background-color: #222229; border: 1px solid #32323A; border-radius: 5px; height: 10px; }
            QProgressBar::chunk { background-color: #FF0033; border-radius: 4px; }
            QTextEdit { background-color: #121216; color: #D4D4D8; border: 1px solid #303038; border-radius: 8px; padding: 8px; font-size: 12px; }
            QPushButton { background-color: #202027; color: #FFFFFF; border: 1px solid #35353E; border-radius: 8px; padding: 6px 14px; font-size: 12px; font-weight: 600; }
            QPushButton:hover { background-color: #2A2A33; border-color: #484854; }
            QPushButton#BtnPrimary { background-color: #FF0033; border-color: #FF0033; color: #FFFFFF; }
            QPushButton#BtnPrimary:hover { background-color: #FF2851; }
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.lbl_status = QLabel("Đang kiểm tra phiên bản mới...")
        self.lbl_status.setObjectName("UpdateTitle")
        lay.addWidget(self.lbl_status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # Indeterminate mượt mà khi đang kiểm tra
        lay.addWidget(self.progress)

        card = QFrame()
        card.setObjectName("UpdateCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        self.lbl_sw_info = QLabel("Đang kết nối máy chủ...")
        self.lbl_sw_info.setWordWrap(True)
        self.lbl_mod_info = QLabel("Đang chờ kiểm tra danh sách Model AI...")
        self.lbl_mod_info.setObjectName("UpdateSub")
        self.lbl_mod_info.setWordWrap(True)
        cl.addWidget(self.lbl_sw_info)
        cl.addWidget(self.lbl_mod_info)
        lay.addWidget(card)

        self.txt_notes = QTextEdit()
        self.txt_notes.setReadOnly(True)
        self.txt_notes.setFixedHeight(110)
        self.txt_notes.setVisible(False)
        lay.addWidget(self.txt_notes)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_update_now = QPushButton(" Cập nhật ngay")
        self.btn_update_now.setObjectName("BtnPrimary")
        self.btn_update_now.setIcon(make_svg_icon("cloud_download", "#FFFFFF", 15))
        self.btn_update_now.setVisible(False)
        self.btn_update_now.clicked.connect(self._handle_update_now)

        self.btn_retry = QPushButton(" Thử lại")
        self.btn_retry.setIcon(make_svg_icon("refresh_cw", "#E4E4E7", 15))
        self.btn_retry.clicked.connect(self.start_check)

        self.btn_view_log = QPushButton(" Xem nhật ký lỗi")
        self.btn_view_log.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        self.btn_view_log.clicked.connect(self._open_log_folder)

        self.btn_copy_err = QPushButton(" Sao chép lỗi")
        self.btn_copy_err.setIcon(make_svg_icon("copy", "#E4E4E7", 15))
        self.btn_copy_err.setVisible(False)
        self.btn_copy_err.clicked.connect(self._copy_error)

        self.btn_close = QPushButton("Đóng")
        self.btn_close.clicked.connect(self.close)

        btn_row.addWidget(self.btn_update_now)
        btn_row.addWidget(self.btn_retry)
        btn_row.addWidget(self.btn_view_log)
        btn_row.addWidget(self.btn_copy_err)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        lay.addLayout(btn_row)

    def is_checking(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def start_check(self) -> None:
        if self.is_checking():
            return
        self._last_error_text = ""
        self._last_sw_result = None
        self.btn_retry.setEnabled(False)
        self.btn_update_now.setVisible(False)
        self.btn_copy_err.setVisible(False)
        self.txt_notes.setVisible(False)
        self.progress.setRange(0, 0)
        self.lbl_status.setText("Đang kiểm tra phiên bản mới...")
        self.lbl_sw_info.setText("Đang kết nối máy chủ...")
        self.lbl_mod_info.setText("Đang kiểm tra danh sách Model AI...")

        th = QThread()
        worker = _SafeUpdateCheckWorker(self._models_root, self._version_json)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        worker.stage_changed.connect(self._on_stage)
        worker.completed.connect(self._on_completed)

        # Vòng đời QThread chuẩn an toàn 100%: CHỈ giải phóng khi th.finished thực sự phát ra!
        def _stop_thread(*_args) -> None:
            if th.isRunning():
                th.quit()

        worker.completed.connect(_stop_thread)

        def _on_thread_finished() -> None:
            if self._thread is th:
                self._thread = None
                self._worker = None
            pair = (th, worker)
            if pair in UpdateCheckDialog._retiring_threads:
                UpdateCheckDialog._retiring_threads.remove(pair)
            worker.deleteLater()
            th.deleteLater()

        th.finished.connect(_on_thread_finished)
        UpdateCheckDialog._retiring_threads.append((th, worker))
        self._thread = th
        self._worker = worker
        th.start()

    def _on_stage(self, text: str) -> None:
        self.lbl_status.setText(text)

    def _on_completed(self, sw: SoftwareUpdateCheckResult, mod: ModelCatalogCheckResult) -> None:
        self._last_sw_result = sw
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.btn_retry.setEnabled(True)

        if sw.status == "update_available":
            self.lbl_status.setText("Đã tìm thấy phiên bản mới.")
            self.lbl_sw_info.setText(
                f"<b>Phiên bản hiện tại:</b> v{sw.current_version} → <b>Phiên bản mới:</b> v{sw.latest_version} "
                f"· <b>Dung lượng:</b> {sw.size_text}"
            )
            if sw.changelog:
                self.txt_notes.setPlainText(sw.changelog)
                self.txt_notes.setVisible(True)
            self.btn_update_now.setVisible(True)
        elif sw.ok:
            self.lbl_status.setText("Bạn đang sử dụng phiên bản mới nhất.")
            self.lbl_sw_info.setText(f"<b>Demo98 VietSub v{sw.current_version}</b> · Không có bản cập nhật phần mềm mới.")
        else:
            self.lbl_status.setText("Không thể hoàn tất kiểm tra phiên bản phần mềm.")
            self.lbl_sw_info.setText(sw.user_message)
            self._last_error_text = sw.error_detail or sw.user_message
            self.btn_copy_err.setVisible(True)

        self.lbl_mod_info.setText(mod.user_message)
        if not mod.ok and mod.error_detail:
            self._last_error_text = (self._last_error_text + "\n" + mod.error_detail).strip()
            self.btn_copy_err.setVisible(True)

    def _handle_update_now(self) -> None:
        if callable(self._on_update_now) and self._last_sw_result is not None:
            self._on_update_now(self._last_sw_result)

    def _open_log_folder(self) -> None:
        log_dir = Path("logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(log_dir.resolve()))  # type: ignore[attr-defined]

    def _copy_error(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None and self._last_error_text:
            cb.setText(self._last_error_text)
            self.btn_copy_err.setText(" Đã sao chép!")

    def closeEvent(self, event) -> None:
        # Đóng popup khi đang kiểm tra: hủy worker an toàn, giữ thread trong _retiring_threads tới khi tự dừng (KHÔNG văng app!)
        if self._worker is not None:
            self._worker.cancel()
        if self._thread is not None and self._thread.isRunning():
            self._thread.quit()
        super().closeEvent(event)
