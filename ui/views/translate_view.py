from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import ConnectionStatus, Segment
from core.srt_batch_studio import (
    SOURCE_LANGUAGES,
    TARGET_LANGUAGES,
    TRANSLATION_CONTEXTS,
    PromptTemplate,
    PromptTemplateManager,
    SRTBatchEngine,
    SRTBatchTask,
    language_name_for,
    run_translation_qc,
    validate_srt_segments,
)
from core.subtitle_io import load_subtitle, ms_to_srt_time
from core.task_queue import TaskCancelledError, TaskControl
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme
from ui.widgets.premium_ui_kit import show_toast

# Bảng màu Dark Purple Premium thống nhất cho Module Dịch SRT đa ngôn ngữ
SRT_STUDIO_THEME = {
    "bg": "#0C0A12",
    "sidebar": "#100D18",
    "panel": "#15111F",
    "elevated": "#1C1629",
    "input": "#110E19",
    "table_hdr": "#211A30",
    "border": "#30263E",
    "border_hover": "#6940A5",
    "purple": "#9333EA",
    "purple_hover": "#A855F7",
    "accent_purple": "#7C3AED",
    "cyan": "#22D3EE",
    "success": "#20C997",
    "warning": "#F59E0B",
    "error": "#EF606F",
    "text": "#F8F7FC",
    "text_sec": "#ADA5BF",
    "text_muted": "#817891",
}


class _DropZoneFrame(QFrame):
    """Khu vực kéo thả nhiều file SRT / VTT / ASS / TXT hoặc thư mục."""

    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setObjectName("SRTDropZone")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        paths: list[Path] = []
        valid_exts = {".srt", ".vtt", ".ass", ".txt"}
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.is_file() and p.suffix.lower() in valid_exts:
                paths.append(p)
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in valid_exts:
                        paths.append(child)
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


class PromptManagerDialog(QDialog):
    """Hộp thoại Quản lý Prompt chuyên nghiệp (biến động, nhân bản, đặt mặc định, khôi phục)."""

    def __init__(self, mgr: PromptTemplateManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mgr = mgr
        self.setWindowTitle("Quản lý Prompt dịch thuật AI — Demo98 VietSub")
        self.resize(820, 560)
        t = SRT_STUDIO_THEME
        self.setStyleSheet(
            f"QDialog {{ background-color: {t['bg']}; color: {t['text']}; }}"
            f"QListWidget, QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{ background-color: {t['input']}; "
            f"color: {t['text']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 6px; font-size: 12.5px; }}"
            f"QLabel {{ color: {t['text_sec']}; font-size: 12px; }}"
            f"QPushButton {{ background-color: {t['elevated']}; color: {t['text']}; border: 1px solid {t['border']}; "
            "border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; }"
            f"QPushButton:hover {{ border-color: {t['purple_hover']}; }}"
        )

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # Trái: Danh sách Prompt
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Danh sách Prompt</b>"))
        self.list_widget = QListWidget()
        self.list_widget.setMinimumWidth(230)
        self.list_widget.currentRowChanged.connect(self._on_select)
        left.addWidget(self.list_widget, 1)

        lbtns = QHBoxLayout()
        btn_new = QPushButton("+ Tạo mới")
        btn_new.clicked.connect(self._create_new)
        btn_dup = QPushButton("Nhân bản")
        btn_dup.clicked.connect(self._duplicate_cur)
        btn_rst = QPushButton("Khôi phục")
        btn_rst.clicked.connect(self._reset_defaults)
        for b in (btn_new, btn_dup, btn_rst):
            lbtns.addWidget(b)
        left.addLayout(lbtns)
        root.addLayout(left, 1)

        # Phải: Chỉnh sửa chi tiết Prompt
        right = QVBoxLayout()
        right.setSpacing(8)
        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("Tên Prompt...")
        right.addWidget(QLabel("Tên Prompt"))
        right.addWidget(self.edt_name)

        row_meta = QHBoxLayout()
        self.cmb_ctx = QComboBox()
        for c_code, c_lbl in TRANSLATION_CONTEXTS:
            self.cmb_ctx.addItem(c_lbl, c_code)
        self.spn_len = QSpinBox()
        self.spn_len.setRange(20, 120)
        self.spn_len.setValue(44)
        self.spn_len.setSuffix(" ký tự/dòng")
        self.chk_default = QCheckBox("Đặt làm mặc định")
        self.chk_default.setStyleSheet(f"color: {t['text']};")
        row_meta.addWidget(self.cmb_ctx, 2)
        row_meta.addWidget(self.spn_len, 1)
        row_meta.addWidget(self.chk_default)
        right.addLayout(row_meta)

        self.edt_pronoun = QLineEdit()
        self.edt_pronoun.setPlaceholderText("Quy tắc xưng hô...")
        right.addWidget(QLabel("Quy tắc xưng hô & Tên riêng"))
        right.addWidget(self.edt_pronoun)

        right.addWidget(
            QLabel(
                "Nội dung chỉ dẫn AI (Biến hỗ trợ: {source_language}, {target_language}, {context}, "
                "{characters}, {glossary}, {previous_context}, {subtitle_content})"
            )
        )
        self.edt_body = QPlainTextEdit()
        right.addWidget(self.edt_body, 1)

        btns = QHBoxLayout()
        btn_save = QPushButton("Lưu Prompt")
        btn_save.setStyleSheet(
            f"QPushButton {{ background-color: {t['purple']}; color: #FFFFFF; border: none; border-radius: 8px; padding: 7px 16px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {t['purple_hover']}; }}"
        )
        btn_save.clicked.connect(self._save_current)
        btn_close = QPushButton("Đóng")
        btn_close.clicked.connect(self.accept)
        btns.addStretch()
        btns.addWidget(btn_save)
        btns.addWidget(btn_close)
        right.addLayout(btns)
        root.addLayout(right, 2)

        self._templates: list[PromptTemplate] = []
        self._reload_list()

    def _reload_list(self) -> None:
        self._templates = self.mgr.list_templates()
        self.list_widget.clear()
        for tp in self._templates:
            star = "★ " if tp.is_default else ""
            self.list_widget.addItem(f"{star}{tp.name}")
        if self._templates:
            self.list_widget.setCurrentRow(0)

    def _on_select(self, row: int) -> None:
        if not (0 <= row < len(self._templates)):
            return
        tp = self._templates[row]
        self.edt_name.setText(tp.name)
        idx = self.cmb_ctx.findData(tp.context_code)
        if idx >= 0:
            self.cmb_ctx.setCurrentIndex(idx)
        self.spn_len.setValue(tp.max_chars_per_line)
        self.chk_default.setChecked(tp.is_default)
        self.edt_pronoun.setText(tp.pronoun_rules)
        self.edt_body.setPlainText(tp.instructions)

    def _create_new(self) -> None:
        tp = PromptTemplate(id=f"user_{int(time.time())}", name="Prompt tùy chỉnh mới")
        self.mgr.upsert(tp)
        self._reload_list()
        self.list_widget.setCurrentRow(len(self._templates) - 1)

    def _duplicate_cur(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._templates):
            self.mgr.duplicate(self._templates[row].id)
            self._reload_list()

    def _reset_defaults(self) -> None:
        self.mgr.reset_defaults()
        self._reload_list()

    def _save_current(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self._templates)):
            return
        tp = self._templates[row]
        tp.name = self.edt_name.text().strip() or tp.name
        tp.context_code = str(self.cmb_ctx.currentData() or "auto")
        tp.max_chars_per_line = self.spn_len.value()
        tp.is_default = self.chk_default.isChecked()
        tp.pronoun_rules = self.edt_pronoun.text().strip()
        tp.instructions = self.edt_body.toPlainText()
        self.mgr.upsert(tp)
        self._reload_list()
        self.list_widget.setCurrentRow(row)


class TranslateView(QWidget):
    """Module Dịch SRT đa ngôn ngữ — Dark Purple Premium 4-Zone Studio (Batch Đa ngôn ngữ + Biên tập song ngữ + AI QC)."""

    send_to_dubbing_requested = Signal()
    _conn_checked_sig = Signal(dict)
    _batch_task_sig = Signal(int, object)
    _batch_done_sig = Signal(bool, str)

    def __init__(
        self,
        registry: ProviderRegistry,
        on_translate_all: Callable[[str, str], None],
        on_translate_selected: Callable[[str, str, list[int]], None],
        on_open_glossary: Callable[[], None],
        on_segment_edited: Callable[[int, str], None],
        on_export_subtitle: Callable[[Path], None] | None = None,
        on_extract_video_srt: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.on_translate_all = on_translate_all
        self.on_translate_selected = on_translate_selected
        self.on_open_glossary = on_open_glossary
        self.on_segment_edited = on_segment_edited
        self.on_export_subtitle = on_export_subtitle
        self.on_extract_video_srt = on_extract_video_srt

        self._segments: list[Segment] = []
        self._suppress_edit_signal = False
        self._syncing_scroll = False
        self._undo_stack: list[tuple[int, str, str]] = []
        self._redo_stack: list[tuple[int, str, str]] = []
        self._flagged_rows: set[int] = set()

        # Trạng thái Batch Đa ngôn ngữ & Prompt Manager
        self._batch_files: list[Path] = []
        self._batch_tasks: list[SRTBatchTask] = []
        self._output_dir: Path | None = None
        self._batch_control: TaskControl | None = None
        self._batch_running: bool = False
        self._batch_paused: bool = False
        self._batch_started_at: float = 0.0
        self._lang_checkboxes: dict[str, QCheckBox] = {}
        self._lang_cards: dict[str, QFrame] = {}
        self._lang_presets: dict[str, dict[str, Any]] = {}
        self.prompt_mgr = PromptTemplateManager()
        self.batch_engine = SRTBatchEngine()

        queued = Qt.ConnectionType.QueuedConnection
        self._conn_checked_sig.connect(self._on_conn_checked, queued)
        self._batch_task_sig.connect(self._on_batch_task_updated, queued)
        self._batch_done_sig.connect(self._on_batch_finished, queued)

        self.setObjectName("TranslateViewRoot")
        self._build_ui()
        self._apply_purple_theme()
        self.reload_providers()
        self._update_selected_lang_badge()
        self._update_bottom_stats()

    # ==================================================================
    # XÂY DỰNG GIAO DIỆN 4 KHU VỰC (A · B · C · D)
    # ==================================================================
    def _build_ui(self) -> None:
        t = SRT_STUDIO_THEME
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # ----- A. HEADER (Gọn, thương hiệu DEMO98 VIETSUB / DỊCH SRT) -----
        hdr = QFrame()
        hdr.setObjectName("SRTHeader")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(12)

        ico_box = QLabel()
        ico_box.setFixedSize(40, 40)
        ico_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico_box.setStyleSheet(
            f"background-color: rgba(147, 51, 234, 0.18); border: 1px solid {t['purple']}; border-radius: 11px;"
        )
        ico_box.setPixmap(make_svg_icon("languages", t["purple_hover"], 20).pixmap(QSize(20, 20)))
        hl.addWidget(ico_box)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        lbl_brand = QLabel("DEMO98 VIETSUB / DỊCH SRT")
        lbl_brand.setStyleSheet(
            f"color: {t['purple_hover']}; font-size: 10.5px; font-weight: 700; letter-spacing: 1.4px; background: transparent;"
        )
        lbl_title = QLabel("Dịch SRT đa ngôn ngữ")
        lbl_title.setStyleSheet(f"color: {t['text']}; font-size: 22px; font-weight: 800; background: transparent;")
        lbl_sub = QLabel("Dịch hàng loạt · Đa ngôn ngữ · Giữ nguyên thời gian")
        lbl_sub.setStyleSheet(f"color: {t['text_sec']}; font-size: 12px; background: transparent;")
        title_col.addWidget(lbl_brand)
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sub)
        hl.addLayout(title_col)
        hl.addStretch(1)

        self.lbl_conn_status = QLabel("● Chưa kiểm tra AI")
        self.lbl_conn_status.setStyleSheet(
            f"background-color: {t['elevated']}; border: 1px solid {t['border']}; border-radius: 8px; "
            f"padding: 5px 10px; color: {t['text_sec']}; font-size: 11.5px; font-weight: 600;"
        )
        hl.addWidget(self.lbl_conn_status)

        self.lbl_active_model_pill = QLabel("Model: Auto")
        self.lbl_active_model_pill.setStyleSheet(
            f"background-color: rgba(34, 211, 238, 0.12); border: 1px solid rgba(34, 211, 238, 0.35); "
            f"border-radius: 8px; padding: 5px 10px; color: {t['cyan']}; font-size: 11.5px; font-weight: 600;"
        )
        hl.addWidget(self.lbl_active_model_pill)

        if self.on_extract_video_srt is not None:
            btn_ext = QPushButton(" Tách SRT từ video")
            btn_ext.setObjectName("SRTBtnSec")
            btn_ext.setIcon(make_svg_icon("captions", t["cyan"], 15))
            btn_ext.setFixedHeight(34)
            btn_ext.clicked.connect(self.on_extract_video_srt)
            hl.addWidget(btn_ext)

        self.btn_send_dub = QPushButton(" Sang lồng tiếng")
        self.btn_send_dub.setObjectName("SRTBtnSec")
        self.btn_send_dub.setIcon(make_svg_icon("mic", t["purple_hover"], 15))
        self.btn_send_dub.setFixedHeight(34)
        self.btn_send_dub.clicked.connect(self._emit_send_to_dubbing)
        hl.addWidget(self.btn_send_dub)

        root.addWidget(hdr)

        # ----- B & C. KHU VỰC CHÍNH 2 CỘT (55% TRÁI / 45% PHẢI · KÉO ĐỔI RỘNG) -----
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setHandleWidth(6)
        self.main_splitter.setChildrenCollapsible(False)

        self.main_splitter.addWidget(self._build_left_panel())
        self.main_splitter.addWidget(self._build_right_panel())
        self.main_splitter.setStretchFactor(0, 55)
        self.main_splitter.setStretchFactor(1, 45)
        self.main_splitter.setSizes([660, 540])
        root.addWidget(self.main_splitter, 1)

        # ----- D. THANH ĐIỀU KHIỂN CỐ ĐỊNH PHÍA DƯỚI -----
        root.addWidget(self._build_bottom_bar())

    def _build_left_panel(self) -> QWidget:
        t = SRT_STUDIO_THEME
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 1. Thẻ Thêm tệp phụ đề SRT + Drop Zone
        file_card = QFrame()
        file_card.setObjectName("SRTPanel")
        fl = QVBoxLayout(file_card)
        fl.setContentsMargins(14, 12, 14, 12)
        fl.setSpacing(8)

        ft_row = QHBoxLayout()
        self.lbl_files_header = QLabel("Tệp phụ đề SRT (0)")
        self.lbl_files_header.setStyleSheet(f"color: {t['text']}; font-size: 14.5px; font-weight: 700; background: transparent;")
        ft_row.addWidget(self.lbl_files_header)
        ft_row.addStretch()

        self.btn_add_srt = QPushButton(" + Thêm SRT")
        self.btn_add_srt.setObjectName("SRTBtnCyan")
        self.btn_add_srt.setIcon(make_svg_icon("upload", "#081418", 15))
        self.btn_add_srt.setFixedHeight(34)
        self.btn_add_srt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_srt.clicked.connect(self._pick_srt_files)

        btn_add_dir = QPushButton(" Thêm thư mục")
        btn_add_dir.setObjectName("SRTBtnSec")
        btn_add_dir.setIcon(make_svg_icon("folder_open", t["text_sec"], 14))
        btn_add_dir.setFixedHeight(34)
        btn_add_dir.clicked.connect(self._pick_srt_folder)

        btn_rm_sel = QPushButton("Xóa chọn")
        btn_rm_sel.setObjectName("SRTBtnSec")
        btn_rm_sel.setFixedHeight(34)
        btn_rm_sel.clicked.connect(self._remove_selected_files)

        btn_clear_all = QPushButton("Xóa hết")
        btn_clear_all.setObjectName("SRTBtnDanger")
        btn_clear_all.setFixedHeight(34)
        btn_clear_all.clicked.connect(self._clear_all_files)

        for b in (self.btn_add_srt, btn_add_dir, btn_rm_sel, btn_clear_all):
            ft_row.addWidget(b)
        fl.addLayout(ft_row)

        self.drop_zone = _DropZoneFrame()
        self.drop_zone.setFixedHeight(56)
        self.drop_zone.files_dropped.connect(self.add_srt_files)
        dz_l = QHBoxLayout(self.drop_zone)
        dz_l.setContentsMargins(14, 6, 14, 6)
        dz_ico = QLabel()
        dz_ico.setPixmap(make_svg_icon("captions", t["cyan"], 18).pixmap(QSize(18, 18)))
        dz_lbl = QLabel("Kéo thả tệp phụ đề (.srt, .vtt, .ass, .txt) hoặc thư mục vào đây · Tự nhận diện UTF-8 / UTF-16")
        dz_lbl.setStyleSheet(f"color: {t['text_sec']}; font-size: 12px; background: transparent;")
        dz_l.addStretch()
        dz_l.addWidget(dz_ico)
        dz_l.addWidget(dz_lbl)
        dz_l.addStretch()
        fl.addWidget(self.drop_zone)
        lay.addWidget(file_card)

        # 2. Thẻ Tiến độ & Kết quả dịch + Tab Biên tập song ngữ trực tiếp
        res_card = QFrame()
        res_card.setObjectName("SRTPanel")
        rl = QVBoxLayout(res_card)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(8)

        self.left_tabs = QTabWidget()
        self.left_tabs.setObjectName("SRTSubTabs")

        # Tab 1: Bảng Tiến độ & Kết quả dịch (8 cột)
        tab_batch = QWidget()
        tbl_lay = QVBoxLayout(tab_batch)
        tbl_lay.setContentsMargins(0, 6, 0, 0)
        tbl_lay.setSpacing(6)

        self.batch_table = QTableWidget(0, 8)
        self.batch_table.setHorizontalHeaderLabels([
            "Chọn", "STT", "Tên file", "Ngôn ngữ", "Số câu", "Tiến trình", "Trạng thái", "Thao tác",
        ])
        apply_dark_table_theme(self.batch_table)
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        bh = self.batch_table.horizontalHeader()
        bh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.batch_table.setColumnWidth(0, 42)
        bh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.batch_table.setColumnWidth(1, 38)
        bh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for col, w in ((3, 106), (4, 58), (5, 76), (6, 100), (7, 94)):
            bh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.batch_table.setColumnWidth(col, w)
        self.batch_table.cellDoubleClicked.connect(self._open_batch_row_in_editor)
        tbl_lay.addWidget(self.batch_table, 1)
        self.left_tabs.addTab(tab_batch, make_svg_icon("list_ordered", t["purple_hover"], 14), "Tiến độ & Kết quả dịch")

        # Tab 2: Trình chỉnh sửa phụ đề song ngữ (Giữ 100% tương thích src_table / dst_table cũ)
        tab_editor = QWidget()
        ed_lay = QVBoxLayout(tab_editor)
        ed_lay.setContentsMargins(0, 6, 0, 0)
        ed_lay.setSpacing(6)

        ed_tools = QHBoxLayout()
        ed_tools.setSpacing(6)
        self.edt_find = QLineEdit()
        self.edt_find.setObjectName("SRTInput")
        self.edt_find.setPlaceholderText("Tìm trong bản dịch...")
        self.edt_find.setFixedHeight(32)
        self.edt_replace = QLineEdit()
        self.edt_replace.setObjectName("SRTInput")
        self.edt_replace.setPlaceholderText("Thay thế bằng...")
        self.edt_replace.setFixedHeight(32)

        btn_rep = QPushButton("Thay thế")
        btn_rep.setObjectName("SRTBtnSec")
        btn_rep.setFixedHeight(32)
        btn_rep.clicked.connect(self._replace_in_translations)

        btn_retrans = QPushButton("Dịch lại chọn")
        btn_retrans.setObjectName("SRTBtnSec")
        btn_retrans.setFixedHeight(32)
        btn_retrans.clicked.connect(self._trigger_retranslate)

        btn_undo = QPushButton("↶")
        btn_undo.setObjectName("SRTBtnSec")
        btn_undo.setFixedSize(32, 32)
        btn_undo.setToolTip("Hoàn tác")
        btn_undo.clicked.connect(self._undo_edit)

        btn_redo = QPushButton("↷")
        btn_redo.setObjectName("SRTBtnSec")
        btn_redo.setFixedSize(32, 32)
        btn_redo.setToolTip("Làm lại")
        btn_redo.clicked.connect(self._redo_edit)

        btn_exp_cur = QPushButton("Xuất SRT")
        btn_exp_cur.setObjectName("SRTBtnSec")
        btn_exp_cur.setFixedHeight(32)
        btn_exp_cur.clicked.connect(self._pick_export)

        for w in (self.edt_find, self.edt_replace, btn_rep, btn_retrans, btn_undo, btn_redo, btn_exp_cur):
            ed_tools.addWidget(w)
        ed_lay.addLayout(ed_tools)

        ed_split = QSplitter(Qt.Orientation.Horizontal)
        ed_split.setHandleWidth(5)

        self.src_table = QTableWidget(0, 4)
        self.src_table.setHorizontalHeaderLabels(["#", "Thời gian", "Vai", "Nội dung gốc"])
        apply_dark_table_theme(self.src_table)
        self.src_table.verticalHeader().setVisible(False)
        self.src_table.horizontalHeader().setStretchLastSection(True)
        self.src_table.setColumnWidth(0, 36)
        self.src_table.setColumnWidth(1, 140)
        self.src_table.setColumnWidth(2, 48)

        self.dst_table = QTableWidget(0, 2)
        self.dst_table.setHorizontalHeaderLabels(["#", "Bản dịch (chỉnh sửa trực tiếp)"])
        apply_dark_table_theme(self.dst_table)
        self.dst_table.verticalHeader().setVisible(False)
        self.dst_table.horizontalHeader().setStretchLastSection(True)
        self.dst_table.setColumnWidth(0, 36)
        self.dst_table.itemChanged.connect(self._on_dst_item_changed)

        self.src_table.verticalScrollBar().valueChanged.connect(self._sync_from_src)
        self.dst_table.verticalScrollBar().valueChanged.connect(self._sync_from_dst)
        ed_split.addWidget(self.src_table)
        ed_split.addWidget(self.dst_table)
        ed_split.setSizes([320, 340])
        ed_lay.addWidget(ed_split, 1)

        self.left_tabs.addTab(tab_editor, make_svg_icon("type", t["cyan"], 14), "Biên tập song ngữ")
        rl.addWidget(self.left_tabs, 1)
        lay.addWidget(res_card, 1)
        return box

    def _build_right_panel(self) -> QWidget:
        t = SRT_STUDIO_THEME
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 1. Thẻ Nguồn dịch & Ngữ cảnh AI
        ai_card = QFrame()
        ai_card.setObjectName("SRTPanel")
        al = QVBoxLayout(ai_card)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(8)

        al.addWidget(self._section_label("Nguồn dịch & Ngữ cảnh AI"))

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)

        # Ngôn ngữ gốc
        grid.addWidget(QLabel("Ngôn ngữ gốc"), 0, 0)
        self.cmb_src_lang = QComboBox()
        self.cmb_src_lang.setObjectName("SRTCombo")
        self.cmb_src_lang.setFixedHeight(36)
        for code, lbl in SOURCE_LANGUAGES:
            self.cmb_src_lang.addItem(lbl, code)
        grid.addWidget(self.cmb_src_lang, 0, 1, 1, 2)

        # Nguồn dịch (Provider)
        grid.addWidget(QLabel("Nguồn dịch"), 1, 0)
        self.provider_combo = QComboBox()
        self.provider_combo.setObjectName("SRTCombo")
        self.provider_combo.setFixedHeight(36)
        self.provider_combo.currentIndexChanged.connect(self.reload_models)
        grid.addWidget(self.provider_combo, 1, 1)

        btn_chk = QPushButton(" Kiểm tra")
        btn_chk.setObjectName("SRTBtnSec")
        btn_chk.setIcon(make_svg_icon("cable", t["cyan"], 14))
        btn_chk.setFixedHeight(36)
        btn_chk.clicked.connect(self.check_active_connection)
        grid.addWidget(btn_chk, 1, 2)

        # Model AI
        grid.addWidget(QLabel("Model AI"), 2, 0)
        self.model_combo = QComboBox()
        self.model_combo.setObjectName("SRTCombo")
        self.model_combo.setFixedHeight(36)
        self.model_combo.currentTextChanged.connect(self._on_model_changed)
        grid.addWidget(self.model_combo, 2, 1)

        btn_ref = QPushButton(" Làm mới")
        btn_ref.setObjectName("SRTBtnSec")
        btn_ref.setIcon(make_svg_icon("refresh_cw", t["text_sec"], 14))
        btn_ref.setFixedHeight(36)
        btn_ref.clicked.connect(self.reload_models)
        grid.addWidget(btn_ref, 2, 2)

        # Ngữ cảnh AI (20 thể loại) + Quản lý Prompt
        grid.addWidget(QLabel("Ngữ cảnh AI"), 3, 0)
        self.cmb_context = QComboBox()
        self.cmb_context.setObjectName("SRTCombo")
        self.cmb_context.setFixedHeight(36)
        for c_code, c_lbl in TRANSLATION_CONTEXTS:
            self.cmb_context.addItem(c_lbl, c_code)
        grid.addWidget(self.cmb_context, 3, 1)

        btn_prompt = QPushButton(" Quản lý Prompt")
        btn_prompt.setObjectName("SRTBtnSec")
        btn_prompt.setIcon(make_svg_icon("sparkles", t["purple_hover"], 14))
        btn_prompt.setFixedHeight(36)
        btn_prompt.clicked.connect(self._open_prompt_manager)
        grid.addWidget(btn_prompt, 3, 2)

        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 1)
        al.addLayout(grid)
        lay.addWidget(ai_card)

        # 2. Thẻ Ngôn ngữ đích (21 ngôn ngữ, tìm kiếm, lọc nhanh khu vực, lưới 3 cột)
        lang_card = QFrame()
        lang_card.setObjectName("SRTPanel")
        ll = QVBoxLayout(lang_card)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)

        lh = QHBoxLayout()
        self.lbl_lang_header = QLabel("Ngôn ngữ đích · 1 đã chọn")
        self.lbl_lang_header.setStyleSheet(f"color: {t['text']}; font-size: 14.5px; font-weight: 700; background: transparent;")
        lh.addWidget(self.lbl_lang_header)
        lh.addStretch()

        btn_sel_all = QPushButton("Chọn tất cả")
        btn_sel_all.setObjectName("SRTBtnMini")
        btn_sel_all.clicked.connect(lambda: self._set_all_languages(True))
        btn_desel = QPushButton("Bỏ chọn")
        btn_desel.setObjectName("SRTBtnMini")
        btn_desel.clicked.connect(lambda: self._set_all_languages(False))
        lh.addWidget(btn_sel_all)
        lh.addWidget(btn_desel)
        ll.addLayout(lh)

        # Ô tìm kiếm + Nhóm chọn nhanh
        self.edt_lang_search = QLineEdit()
        self.edt_lang_search.setObjectName("SRTInput")
        self.edt_lang_search.setFixedHeight(34)
        self.edt_lang_search.setPlaceholderText("Tìm kiếm ngôn ngữ (VD: Tiếng Việt, Nhật, Hàn, en, ja)...")
        self.edt_lang_search.textChanged.connect(self._filter_language_grid)
        ll.addWidget(self.edt_lang_search)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(5)
        for lbl, mode in (
            ("Việt – Anh", "vi_en"),
            ("Đông Nam Á", "sea"),
            ("Châu Á", "asia"),
            ("Châu Âu", "eu"),
            ("Phổ biến", "popular"),
            ("Tất cả", "all"),
        ):
            qb = QPushButton(lbl)
            qb.setObjectName("SRTBtnChip")
            qb.clicked.connect(lambda _=False, m=mode: self._apply_quick_lang_group(m))
            quick_row.addWidget(qb)
        quick_row.addStretch()
        ll.addLayout(quick_row)

        # Lưới ngôn ngữ có thanh cuộn riêng
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")

        grid_host = QWidget()
        grid_host.setStyleSheet("background: transparent;")
        self.lang_grid = QGridLayout(grid_host)
        self.lang_grid.setContentsMargins(0, 2, 4, 2)
        self.lang_grid.setHorizontalSpacing(6)
        self.lang_grid.setVerticalSpacing(6)

        for idx, item in enumerate(TARGET_LANGUAGES):
            code = item["code"]
            name = item["name"]
            card = QFrame()
            card.setObjectName("LangCard")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(8, 5, 6, 5)
            cl.setSpacing(4)

            chk = QCheckBox(f"{name}")
            chk.setToolTip(f"{name} ({code})")
            chk.setChecked(code == "vi")
            chk.toggled.connect(lambda checked, c=code: self._on_lang_toggled(c, checked))

            lbl_code = QLabel(code.upper())
            lbl_code.setStyleSheet(f"color: {t['text_muted']}; font-size: 9.5px; font-family: 'Consolas', monospace;")

            btn_gear = QPushButton()
            btn_gear.setIcon(make_svg_icon("settings", t["text_muted"], 12))
            btn_gear.setIconSize(QSize(12, 12))
            btn_gear.setFixedSize(20, 20)
            btn_gear.setToolTip(f"Cài đặt riêng cho {name}")
            btn_gear.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 4px; } QPushButton:hover { background: rgba(147,51,234,0.25); }")
            btn_gear.clicked.connect(lambda _=False, c=code, n=name: self._open_lang_settings(c, n))

            cl.addWidget(chk, 1)
            cl.addWidget(lbl_code)
            cl.addWidget(btn_gear)
            self._lang_checkboxes[code] = chk
            self._lang_cards[code] = card
            self._style_lang_card(code, code == "vi")
            self.lang_grid.addWidget(card, idx // 2, idx % 2)

        scroll.setWidget(grid_host)
        ll.addWidget(scroll, 1)
        lay.addWidget(lang_card, 1)
        return box

    def _build_bottom_bar(self) -> QFrame:
        t = SRT_STUDIO_THEME
        bar = QFrame()
        bar.setObjectName("SRTBottomBar")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(8)

        # Dòng 1: Thông tin tổng quan & tiến độ
        info_row = QHBoxLayout()
        self.lbl_bottom_task = QLabel("Sẵn sàng · Thêm tệp SRT hoặc chọn ngôn ngữ đích để bắt đầu")
        self.lbl_bottom_task.setStyleSheet(f"color: {t['text_sec']}; font-size: 12px;")
        self.lbl_bottom_pct = QLabel("0%")
        self.lbl_bottom_pct.setStyleSheet(f"color: {t['cyan']}; font-family: 'Consolas', monospace; font-size: 12px; font-weight: 700;")
        info_row.addWidget(self.lbl_bottom_task, 1)
        info_row.addWidget(self.lbl_bottom_pct)
        bl.addLayout(info_row)

        # Dòng 2: Thanh Loading ngang toàn chiều rộng (8px gradient tím)
        self.bottom_progress = QProgressBar()
        self.bottom_progress.setRange(0, 100)
        self.bottom_progress.setValue(0)
        self.bottom_progress.setTextVisible(False)
        self.bottom_progress.setFixedHeight(8)
        self.bottom_progress.setStyleSheet(
            f"QProgressBar {{ background-color: {t['input']}; border: none; border-radius: 4px; }}"
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7C3AED, stop:1 #A855F7); border-radius: 4px; }"
        )
        bl.addWidget(self.bottom_progress)

        # Dòng 3: Trái (Thư mục lưu · Kiểm lỗi SRT · Từ điển AI · Sửa lỗi QC) | Phải (Tạm dừng · Dừng · Dịch và lưu SRT)
        act_row = QHBoxLayout()
        act_row.setSpacing(8)

        self.btn_out_dir = QPushButton(" Thư mục lưu")
        self.btn_out_dir.setObjectName("SRTBtnSec")
        self.btn_out_dir.setIcon(make_svg_icon("folder_open", t["text_sec"], 15))
        self.btn_out_dir.setFixedHeight(38)
        self.btn_out_dir.clicked.connect(self._pick_output_dir)

        btn_val_srt = QPushButton(" Kiểm lỗi SRT")
        btn_val_srt.setObjectName("SRTBtnSec")
        btn_val_srt.setIcon(make_svg_icon("check", t["cyan"], 15))
        btn_val_srt.setFixedHeight(38)
        btn_val_srt.clicked.connect(self._run_srt_validator_dialog)

        btn_glossary = QPushButton(" Từ điển AI")
        btn_glossary.setObjectName("SRTBtnSec")
        btn_glossary.setIcon(make_svg_icon("book_open", t["purple_hover"], 15))
        btn_glossary.setFixedHeight(38)
        btn_glossary.clicked.connect(self.on_open_glossary)

        btn_qc = QPushButton(" Sửa lỗi QC")
        btn_qc.setObjectName("SRTBtnSec")
        btn_qc.setIcon(make_svg_icon("sparkles", t["warning"], 15))
        btn_qc.setFixedHeight(38)
        btn_qc.clicked.connect(self._run_ai_qc_dialog)

        self.chk_bilingual = QCheckBox("Xuất song ngữ")
        self.chk_bilingual.setStyleSheet(f"color: {t['text_sec']}; font-size: 12px;")

        for w in (self.btn_out_dir, btn_val_srt, btn_glossary, btn_qc, self.chk_bilingual):
            act_row.addWidget(w)

        act_row.addStretch(1)

        self.btn_pause = QPushButton("Tạm dừng")
        self.btn_pause.setObjectName("SRTBtnSec")
        self.btn_pause.setFixedHeight(38)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._toggle_pause_batch)

        self.btn_stop = QPushButton("Dừng")
        self.btn_stop.setObjectName("SRTBtnDanger")
        self.btn_stop.setFixedHeight(38)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_batch)

        self.btn_translate_all = QPushButton("  Dịch và lưu SRT")
        self.btn_translate_all.setObjectName("SRTBtnPrimary")
        self.btn_translate_all.setIcon(make_svg_icon("sparkles", "#FFFFFF", 16))
        self.btn_translate_all.setFixedHeight(42)
        self.btn_translate_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_translate_all.clicked.connect(self._trigger_translate_all)

        act_row.addWidget(self.btn_pause)
        act_row.addWidget(self.btn_stop)
        act_row.addWidget(self.btn_translate_all)
        bl.addLayout(act_row)
        return bar

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(f"color: {SRT_STUDIO_THEME['text']}; font-size: 14.5px; font-weight: 700; background: transparent;")
        return lbl

    def _apply_purple_theme(self) -> None:
        t = SRT_STUDIO_THEME
        self.setStyleSheet(
            f"QWidget#TranslateViewRoot {{ background-color: {t['bg']}; color: {t['text']}; }}"
            f"QWidget#TranslateViewRoot QLabel {{ color: {t['text_sec']}; font-size: 12px; font-weight: 600; background: transparent; }}"
            f"QSplitter::handle {{ background-color: {t['table_hdr']}; border-radius: 2px; }}"
            f"QSplitter::handle:hover {{ background-color: {t['purple']}; }}"
            f"QFrame#SRTHeader, QFrame#SRTPanel, QFrame#SRTBottomBar {{ background-color: {t['panel']}; "
            f"border: 1px solid {t['border']}; border-radius: 14px; }}"
            f"QFrame#SRTDropZone {{ background-color: {t['input']}; border: 1px dashed {t['border_hover']}; border-radius: 10px; }}"
            f"QFrame#SRTDropZone:hover {{ border-color: {t['cyan']}; background-color: rgba(34, 211, 238, 0.06); }}"
            f"QComboBox#SRTCombo, QLineEdit#SRTInput {{ background-color: {t['input']}; color: {t['text']}; "
            f"border: 1px solid {t['border']}; border-radius: 8px; padding: 4px 10px; font-size: 12.5px; }}"
            f"QComboBox#SRTCombo:hover, QLineEdit#SRTInput:focus {{ border-color: {t['purple']}; }}"
            f"QComboBox#SRTCombo QAbstractItemView {{ background-color: {t['elevated']}; color: {t['text']}; "
            f"border: 1px solid {t['border']}; selection-background-color: {t['purple']}; }}"
            "QPushButton#SRTBtnPrimary { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7C3AED, stop:1 #A855F7); "
            "color: #FFFFFF; border: none; border-radius: 10px; padding: 0 20px; font-size: 13.5px; font-weight: 700; }"
            "QPushButton#SRTBtnPrimary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9333EA, stop:1 #C084FC); }"
            "QPushButton#SRTBtnPrimary:disabled { background: #2D243C; color: #817891; }"
            f"QPushButton#SRTBtnCyan {{ background-color: {t['cyan']}; color: #081418; border: none; "
            "border-radius: 9px; padding: 0 12px; font-size: 12px; font-weight: 700; }"
            "QPushButton#SRTBtnCyan:hover { background-color: #38E8FF; }"
            f"QPushButton#SRTBtnSec {{ background-color: {t['elevated']}; color: {t['text']}; border: 1px solid {t['border']}; "
            "border-radius: 9px; padding: 0 11px; font-size: 12px; font-weight: 600; }"
            f"QPushButton#SRTBtnSec:hover {{ border-color: {t['border_hover']}; background-color: #261D38; }}"
            f"QPushButton#SRTBtnDanger {{ background-color: rgba(239, 96, 111, 0.14); color: {t['error']}; "
            f"border: 1px solid rgba(239, 96, 111, 0.45); border-radius: 9px; padding: 0 11px; font-size: 12px; font-weight: 600; }}"
            "QPushButton#SRTBtnDanger:hover { background-color: rgba(239, 96, 111, 0.28); }"
            f"QPushButton#SRTBtnMini {{ background: transparent; color: {t['purple_hover']}; border: none; font-size: 11.5px; font-weight: 600; padding: 2px 6px; }}"
            f"QPushButton#SRTBtnMini:hover {{ color: #FFFFFF; }}"
            f"QPushButton#SRTBtnChip {{ background-color: {t['elevated']}; color: {t['text_sec']}; border: 1px solid {t['border']}; "
            "border-radius: 7px; padding: 3px 8px; font-size: 11px; font-weight: 600; }"
            f"QPushButton#SRTBtnChip:hover {{ border-color: {t['purple']}; color: #FFFFFF; }}"
            f"QTabWidget#SRTSubTabs::pane {{ border: none; }}"
            f"QTabWidget#SRTSubTabs > QTabBar::tab {{ background: {t['input']}; color: {t['text_sec']}; border: 1px solid {t['border']}; "
            "border-radius: 8px; padding: 5px 12px; margin-right: 6px; font-size: 12px; font-weight: 600; }"
            f"QTabWidget#SRTSubTabs > QTabBar::tab:selected {{ background: rgba(147, 51, 234, 0.22); border-color: {t['purple']}; color: #FFFFFF; }}"
        )

    # ==================================================================
    # NGÔN NGỮ ĐÍCH & QUẢN LÝ FILE SRT
    # ==================================================================
    def _style_lang_card(self, code: str, checked: bool) -> None:
        t = SRT_STUDIO_THEME
        card = self._lang_cards.get(code)
        if card is None:
            return
        if checked:
            card.setStyleSheet(
                f"QFrame#LangCard {{ background-color: rgba(147, 51, 234, 0.18); border: 1px solid {t['purple']}; border-radius: 8px; }}"
                f"QCheckBox {{ color: #FFFFFF; font-size: 11.5px; font-weight: 600; background: transparent; }}"
            )
        else:
            card.setStyleSheet(
                f"QFrame#LangCard {{ background-color: {t['input']}; border: 1px solid {t['border']}; border-radius: 8px; }}"
                f"QCheckBox {{ color: {t['text_sec']}; font-size: 11.5px; background: transparent; }}"
            )

    def _on_lang_toggled(self, code: str, checked: bool) -> None:
        self._style_lang_card(code, checked)
        self._update_selected_lang_badge()
        self._rebuild_planned_tasks()

    def selected_target_languages(self) -> list[str]:
        return [code for code, chk in self._lang_checkboxes.items() if chk.isChecked()]

    def _update_selected_lang_badge(self) -> None:
        n = len(self.selected_target_languages())
        self.lbl_lang_header.setText(f"Ngôn ngữ đích · {n} đã chọn")

    def _set_all_languages(self, checked: bool) -> None:
        for code, chk in self._lang_checkboxes.items():
            chk.blockSignals(True)
            chk.setChecked(checked)
            chk.blockSignals(False)
            self._style_lang_card(code, checked)
        self._update_selected_lang_badge()
        self._rebuild_planned_tasks()

    def _apply_quick_lang_group(self, mode: str) -> None:
        for item in TARGET_LANGUAGES:
            code = item["code"]
            if mode == "vi_en":
                sel = code in ("vi", "en")
            elif mode == "popular":
                sel = item["popular"] == "1"
            elif mode == "all":
                sel = True
            else:
                sel = item["region"] == mode
            chk = self._lang_checkboxes[code]
            chk.blockSignals(True)
            chk.setChecked(sel)
            chk.blockSignals(False)
            self._style_lang_card(code, sel)
        self._update_selected_lang_badge()
        self._rebuild_planned_tasks()

    def _filter_language_grid(self, text: str) -> None:
        q = (text or "").strip().lower()
        for item in TARGET_LANGUAGES:
            code = item["code"]
            match = (not q) or (q in item["name"].lower()) or (q in code.lower())
            self._lang_cards[code].setVisible(match)

    def _open_lang_settings(self, code: str, name: str) -> None:
        cur = self._lang_presets.get(code, {"max_chars": 44, "dub_opt": True})
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Cài đặt riêng — {name} ({code.upper()})")
        dlg.resize(360, 200)
        lay = QVBoxLayout(dlg)
        spn = QSpinBox()
        spn.setRange(20, 120)
        spn.setValue(int(cur.get("max_chars", 44)))
        spn.setSuffix(" ký tự/dòng")
        chk_dub = QCheckBox("Tối ưu độ dài câu cho Lồng tiếng AI")
        chk_dub.setChecked(bool(cur.get("dub_opt", True)))
        lay.addWidget(QLabel(f"Giới hạn độ dài phụ đề ({name}):"))
        lay.addWidget(spn)
        lay.addWidget(chk_dub)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._lang_presets[code] = {"max_chars": spn.value(), "dub_opt": chk_dub.isChecked()}
            show_toast(self, f"Đã lưu cấu hình riêng cho {name}.", "success")

    def _pick_srt_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn tệp phụ đề SRT / VTT / ASS / TXT",
            "",
            "Tệp phụ đề (*.srt *.vtt *.ass *.txt);;Tất cả (*.*)",
        )
        if paths:
            self.add_srt_files([Path(p) for p in paths])

    def _pick_srt_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa tệp phụ đề")
        if not folder:
            return
        valid_exts = {".srt", ".vtt", ".ass", ".txt"}
        found = [p for p in sorted(Path(folder).rglob("*")) if p.is_file() and p.suffix.lower() in valid_exts]
        if found:
            self.add_srt_files(found)
        else:
            show_toast(self, "Không tìm thấy tệp phụ đề nào trong thư mục đã chọn.", "warning")

    def add_srt_files(self, paths: list[Path]) -> int:
        existing = {p.resolve() for p in self._batch_files}
        added = 0
        for p in paths:
            rp = Path(p).resolve()
            if rp.is_file() and rp not in existing:
                self._batch_files.append(rp)
                existing.add(rp)
                added += 1
        self.lbl_files_header.setText(f"Tệp phụ đề SRT ({len(self._batch_files)})")
        if added > 0 and not self._segments and self._batch_files:
            try:
                doc = load_subtitle(self._batch_files[0])
                self.set_segments(doc.segments)
            except Exception:
                pass
        self._rebuild_planned_tasks()
        return added

    def _remove_selected_files(self) -> None:
        rows = sorted({it.row() for it in self.batch_table.selectedItems()}, reverse=True)
        if not rows:
            return
        remove_paths = {self._batch_tasks[r].source_path for r in rows if 0 <= r < len(self._batch_tasks)}
        self._batch_files = [p for p in self._batch_files if p not in remove_paths]
        self.lbl_files_header.setText(f"Tệp phụ đề SRT ({len(self._batch_files)})")
        self._rebuild_planned_tasks()

    def _clear_all_files(self) -> None:
        self._batch_files.clear()
        self._batch_tasks.clear()
        self.lbl_files_header.setText("Tệp phụ đề SRT (0)")
        self._refresh_batch_table()
        self._update_bottom_stats()

    def _rebuild_planned_tasks(self) -> None:
        if self._batch_running:
            return
        langs = self.selected_target_languages()
        pid, mid = self.current_provider_and_model()
        if not self._batch_files or not langs:
            self._batch_tasks = []
            self._refresh_batch_table()
            self._update_bottom_stats()
            return
        self._batch_tasks = self.batch_engine.plan_tasks(
            self._batch_files,
            langs,
            provider_id=pid,
            model_id=mid,
            output_dir=self._output_dir,
            bilingual=self.chk_bilingual.isChecked(),
        )
        # Đếm số câu nhanh cho từng file (cache theo path)
        cue_counts: dict[Path, int] = {}
        for tk in self._batch_tasks:
            if tk.source_path not in cue_counts:
                try:
                    cue_counts[tk.source_path] = len(load_subtitle(tk.source_path).segments)
                except Exception:
                    cue_counts[tk.source_path] = 0
            tk.total_cues = cue_counts[tk.source_path]
        self._refresh_batch_table()
        self._update_bottom_stats()

    def _refresh_batch_table(self) -> None:
        t = SRT_STUDIO_THEME
        self.batch_table.clearContents()
        self.batch_table.setRowCount(len(self._batch_tasks))
        status_meta = {
            "pending": ("Đang chờ", t["text_muted"]),
            "analyzing": ("Đang phân tích", t["cyan"]),
            "translating": ("Đang dịch...", t["purple_hover"]),
            "verifying": ("Đang kiểm tra", "#38BDF8"),
            "done": ("Hoàn thành", t["success"]),
            "warning": ("Cần kiểm tra", t["warning"]),
            "failed": ("Thất bại", t["error"]),
            "paused": ("Tạm dừng", t["warning"]),
        }
        for row, tk in enumerate(self._batch_tasks):
            self.batch_table.setRowHeight(row, 34)
            chk_w = QWidget()
            cl = QHBoxLayout(chk_w)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cb = QCheckBox()
            cb.setChecked(True)
            cl.addWidget(cb)
            self.batch_table.setCellWidget(row, 0, chk_w)

            self.batch_table.setItem(row, 1, QTableWidgetItem(str(row + 1)))
            it_name = QTableWidgetItem(tk.source_path.name)
            it_name.setToolTip(str(tk.source_path))
            self.batch_table.setItem(row, 2, it_name)
            self.batch_table.setItem(row, 3, QTableWidgetItem(f"{language_name_for(tk.target_lang)}"))
            self.batch_table.setItem(row, 4, QTableWidgetItem(str(tk.total_cues)))
            self.batch_table.setItem(row, 5, QTableWidgetItem(f"{tk.progress_pct}%"))

            st_txt, st_col = status_meta.get(tk.status, ("Đang chờ", t["text_muted"]))
            it_st = QTableWidgetItem(st_txt)
            it_st.setForeground(QColor(st_col))
            if tk.error_message:
                it_st.setToolTip(tk.error_message)
            self.batch_table.setItem(row, 6, it_st)

            btn_edit = QPushButton("Biên tập")
            btn_edit.setObjectName("SRTBtnChip")
            btn_edit.clicked.connect(lambda _=False, r=row: self._open_batch_row_in_editor(r, 0))
            self.batch_table.setCellWidget(row, 7, btn_edit)

    def _open_batch_row_in_editor(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._batch_tasks)):
            return
        tk = self._batch_tasks[row]
        if tk.segments:
            self.set_segments(tk.segments)
        else:
            try:
                self.set_segments(load_subtitle(tk.source_path).segments)
            except Exception:
                return
        self.left_tabs.setCurrentIndex(1)

    def _update_bottom_stats(self) -> None:
        n_files = len(self._batch_files)
        n_langs = len(self.selected_target_languages())
        n_tasks = len(self._batch_tasks)
        total_cues = sum(tk.total_cues for tk in self._batch_tasks) if self._batch_tasks else len(self._segments)
        if n_tasks > 0:
            avg_pct = int(round(sum(tk.progress_pct for tk in self._batch_tasks) / n_tasks))
        else:
            avg_pct = 0
        self.bottom_progress.setValue(avg_pct)
        self.lbl_bottom_pct.setText(f"{avg_pct}%")
        if self._batch_running:
            elapsed = max(1.0, time.monotonic() - self._batch_started_at)
            eta = int(round(elapsed * (100 - avg_pct) / max(1, avg_pct))) if avg_pct >= 5 else 0
            eta_txt = f" · Còn ~{eta // 60:02d}:{eta % 60:02d}" if eta > 0 else ""
            self.lbl_bottom_task.setText(f"Đang dịch {n_tasks} tác vụ ({n_files} file × {n_langs} ngôn ngữ · {total_cues} câu){eta_txt}")
        else:
            self.lbl_bottom_task.setText(
                f"{n_files} tệp SRT · {n_langs} ngôn ngữ đích · {n_tasks} tác vụ · {total_cues} câu thoại"
                if n_files > 0
                else f"Dự án hiện tại: {len(self._segments)} câu thoại · Chọn thêm tệp SRT để dịch hàng loạt"
            )

    # ==================================================================
    # PROVIDER · MODEL · CONNECTION CHECK (THREAD-SAFE QUEUEDCONNECTION)
    # ==================================================================
    def reload_providers(self) -> None:
        prev_pid = str(self.provider_combo.currentData() or "")
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for spec in self.registry.list_specs("translate"):
            tag = "" if spec.implemented else " (Chưa triển khai)"
            self.provider_combo.addItem(f"{spec.name}{tag}", spec.id)

        # Mặc định ưu tiên dùng Gemini Web (Google AI Studio Phiên Web) thay vì gọi Gemini API
        target_pid = prev_pid if (prev_pid and prev_pid != "gemini") else "gemini_web"
        idx = self.provider_combo.findData(target_pid)
        if idx < 0:
            idx = self.provider_combo.findData("gemini_web")
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.blockSignals(False)
        self.reload_models()

    def reload_models(self) -> None:
        pid = self.provider_combo.currentData()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        if pid == "gemini_web":
            # Dùng trực tiếp model mặc định đang có trên web Google AI Studio
            self.model_combo.addItem("Model mặc định đang có trên web (AI Studio)", "gemini-web-active")
            try:
                provider = self.registry.get_translate_provider(pid)
                for m in provider.list_models():
                    if m.id != "gemini-web-active":
                        self.model_combo.addItem(m.name, m.id)
            except Exception:
                pass
            self.model_combo.setCurrentIndex(0)
        else:
            self.model_combo.addItem("Auto — Tự động tối ưu", "auto")
            if pid:
                try:
                    provider = self.registry.get_translate_provider(pid)
                    for m in provider.list_models():
                        self.model_combo.addItem(m.name, m.id)
                except ProviderNotImplementedError:
                    self.model_combo.addItem("(Chưa triển khai)", "")
                except Exception as exc:
                    self.model_combo.addItem(f"(Lỗi tải model: {exc})", "")
        self.model_combo.blockSignals(False)
        self._on_model_changed(self.model_combo.currentText())

    def _on_model_changed(self, text: str) -> None:
        short = (text or "Auto")[:28]
        self.lbl_active_model_pill.setText(f"Model: {short}")

    def current_provider_and_model(self) -> tuple[str, str]:
        fallback_pid = str(self.config.get("default_translate_provider", "gemini") or "gemini") if hasattr(self, "config") and self.config is not None else "gemini"
        fallback_mid = str(self.config.get("default_translate_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite") if hasattr(self, "config") and self.config is not None else "gemini-3.5-flash-lite"
        pid = str(self.provider_combo.currentData() or fallback_pid)
        mid = str(self.model_combo.currentData() or "")
        if pid == "gemini_web":
            return pid, (mid or "gemini-web-active")
        if mid == "auto" and self.model_combo.count() > 1:
            mid = str(self.model_combo.itemData(1) or "")
        return pid, (mid or fallback_mid)

    def check_active_connection(self) -> None:
        pid = self.provider_combo.currentData()
        if not pid:
            return
        try:
            provider = self.registry.get_translate_provider(pid)
        except Exception as exc:
            self._on_conn_checked({"ok": False, "message": str(exc)})
            return
        self.lbl_conn_status.setText("● Đang kiểm tra kết nối...")

        def _worker() -> None:
            try:
                if hasattr(provider, "verify_live_connection"):
                    res = provider.verify_live_connection()
                    self._conn_checked_sig.emit(dict(res))
                    return
                chk = provider.check_connection()
                ok = chk.status == ConnectionStatus.CONNECTED
                self._conn_checked_sig.emit({"ok": ok, "message": chk.message})
            except Exception as exc:
                self._conn_checked_sig.emit({"ok": False, "message": str(exc)})

        threading.Thread(target=_worker, name="d98-srt-conn-check", daemon=True).start()

    def _on_conn_checked(self, res: dict) -> None:
        t = SRT_STUDIO_THEME
        ok = bool(res.get("ok"))
        msg = str(res.get("message", "") or ("AI đã kết nối" if ok else "Chưa kết nối"))
        if ok:
            self.lbl_conn_status.setText("● AI đã kết nối")
            self.lbl_conn_status.setToolTip(msg)
            self.lbl_conn_status.setStyleSheet(
                f"background-color: rgba(32, 201, 151, 0.14); border: 1px solid {t['success']}; "
                f"border-radius: 8px; padding: 5px 10px; color: {t['success']}; font-size: 11.5px; font-weight: 700;"
            )
        else:
            self.lbl_conn_status.setText("● Chưa kết nối AI")
            self.lbl_conn_status.setToolTip(msg)
            self.lbl_conn_status.setStyleSheet(
                f"background-color: rgba(239, 96, 111, 0.14); border: 1px solid {t['error']}; "
                f"border-radius: 8px; padding: 5px 10px; color: {t['error']}; font-size: 11.5px; font-weight: 700;"
            )

    # ==================================================================
    # CHẠY DỊCH HÀNG LOẠT & DỊCH DỰ ÁN HIỆN TẠI
    # ==================================================================
    def _trigger_translate_all(self) -> None:
        if self._batch_running:
            return
        pid, mid = self.current_provider_and_model()
        # Nếu có danh sách file SRT hàng loạt -> chạy SRTBatchEngine đa ngôn ngữ
        if self._batch_files:
            langs = self.selected_target_languages()
            if not langs:
                QMessageBox.information(self, "Chưa chọn ngôn ngữ đích", "Hãy tick chọn ít nhất 1 ngôn ngữ đích ở cột bên phải.")
                return
            self._rebuild_planned_tasks()
            tasks = list(self._batch_tasks)
            control = TaskControl()
            self._batch_control = control
            self._batch_running = True
            self._batch_paused = False
            self._batch_started_at = time.monotonic()
            self.btn_translate_all.setEnabled(False)
            self.btn_translate_all.setText("  Đang dịch SRT...")
            self.btn_pause.setEnabled(True)
            self.btn_stop.setEnabled(True)
            self._update_bottom_stats()
            bilingual = self.chk_bilingual.isChecked()

            def _worker() -> None:
                try:
                    self.batch_engine.run_batch(
                        tasks,
                        provider_resolver=self.registry.get_translate_provider,
                        bilingual=bilingual,
                        checkpoint_dir=Path("data") / "srt_checkpoints",
                        control=control,
                        on_task_update=lambda idx, tk: self._batch_task_sig.emit(idx, tk),
                    )
                    self._batch_done_sig.emit(True, f"Đã hoàn tất dịch {len(tasks)} tác vụ SRT!")
                except TaskCancelledError:
                    self._batch_done_sig.emit(False, "Đã dừng dịch hàng loạt theo yêu cầu.")
                except Exception as exc:
                    self._batch_done_sig.emit(False, str(exc))

            threading.Thread(target=_worker, name="d98-srt-batch", daemon=True).start()
            return

        # Không có file batch rời -> dịch trực tiếp dự án hiện tại qua callback MainWindow
        self.on_translate_all(pid, mid)

    def _on_batch_task_updated(self, _idx: int, _task: object) -> None:
        self._refresh_batch_table()
        self._update_bottom_stats()

    def _on_batch_finished(self, ok: bool, message: str) -> None:
        self._batch_running = False
        self._batch_control = None
        self.btn_translate_all.setEnabled(True)
        self.btn_translate_all.setText("  Dịch và lưu SRT")
        self.btn_pause.setEnabled(False)
        self.btn_pause.setText("Tạm dừng")
        self.btn_stop.setEnabled(False)
        self._refresh_batch_table()
        self._update_bottom_stats()
        # Tự nạp kết quả tiếng Việt đầu tiên vào biên tập song ngữ & đồng bộ sang Lồng tiếng
        done_vi = next((tk for tk in self._batch_tasks if tk.status == "done" and tk.segments), None)
        if done_vi is not None:
            self.set_segments(done_vi.segments)
        show_toast(self, message, "success" if ok else "warning")

    def _toggle_pause_batch(self) -> None:
        if self._batch_control is None:
            return
        self._batch_paused = not self._batch_paused
        if self._batch_paused:
            self._batch_control.request_pause()
            self.btn_pause.setText("Tiếp tục")
        else:
            self._batch_control.resume()
            self.btn_pause.setText("Tạm dừng")

    def _stop_batch(self) -> None:
        if self._batch_control is not None:
            self._batch_control.cancel()

    # ==================================================================
    # CÔNG CỤ: PROMPT · KIỂM LỖI SRT · AI QC · THƯ MỤC LƯU · BIÊN TẬP
    # ==================================================================
    def _open_prompt_manager(self) -> None:
        dlg = PromptManagerDialog(self.prompt_mgr, parent=self)
        dlg.exec()

    def _pick_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu tệp SRT đã dịch")
        if folder:
            self._output_dir = Path(folder)
            self.btn_out_dir.setToolTip(f"Thư mục lưu: {folder}")
            self._rebuild_planned_tasks()
            show_toast(self, f"Đã đặt thư mục lưu: {Path(folder).name}", "info")

    def _run_srt_validator_dialog(self) -> None:
        segs = list(self._segments)
        if not segs and self._batch_files:
            try:
                segs = load_subtitle(self._batch_files[0]).segments
            except Exception as exc:
                QMessageBox.warning(self, "Lỗi đọc SRT", str(exc))
                return
        rep = validate_srt_segments(segs, check_translation=False)
        summary = (
            f"Tổng số câu: {rep.total_cues}\n"
            f"• Hợp lệ: {rep.valid_cues}\n"
            f"• Lỗi (ERROR): {rep.error_count}\n"
            f"• Cảnh báo (WARNING): {rep.warning_count}"
        )
        if rep.issues:
            details = "\n".join(f"[{i.severity}] Câu #{i.segment_index}: {i.message}" for i in rep.issues[:15])
            QMessageBox.information(self, "Kết quả Kiểm lỗi SRT", f"{summary}\n\nChi tiết:\n{details}")
        else:
            QMessageBox.information(self, "Kết quả Kiểm lỗi SRT", f"{summary}\n\n✔ Cấu trúc SRT hợp lệ 100%.")

    def _run_ai_qc_dialog(self) -> None:
        if not self._segments:
            QMessageBox.information(self, "AI QC", "Chưa có bản dịch nào trong trình biên tập để kiểm tra QC.")
            return
        issues = run_translation_qc(self._segments)
        if not issues:
            QMessageBox.information(self, "AI QC — Đạt chuẩn", f"Đã kiểm tra {len(self._segments)} câu: Không phát hiện lỗi dịch thuật hay câu quá dài.")
            return
        preview = "\n".join(f"[{it.severity}] Câu #{it.segment_index}: {it.reason}" for it in issues[:15])
        QMessageBox.warning(self, f"AI QC — Phát hiện {len(issues)} mục cần kiểm tra", preview)

    # --- Biên tập song ngữ & tương thích ngược ---
    def set_segments(self, segments: list[Segment]) -> None:
        self._segments = list(segments)
        self._suppress_edit_signal = True
        self.src_table.setRowCount(len(self._segments))
        self.dst_table.setRowCount(len(self._segments))
        for row, seg in enumerate(self._segments):
            time_range = f"{ms_to_srt_time(seg.start_ms)} → {ms_to_srt_time(seg.end_ms)}"
            for col, val in enumerate((str(seg.index), time_range, seg.speaker_id, seg.source_text)):
                it = QTableWidgetItem(val)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.src_table.setItem(row, col, it)

            d_idx = QTableWidgetItem(str(seg.index))
            d_idx.setFlags(d_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.dst_table.setItem(row, 0, d_idx)
            self.dst_table.setItem(row, 1, QTableWidgetItem(seg.translated_text))
        self._suppress_edit_signal = False
        self._update_bottom_stats()

    def _sync_from_src(self, val: int) -> None:
        if not self._syncing_scroll:
            self._syncing_scroll = True
            self.dst_table.verticalScrollBar().setValue(val)
            self._syncing_scroll = False

    def _sync_from_dst(self, val: int) -> None:
        if not self._syncing_scroll:
            self._syncing_scroll = True
            self.src_table.verticalScrollBar().setValue(val)
            self._syncing_scroll = False

    def _on_dst_item_changed(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit_signal or item.column() != 1:
            return
        row = item.row()
        if 0 <= row < len(self._segments):
            old_t = self._segments[row].translated_text
            new_t = item.text()
            if old_t != new_t:
                self._undo_stack.append((row, old_t, new_t))
                self._redo_stack.clear()
                self._segments[row].translated_text = new_t
                self.on_segment_edited(row, new_t)

    def _replace_in_translations(self) -> None:
        find_txt = self.edt_find.text()
        rep_txt = self.edt_replace.text()
        if not find_txt:
            return
        changed = 0
        self._suppress_edit_signal = True
        for row, seg in enumerate(self._segments):
            if find_txt in (seg.translated_text or ""):
                old_t = seg.translated_text
                new_t = old_t.replace(find_txt, rep_txt)
                self._undo_stack.append((row, old_t, new_t))
                seg.translated_text = new_t
                it = self.dst_table.item(row, 1)
                if it:
                    it.setText(new_t)
                self.on_segment_edited(row, new_t)
                changed += 1
        self._suppress_edit_signal = False
        show_toast(self, f"Đã thay thế trong {changed} câu thoại.", "success" if changed else "info")

    def _undo_edit(self) -> None:
        if not self._undo_stack:
            return
        row, old_t, new_t = self._undo_stack.pop()
        self._redo_stack.append((row, old_t, new_t))
        self._suppress_edit_signal = True
        if 0 <= row < len(self._segments):
            self._segments[row].translated_text = old_t
            it = self.dst_table.item(row, 1)
            if it:
                it.setText(old_t)
            self.on_segment_edited(row, old_t)
        self._suppress_edit_signal = False

    def _redo_edit(self) -> None:
        if not self._redo_stack:
            return
        row, old_t, new_t = self._redo_stack.pop()
        self._undo_stack.append((row, old_t, new_t))
        self._suppress_edit_signal = True
        if 0 <= row < len(self._segments):
            self._segments[row].translated_text = new_t
            it = self.dst_table.item(row, 1)
            if it:
                it.setText(new_t)
            self.on_segment_edited(row, new_t)
        self._suppress_edit_signal = False

    def _trigger_retranslate(self) -> None:
        rows = sorted({i.row() for i in self.dst_table.selectedItems()} | {i.row() for i in self.src_table.selectedItems()})
        if not rows:
            show_toast(self, "Hãy chọn ít nhất 1 dòng trong Biên tập song ngữ để dịch lại.", "warning")
            return
        pid, mid = self.current_provider_and_model()
        self.on_translate_selected(pid, mid, rows)

    def _pick_export(self) -> None:
        if self.on_export_subtitle is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Xuất phụ đề đã dịch", "subtitle_vi.srt", "SRT (*.srt);;ASS (*.ass);;VTT (*.vtt);;TXT (*.txt)")
        if path:
            self.on_export_subtitle(Path(path))

    def _emit_send_to_dubbing(self) -> None:
        self.send_to_dubbing_requested.emit()
