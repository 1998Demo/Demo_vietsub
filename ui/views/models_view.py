from __future__ import annotations

import os
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.branding import get_branding
from core.dubbing import VoiceLibraryManager
from core.model_hub import ModelAsset, ModelHubManager
from core.provider_setup import format_bytes
from core.resource_manager import (
    PERFORMANCE_PROFILES,
    RESOURCE_BADGES,
    InventorySnapshot,
    ManagedResource,
    ResourceUpdateManager,
    recommend_for_hardware,
)
from core.task_queue import TaskCancelledError, TaskControl
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager


class _ResourceWorker(QObject):
    """Worker chạy nền không làm treo UI, hỗ trợ Tạm dừng / Tiếp tục / Hủy tải qua TaskControl."""

    progress = Signal(int, int, str)
    finished = Signal(bool, object, str)

    def __init__(self, fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any], control: TaskControl) -> None:
        super().__init__()
        self._fn = fn
        self._control = control

    def run(self) -> None:
        try:
            res = self._fn(self._control, lambda c, t, m: self.progress.emit(c, t, m))
            self.finished.emit(True, res, "")
        except TaskCancelledError:
            self.finished.emit(False, None, "Đã hủy tác vụ theo yêu cầu người dùng.")
        except Exception as exc:
            self.finished.emit(False, None, str(exc))


class ModelsView(QWidget):
    """Trung tâm Auto Update & Resource Manager (9 tab) tích hợp trực tiếp vào mục Tài nguyên."""

    resources_changed = Signal()

    def __init__(
        self,
        hub: ModelHubManager,
        on_download_asset: Callable[[ModelAsset], None],
        registry: Any | None = None,
        session_manager: Any | None = None,
        audio_engine: AudioEngine | None = None,
        is_app_busy_fn: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.hub = hub
        self.on_download_asset = on_download_asset
        self.registry = registry
        self.session_manager = session_manager
        self.is_app_busy_fn = is_app_busy_fn

        self.manager = ResourceUpdateManager(
            config=hub.config,
            hub=hub,
            registry=registry,
            session_manager=session_manager,
            audio_engine=audio_engine,
        )
        self.voice_lib = VoiceLibraryManager(registry) if registry is not None else None

        self._snapshot: InventorySnapshot | None = None
        self._tables_map: dict[str, tuple[QTableWidget, list[ManagedResource]]] = {}
        self._worker_thread: QThread | None = None
        self._worker: _ResourceWorker | None = None
        self._control: TaskControl | None = None
        self._busy: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)

        # ===== TIÊU ĐỀ & PHIÊN BẢN =====
        hdr = QHBoxLayout()
        vinfo = self.manager.get_version_info()
        self.lbl_title = QLabel(
            f"<h2 style='margin:0;'>Trung tâm Cập nhật & Tài nguyên "
            f"<span style='font-size:13px; color:#A1A1AA;'>v{vinfo.get('version', '2.4.0')}</span></h2>"
        )
        hdr.addWidget(self.lbl_title)
        hdr.addStretch()
        self.lbl_profile_lbl = QLabel("Hồ sơ hiệu năng:")
        self.cmb_profile = QComboBox()
        for pid, plabel in PERFORMANCE_PROFILES:
            self.cmb_profile.addItem(plabel, pid)
        saved_prof = str(hub.config.get("hardware_profile_mode", "balanced") or "balanced")
        idx_p = self.cmb_profile.findData(saved_prof)
        if idx_p >= 0:
            self.cmb_profile.setCurrentIndex(idx_p)
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)
        hdr.addWidget(self.lbl_profile_lbl)
        hdr.addWidget(self.cmb_profile)
        root.addLayout(hdr)

        # ===== 10 NÚT CHỨC NĂNG CHÍNH =====
        bar_card = QFrame()
        bar_card.setProperty("class", "Card")
        bar_grid = QGridLayout(bar_card)
        bar_grid.setContentsMargins(8, 6, 8, 6)
        bar_grid.setSpacing(6)

        self.btn_check_update = QPushButton(" Kiểm tra cập nhật")
        self.btn_check_update.setIcon(make_svg_icon("refresh_cw", "#FFFFFF", 15))
        self.btn_check_update.setIconSize(QSize(15, 15))
        self.btn_check_update.setProperty("primary", True)
        self.btn_check_update.clicked.connect(self.check_updates_and_rescan)

        self.btn_update_all = QPushButton(" Cập nhật tất cả")
        self.btn_update_all.setIcon(make_svg_icon("download", "#D4D4D8", 15))
        self.btn_update_all.setIconSize(QSize(15, 15))
        self.btn_update_all.clicked.connect(self.run_update_all)

        self.btn_install_missing = QPushButton(" Cài đặt thành phần còn thiếu")
        self.btn_install_missing.setIcon(make_svg_icon("package", "#D4D4D8", 15))
        self.btn_install_missing.setIconSize(QSize(15, 15))
        self.btn_install_missing.clicked.connect(self.run_install_missing)

        self.btn_auto_repair = QPushButton(" Sửa chữa tự động")
        self.btn_auto_repair.setIcon(make_svg_icon("settings", "#D4D4D8", 15))
        self.btn_auto_repair.setIconSize(QSize(15, 15))
        self.btn_auto_repair.clicked.connect(self.run_auto_repair)

        self.btn_download_sel = QPushButton(" Tải xuống đã chọn")
        self.btn_download_sel.setIcon(make_svg_icon("cloud_download", "#D4D4D8", 15))
        self.btn_download_sel.setIconSize(QSize(15, 15))
        self.btn_download_sel.clicked.connect(self.download_selected_resource)

        self.btn_pause = QPushButton(" Tạm dừng")
        self.btn_pause.setIcon(make_svg_icon("pause", "#D4D4D8", 15))
        self.btn_pause.setIconSize(QSize(15, 15))
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._pause_active)

        self.btn_resume = QPushButton(" Tiếp tục")
        self.btn_resume.setIcon(make_svg_icon("play", "#D4D4D8", 15))
        self.btn_resume.setIconSize(QSize(15, 15))
        self.btn_resume.setEnabled(False)
        self.btn_resume.clicked.connect(self._resume_active)

        self.btn_cancel = QPushButton(" Hủy tải")
        self.btn_cancel.setIcon(make_svg_icon("x", "#FECDD3", 15))
        self.btn_cancel.setIconSize(QSize(15, 15))
        self.btn_cancel.setProperty("danger", True)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_active)

        self.btn_open_storage = QPushButton(" Mở thư mục lưu trữ")
        self.btn_open_storage.setIcon(make_svg_icon("folder_open", "#D4D4D8", 15))
        self.btn_open_storage.setIconSize(QSize(15, 15))
        self.btn_open_storage.clicked.connect(self._open_storage_dir)

        self.btn_rollback = QPushButton(" Khôi phục phiên bản trước")
        self.btn_rollback.setIcon(make_svg_icon("history", "#D4D4D8", 15))
        self.btn_rollback.setIconSize(QSize(15, 15))
        self.btn_rollback.clicked.connect(self.run_rollback)

        self._action_buttons = [
            self.btn_check_update,
            self.btn_update_all,
            self.btn_install_missing,
            self.btn_auto_repair,
            self.btn_download_sel,
            self.btn_pause,
            self.btn_resume,
            self.btn_cancel,
            self.btn_open_storage,
            self.btn_rollback,
        ]
        for i, btn in enumerate(self._action_buttons):
            bar_grid.addWidget(btn, i // 5, i % 5)
        root.addWidget(bar_card)

        # ===== THANH TIẾN TRÌNH TẢI (MB/s · ETA) =====
        prog_row = QHBoxLayout()
        self.lbl_op_status = QLabel("Sẵn sàng kiểm kê & cập nhật tài nguyên.")
        self.lbl_op_status.setStyleSheet("font-size: 12px;")
        self.op_progress = QProgressBar()
        self.op_progress.setRange(0, 100)
        self.op_progress.setFixedWidth(280)
        self.op_progress.setVisible(False)
        prog_row.addWidget(self.lbl_op_status, 1)
        prog_row.addWidget(self.op_progress)
        root.addLayout(prog_row)

        # ===== 9 TAB TRUNG TÂM CẬP NHẬT =====
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_overview_tab(), "Tổng quan")
        self.tabs.addTab(self._build_software_tab(), "Phần mềm")
        self.tabs.addTab(self._build_resource_table_tab("models_ai"), "Model AI")
        self.tabs.addTab(self._build_resource_table_tab("translate"), "Dịch thuật")
        self.tabs.addTab(self._build_resource_table_tab("dubbing"), "Lồng tiếng")
        self.tabs.addTab(self._build_voices_tab(), "Kho giọng")
        self.tabs.addTab(self._build_resource_table_tab("libraries"), "Thư viện")
        self.tabs.addTab(self._build_assets_tab(), "Tài nguyên")
        self.tabs.addTab(self._build_history_tab(), "Lịch sử cập nhật")
        root.addWidget(self.tabs, 1)

        # Tương thích ngược thuộc tính self.table cho code/test cũ
        self.table = self._tables_map["models_ai"][0]
        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)
        self.refresh_table()

    def _refresh_theme_icons(self, tokens) -> None:
        ico_col = "#D4D4D8" if tokens.is_dark else "#3F3F46"
        self.btn_update_all.setIcon(make_svg_icon("download", ico_col, 15))
        self.btn_install_missing.setIcon(make_svg_icon("package", ico_col, 15))
        self.btn_auto_repair.setIcon(make_svg_icon("settings", ico_col, 15))
        self.btn_download_sel.setIcon(make_svg_icon("cloud_download", ico_col, 15))
        self.btn_pause.setIcon(make_svg_icon("pause", ico_col, 15))
        self.btn_resume.setIcon(make_svg_icon("play", ico_col, 15))
        self.btn_open_storage.setIcon(make_svg_icon("folder_open", ico_col, 15))
        self.btn_rollback.setIcon(make_svg_icon("history", ico_col, 15))
        for tbl, _ in self._tables_map.values():
            apply_dark_table_theme(tbl, tokens)
        if hasattr(self, "voices_table"):
            apply_dark_table_theme(self.voices_table, tokens)
        if hasattr(self, "history_table"):
            apply_dark_table_theme(self.history_table, tokens)

    # ------------------------------------------------------------------
    # Xây dựng các Tab
    # ------------------------------------------------------------------
    def _build_overview_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        self.lbl_hw_summary = QLabel("Đang quét cấu hình phần cứng...")
        self.lbl_hw_summary.setWordWrap(True)
        hw_card = QFrame()
        hw_card.setProperty("class", "Card")
        hw_l = QVBoxLayout(hw_card)
        hw_l.addWidget(QLabel("<b>Cấu hình phần cứng máy hiện tại</b>"))
        hw_l.addWidget(self.lbl_hw_summary)
        lay.addWidget(hw_card)

        self.lbl_inv_summary = QLabel("Đang kiểm kê dự án...")
        self.lbl_inv_summary.setWordWrap(True)
        inv_card = QFrame()
        inv_card.setProperty("class", "Card")
        inv_l = QVBoxLayout(inv_card)
        inv_l.addWidget(QLabel(f"<b>Kiểm kê tổng thể dự án {get_branding().app_name}</b>"))
        inv_l.addWidget(self.lbl_inv_summary)
        lay.addWidget(inv_card)
        lay.addStretch()
        return w

    def _build_software_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)
        vinfo = self.manager.get_version_info()

        info_card = QFrame()
        info_card.setProperty("class", "Card")
        il = QVBoxLayout(info_card)
        self.lbl_sw_ver = QLabel(
            f"<b>{get_branding().app_name} v{vinfo.get('version', '2.4.0')}</b> · Kênh: {vinfo.get('channel', 'stable')} "
            f"· Ngày phát hành: {vinfo.get('release_date', '—')}"
        )
        il.addWidget(self.lbl_sw_ver)

        feed_row = QHBoxLayout()
        feed_row.addWidget(QLabel("URL nguồn cập nhật (tùy chọn):"))
        self.edt_feed_url = QLineEdit(str(vinfo.get("update_feed_url", "")))
        self.edt_feed_url.setPlaceholderText("Để trống nếu cập nhật bằng gói ZIP cục bộ")
        btn_apply_zip = QPushButton("Cập nhật từ gói ZIP cục bộ...")
        btn_apply_zip.setProperty("primary", True)
        btn_apply_zip.clicked.connect(self._update_from_local_zip)
        feed_row.addWidget(self.edt_feed_url, 1)
        feed_row.addWidget(btn_apply_zip)
        il.addLayout(feed_row)
        lay.addWidget(info_card)

        lay.addWidget(QLabel("<b>Nhật ký thay đổi (Changelog)</b>"))
        self.txt_changelog = QTextEdit()
        self.txt_changelog.setReadOnly(True)
        self.txt_changelog.setPlainText("\n\n".join(vinfo.get("changelog", [])))
        lay.addWidget(self.txt_changelog, 1)
        return w

    def _build_resource_table_tab(self, tab_key: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        tbl = QTableWidget(0, 8)
        tbl.setHorizontalHeaderLabels([
            "Tên tài nguyên",
            "Nhóm",
            "Hiện tại",
            "Mới nhất",
            "Dung lượng",
            "Yêu cầu RAM/VRAM",
            "Trạng thái",
            "Gợi ý / Mô tả",
        ])
        tbl.setAlternatingRowColors(True)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.verticalHeader().setVisible(False)
        tbl.setMouseTracking(True)
        tbl.setColumnWidth(0, 230)
        tbl.setColumnWidth(1, 145)
        tbl.setColumnWidth(2, 100)
        tbl.setColumnWidth(3, 85)
        tbl.setColumnWidth(4, 95)
        tbl.setColumnWidth(5, 130)
        tbl.setColumnWidth(6, 135)
        apply_dark_table_theme(tbl)
        lay.addWidget(tbl, 1)
        self._tables_map[tab_key] = (tbl, [])
        return w

    def _build_voices_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.voices_table = QTableWidget(0, 5)
        self.voices_table.setHorizontalHeaderLabels(["Tên giọng", "Giới tính / Vùng", "Engine", "Loại", "Trạng thái"])
        self.voices_table.setAlternatingRowColors(True)
        self.voices_table.horizontalHeader().setStretchLastSection(True)
        self.voices_table.verticalHeader().setVisible(False)
        self.voices_table.setMouseTracking(True)
        self.voices_table.setColumnWidth(0, 220)
        self.voices_table.setColumnWidth(1, 150)
        self.voices_table.setColumnWidth(2, 160)
        self.voices_table.setColumnWidth(3, 95)
        apply_dark_table_theme(self.voices_table)
        lay.addWidget(self.voices_table, 1)
        return w

    def _build_assets_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("Thư mục lưu model AI:"))
        self.edt_models_dir = QLineEdit(str(self.hub.models_root))
        self.edt_models_dir.setReadOnly(True)
        btn_pick = QPushButton("Đổi thư mục lưu model...")
        btn_pick.clicked.connect(self._pick_models_dir)
        dir_row.addWidget(self.edt_models_dir, 1)
        dir_row.addWidget(btn_pick)
        lay.addLayout(dir_row)

        tbl_wrap = self._build_resource_table_tab("assets")
        lay.addWidget(tbl_wrap, 1)
        return w

    def _build_history_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Thời gian (UTC)", "Thao tác", "Đối tượng", "Kết quả", "Chi tiết"])
        self.history_table.setAlternatingRowColors(True)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setMouseTracking(True)
        self.history_table.setColumnWidth(0, 155)
        self.history_table.setColumnWidth(1, 150)
        self.history_table.setColumnWidth(2, 190)
        self.history_table.setColumnWidth(3, 95)
        apply_dark_table_theme(self.history_table)
        lay.addWidget(self.history_table, 1)
        return w

    # ------------------------------------------------------------------
    # Nạp dữ liệu kiểm kê thật vào toàn bộ 9 tab
    # ------------------------------------------------------------------
    def refresh_table(self) -> None:
        """Quét lại trạng thái thực tế của toàn bộ hệ thống và cập nhật 9 tab."""
        snap = self.manager.scan_inventory()
        self._snapshot = snap
        hw = snap.hardware
        prof = str(self.cmb_profile.currentData() or "balanced")

        self.lbl_hw_summary.setText(
            f"• <b>Hệ điều hành:</b> {hw.os_name} &nbsp;|&nbsp; <b>Python:</b> {snap.python_version} "
            f"({'.venv đang hoạt động' if snap.venv_active else 'Python hệ thống'})<br>"
            f"• <b>CPU:</b> {hw.cpu_name} ({hw.cpu_cores} nhân) &nbsp;|&nbsp; "
            f"<b>RAM:</b> {hw.ram_available_gb:.1f} GB khả dụng / {hw.ram_total_gb:.1f} GB tổng<br>"
            f"• <b>GPU:</b> {hw.gpu_name} ({hw.vram_total_gb:.1f} GB VRAM · Driver: {hw.driver_version})<br>"
            f"• <b>CUDA:</b> {'Sẵn sàng (' + hw.cuda_version + ')' if hw.cuda_available else 'Không khả dụng'} &nbsp;|&nbsp; "
            f"<b>PyTorch:</b> {hw.torch_version} &nbsp;|&nbsp; <b>ONNX Runtime:</b> {hw.onnxruntime_version}<br>"
            f"• <b>Ổ đĩa lưu model:</b> Còn trống <b>{hw.disk_free_gb:.1f} GB</b> / {hw.disk_total_gb:.1f} GB"
        )
        miss_txt = ", ".join(snap.missing_items) if snap.missing_items else "Không có"
        brok_txt = ", ".join(snap.broken_items) if snap.broken_items else "Không có"
        self.lbl_inv_summary.setText(
            f"• <b>Phiên bản {get_branding().app_name}:</b> v{snap.app_version} &nbsp;|&nbsp; "
            f"<b>Mã nguồn:</b> {snap.source_files_count} file Python · {snap.config_files_count} file cấu hình<br>"
            f"• <b>Model AI đã nhận diện:</b> {snap.installed_models_count}/{snap.total_models_detected} đã cài đặt "
            f"&nbsp;|&nbsp; <b>Dung lượng model đã dùng:</b> {format_bytes(snap.total_disk_used_bytes)}<br>"
            f"• <b>Thành phần còn thiếu:</b> {miss_txt} &nbsp;|&nbsp; <b>Cảnh báo lỗi:</b> {brok_txt}"
        )

        # Phân loại tài nguyên vào từng tab
        buckets: dict[str, list[ManagedResource]] = {
            "models_ai": [],
            "translate": [],
            "dubbing": [],
            "libraries": [],
            "assets": [],
        }
        for r in snap.resources:
            if r.group in ("stt", "audio_sep", "video_ocr") or (r.group == "translate_offline" and not r.id.startswith("prov-")):
                buckets["models_ai"].append(r)
            if r.group in ("translate_offline", "translate_online"):
                buckets["translate"].append(r)
            if r.group == "tts":
                buckets["dubbing"].append(r)
            if r.group in ("library", "runtime"):
                buckets["libraries"].append(r)
            if r.group in ("asset", "software"):
                buckets["assets"].append(r)

        for key, items in buckets.items():
            tbl, _ = self._tables_map[key]
            self._tables_map[key] = (tbl, items)
            tbl.setRowCount(0)
            for res in items:
                row = tbl.rowCount()
                tbl.insertRow(row)
                badge_txt, _ = RESOURCE_BADGES.get(res.status, RESOURCE_BADGES["not_installed"])
                size_txt = (
                    format_bytes(res.actual_size_bytes)
                    if res.actual_size_bytes > 0
                    else (f"~{res.est_download_mb:.0f} MB" if res.est_download_mb > 0 else "—")
                )
                req_txt = (
                    f"{res.min_ram_gb:.0f}GB / {res.min_vram_gb:.1f}GB"
                    if (res.min_ram_gb > 0 or res.min_vram_gb > 0)
                    else "Nhẹ"
                )
                note = res.description
                if res.min_ram_gb > 0 or res.min_vram_gb > 0:
                    _, rec_note = recommend_for_hardware(hw, res.min_ram_gb, res.min_vram_gb, res.est_download_mb, prof)
                    note = f"{rec_note} · {res.description}"
                if res.is_paid:
                    note = f"[Trả phí · Thủ công] {note}"

                for col, val in enumerate((res.name, res.group_label, res.current_version, res.latest_version, size_txt, req_txt, badge_txt, note)):
                    it = QTableWidgetItem(val)
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    tbl.setItem(row, col, it)

        # Tab Kho giọng
        if self.voice_lib is not None:
            voices = self.voice_lib.list_all_voices()
            self.voices_table.setRowCount(0)
            for v in voices:
                r = self.voices_table.rowCount()
                self.voices_table.insertRow(r)
                kind = "Offline" if v.is_offline else "Online"
                st = RESOURCE_BADGES["installed"][0] if v.available else RESOURCE_BADGES["not_installed"][0]
                for c, val in enumerate((v.name, f"{v.gender} · {v.region}", v.engine_label, kind, st)):
                    it = QTableWidgetItem(val)
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.voices_table.setItem(r, c, it)

        # Tab Lịch sử cập nhật
        hist = self.manager.load_update_history()
        self.history_table.setRowCount(0)
        for h in hist:
            r = self.history_table.rowCount()
            self.history_table.insertRow(r)
            for c, k in enumerate(("timestamp", "action", "target", "status", "detail")):
                it = QTableWidgetItem(str(h.get(k, "")))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.history_table.setItem(r, c, it)

    # ------------------------------------------------------------------
    # Chạy nền có Tạm dừng / Tiếp tục / Hủy tải
    # ------------------------------------------------------------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for b in (
            self.btn_check_update,
            self.btn_update_all,
            self.btn_install_missing,
            self.btn_auto_repair,
            self.btn_download_sel,
            self.btn_rollback,
        ):
            b.setEnabled(not busy)
        self.btn_pause.setEnabled(busy)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(busy)
        self.op_progress.setVisible(busy)
        if busy:
            self.op_progress.setValue(0)
        if status_text:
            self.lbl_op_status.setText(status_text)

    def _run_bg(
        self,
        title: str,
        fn: Callable[[TaskControl, Callable[[int, int, str], None]], Any],
        on_done: Callable[[bool, Any, str], None],
    ) -> None:
        if self._busy:
            QMessageBox.information(self, "Đang xử lý", "Đang có tác vụ tải/cập nhật chạy nền. Vui lòng chờ hoàn tất.")
            return
        self._control = TaskControl()
        self._set_busy(True, title)
        th = QThread(self)
        worker = _ResourceWorker(fn, self._control)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _prog(cur: int, tot: int, msg: str) -> None:
            pct = int(round((cur / tot) * 100)) if tot > 0 else 0
            self.op_progress.setValue(max(0, min(100, pct)))
            self.lbl_op_status.setText(msg)

        def _fin(ok: bool, res: Any, err: str) -> None:
            self._set_busy(False, "Hoàn tất." if ok else err)
            th.quit()
            worker.deleteLater()
            th.deleteLater()
            self._worker_thread = None
            self._worker = None
            self._control = None
            on_done(ok, res, err)
            self.refresh_table()
            self.resources_changed.emit()

        worker.progress.connect(_prog)
        worker.finished.connect(_fin)
        self._worker_thread = th
        self._worker = worker
        th.start()

    def _pause_active(self) -> None:
        if self._control is not None:
            self._control.request_pause()
            self.btn_pause.setEnabled(False)
            self.btn_resume.setEnabled(True)
            self.lbl_op_status.setText("⏸ Đã tạm dừng tải xuống...")

    def _resume_active(self) -> None:
        if self._control is not None:
            self._control.resume()
            self.btn_pause.setEnabled(True)
            self.btn_resume.setEnabled(False)
            self.lbl_op_status.setText("▶ Tiếp tục tải xuống...")

    def _cancel_active(self) -> None:
        if self._control is not None:
            self._control.request_cancel()
            self.lbl_op_status.setText("Đang hủy tác vụ...")

    # ------------------------------------------------------------------
    # Hành động của 10 nút chức năng
    # ------------------------------------------------------------------
    def _on_profile_changed(self) -> None:
        prof = str(self.cmb_profile.currentData() or "balanced")
        self.hub.config.set("hardware_profile_mode", prof, save=True)
        self.refresh_table()

    def check_updates_and_rescan(self) -> None:
        def _work(_ctrl, prog):
            prog(20, 100, "🟡 Đang kiểm tra phiên bản phần mềm & kiểm kê tài nguyên...")
            sw = self.manager.check_software_update()
            prog(100, 100, sw["message"])
            return sw

        def _done(ok: bool, sw: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi kiểm tra cập nhật", err)
                return
            QMessageBox.information(self, f"Kiểm tra cập nhật {get_branding().app_name}", sw["message"])

        self._run_bg("🟡 Đang kiểm tra cập nhật...", _work, _done)

    def run_update_all(self) -> None:
        sw = self.manager.check_software_update()
        if not sw.get("has_update"):
            QMessageBox.information(
                self,
                "Cập nhật tất cả",
                f"{sw['message']}\n\nCác model tùy chọn dung lượng lớn không tự tải hàng loạt để tiết kiệm ổ đĩa — hãy chọn model cụ thể và bấm 'Tải xuống đã chọn'.",
            )
            return
        QMessageBox.information(self, "Có bản cập nhật mới", f"Phát hiện {get_branding().app_name} v{sw['latest_version']}. Hãy tải gói ZIP phát hành rồi chọn 'Cập nhật từ gói ZIP cục bộ'.")

    def run_install_missing(self) -> None:
        if self.manager.provider_setup is None:
            QMessageBox.information(self, "Thành phần cốt lõi", "Môi trường hiện tại đã đầy đủ.")
            return
        missing = self.manager.provider_setup.find_missing_packages()
        if not missing:
            QMessageBox.information(self, "Đầy đủ thư viện", "Tất cả thư viện Python cốt lõi đã được cài đặt đầy đủ.")
            return

        def _work(ctrl, prog):
            return self.manager.provider_setup.install_missing_components(missing, on_progress=prog, control=ctrl)

        def _done(ok: bool, res: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi cài đặt", err)
                return
            succ, msg = res
            QMessageBox.information(self, "Cài đặt thành phần thiếu", msg) if succ else QMessageBox.warning(self, "Cài đặt lỗi", msg)

        self._run_bg("🔵 Đang cài đặt thành phần còn thiếu...", _work, _done)

    def run_auto_repair(self) -> None:
        def _work(_ctrl, prog):
            return self.manager.run_auto_repair(on_progress=prog)

        def _done(ok: bool, rep: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi tự động sửa chữa", err)
                return
            body = (
                f"Đã kiểm tra: {rep.checked_count} hạng mục\n"
                f"• Đã sửa: {len(rep.fixed_items)}\n"
                f"• Cảnh báo: {len(rep.warnings)}\n"
                f"• Lỗi nghiêm trọng: {len(rep.errors)}\n"
                f"Nhật ký: {rep.log_path}"
            )
            if rep.fixed_items:
                body += "\n\nĐã khắc phục:\n- " + "\n- ".join(rep.fixed_items)
            if rep.errors:
                body += "\n\nCần xử lý:\n- " + "\n- ".join(rep.errors)
            QMessageBox.information(self, "Kết quả Tự động sửa chữa", body)

        self._run_bg("🟡 Đang kiểm tra & tự động sửa chữa hệ thống...", _work, _done)

    def _current_selected_resource(self) -> ManagedResource | None:
        tab_idx = self.tabs.currentIndex()
        key_by_idx = {2: "models_ai", 3: "translate", 4: "dubbing", 6: "libraries", 7: "assets"}
        key = key_by_idx.get(tab_idx)
        if not key or key not in self._tables_map:
            return None
        tbl, items = self._tables_map[key]
        row = tbl.currentRow()
        if 0 <= row < len(items):
            return items[row]
        return None

    def download_selected_resource(self) -> None:
        res = self._current_selected_resource()
        if res is None:
            QMessageBox.information(self, "Chưa chọn tài nguyên", "Hãy chọn một dòng trong tab Model AI / Dịch thuật / Lồng tiếng / Thư viện trước.")
            return
        if res.install_type == "external":
            if res.url:
                webbrowser.open(res.url)
            QMessageBox.information(self, res.name, f"Đã mở trang phát hành chính thức của {res.name}:\n{res.url}")
            return
        if res.install_type == "builtin":
            QMessageBox.information(self, res.name, f"Thành phần này đã được tích hợp sẵn trong {get_branding().app_name}.")
            return

        # Cảnh báo nếu tài nguyên dung lượng lớn (> 1000 MB) hoặc vượt RAM/VRAM
        if res.est_download_mb >= 1000 or (self._snapshot and res.min_vram_gb > self._snapshot.hardware.vram_total_gb > 0):
            ans = QMessageBox.question(
                self,
                "Cảnh báo dung lượng / phần cứng",
                f"Bạn chuẩn bị tải '{res.name}' (~{res.est_download_mb:.0f} MB).\n"
                f"Yêu cầu RAM: {res.min_ram_gb:.0f} GB · VRAM: {res.min_vram_gb:.1f} GB.\n\nTiếp tục tải xuống?",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        def _work(ctrl, prog):
            return self.manager.download_resource(res, force=False, control=ctrl, on_progress=prog)

        def _done(ok: bool, out: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Tải xuống dừng/lỗi", err)
                return
            succ, msg = out
            QMessageBox.information(self, res.name, msg) if succ else QMessageBox.warning(self, res.name, msg)

        self._run_bg(f"🔵 Đang tải xuống {res.name}...", _work, _done)

    def _update_from_local_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Chọn gói cập nhật {get_branding().app_name} (.zip)", "", "Gói cập nhật ZIP (*.zip)")
        if not path:
            return
        ok, msg = self.manager.apply_zip_update(Path(path), is_busy_fn=self.is_app_busy_fn)
        self.refresh_table()
        if ok:
            QMessageBox.information(self, "Cập nhật thành công — 🟣 Cần khởi động lại", msg + f"\n\nVui lòng khởi động lại {get_branding().app_name} để áp dụng hoàn toàn.")
        else:
            QMessageBox.warning(self, "Cập nhật không thành công", msg)

    def run_rollback(self) -> None:
        ans = QMessageBox.question(
            self,
            "Khôi phục phiên bản trước",
            "Bạn có chắc muốn khôi phục mã nguồn về bản sao lưu gần nhất? (Dữ liệu người dùng, API key & model AI được giữ nguyên.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ok, msg = self.manager.rollback_last_update()
        self.refresh_table()
        QMessageBox.information(self, "Khôi phục phiên bản", msg) if ok else QMessageBox.warning(self, "Không thể khôi phục", msg)

    def _open_storage_dir(self) -> None:
        target = self.hub.models_root
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _pick_models_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu trữ Model AI", str(self.hub.models_root))
        if not folder:
            return
        self.hub.config.set("models_dir", folder, save=True)
        self.hub.models_root = Path(folder)
        self.edt_models_dir.setText(folder)
        self.refresh_table()
