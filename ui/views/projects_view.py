from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import Project
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager
from ui.widgets.premium_ui_kit import (
    PREMIUM_PALETTE,
    AnimatedToggleSwitch,
    GradientProgressBar,
    show_toast,
)


class _VideoDropZone(QFrame):
    """Vùng kéo thả video / tệp phụ đề trực quan với viền nét đứt hiện đại."""

    def __init__(self, on_file_dropped: Callable[[Path], None], on_click_video: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_file_dropped = on_file_dropped
        self._on_click_video = on_click_video
        self.setAcceptDrops(True)
        self.setObjectName("SubDropZone")
        self.setMinimumHeight(148)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(8)
        lay.setContentsMargins(20, 18, 20, 18)

        self.lbl_icon = QLabel()
        self.lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_icon.setPixmap(make_svg_icon("film_play", PREMIUM_PALETTE["accent_red"], 36).pixmap(QSize(36, 36)))
        self.lbl_icon.setStyleSheet("background: transparent;")

        self.lbl_main = QLabel("Kéo thả video hoặc phụ đề (MP4, MKV, MOV, SRT, ASS) vào đây")
        self.lbl_main.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_main.setStyleSheet("color: #F5F6FA; font-size: 14px; font-weight: 700; background: transparent;")

        self.lbl_sub = QLabel("Hỗ trợ nhận diện Whisper AI, OCR phụ đề cứng & trích xuất phụ đề nhúng — bảo toàn 100% mốc thời gian")
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setStyleSheet("color: #A0A6B8; font-size: 12px; background: transparent;")

        lay.addWidget(self.lbl_icon)
        lay.addWidget(self.lbl_main)
        lay.addWidget(self.lbl_sub)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setProperty("dragging", "true")
            self.style().unpolish(self)
            self.style().polish(self)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.setProperty("dragging", "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self.setProperty("dragging", "false")
        self.style().unpolish(self)
        self.style().polish(self)
        urls = event.mimeData().urls()
        if not urls:
            return
        path = Path(urls[0].toLocalFile())
        if path.suffix.lower() in {".srt", ".ass", ".txt", ".vtt"}:
            self._on_file_dropped(path)
        else:
            self.lbl_main.setText(f"Đã chọn video: {path.name}")
            self._on_click_video()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click_video()
        super().mouseReleaseEvent(event)


class ProjectsView(QWidget):
    """Module Tách phụ đề & Quản lý Dự án — Bố cục 2 cột 65% / 35% chuẩn Premium Dark UI."""

    def __init__(
        self,
        on_import_file: Callable[[Path], None],
        on_extract_video_srt: Callable[[], None],
        on_open_project: Callable[[int], None],
        on_delete_project: Callable[[int], None],
        on_export_subtitle: Callable[[Path], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_import_file = on_import_file
        self.on_extract_video_srt = on_extract_video_srt
        self.on_open_project = on_open_project
        self.on_delete_project = on_delete_project
        self.on_export_subtitle = on_export_subtitle
        self._projects: list[Project] = []

        self.setObjectName("ProjectsViewRoot")
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        # ---- TIÊU ĐỀ TRANG ----
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        ico = QLabel()
        ico.setFixedSize(40, 40)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background-color: #181A22; border: 1px solid #2C2F3A; border-radius: 11px;")
        ico.setPixmap(make_svg_icon("film_play", PREMIUM_PALETTE["accent_red"], 20).pixmap(QSize(20, 20)))

        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        self.lbl_title = QLabel("Tách phụ đề & Quản lý Dự án")
        self.lbl_title.setStyleSheet("color: #F5F6FA; font-size: 24px; font-weight: 700; background: transparent;")
        self.lbl_desc = QLabel("Tách phụ đề AI bằng Whisper / OCR hoặc quản lý danh sách dự án phụ đề đã nhập.")
        self.lbl_desc.setStyleSheet("color: #A0A6B8; font-size: 13px; background: transparent;")
        tcol.addWidget(self.lbl_title)
        tcol.addWidget(self.lbl_desc)

        hdr.addWidget(ico)
        hdr.addLayout(tcol, 1)

        self.btn_import = QPushButton("  Nhập SRT / ASS / TXT")
        self.btn_import.setObjectName("ProjBtnSec")
        self.btn_import.setIcon(make_svg_icon("upload", "#F5F6FA", 16))
        self.btn_import.setFixedHeight(38)
        self.btn_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import.clicked.connect(self._pick_import)

        self.btn_open = QPushButton("  Mở dự án")
        self.btn_open.setObjectName("ProjBtnSec")
        self.btn_open.setIcon(make_svg_icon("folder_open", "#F5F6FA", 16))
        self.btn_open.setFixedHeight(38)
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.clicked.connect(self._open_selected)

        self.btn_export = QPushButton("  Xuất phụ đề")
        self.btn_export.setObjectName("ProjBtnSec")
        self.btn_export.setIcon(make_svg_icon("download", "#F5F6FA", 16))
        self.btn_export.setFixedHeight(38)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._pick_export)

        self.btn_delete = QPushButton("  Xóa")
        self.btn_delete.setObjectName("ProjBtnDanger")
        self.btn_delete.setIcon(make_svg_icon("trash_2", "#FF365D", 16))
        self.btn_delete.setFixedHeight(38)
        self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete.clicked.connect(self._delete_selected)

        for b in (self.btn_import, self.btn_open, self.btn_export, self.btn_delete):
            hdr.addWidget(b)
        root.addLayout(hdr)

        # ---- BỐ CỤC 2 CỘT 65% / 35% ----
        body = QHBoxLayout()
        body.setSpacing(14)

        # CỘT TRÁI (65%): Vùng kéo thả video + Bảng dự án / câu thoại
        left_col = QVBoxLayout()
        left_col.setSpacing(12)

        self.drop_zone = _VideoDropZone(self.on_import_file, self.on_extract_video_srt, self)
        left_col.addWidget(self.drop_zone)

        tbl_card = QFrame()
        tbl_card.setObjectName("ProjCard")
        tc_lay = QVBoxLayout(tbl_card)
        tc_lay.setContentsMargins(14, 12, 14, 12)
        tc_lay.setSpacing(8)
        lbl_tbl = QLabel("Danh sách dự án & phụ đề gần đây")
        lbl_tbl.setStyleSheet("color: #F5F6FA; font-size: 15px; font-weight: 700; background: transparent;")
        tc_lay.addWidget(lbl_tbl)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tên dự án", "Định dạng", "Tệp nguồn", "Cập nhật lần cuối"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setMouseTracking(True)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 95)
        self.table.setColumnWidth(2, 260)
        self.table.doubleClicked.connect(self._open_selected)
        apply_dark_table_theme(self.table)
        tc_lay.addWidget(self.table, 1)
        left_col.addWidget(tbl_card, 1)

        # CỘT PHẢI (35%): Bảng cấu hình Tách phụ đề + Nút đỏ nổi bật
        right_card = QFrame()
        right_card.setObjectName("ProjCard")
        right_card.setMinimumWidth(300)
        rc_outer = QVBoxLayout(right_card)
        rc_outer.setContentsMargins(16, 16, 16, 16)
        rc_outer.setSpacing(12)

        lbl_cfg = QLabel("Cấu hình tách phụ đề AI")
        lbl_cfg.setStyleSheet("color: #F5F6FA; font-size: 16px; font-weight: 700; background: transparent;")
        rc_outer.addWidget(lbl_cfg)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent; border: none;")
        cfg_w = QWidget()
        cfg_w.setStyleSheet("background: transparent;")
        cfg_lay = QVBoxLayout(cfg_w)
        cfg_lay.setContentsMargins(0, 0, 4, 0)
        cfg_lay.setSpacing(10)

        def _add_combo(label_txt: str, items: list[tuple[str, str]]) -> QComboBox:
            lbl = QLabel(label_txt)
            lbl.setStyleSheet("color: #A0A6B8; font-size: 12px; font-weight: 600; background: transparent;")
            cmb = QComboBox()
            cmb.setObjectName("ProjCombo")
            cmb.setFixedHeight(36)
            for t, d in items:
                cmb.addItem(t, d)
            cfg_lay.addWidget(lbl)
            cfg_lay.addWidget(cmb)
            return cmb

        self.cmb_method = _add_combo(
            "Phương pháp tách phụ đề",
            [
                ("Whisper AI (Nhận diện giọng nói)", "whisper"),
                ("OCR Phụ đề cứng (PaddleOCR / RapidOCR)", "ocr"),
                ("Trích xuất phụ đề nhúng có sẵn (FFmpeg)", "embedded"),
            ],
        )
        self.cmb_src_lang = _add_combo(
            "Ngôn ngữ nguồn",
            [
                ("Tự động nhận diện", "auto"),
                ("Tiếng Trung (zh)", "zh"),
                ("Tiếng Anh (en)", "en"),
                ("Tiếng Nhật (ja)", "ja"),
                ("Tiếng Hàn (ko)", "ko"),
                ("Tiếng Việt (vi)", "vi"),
            ],
        )
        self.cmb_whisper_model = _add_combo(
            "Model nhận diện",
            [
                ("Faster-Whisper Large V3 Turbo (Khuyên dùng)", "large-v3-turbo"),
                ("Faster-Whisper Medium", "medium"),
                ("Faster-Whisper Small (Nhanh)", "small"),
                ("Faster-Whisper Base (Nhẹ)", "base"),
            ],
        )
        self.cmb_device = _add_combo(
            "Thiết bị xử lý",
            [
                ("Tự động (Ưu tiên NVIDIA GPU CUDA)", "auto"),
                ("Chỉ dùng GPU (CUDA)", "cuda"),
                ("Chỉ dùng CPU", "cpu"),
            ],
        )
        self.cmb_format = _add_combo(
            "Định dạng xuất",
            [
                ("SRT (Tiêu chuẩn)", "srt"),
                ("ASS (Định dạng nâng cao)", "ass"),
                ("VTT (WebVTT)", "vtt"),
            ],
        )

        # Khu vực tùy chọn nâng cao thu gọn
        self.btn_adv_toggle = QPushButton("▸ Tùy chọn nâng cao (VAD · Tách giọng UVR)")
        self.btn_adv_toggle.setObjectName("ProjBtnSec")
        self.btn_adv_toggle.setFixedHeight(34)
        self.btn_adv_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_adv_toggle.clicked.connect(self._toggle_advanced)
        cfg_lay.addWidget(self.btn_adv_toggle)

        self.adv_box = QFrame()
        self.adv_box.setStyleSheet("background-color: #111218; border: 1px solid #252834; border-radius: 10px;")
        adv_lay = QVBoxLayout(self.adv_box)
        adv_lay.setContentsMargins(12, 10, 12, 10)
        adv_lay.setSpacing(8)

        row_vad = QHBoxLayout()
        row_vad.addWidget(QLabel("Lọc khoảng lặng Silero VAD"), 1)
        self.sw_vad = AnimatedToggleSwitch(checked=True)
        row_vad.addWidget(self.sw_vad)
        adv_lay.addLayout(row_vad)

        row_uvr = QHBoxLayout()
        row_uvr.addWidget(QLabel("Tách giọng trước bằng UVR"), 1)
        self.sw_uvr = AnimatedToggleSwitch(checked=False)
        row_uvr.addWidget(self.sw_uvr)
        adv_lay.addLayout(row_uvr)

        self.adv_box.setVisible(False)
        cfg_lay.addWidget(self.adv_box)
        cfg_lay.addStretch(1)
        scroll.setWidget(cfg_w)
        rc_outer.addWidget(scroll, 1)

        # Thanh tiến trình tách phụ đề
        self.extract_progress = GradientProgressBar("#FF003C", "#FF365D", height=8)
        self.extract_progress.setVisible(False)
        rc_outer.addWidget(self.extract_progress)

        self.btn_video_srt = QPushButton("  BẮT ĐẦU TÁCH PHỤ ĐỀ")
        self.btn_video_srt.setObjectName("ProjBtnPrimary")
        self.btn_video_srt.setIcon(make_svg_icon("film_play", "#FFFFFF", 18))
        self.btn_video_srt.setIconSize(QSize(18, 18))
        self.btn_video_srt.setFixedHeight(44)
        self.btn_video_srt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_video_srt.clicked.connect(self.on_extract_video_srt)
        rc_outer.addWidget(self.btn_video_srt)

        body.addLayout(left_col, 65)
        body.addWidget(right_card, 35)
        root.addLayout(body, 1)

        self._apply_styles()
        get_theme_manager().theme_changed.connect(self._refresh_theme_icons)

    def _apply_styles(self) -> None:
        p = PREMIUM_PALETTE
        self.setStyleSheet(
            f"""
            QWidget#ProjectsViewRoot {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
                font-family: {p['font_family']};
            }}
            QFrame#ProjCard {{
                background-color: {p['bg_card']};
                border: 1px solid {p['border']};
                border-radius: 14px;
            }}
            QFrame#SubDropZone {{
                background-color: {p['bg_card']};
                border: 2px dashed #383C4C;
                border-radius: 14px;
            }}
            QFrame#SubDropZone:hover, QFrame#SubDropZone[dragging="true"] {{
                background-color: rgba(255, 0, 60, 0.08);
                border: 2px dashed {p['accent_red']};
            }}
            QPushButton#ProjBtnPrimary {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
                border: 1px solid {p['accent_red_light']};
                border-radius: 10px;
                font-size: 14px;
                font-weight: 700;
                padding: 0 16px;
            }}
            QPushButton#ProjBtnPrimary:hover {{
                background-color: {p['accent_red_light']};
            }}
            QPushButton#ProjBtnPrimary:pressed {{
                background-color: {p['accent_red_pressed']};
            }}
            QPushButton#ProjBtnSec {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                font-size: 13px;
                font-weight: 600;
                padding: 0 14px;
            }}
            QPushButton#ProjBtnSec:hover {{
                background-color: {p['bg_hover']};
                border-color: #464B5C;
            }}
            QPushButton#ProjBtnDanger {{
                background-color: rgba(255, 0, 60, 0.10);
                color: {p['accent_red_light']};
                border: 1px solid rgba(255, 0, 60, 0.45);
                border-radius: 9px;
                font-size: 13px;
                font-weight: 600;
                padding: 0 14px;
            }}
            QPushButton#ProjBtnDanger:hover {{
                background-color: {p['accent_red']};
                color: #FFFFFF;
            }}
            QComboBox#ProjCombo {{
                background-color: {p['bg_nav']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 4px 12px;
                font-size: 13px;
            }}
            QComboBox#ProjCombo:hover, QComboBox#ProjCombo:focus {{
                border-color: {p['accent_red']};
            }}
            QComboBox#ProjCombo QAbstractItemView {{
                background-color: {p['bg_card']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                selection-background-color: rgba(255, 0, 60, 0.22);
            }}
            """
        )

    def _toggle_advanced(self) -> None:
        vis = not self.adv_box.isVisible()
        self.adv_box.setVisible(vis)
        self.btn_adv_toggle.setText(("▾ " if vis else "▸ ") + "Tùy chọn nâng cao (VAD · Tách giọng UVR)")

    def _refresh_theme_icons(self, tokens) -> None:
        apply_dark_table_theme(self.table, tokens)

    def set_projects(self, projects: list[Project]) -> None:
        self._projects = projects
        self.table.setRowCount(0)
        for p in projects:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(p.name))
            self.table.setItem(r, 1, QTableWidgetItem(p.source_format.upper()))
            self.table.setItem(r, 2, QTableWidgetItem(p.source_path))
            self.table.setItem(r, 3, QTableWidgetItem(p.updated_at[:19].replace("T", " ")))

    def _pick_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp phụ đề hoặc kịch bản",
            "",
            "Phụ đề & Kịch bản (*.srt *.ass *.txt *.vtt)",
        )
        if path:
            self.on_import_file(Path(path))
            show_toast(self, f"Đã nhập tệp phụ đề: {Path(path).name}", "success")

    def _pick_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất phụ đề đã dịch",
            "output_vi.srt",
            "SRT (*.srt);;ASS (*.ass);;VTT (*.vtt);;TXT kịch bản (*.txt)",
        )
        if path:
            self.on_export_subtitle(Path(path))

    def _selected_project(self) -> Project | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._projects):
            return self._projects[row]
        return None

    def _open_selected(self) -> None:
        p = self._selected_project()
        if p and p.id is not None:
            self.on_open_project(p.id)

    def _delete_selected(self) -> None:
        p = self._selected_project()
        if not p or p.id is None:
            return
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa dự án",
            f"Bạn có chắc muốn xóa dự án '{p.name}' khỏi danh sách cục bộ?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.on_delete_project(p.id)
