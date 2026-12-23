from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import ConnectionStatus, Segment
from core.subtitle_io import ms_to_srt_time
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager


class _ConnCheckWorker(QObject):
    finished = Signal(dict)

    def __init__(self, provider) -> None:
        super().__init__()
        self._provider = provider

    def run(self) -> None:
        try:
            if hasattr(self._provider, "verify_live_connection"):
                res = self._provider.verify_live_connection()
                self.finished.emit(res)
                return
            chk = self._provider.check_connection()
            if chk.status == ConnectionStatus.CONNECTED:
                self.finished.emit({"ok": True, "code": "ready", "message": chk.message})
            elif chk.status == ConnectionStatus.EXPIRED:
                self.finished.emit({"ok": False, "code": "logged_out", "message": chk.message})
            else:
                self.finished.emit({"ok": False, "code": "bridge_offline", "message": chk.message})
        except Exception as exc:
            self.finished.emit({"ok": False, "code": "bridge_offline", "message": str(exc)})


class TranslateView(QWidget):
    """Màn hình Dịch: bảng 2 cột gốc/dịch sửa trực tiếp, chọn provider/model, từ điển, xưng hô, dịch lại dòng chọn."""

    def __init__(
        self,
        registry: ProviderRegistry,
        on_translate_all: Callable[[str, str], None],
        on_translate_selected: Callable[[str, str, list[int]], None],
        on_open_glossary: Callable[[], None],
        on_segment_edited: Callable[[int, str], None],
        on_export_subtitle: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.on_translate_all = on_translate_all
        self.on_translate_selected = on_translate_selected
        self.on_open_glossary = on_open_glossary
        self.on_segment_edited = on_segment_edited
        self.on_export_subtitle = on_export_subtitle
        self._segments: list[Segment] = []
        self._suppress_edit_signal = False
        self._check_threads: list[QThread] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        # Thẻ kính đầu trang (đồng bộ 100% Theme Đen-Trắng-Đỏ & Aurora Background)
        hdr_card = QFrame()
        hdr_card.setProperty("class", "Card")
        hc_lay = QVBoxLayout(hdr_card)
        hc_lay.setContentsMargins(12, 10, 12, 10)
        hc_lay.setSpacing(8)

        lbl_t = QLabel("Dịch thuật SRT đa ngôn ngữ")
        lbl_t.setStyleSheet("color: #FFFFFF; font-size: 20px; font-weight: 700; background: transparent;")
        hc_lay.addWidget(lbl_t)

        # Thanh công cụ
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("Nguồn dịch:"))
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumWidth(210)
        bar.addWidget(self.provider_combo)

        bar.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(190)
        bar.addWidget(self.model_combo)

        self.btn_refresh_models = QPushButton(" Tải model")
        self.btn_refresh_models.setIcon(make_svg_icon("refresh_cw", "#D4D4D8", 15))
        self.btn_refresh_models.setIconSize(QSize(15, 15))
        self.btn_refresh_models.clicked.connect(self.reload_models)
        bar.addWidget(self.btn_refresh_models)

        self.btn_check_conn = QPushButton(" Kiểm tra kết nối")
        self.btn_check_conn.setIcon(make_svg_icon("cable", "#D4D4D8", 15))
        self.btn_check_conn.setIconSize(QSize(15, 15))
        self.btn_check_conn.setToolTip("Xác minh kết nối thực tế, đăng nhập và quyền sử dụng model trước khi dịch")
        self.btn_check_conn.clicked.connect(self.check_active_connection)
        bar.addWidget(self.btn_check_conn)

        self.btn_glossary = QPushButton(" Từ điển && Xưng hô")
        self.btn_glossary.setIcon(make_svg_icon("book_open", "#D4D4D8", 15))
        self.btn_glossary.setIconSize(QSize(15, 15))
        self.btn_glossary.clicked.connect(self.on_open_glossary)
        bar.addWidget(self.btn_glossary)

        # Hàng 2: Phương thức dịch (Online / Offline / Tự động) + 10 Phong cách dịch + Quản lý Model Offline
        from core.offline_translate_manager import TRANSLATION_STYLES

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("Phương thức:"))
        self.cmb_translate_mode = QComboBox()
        self.cmb_translate_mode.addItem("Tự động lựa chọn", "auto")
        self.cmb_translate_mode.addItem("Dịch AI Online", "online")
        self.cmb_translate_mode.addItem("Dịch AI Offline (Không gửi lên mạng)", "offline")
        self.cmb_translate_mode.currentIndexChanged.connect(self._on_translate_mode_changed)
        row2.addWidget(self.cmb_translate_mode)

        row2.addWidget(QLabel("Phong cách dịch:"))
        self.cmb_translate_style = QComboBox()
        for scode, slbl in TRANSLATION_STYLES:
            self.cmb_translate_style.addItem(slbl, scode)
        row2.addWidget(self.cmb_translate_style)

        self.btn_offline_models = QPushButton(" Quản lý Model Dịch Offline (8 Model)")
        self.btn_offline_models.setIcon(make_svg_icon("package", "#D4D4D8", 15))
        self.btn_offline_models.setIconSize(QSize(15, 15))
        self.btn_offline_models.clicked.connect(self._open_offline_model_center)
        row2.addWidget(self.btn_offline_models)
        row2.addStretch(1)
        hc_lay.addLayout(row2)

        bar.addStretch()

        self.btn_retranslate = QPushButton(" Dịch lại dòng chọn")
        self.btn_retranslate.setIcon(make_svg_icon("refresh_cw", "#D4D4D8", 15))
        self.btn_retranslate.setIconSize(QSize(15, 15))
        self.btn_retranslate.clicked.connect(self._trigger_retranslate)
        bar.addWidget(self.btn_retranslate)

        self.btn_translate_all = QPushButton(" Dịch toàn bộ")
        self.btn_translate_all.setIcon(make_svg_icon("languages", "#FFFFFF", 16))
        self.btn_translate_all.setIconSize(QSize(16, 16))
        self.btn_translate_all.setProperty("primary", True)
        self.btn_translate_all.setToolTip("Dịch các dòng chưa có bản dịch (tự lưu từng lô và tiếp tục nếu bị gián đoạn)")
        self.btn_translate_all.clicked.connect(self._trigger_translate_all)
        bar.addWidget(self.btn_translate_all)

        self.btn_export = QPushButton(" Lưu / Xuất SRT...")
        self.btn_export.setIcon(make_svg_icon("download", "#D4D4D8", 15))
        self.btn_export.setIconSize(QSize(15, 15))
        self.btn_export.clicked.connect(self._pick_export)
        bar.addWidget(self.btn_export)

        hc_lay.addLayout(bar)

        # Dòng trạng thái kết nối 6 cấp (chỉ báo 'Sẵn sàng dịch' sau khi xác minh thành công!)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 2, 0, 0)
        self.lbl_conn_status = QLabel("⚪ Chưa kiểm tra kết nối · Bấm 'Kiểm tra kết nối' trước khi dịch.")
        self.lbl_conn_status.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        status_row.addWidget(self.lbl_conn_status)
        status_row.addStretch()
        hc_lay.addLayout(status_row)
        layout.addWidget(hdr_card)

        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)

        # Bảng 2 cột Gốc / Dịch (kèm #, Mốc thời gian, Nhân vật)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Mốc thời gian", "Nhân vật", "Lời gốc", "Bản dịch (sửa trực tiếp)"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 48)
        self.table.setColumnWidth(1, 185)
        self.table.setColumnWidth(2, 95)
        self.table.setColumnWidth(3, 330)
        self.table.verticalHeader().setVisible(False)
        self.table.setMouseTracking(True)
        self.table.itemChanged.connect(self._on_item_changed)
        apply_dark_table_theme(self.table)
        layout.addWidget(self.table, 1)

        self.provider_combo.currentIndexChanged.connect(self.reload_models)
        self.reload_providers()

    def _refresh_theme_icons(self, tokens) -> None:
        ico_col = "#D4D4D8" if tokens.is_dark else "#3F3F46"
        self.btn_refresh_models.setIcon(make_svg_icon("refresh_cw", ico_col, 15))
        self.btn_check_conn.setIcon(make_svg_icon("cable", ico_col, 15))
        self.btn_glossary.setIcon(make_svg_icon("book_open", ico_col, 15))
        self.btn_retranslate.setIcon(make_svg_icon("refresh_cw", ico_col, 15))
        self.btn_export.setIcon(make_svg_icon("download", ico_col, 15))
        apply_dark_table_theme(self.table, tokens)

    def reload_providers(self) -> None:
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for spec in self.registry.list_specs(kind="translate"):
            suffix = "" if spec.implemented else f" [GĐ{spec.stage}]"
            self.provider_combo.addItem(f"{spec.name}{suffix}", spec.id)
        self.provider_combo.blockSignals(False)
        self.reload_models()

    def reload_models(self) -> None:
        self.model_combo.clear()
        provider_id = self.provider_combo.currentData()
        if not provider_id:
            return
        self.set_connection_badge("idle", "Chưa kiểm tra kết nối · Bấm 'Kiểm tra kết nối' trước khi dịch.")
        try:
            provider = self.registry.get_translate_provider(provider_id)
            models = provider.list_models()
            for m in models:
                self.model_combo.addItem(m.name, m.id)
            if not models:
                self.model_combo.addItem("(Chưa có model — kiểm tra kết nối)", "")
        except ProviderNotImplementedError as exc:
            self.model_combo.addItem(str(exc), "")
        except Exception as exc:
            self.model_combo.addItem(f"Lỗi: {exc}", "")

    def set_connection_badge(self, code: str, detail: str = "") -> None:
        presets = {
            "ready": ("🟢 Đã kết nối – Sẵn sàng dịch", "#4ade80"),
            "checking": ("🟡 Đang kiểm tra kết nối...", "#facc15"),
            "logged_out": ("🔴 Chưa đăng nhập", "#f87171"),
            "permission_denied": ("🔴 Không có quyền sử dụng model", "#f87171"),
            "bridge_offline": ("🔴 Mất kết nối Web Bridge", "#f87171"),
            "rate_limited": ("🟠 Đã đạt giới hạn sử dụng", "#fb923c"),
            "idle": ("⚪ Chưa kiểm tra kết nối", "#A1A1AA"),
        }
        title, color = presets.get(code, ("🔴 Lỗi kết nối", "#f87171"))
        short_detail = (detail or "").splitlines()[0].strip()
        txt = f"{title}" if (not short_detail or short_detail in title) else f"{title} · {short_detail}"
        self.lbl_conn_status.setText(txt)
        self.lbl_conn_status.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600;")
        if detail:
            self.lbl_conn_status.setToolTip(detail)

    def check_active_connection(self) -> None:
        provider_id = str(self.provider_combo.currentData() or "")
        if not provider_id:
            return
        try:
            provider = self.registry.get_translate_provider(provider_id)
        except Exception as exc:
            self.set_connection_badge("bridge_offline", str(exc))
            return

        self.btn_check_conn.setEnabled(False)
        self.set_connection_badge("checking", "Đang xác minh phiên đăng nhập và quyền chạy model...")

        th = QThread(self)
        worker = _ConnCheckWorker(provider)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _done(res: dict) -> None:
            self.btn_check_conn.setEnabled(True)
            code = str(res.get("code") or ("ready" if res.get("ok") else "bridge_offline"))
            self.set_connection_badge(code, str(res.get("message") or ""))
            if code == "ready" and res.get("model"):
                self.reload_models()
                self.set_connection_badge("ready", f"Model đang dùng: {res.get('model')}")
            th.quit()
            worker.deleteLater()
            if th in self._check_threads:
                self._check_threads.remove(th)

        worker.finished.connect(_done)
        self._check_threads.append(th)
        th.start()

    def set_segments(self, segments: list[Segment]) -> None:
        self._segments = segments
        self._suppress_edit_signal = True
        self.table.setRowCount(0)
        for seg in segments:
            r = self.table.rowCount()
            self.table.insertRow(r)

            it_idx = QTableWidgetItem(str(seg.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_time = QTableWidgetItem(f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_spk = QTableWidgetItem(seg.speaker_id)
            it_spk.setFlags(it_spk.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_src = QTableWidgetItem(seg.source_text)
            it_src.setFlags(it_src.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_tgt = QTableWidgetItem(seg.translated_text)

            self.table.setItem(r, 0, it_idx)
            self.table.setItem(r, 1, it_time)
            self.table.setItem(r, 2, it_spk)
            self.table.setItem(r, 3, it_src)
            self.table.setItem(r, 4, it_tgt)
        self._suppress_edit_signal = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit_signal or item.column() != 4:
            return
        row = item.row()
        if 0 <= row < len(self._segments):
            self.on_segment_edited(row, item.text())

    def _trigger_translate_all(self) -> None:
        pid = str(self.provider_combo.currentData() or "")
        mid = str(self.model_combo.currentData() or "")
        self.on_translate_all(pid, mid)

    def _trigger_retranslate(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if not rows:
            return
        pid = str(self.provider_combo.currentData() or "")
        mid = str(self.model_combo.currentData() or "")
        self.on_translate_selected(pid, mid, rows)

    def _on_translate_mode_changed(self) -> None:
        mode = str(self.cmb_translate_mode.currentData() or "auto")
        if mode == "offline":
            idx = self.provider_combo.findData("ollama")
            if idx >= 0:
                self.provider_combo.setCurrentIndex(idx)
                self.reload_models()

    def _open_offline_model_center(self) -> None:
        from ui.dialogs.offline_translate_center_dialog import OfflineTranslateCenterDialog

        dlg = OfflineTranslateCenterDialog(models_root=Path("models"), parent=self)
        if dlg.exec() == dlg.DialogCode.Accepted and dlg.selected_ollama_tag:
            idx = self.provider_combo.findData("ollama")
            if idx >= 0:
                self.provider_combo.setCurrentIndex(idx)
                self.reload_models()
            midx = self.model_combo.findData(dlg.selected_ollama_tag)
            if midx >= 0:
                self.model_combo.setCurrentIndex(midx)

    def _pick_export(self) -> None:
        if not self.on_export_subtitle:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu / Xuất phụ đề đã dịch",
            "output_vi.srt",
            "SRT (*.srt);;ASS (*.ass);;TXT kịch bản (*.txt)",
        )
        if path:
            self.on_export_subtitle(Path(path))
