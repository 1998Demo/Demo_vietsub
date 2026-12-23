from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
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
from ui.widgets.premium_ui_kit import PREMIUM_PALETTE, show_toast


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
    """Module Dịch SRT đa ngôn ngữ — 2 cột đồng bộ (Phụ đề gốc / Phụ đề đã dịch), Tìm & Thay thế, Undo/Redo."""

    send_to_dubbing_requested = Signal()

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
        self._syncing_scroll = False
        self._check_threads: list[QThread] = []
        self._undo_stack: list[tuple[int, str, str]] = []
        self._redo_stack: list[tuple[int, str, str]] = []
        self._flagged_rows: set[int] = set()

        self.setObjectName("TranslateViewRoot")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(12)

        # ---- THẺ ĐIỀU KHIỂN PHÍA TRÊN ----
        hdr_card = QFrame()
        hdr_card.setObjectName("TransCard")
        hc_lay = QVBoxLayout(hdr_card)
        hc_lay.setContentsMargins(16, 14, 16, 14)
        hc_lay.setSpacing(10)

        # Hàng tiêu đề + chọn ngôn ngữ (Nguồn ⇄ Đích) + Nút Bắt đầu dịch
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        ico = QLabel()
        ico.setFixedSize(36, 36)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background-color: #111218; border: 1px solid #2C2F3A; border-radius: 10px;")
        ico.setPixmap(make_svg_icon("languages", PREMIUM_PALETTE["accent_red"], 19).pixmap(QSize(19, 19)))

        lbl_t = QLabel("Dịch SRT đa ngôn ngữ")
        lbl_t.setStyleSheet("color: #F5F6FA; font-size: 20px; font-weight: 700; background: transparent;")
        top_row.addWidget(ico)
        top_row.addWidget(lbl_t)
        top_row.addSpacing(12)

        self.cmb_src_lang = QComboBox()
        self.cmb_src_lang.setObjectName("TransCombo")
        self.cmb_src_lang.setFixedHeight(36)
        for lbl, code in [("Tự động", "auto"), ("Trung (ZH)", "zh"), ("Anh (EN)", "en"), ("Nhật (JA)", "ja"), ("Hàn (KO)", "ko"), ("Việt (VI)", "vi")]:
            self.cmb_src_lang.addItem(lbl, code)

        self.btn_swap_lang = QPushButton("⇄")
        self.btn_swap_lang.setObjectName("TransBtnSec")
        self.btn_swap_lang.setFixedSize(36, 36)
        self.btn_swap_lang.setToolTip("Đảo ngôn ngữ nguồn và đích")
        self.btn_swap_lang.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_swap_lang.clicked.connect(self._swap_languages)

        self.cmb_tgt_lang = QComboBox()
        self.cmb_tgt_lang.setObjectName("TransCombo")
        self.cmb_tgt_lang.setFixedHeight(36)
        for lbl, code in [("Tiếng Việt (VI)", "vi"), ("Tiếng Anh (EN)", "en"), ("Tiếng Trung (ZH)", "zh"), ("Tiếng Nhật (JA)", "ja"), ("Tiếng Hàn (KO)", "ko")]:
            self.cmb_tgt_lang.addItem(lbl, code)

        top_row.addWidget(self.cmb_src_lang)
        top_row.addWidget(self.btn_swap_lang)
        top_row.addWidget(self.cmb_tgt_lang)
        top_row.addStretch(1)

        self.btn_translate_all = QPushButton("  Bắt đầu dịch toàn bộ")
        self.btn_translate_all.setObjectName("TransBtnPrimary")
        self.btn_translate_all.setProperty("primary", True)
        self.btn_translate_all.setIcon(make_svg_icon("languages", "#FFFFFF", 16))
        self.btn_translate_all.setFixedHeight(38)
        self.btn_translate_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_translate_all.clicked.connect(self._trigger_translate_all)

        self.btn_export = QPushButton("  Xuất SRT")
        self.btn_export.setObjectName("TransBtnSec")
        self.btn_export.setIcon(make_svg_icon("download", "#F5F6FA", 15))
        self.btn_export.setFixedHeight(38)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._pick_export)

        self.btn_send_dub = QPushButton("  Sang lồng tiếng")
        self.btn_send_dub.setObjectName("TransBtnSec")
        self.btn_send_dub.setIcon(make_svg_icon("mic", PREMIUM_PALETTE["accent_red_light"], 15))
        self.btn_send_dub.setFixedHeight(38)
        self.btn_send_dub.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_dub.clicked.connect(self._emit_send_to_dubbing)

        top_row.addWidget(self.btn_translate_all)
        top_row.addWidget(self.btn_export)
        top_row.addWidget(self.btn_send_dub)
        hc_lay.addLayout(top_row)

        # Hàng 2: Nguồn dịch · Model · Phương thức · Phong cách · Từ điển · Kiểm tra kết nối
        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.provider_combo = QComboBox()
        self.provider_combo.setObjectName("TransCombo")
        self.provider_combo.setFixedHeight(34)
        self.provider_combo.setMinimumWidth(190)

        self.model_combo = QComboBox()
        self.model_combo.setObjectName("TransCombo")
        self.model_combo.setFixedHeight(34)
        self.model_combo.setMinimumWidth(175)

        from core.offline_translate_manager import TRANSLATION_STYLES

        self.cmb_translate_mode = QComboBox()
        self.cmb_translate_mode.setObjectName("TransCombo")
        self.cmb_translate_mode.setFixedHeight(34)
        self.cmb_translate_mode.addItem("Tự động", "auto")
        self.cmb_translate_mode.addItem("AI Online", "online")
        self.cmb_translate_mode.addItem("AI Offline", "offline")
        self.cmb_translate_mode.currentIndexChanged.connect(self._on_translate_mode_changed)

        self.cmb_translate_style = QComboBox()
        self.cmb_translate_style.setObjectName("TransCombo")
        self.cmb_translate_style.setFixedHeight(34)
        for scode, slbl in TRANSLATION_STYLES:
            self.cmb_translate_style.addItem(slbl, scode)

        self.btn_refresh_models = QPushButton(" Tải model")
        self.btn_refresh_models.setObjectName("TransBtnSec")
        self.btn_refresh_models.setIcon(make_svg_icon("refresh_cw", "#F5F6FA", 14))
        self.btn_refresh_models.setFixedHeight(34)
        self.btn_refresh_models.clicked.connect(self.reload_models)

        self.btn_check_conn = QPushButton(" Kiểm tra")
        self.btn_check_conn.setObjectName("TransBtnSec")
        self.btn_check_conn.setIcon(make_svg_icon("cable", "#F5F6FA", 14))
        self.btn_check_conn.setFixedHeight(34)
        self.btn_check_conn.clicked.connect(self.check_active_connection)

        self.btn_glossary = QPushButton(" Từ điển")
        self.btn_glossary.setObjectName("TransBtnSec")
        self.btn_glossary.setIcon(make_svg_icon("book_open", "#F5F6FA", 14))
        self.btn_glossary.setFixedHeight(34)
        self.btn_glossary.clicked.connect(self.on_open_glossary)

        self.btn_offline_models = QPushButton(" Model Offline")
        self.btn_offline_models.setObjectName("TransBtnSec")
        self.btn_offline_models.setIcon(make_svg_icon("package", "#F5F6FA", 14))
        self.btn_offline_models.setFixedHeight(34)
        self.btn_offline_models.clicked.connect(self._open_offline_model_center)

        for w in (
            self.provider_combo,
            self.model_combo,
            self.cmb_translate_mode,
            self.cmb_translate_style,
            self.btn_refresh_models,
            self.btn_check_conn,
            self.btn_glossary,
            self.btn_offline_models,
        ):
            bar.addWidget(w)
        bar.addStretch(1)
        hc_lay.addLayout(bar)

        # Hàng 3: Tìm & Thay thế + Dịch lại + Đánh dấu lỗi + Sao chép + Undo/Redo + Trạng thái
        tools_row = QHBoxLayout()
        tools_row.setSpacing(6)

        self.edt_find = QLineEdit()
        self.edt_find.setObjectName("TransInput")
        self.edt_find.setFixedHeight(32)
        self.edt_find.setPlaceholderText("Tìm kiếm trong bản dịch...")
        self.edt_find.setMaximumWidth(200)

        self.edt_replace = QLineEdit()
        self.edt_replace.setObjectName("TransInput")
        self.edt_replace.setFixedHeight(32)
        self.edt_replace.setPlaceholderText("Thay thế bằng...")
        self.edt_replace.setMaximumWidth(170)

        self.btn_replace_all = QPushButton("Thay thế")
        self.btn_replace_all.setObjectName("TransBtnSec")
        self.btn_replace_all.setFixedHeight(32)
        self.btn_replace_all.clicked.connect(self._replace_in_translations)

        self.btn_retranslate = QPushButton(" Dịch lại chọn")
        self.btn_retranslate.setObjectName("TransBtnSec")
        self.btn_retranslate.setIcon(make_svg_icon("refresh_cw", "#F5F6FA", 14))
        self.btn_retranslate.setFixedHeight(32)
        self.btn_retranslate.clicked.connect(self._trigger_retranslate)

        self.btn_flag_err = QPushButton("Đánh dấu lỗi")
        self.btn_flag_err.setObjectName("TransBtnSec")
        self.btn_flag_err.setFixedHeight(32)
        self.btn_flag_err.clicked.connect(self._toggle_flag_selected)

        self.btn_copy_sel = QPushButton("Sao chép")
        self.btn_copy_sel.setObjectName("TransBtnSec")
        self.btn_copy_sel.setFixedHeight(32)
        self.btn_copy_sel.clicked.connect(self._copy_selected_translation)

        self.btn_undo = QPushButton("↶ Hoàn tác")
        self.btn_undo.setObjectName("TransBtnSec")
        self.btn_undo.setFixedHeight(32)
        self.btn_undo.clicked.connect(self._undo_edit)

        self.btn_redo = QPushButton("↷ Làm lại")
        self.btn_redo.setObjectName("TransBtnSec")
        self.btn_redo.setFixedHeight(32)
        self.btn_redo.clicked.connect(self._redo_edit)

        self.lbl_conn_status = QLabel("Chưa kiểm tra kết nối")
        self.lbl_conn_status.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 600;")

        for w in (
            self.edt_find,
            self.edt_replace,
            self.btn_replace_all,
            self.btn_retranslate,
            self.btn_flag_err,
            self.btn_copy_sel,
            self.btn_undo,
            self.btn_redo,
        ):
            tools_row.addWidget(w)
        tools_row.addStretch(1)
        tools_row.addWidget(self.lbl_conn_status)
        hc_lay.addLayout(tools_row)
        layout.addWidget(hdr_card)

        # ---- KHU VỰC CHÍNH: HAI CỘT ĐỒNG BỘ (PHỤ ĐỀ GỐC | PHỤ ĐỀ ĐÃ DỊCH) ----
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(6)
        splitter.setStyleSheet("QSplitter::handle { background: #232630; border-radius: 3px; }")

        # Cột trái: PHỤ ĐỀ GỐC
        left_box = QFrame()
        left_box.setObjectName("TransCard")
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(6)
        lbl_l = QLabel("PHỤ ĐỀ GỐC")
        lbl_l.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 700; letter-spacing: 1px;")
        ll.addWidget(lbl_l)

        self.src_table = QTableWidget(0, 4)
        self.src_table.setHorizontalHeaderLabels(["#", "Bắt đầu → Kết thúc", "Vai", "Nội dung gốc"])
        self.src_table.setAlternatingRowColors(True)
        self.src_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.src_table.horizontalHeader().setStretchLastSection(True)
        self.src_table.verticalHeader().setVisible(False)
        self.src_table.verticalHeader().setDefaultSectionSize(44)
        self.src_table.setColumnWidth(0, 44)
        self.src_table.setColumnWidth(1, 175)
        self.src_table.setColumnWidth(2, 65)
        apply_dark_table_theme(self.src_table)
        ll.addWidget(self.src_table, 1)

        # Cột phải: PHỤ ĐỀ ĐÃ DỊCH (sửa trực tiếp + Trạng thái)
        right_box = QFrame()
        right_box.setObjectName("TransCard")
        rl = QVBoxLayout(right_box)
        rl.setContentsMargins(10, 10, 10, 10)
        rl.setSpacing(6)
        lbl_r = QLabel("PHỤ ĐỀ ĐÃ DỊCH (SỬA TRỰC TIẾP)")
        lbl_r.setStyleSheet(f"color: {PREMIUM_PALETTE['accent_red_light']}; font-size: 12px; font-weight: 700; letter-spacing: 1px;")
        rl.addWidget(lbl_r)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Bản dịch (nhấp đúp để sửa)", "Trạng thái"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(2, 105)
        self.table.horizontalHeader().setSectionResizeMode(1, self.table.horizontalHeader().ResizeMode.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        apply_dark_table_theme(self.table)
        rl.addWidget(self.table, 1)

        # Đồng bộ cuộn dọc & chọn dòng giữa 2 bảng
        self.src_table.verticalScrollBar().valueChanged.connect(self._sync_scroll_from_src)
        self.table.verticalScrollBar().valueChanged.connect(self._sync_scroll_from_tgt)
        self.src_table.currentCellChanged.connect(lambda r, _c, _pr, _pc: self._sync_row_selection(r, from_src=True))
        self.table.currentCellChanged.connect(lambda r, _c, _pr, _pc: self._sync_row_selection(r, from_src=False))

        splitter.addWidget(left_box)
        splitter.addWidget(right_box)
        splitter.setSizes([520, 560])
        layout.addWidget(splitter, 1)

        self._apply_styles()
        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)
        self.provider_combo.currentIndexChanged.connect(self.reload_models)
        self.reload_providers()

    def _apply_styles(self) -> None:
        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QWidget#TranslateViewRoot {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
                font-family: {p['font_family']};
            }}
            QFrame#TransCard {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 14px;
            }}
            QPushButton#TransBtnPrimary {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
                border: 1px solid {p['accent_red_light']};
                border-radius: 9px;
                padding: 0 16px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#TransBtnPrimary:hover {{ background-color: {p['accent_red_light']}; }}
            QPushButton#TransBtnPrimary:pressed {{ background-color: {p['accent_red_pressed']}; }}
            QPushButton#TransBtnSec {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 0 10px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#TransBtnSec:hover {{
                background-color: {p['bg_hover']};
                border-color: #464B5C;
            }}
            QComboBox#TransCombo, QLineEdit#TransInput {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QComboBox#TransCombo:focus, QLineEdit#TransInput:focus {{
                border-color: {p['accent_red']};
            }}
            QComboBox#TransCombo QAbstractItemView {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                selection-background-color: rgba(255, 0, 60, 0.22);
            }}
            """
        )

    def _sync_scroll_from_src(self, val: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        self.table.verticalScrollBar().setValue(val)
        self._syncing_scroll = False

    def _sync_scroll_from_tgt(self, val: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        self.src_table.verticalScrollBar().setValue(val)
        self._syncing_scroll = False

    def _sync_row_selection(self, row: int, from_src: bool) -> None:
        if row < 0:
            return
        target = self.table if from_src else self.src_table
        if target.currentRow() != row and row < target.rowCount():
            target.selectRow(row)

    def _swap_languages(self) -> None:
        src_code = self.cmb_src_lang.currentData()
        tgt_code = self.cmb_tgt_lang.currentData()
        if src_code == "auto":
            show_toast(self, "Hãy chọn ngôn ngữ nguồn cụ thể để đảo chiều.", "info")
            return
        i_src = self.cmb_src_lang.findData(tgt_code)
        i_tgt = self.cmb_tgt_lang.findData(src_code)
        if i_src >= 0:
            self.cmb_src_lang.setCurrentIndex(i_src)
        if i_tgt >= 0:
            self.cmb_tgt_lang.setCurrentIndex(i_tgt)

    def _emit_send_to_dubbing(self) -> None:
        self.send_to_dubbing_requested.emit()
        show_toast(self, "Đã sẵn sàng chuyển phụ đề sang module Lồng tiếng AI.", "success")

    def _refresh_theme_icons(self, tokens) -> None:
        apply_dark_table_theme(self.src_table, tokens)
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
        self.set_connection_badge("idle", "Chưa kiểm tra kết nối")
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
            "ready": ("● Sẵn sàng dịch", PREMIUM_PALETTE["success"]),
            "checking": ("● Đang kiểm tra...", PREMIUM_PALETTE["warning"]),
            "logged_out": ("● Chưa đăng nhập", PREMIUM_PALETTE["accent_red_light"]),
            "permission_denied": ("● Không có quyền model", PREMIUM_PALETTE["accent_red_light"]),
            "bridge_offline": ("● Mất kết nối", PREMIUM_PALETTE["accent_red_light"]),
            "rate_limited": ("● Đạt giới hạn", PREMIUM_PALETTE["warning"]),
            "idle": ("● Chưa kiểm tra", PREMIUM_PALETTE["text_secondary"]),
        }
        title, color = presets.get(code, ("● Lỗi kết nối", PREMIUM_PALETTE["accent_red_light"]))
        short = (detail or "").splitlines()[0].strip()
        txt = title if (not short or short in title) else f"{title} · {short[:48]}"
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
        self.set_connection_badge("checking", "Đang xác minh...")
        th = QThread(self)
        worker = _ConnCheckWorker(provider)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _done(res: dict) -> None:
            self.btn_check_conn.setEnabled(True)
            code = str(res.get("code") or ("ready" if res.get("ok") else "bridge_offline"))
            self.set_connection_badge(code, str(res.get("message") or ""))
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
        self.src_table.setRowCount(0)
        self.table.setRowCount(0)
        for seg in segments:
            r = self.src_table.rowCount()
            self.src_table.insertRow(r)
            self.table.insertRow(r)

            it_idx1 = QTableWidgetItem(str(seg.index))
            it_idx1.setFlags(it_idx1.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_time = QTableWidgetItem(f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_spk = QTableWidgetItem(seg.speaker_id)
            it_spk.setFlags(it_spk.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_src = QTableWidgetItem(seg.source_text)
            it_src.setFlags(it_src.flags() & ~Qt.ItemFlag.ItemIsEditable)

            self.src_table.setItem(r, 0, it_idx1)
            self.src_table.setItem(r, 1, it_time)
            self.src_table.setItem(r, 2, it_spk)
            self.src_table.setItem(r, 3, it_src)

            it_idx2 = QTableWidgetItem(str(seg.index))
            it_idx2.setFlags(it_idx2.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_tgt = QTableWidgetItem(seg.translated_text)
            is_done = bool((seg.translated_text or "").strip())
            st_txt = "Đã dịch" if is_done else "Chờ dịch"
            if r in self._flagged_rows:
                st_txt = "Cần kiểm tra"
            it_st = QTableWidgetItem(st_txt)
            it_st.setFlags(it_st.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_st.setForeground(
                QColor(
                    PREMIUM_PALETTE["warning"]
                    if r in self._flagged_rows
                    else (PREMIUM_PALETTE["success"] if is_done else PREMIUM_PALETTE["text_secondary"])
                )
            )
            self.table.setItem(r, 0, it_idx2)
            self.table.setItem(r, 1, it_tgt)
            self.table.setItem(r, 2, it_st)
        self._suppress_edit_signal = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit_signal or item.column() != 1:
            return
        row = item.row()
        if 0 <= row < len(self._segments):
            old_txt = self._segments[row].translated_text
            new_txt = item.text()
            if old_txt != new_txt:
                self._undo_stack.append((row, old_txt, new_txt))
                self._redo_stack.clear()
                self._segments[row].translated_text = new_txt
                st_it = self.table.item(row, 2)
                if st_it is not None:
                    st_it.setText("Đã sửa" if new_txt.strip() else "Chờ dịch")
                    st_it.setForeground(QColor(PREMIUM_PALETTE["success"] if new_txt.strip() else PREMIUM_PALETTE["text_secondary"]))
                self.on_segment_edited(row, new_txt)

    def _undo_edit(self) -> None:
        if not self._undo_stack:
            return
        row, old_txt, new_txt = self._undo_stack.pop()
        self._redo_stack.append((row, old_txt, new_txt))
        self._apply_edit_without_history(row, old_txt)

    def _redo_edit(self) -> None:
        if not self._redo_stack:
            return
        row, old_txt, new_txt = self._redo_stack.pop()
        self._undo_stack.append((row, old_txt, new_txt))
        self._apply_edit_without_history(row, new_txt)

    def _apply_edit_without_history(self, row: int, text: str) -> None:
        if 0 <= row < len(self._segments):
            self._suppress_edit_signal = True
            self._segments[row].translated_text = text
            it = self.table.item(row, 1)
            if it is not None:
                it.setText(text)
            self._suppress_edit_signal = False
            self.on_segment_edited(row, text)

    def _replace_in_translations(self) -> None:
        find_txt = self.edt_find.text()
        rep_txt = self.edt_replace.text()
        if not find_txt:
            return
        changed = 0
        self._suppress_edit_signal = True
        for row, seg in enumerate(self._segments):
            if find_txt in seg.translated_text:
                old_t = seg.translated_text
                new_t = old_t.replace(find_txt, rep_txt)
                self._undo_stack.append((row, old_t, new_t))
                seg.translated_text = new_t
                it = self.table.item(row, 1)
                if it is not None:
                    it.setText(new_t)
                self.on_segment_edited(row, new_t)
                changed += 1
        self._suppress_edit_signal = False
        show_toast(self, f"Đã thay thế trong {changed} câu phụ đề.", "success" if changed else "info")

    def _toggle_flag_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= self.table.rowCount():
            return
        if row in self._flagged_rows:
            self._flagged_rows.remove(row)
        else:
            self._flagged_rows.add(row)
        it = self.table.item(row, 2)
        if it is not None:
            flagged = row in self._flagged_rows
            it.setText("Cần kiểm tra" if flagged else "Đã dịch")
            it.setForeground(QColor(PREMIUM_PALETTE["warning"] if flagged else PREMIUM_PALETTE["success"]))

    def _copy_selected_translation(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._segments):
            txt = self._segments[row].translated_text or self._segments[row].source_text
            QApplication.clipboard().setText(txt)
            show_toast(self, "Đã sao chép nội dung câu thoại.", "info")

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
        if self.on_export_subtitle is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu / Xuất phụ đề đã dịch",
            "output_vi.srt",
            "SRT (*.srt);;ASS (*.ass);;TXT kịch bản (*.txt)",
        )
        if path:
            self.on_export_subtitle(Path(path))
            show_toast(self, f"Đã xuất phụ đề: {Path(path).name}", "success")
