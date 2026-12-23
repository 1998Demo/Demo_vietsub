from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.dubbing import DubVoiceProfile, VoiceLibraryManager
from core.models import ConnectionStatus
from core.review_studio import (
    ASPECT_RATIOS,
    BUILD_MODES,
    CONTENT_GENRES,
    EXPORT_FPS_OPTIONS,
    MOTION_SMOOTH_MODES,
    PROMPT_VARIABLES,
    PROVIDER_CAPABILITIES,
    REVIEW_DURATIONS,
    REVIEW_LANGUAGES,
    REVIEW_STYLE_LIBRARY,
    SPEECH_LANGUAGES,
    PromptTemplate,
    PromptTemplateManager,
    ReviewProConfig,
    ReviewVoiceConfig,
)
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.icons import get_icon_manager
from ui.icons_3d_png import get_3d_png_icon, get_3d_png_pixmap
from ui.theme import ThemeTokens, _blend_hex, _hex_to_rgb, get_theme_manager


_BUILD_MODE_PILLS: dict[str, tuple[str, str]] = {
    "stretch_to_voice": ("Hoàn chỉnh", "#8B5CF6"),
    "cumulative_segments": ("Khuyên dùng", "#FF7900"),
}


class _SelectableCard(QFrame):
    """Card lựa chọn 3D theo ảnh mẫu: icon 3D PNG trong suốt, badge góc phải, viền phát sáng & dấu tích ✓ khi chọn."""

    def __init__(
        self,
        card_id: str,
        title: str,
        desc: str,
        on_click,
        pill_text: str = "",
        pill_color: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.card_id = card_id
        self._on_click = on_click
        self._selected = False
        self._pill_text = pill_text
        self._pill_color = pill_color
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ReviewChoiceCard")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        self.lbl_icon = QLabel()
        self.lbl_icon.setFixedSize(26, 26)
        self.lbl_icon.setStyleSheet("background: transparent;")
        top.addWidget(self.lbl_icon)

        self.lbl_title = QLabel(f"<b>{title}</b>")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet("background: transparent; font-size: 12.5px;")
        top.addWidget(self.lbl_title, 1)

        if pill_text:
            self.lbl_pill = QLabel(pill_text)
            self.lbl_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            top.addWidget(self.lbl_pill)
        else:
            self.lbl_pill = None

        self.lbl_check = QLabel("✓")
        self.lbl_check.setFixedSize(18, 18)
        self.lbl_check.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_check.setVisible(False)
        top.addWidget(self.lbl_check)

        lay.addLayout(top)

        self.lbl_desc = QLabel(desc)
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
        lay.addWidget(self.lbl_desc)

        self.set_selected(False)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        super().mousePressEvent(event)
        self._on_click(self.card_id)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        tok = get_theme_manager().tokens()
        pm = get_3d_png_pixmap(self.card_id, tok.accent, size=26, active=selected)
        self.lbl_icon.setPixmap(pm)

        if self.lbl_pill is not None:
            p_bg = tok.accent if self._pill_text == "Khuyên dùng" else (self._pill_color or tok.accent)
            p_fg = tok.text_on_accent if self._pill_text == "Khuyên dùng" else "#FFFFFF"
            self.lbl_pill.setStyleSheet(
                f"background-color: {p_bg}; color: {p_fg}; font-size: 10px; font-weight: 700; "
                f"padding: 2px 8px; border-radius: 9px;"
            )

        self.lbl_check.setVisible(selected)
        self.lbl_check.setStyleSheet(
            f"background-color: {tok.accent}; color: {tok.text_on_accent}; "
            f"border-radius: 9px; font-size: 11px; font-weight: 800;"
        )

        if selected:
            self.setStyleSheet(
                f"QFrame#ReviewChoiceCard {{"
                f"  background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                f"    stop:0 rgba({tok.accent_rgb}, 0.20), stop:0.55 rgba(20, 18, 22, 0.92), stop:1 rgba({tok.accent_rgb}, 0.10));"
                f"  border: 1.6px solid {tok.accent};"
                f"  border-radius: 12px;"
                f"}}"
            )
            self.lbl_title.setStyleSheet("background: transparent; color: #FFFFFF; font-size: 12.5px;")
        else:
            self.setStyleSheet(
                f"QFrame#ReviewChoiceCard {{"
                f"  background-color: rgba(20, 20, 24, 0.84);"
                f"  border: 1px solid rgba(255, 255, 255, 0.08);"
                f"  border-radius: 12px;"
                f"}}"
                f"QFrame#ReviewChoiceCard:hover {{"
                f"  background-color: rgba(30, 28, 34, 0.90);"
                f"  border: 1px solid rgba({tok.accent_rgb}, 0.50);"
                f"}}"
            )
            self.lbl_title.setStyleSheet("background: transparent; color: #EAEAF0; font-size: 12.5px;")


class ReviewVoicePickerDialog(QDialog):
    """Hộp thoại Cấu hình Giọng Review độc lập (Offline / Online / Clone / Yêu thích + Tốc độ/Âm lượng/Cao độ)."""

    def __init__(
        self,
        registry: ProviderRegistry,
        voice_cfg: ReviewVoiceConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Giọng Review (Lưu riêng biệt)")
        self.resize(740, 520)
        self.voice_lib = VoiceLibraryManager(registry)
        self._cfg = copy.deepcopy(voice_cfg)
        self._all_voices = self.voice_lib.list_all_voices()

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.cmb_group = QComboBox()
        self.cmb_group.addItems(["Tất cả giọng", "Giọng đọc Offline", "Giọng đọc Online", "Giọng đã Clone", "Giọng yêu thích"])
        self.cmb_group.currentIndexChanged.connect(self._filter)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("Tìm giọng Review theo tên, vùng miền, engine...")
        self.edt_search.textChanged.connect(self._filter)
        top.addWidget(self.cmb_group)
        top.addWidget(self.edt_search, 1)
        root.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.currentItemChanged.connect(self._on_voice_selected)
        root.addWidget(self.list_w, 1)

        form = QFormLayout()
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItems(REVIEW_LANGUAGES)
        idx_l = self.cmb_lang.findText(self._cfg.language)
        if idx_l >= 0:
            self.cmb_lang.setCurrentIndex(idx_l)

        self.sp_speed = QDoubleSpinBox()
        self.sp_speed.setRange(0.5, 2.0)
        self.sp_speed.setSingleStep(0.05)
        self.sp_speed.setValue(self._cfg.speed)
        self.sp_speed.setSuffix("x")

        self.sp_vol = QSpinBox()
        self.sp_vol.setRange(0, 200)
        self.sp_vol.setValue(self._cfg.volume_pct)
        self.sp_vol.setSuffix("%")

        self.sp_pitch = QDoubleSpinBox()
        self.sp_pitch.setRange(-12.0, 12.0)
        self.sp_pitch.setSingleStep(0.5)
        self.sp_pitch.setValue(self._cfg.pitch_semitones)
        self.sp_pitch.setSuffix(" st")

        self.sp_pause = QSpinBox()
        self.sp_pause.setRange(0, 1500)
        self.sp_pause.setValue(self._cfg.pause_ms)
        self.sp_pause.setSuffix(" ms")

        self.chk_norm = QCheckBox("Chuẩn hóa âm lượng tự động (chống vỡ tiếng)")
        self.chk_norm.setChecked(self._cfg.normalize_audio)

        form.addRow("Ngôn ngữ lời Review:", self.cmb_lang)
        form.addRow("Tốc độ đọc (0.5x–2.0x):", self.sp_speed)
        form.addRow("Âm lượng (0–200%):", self.sp_vol)
        form.addRow("Cao độ (-12..+12 st):", self.sp_pitch)
        form.addRow("Khoảng nghỉ giữa câu:", self.sp_pause)
        form.addRow("", self.chk_norm)
        root.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_cancel = QPushButton("Hủy")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Chọn giọng Review này")
        btn_ok.setProperty("primary", True)
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        root.addLayout(btns)
        self._filter()

    def _filter(self) -> None:
        self.list_w.clear()
        g = self.cmb_group.currentIndex()
        q = self.edt_search.text().strip().lower()
        for v in self._all_voices:
            if g == 1 and not v.is_offline:
                continue
            if g == 2 and v.is_offline:
                continue
            if g == 3 and not v.is_custom:
                continue
            if g == 4 and not v.is_favorite:
                continue
            if q and q not in f"{v.name} {v.region} {v.engine_label} {v.voice_id}".lower():
                continue
            tag = "Offline" if v.is_offline else "Online"
            it = QListWidgetItem(f"{v.name} · {v.gender} · {v.region} [{tag} · {v.engine_label}]")
            it.setData(Qt.ItemDataRole.UserRole, v)
            self.list_w.addItem(it)
            if v.voice_id == self._cfg.voice_id and v.provider_id == self._cfg.provider_id:
                self.list_w.setCurrentItem(it)

    def _on_voice_selected(self, cur: QListWidgetItem | None) -> None:
        if cur is None:
            return
        vp: DubVoiceProfile = cur.data(Qt.ItemDataRole.UserRole)
        self._cfg.provider_id = vp.provider_id
        self._cfg.voice_id = vp.voice_id
        self._cfg.voice_name = f"{vp.name} ({vp.engine_label})"

    def result_voice(self) -> ReviewVoiceConfig:
        self._cfg.language = self.cmb_lang.currentText()
        self._cfg.speed = float(self.sp_speed.value())
        self._cfg.volume_pct = int(self.sp_vol.value())
        self._cfg.pitch_semitones = float(self.sp_pitch.value())
        self._cfg.pause_ms = int(self.sp_pause.value())
        self._cfg.normalize_audio = self.chk_norm.isChecked()
        return self._cfg


class PromptLibraryDialog(QDialog):
    """Trình quản lý Mẫu Prompt cá nhân ('Mẫu của bạn') với 10 biến động & Nhập/Xuất JSON."""

    def __init__(self, mgr: PromptTemplateManager, active_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quản lý Mẫu Prompt Cá nhân (Mẫu của bạn)")
        self.resize(860, 560)
        self.mgr = mgr
        self.selected_id = active_id

        root = QVBoxLayout(self)
        top_bar = QHBoxLayout()
        for label, fn in (
            ("+ Tạo mới", self._new_tpl),
            ("Nhân bản", self._dup_tpl),
            ("★ Yêu thích", self._fav_tpl),
            ("Xóa", self._del_tpl),
            ("Nhập JSON", self._import_json),
            ("Xuất JSON", self._export_json),
            ("Khôi phục mặc định", self._reset_defaults),
        ):
            b = QPushButton(label)
            b.clicked.connect(fn)
            top_bar.addWidget(b)
        top_bar.addStretch()
        root.addLayout(top_bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.list_w = QListWidget()
        self.list_w.currentItemChanged.connect(self._on_select)
        split.addWidget(self.list_w)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("Tên mẫu Prompt...")
        rl.addWidget(QLabel("<b>Tên mẫu:</b>"))
        rl.addWidget(self.edt_name)

        vars_lbl = QLabel("<b>Biến động hỗ trợ:</b> " + " · ".join(PROMPT_VARIABLES))
        vars_lbl.setWordWrap(True)
        vars_lbl.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        rl.addWidget(vars_lbl)

        self.txt_content = QTextEdit()
        rl.addWidget(self.txt_content, 1)

        btn_row = QHBoxLayout()
        btn_prev = QPushButton("Xem trước kịch bản mẫu")
        btn_prev.clicked.connect(self._preview)
        btn_save = QPushButton("Lưu mẫu đang sửa")
        btn_save.clicked.connect(self._save_current)
        btn_use = QPushButton("Dùng mẫu này")
        btn_use.setProperty("primary", True)
        btn_use.clicked.connect(self._use_and_close)
        btn_row.addWidget(btn_prev)
        btn_row.addWidget(btn_save)
        btn_row.addStretch()
        btn_row.addWidget(btn_use)
        rl.addLayout(btn_row)
        split.addWidget(right)
        split.setSizes([260, 560])
        root.addWidget(split, 1)

        self._reload()

    def _reload(self) -> None:
        self.list_w.clear()
        for t in self.mgr.list_templates():
            star = "★ " if t.is_favorite else ""
            it = QListWidgetItem(f"{star}{t.name}")
            it.setData(Qt.ItemDataRole.UserRole, t.id)
            self.list_w.addItem(it)
            if t.id == self.selected_id:
                self.list_w.setCurrentItem(it)

    def _on_select(self, cur: QListWidgetItem | None) -> None:
        if cur is None:
            return
        tid = str(cur.data(Qt.ItemDataRole.UserRole) or "")
        tpl = self.mgr.get_template(tid)
        if tpl:
            self.selected_id = tpl.id
            self.edt_name.setText(tpl.name)
            self.txt_content.setPlainText(tpl.content)

    def _new_tpl(self) -> None:
        import time

        tpl = self.mgr.save_template(
            PromptTemplate(
                id=f"custom_{int(time.time() * 1000)}",
                name="Mẫu Prompt mới",
                content="Viết Review cho {ten_phim} ({the_loai}) phong cách {van_phong} trong {thoi_luong}.\nNội dung: {noi_dung}",
            )
        )
        self.selected_id = tpl.id
        self._reload()

    def _dup_tpl(self) -> None:
        dup = self.mgr.duplicate_template(self.selected_id)
        if dup:
            self.selected_id = dup.id
            self._reload()

    def _fav_tpl(self) -> None:
        self.mgr.toggle_favorite(self.selected_id)
        self._reload()

    def _del_tpl(self) -> None:
        if self.mgr.delete_template(self.selected_id):
            self._reload()

    def _save_current(self) -> None:
        if not self.selected_id:
            return
        old = self.mgr.get_template(self.selected_id)
        self.mgr.save_template(
            PromptTemplate(
                id=self.selected_id,
                name=self.edt_name.text().strip() or self.selected_id,
                content=self.txt_content.toPlainText(),
                is_favorite=old.is_favorite if old else False,
            )
        )
        self._reload()

    def _preview(self) -> None:
        sample = PromptTemplate("prev", "Preview", self.txt_content.toPlainText()).render(
            {
                "ten_phim": "Đại Gia Ẩn Danh S01E01",
                "ten_kenh": "Demo98 Review",
                "so_tap": "Tập 1",
                "the_loai": "Phim ngắn Trung Quốc",
                "nhan_vat": "Lâm Phong, Tô Mộc Tuyết",
                "noi_dung": "(Nội dung phụ đề tóm tắt...)",
                "ngon_ngu": "Tiếng Việt",
                "van_phong": "Reviewer xen hài hước",
                "thoi_luong": "3 phút",
                "toc_do_doc": "1.15x",
            }
        )
        QMessageBox.information(self, "Xem trước Prompt đã điền biến", sample)

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Mẫu Prompt JSON", "", "JSON (*.json)")
        if path:
            cnt = self.mgr.import_json(Path(path))
            self._reload()
            QMessageBox.information(self, "Nhập thành công", f"Đã nhập {cnt} mẫu Prompt.")

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Mẫu Prompt JSON", "hvsub_prompts.json", "JSON (*.json)")
        if path:
            self.mgr.export_json(Path(path))
            QMessageBox.information(self, "Xuất thành công", f"Đã xuất danh sách Prompt tới:\n{path}")

    def _reset_defaults(self) -> None:
        self.mgr.reset_defaults()
        self.selected_id = "demo98_default"
        self._reload()

    def _use_and_close(self) -> None:
        self._save_current()
        self.accept()


class ReviewConfigProDialog(QDialog):
    """Cửa sổ CẤU HÌNH REVIEW PHIM theo sát bố cục thiết kế tham chiếu:
    - Nền Gradient Đen Cam / Đen Đỏ vẽ native + cache QPixmap (không nhấp nháy).
    - Icon 3D PNG trong suốt độ phân giải cao.
    - Bố cục 2 cột 50/50 cân đối + Thanh Xuất Video 3 cột + Footer hành động cố định.
    """

    def __init__(
        self,
        registry: ProviderRegistry,
        config: ReviewProConfig,
        session_manager: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        from core.branding import get_branding
        self.setWindowTitle(f"Cấu hình Review Phim — {get_branding().app_name}")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )
        self.registry = registry
        self.session_manager = session_manager
        self._original_snapshot = copy.deepcopy(config)
        self._cfg = copy.deepcopy(config)
        self.prompt_mgr = PromptTemplateManager()
        self._apply_scope: str = "current"
        self._bg_cache: QPixmap | None = None
        self._bg_cache_key: tuple[Any, ...] = ()

        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.resize(int(geo.width() * 0.92), int(geo.height() * 0.92))
        else:
            self.resize(1360, 820)

        self._build_mode_cards: dict[str, _SelectableCard] = {}
        self._style_cards: dict[str, _SelectableCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(10)

        # ===== HEADER GIỐNG ẢNH THAM CHIẾU =====
        root.addLayout(self._build_header())

        # ===== THÂN 2 CỘT 50 / 50 =====
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(8)
        split.setStyleSheet("QSplitter { background: transparent; } QSplitter::handle { background: transparent; }")
        split.addWidget(self._build_left_column())
        split.addWidget(self._build_right_column())
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)

        # ===== THANH XUẤT VIDEO 3 CỘT + FOOTER HÀNH ĐỘNG =====
        root.addWidget(self._build_export_strip())
        root.addLayout(self._build_footer_bar())

        self._populate_from_config(self._cfg)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        """Vẽ nền Gradient Đen Cam / Đen Đỏ đa lớp có cache QPixmap — 0% CPU khi đứng yên."""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        tok: ThemeTokens = get_theme_manager().tokens()
        key = (w, h, tok.id)
        if self._bg_cache is None or self._bg_cache_key != key:
            pm = QPixmap(w, h)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            s_hex, m_hex, e_hex = tok.resolved_bg_stops()
            lin = QLinearGradient(0, 0, w, h)
            lin.setColorAt(0.0, QColor(s_hex))
            lin.setColorAt(0.45, QColor(m_hex))
            lin.setColorAt(1.0, QColor(e_hex))
            p.fillRect(0, 0, w, h, lin)

            ar, ag, ab = _hex_to_rgb(tok.accent)
            # Ánh sáng nhẹ góc trên trái
            g1 = QRadialGradient(w * 0.08, h * 0.06, max(w, h) * 0.55)
            g1.setColorAt(0.0, QColor(ar, ag, ab, 36))
            g1.setColorAt(0.45, QColor(ar, ag, ab, 14))
            g1.setColorAt(1.0, QColor(ar, ag, ab, 0))
            p.fillRect(0, 0, w, h, g1)

            # Ánh sáng phụ góc dưới phải
            g2 = QRadialGradient(w * 0.92, h * 0.94, max(w, h) * 0.45)
            g2.setColorAt(0.0, QColor(ar, ag, ab, 24))
            g2.setColorAt(1.0, QColor(ar, ag, ab, 0))
            p.fillRect(0, 0, w, h, g2)
            p.end()
            self._bg_cache = pm
            self._bg_cache_key = key

        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._bg_cache)
        painter.end()

    def _section_header(self, icon_key: str, text: str) -> QHBoxLayout:
        tok = get_theme_manager().tokens()
        row = QHBoxLayout()
        row.setContentsMargins(2, 4, 2, 2)
        row.setSpacing(8)
        ic = QLabel()
        ic.setFixedSize(22, 22)
        ic.setPixmap(get_3d_png_pixmap(icon_key, tok.accent, size=22, active=True))
        ic.setStyleSheet("background: transparent;")
        lbl = QLabel(f"<b>{text}</b>")
        lbl.setStyleSheet("background: transparent; color: #D4D4DC; font-size: 11.5px; letter-spacing: 0.8px;")
        row.addWidget(ic)
        row.addWidget(lbl)
        row.addStretch()
        return row

    def _build_header(self) -> QHBoxLayout:
        tok = get_theme_manager().tokens()
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 4)

        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel("Cấu hình Review Phim")
        title.setStyleSheet("background: transparent; color: #FFFFFF; font-size: 20px; font-weight: 800;")
        sub = QLabel("Giọng đọc được lưu riêng cho Review. Hình ảnh, âm lượng và khung xuất chỉnh trực tiếp ở màn hình Review.")
        sub.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 12px;")
        left.addWidget(title)
        left.addWidget(sub)
        row.addLayout(left, 1)

        pill = QLabel("✦  AI & lời kể")
        pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pill.setStyleSheet(
            f"background-color: rgba({tok.accent_rgb}, 0.16); color: {tok.accent_hover}; "
            f"border: 1px solid rgba({tok.accent_rgb}, 0.45); border-radius: 12px; "
            f"padding: 5px 12px; font-size: 11.5px; font-weight: 700;"
        )
        row.addWidget(pill, alignment=Qt.AlignmentFlag.AlignTop)
        return row

    # ------------------------------------------------------------------
    # CỘT TRÁI: Cách dựng 2x2 · AI phân tích & Tài khoản/Model · Song song
    # ------------------------------------------------------------------
    def _build_left_column(self) -> QScrollArea:
        tok = get_theme_manager().tokens()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 8, 6)
        lay.setSpacing(10)

        # 1. CÁCH DỰNG & ĐỒNG BỘ (Lưới 2x2)
        lay.addLayout(self._section_header("build_section", "CÁCH DỰNG & ĐỒNG BỘ"))
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, (mid, title, desc) in enumerate(BUILD_MODES):
            p_txt, p_col = _BUILD_MODE_PILLS.get(mid, ("", ""))
            clean_title = title.replace(" (Khuyên dùng)", "")
            card = _SelectableCard(mid, clean_title, desc, self._select_build_mode, pill_text=p_txt, pill_color=p_col)
            self._build_mode_cards[mid] = card
            grid.addWidget(card, i // 2, i % 2)
        lay.addLayout(grid)

        # 2. AI PHÂN TÍCH
        lay.addLayout(self._section_header("ai_section", "AI PHÂN TÍCH"))
        lbl_src = QLabel("Nguồn phân tích")
        lbl_src.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        lay.addWidget(lbl_src)

        self.cmb_provider = QComboBox()
        self.cmb_provider.setMinimumHeight(34)
        for spec in self.registry.list_specs(kind="translate"):
            if spec.implemented:
                self.cmb_provider.addItem(spec.name, spec.id)
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)
        lay.addWidget(self.cmb_provider)

        # Card Quản lý Tài khoản & Model giống ảnh mẫu
        acc_card = QFrame()
        acc_card.setObjectName("ProSubCard")
        acc_card.setStyleSheet(
            f"QFrame#ProSubCard {{"
            f"  background-color: rgba(18, 18, 22, 0.86);"
            f"  border: 1px solid rgba(255, 255, 255, 0.08);"
            f"  border-radius: 12px;"
            f"}}"
        )
        ac = QVBoxLayout(acc_card)
        ac.setContentsMargins(12, 10, 12, 10)
        ac.setSpacing(8)

        # Hàng đầu: Tài khoản · N + 4 nút tròn (Cảnh báo, Kết nối, Làm mới, Lịch sử)
        acc_hdr = QHBoxLayout()
        self.lbl_acc_count = QLabel("Tài khoản · 0")
        self.lbl_acc_count.setStyleSheet("background: transparent; color: #D4D4DC; font-size: 12px; font-weight: 600;")
        acc_hdr.addWidget(self.lbl_acc_count)
        acc_hdr.addStretch()

        self.lbl_acc_warn = QLabel("⚠")
        self.lbl_acc_warn.setStyleSheet("background: transparent; color: #F59E0B; font-size: 15px;")
        acc_hdr.addWidget(self.lbl_acc_warn)

        def _round_btn(icon_name: str, tip: str, accent_bg: bool = False) -> QPushButton:
            b = QPushButton("")
            b.setFixedSize(30, 30)
            b.setToolTip(tip)
            ic_color = "#FFFFFF" if accent_bg else "#A1A1AA"
            b.setIcon(get_icon_manager().icon(icon_name, color=ic_color, size=15))
            if accent_bg:
                b.setStyleSheet(
                    f"QPushButton {{ background-color: rgba({tok.accent_rgb}, 0.22); "
                    f"border: 1px solid {tok.accent}; border-radius: 15px; }}"
                    f"QPushButton:hover {{ background-color: {tok.accent}; }}"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background-color: rgba(34, 34, 40, 0.9); "
                    "border: 1px solid rgba(255,255,255,0.12); border-radius: 15px; }"
                    f"QPushButton:hover {{ border-color: {tok.accent}; }}"
                )
            return b

        self.btn_connect = _round_btn("link", "Kiểm tra kết nối / Đăng nhập", accent_bg=True)
        self.btn_connect.clicked.connect(self._check_provider_conn)
        self.btn_refresh_acc = _round_btn("refresh_cw", "Làm mới trạng thái tài khoản")
        self.btn_refresh_acc.clicked.connect(self._update_account_card)
        self.btn_history_acc = _round_btn("history", "Xem khả năng model & ghi chú kết nối")
        self.btn_history_acc.clicked.connect(self._show_provider_caps_info)
        for b in (self.btn_connect, self.btn_refresh_acc, self.btn_history_acc):
            acc_hdr.addWidget(b)
        ac.addLayout(acc_hdr)

        # Hàng dropdown tài khoản + nút + và xóa
        acc_row = QHBoxLayout()
        acc_row.setSpacing(6)
        self.cmb_account = QComboBox()
        self.cmb_account.setMinimumHeight(32)
        btn_add_acc = _round_btn("plus", "Thêm / Nhập API Key mới")
        btn_add_acc.clicked.connect(self._enter_api_key_quick)
        btn_del_acc = _round_btn("trash_2", "Ngắt kết nối nhà cung cấp này")
        btn_del_acc.clicked.connect(self._disconnect_quick)
        acc_row.addWidget(self.cmb_account, 1)
        acc_row.addWidget(btn_add_acc)
        acc_row.addWidget(btn_del_acc)
        ac.addLayout(acc_row)

        # Hàng Model + nút tải danh sách Model
        lbl_m = QLabel("Model")
        lbl_m.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        ac.addWidget(lbl_m)
        m_row = QHBoxLayout()
        m_row.setSpacing(6)
        self.cmb_model = QComboBox()
        self.cmb_model.setMinimumHeight(32)
        btn_reload_m = _round_btn("download", "Tải danh sách Model thực tế từ nhà cung cấp", accent_bg=True)
        btn_reload_m.clicked.connect(lambda: self._reload_models())
        m_row.addWidget(self.cmb_model, 1)
        m_row.addWidget(btn_reload_m)
        ac.addLayout(m_row)

        # Hàng 2 thanh hạn mức 5 giờ / Tuần (chỉ hiển thị dữ liệu thật, '--' khi chưa có)
        q_row = QHBoxLayout()
        q_row.setSpacing(12)
        for lbl_txt, attr_name in (("5 giờ", "bar_quota_5h"), ("Tuần", "bar_quota_week")):
            col = QVBoxLayout()
            col.setSpacing(3)
            top_q = QHBoxLayout()
            ql = QLabel(lbl_txt)
            ql.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
            qv = QLabel("--")
            qv.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
            top_q.addWidget(ql)
            top_q.addStretch()
            top_q.addWidget(qv)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(5)
            col.addLayout(top_q)
            col.addWidget(bar)
            setattr(self, attr_name, bar)
            q_row.addLayout(col, 1)
        ac.addLayout(q_row)

        self.lbl_account_info = QLabel("Chưa kiểm tra kết nối. Bấm Kết nối để xác minh.")
        self.lbl_account_info.setWordWrap(True)
        self.lbl_account_info.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
        ac.addWidget(self.lbl_account_info)
        lay.addWidget(acc_card)

        # 3. CARD PHÂN TÍCH SONG SONG (Lưới 2x2 giống ảnh mẫu)
        par_card = QFrame()
        par_card.setObjectName("ProSubCard")
        par_card.setStyleSheet(acc_card.styleSheet())
        pl = QVBoxLayout(par_card)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(8)

        self.chk_parallel = QCheckBox("Phân tích song song")
        self.chk_parallel.setStyleSheet("background: transparent; font-weight: 600; font-size: 12.5px;")
        self.chk_parallel.toggled.connect(self._update_parallel_caption)
        pl.addWidget(self.chk_parallel)

        pgrid = QGridLayout()
        pgrid.setSpacing(8)
        self.cmb_chunk = QComboBox()
        for mins, lbl in ((2, "2 phút/phần"), (5, "5 phút/phần"), (10, "10 phút/phần"), (15, "15 phút/phần"), (20, "20 phút/phần"), (30, "30 phút/phần")):
            self.cmb_chunk.addItem(lbl, mins)

        self.cmb_wait = QComboBox()
        for mins in (5, 10, 15, 30, 60):
            self.cmb_wait.addItem(f"{mins} phút", mins)

        self.sp_workers = QSpinBox()
        self.sp_workers.setRange(1, 8)
        self.sp_workers.valueChanged.connect(self._update_parallel_caption)

        self.sp_per_acc = QSpinBox()
        self.sp_per_acc.setRange(1, 3)

        for r, c, title_txt, widget in (
            (0, 0, "Chia phim", self.cmb_chunk),
            (0, 1, "Chờ mỗi lượt tối đa", self.cmb_wait),
            (1, 0, "Số tác vụ đồng thời", self.sp_workers),
            (1, 1, "Yêu cầu / tài khoản", self.sp_per_acc),
        ):
            box = QVBoxLayout()
            box.setSpacing(3)
            lb = QLabel(title_txt)
            lb.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
            widget.setMinimumHeight(30)
            box.addWidget(lb)
            box.addWidget(widget)
            pgrid.addLayout(box, r, c)
        pl.addLayout(pgrid)

        self.lbl_parallel_mode = QLabel("Xử lý lần lượt")
        self.lbl_parallel_mode.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
        pl.addWidget(self.lbl_parallel_mode)
        lay.addWidget(par_card)
        lay.addStretch()

        scroll.setWidget(body)
        return scroll

    # ------------------------------------------------------------------
    # CỘT PHẢI: Giọng Review · Nội dung & 21 Văn phong · Nâng cao thu gọn
    # ------------------------------------------------------------------
    def _build_right_column(self) -> QScrollArea:
        tok = get_theme_manager().tokens()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 0, 2, 6)
        lay.setSpacing(10)

        # 1. GIỌNG REVIEW
        lay.addLayout(self._section_header("voice_section", "GIỌNG REVIEW"))
        lbl_rl = QLabel("Ngôn ngữ lời review")
        lbl_rl.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        lay.addWidget(lbl_rl)

        self.cmb_review_lang = QComboBox()
        self.cmb_review_lang.setMinimumHeight(34)
        self.cmb_review_lang.addItems(REVIEW_LANGUAGES)
        self.cmb_review_lang.currentTextChanged.connect(self._on_review_lang_changed)
        lay.addWidget(self.cmb_review_lang)

        hint_v = QLabel("Kịch bản và lời đọc dùng ngôn ngữ này. Chọn giọng mới sẽ tự cập nhật theo ngôn ngữ của giọng.")
        hint_v.setWordWrap(True)
        hint_v.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
        lay.addWidget(hint_v)

        self.lbl_voice_summary = QLabel("")
        self.lbl_voice_summary.setWordWrap(True)
        self.lbl_voice_summary.setStyleSheet("background: transparent; color: #E4E4EC; font-size: 12px; font-weight: 600;")
        lay.addWidget(self.lbl_voice_summary)

        self.btn_cfg_voice = QPushButton("  Cấu hình giọng Review")
        self.btn_cfg_voice.setIcon(get_3d_png_icon("voice_section", tok.accent, size=20, active=True))
        self.btn_cfg_voice.setMinimumHeight(38)
        self.btn_cfg_voice.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: rgba({tok.accent_rgb}, 0.12);"
            f"  color: {tok.accent_hover};"
            f"  border: 1.4px solid rgba({tok.accent_rgb}, 0.65);"
            f"  border-radius: 10px; font-size: 12.5px; font-weight: 700;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: rgba({tok.accent_rgb}, 0.24); color: #FFFFFF; border-color: {tok.accent};"
            f"}}"
        )
        self.btn_cfg_voice.clicked.connect(self._open_voice_picker)
        lay.addWidget(self.btn_cfg_voice)

        # 2. NỘI DUNG & VĂN PHONG
        lay.addLayout(self._section_header("style_section", "NỘI DUNG & VĂN PHONG"))

        meta_row = QHBoxLayout()
        meta_row.setSpacing(10)
        g_col = QVBoxLayout()
        g_col.setSpacing(3)
        gl = QLabel("Thể loại nội dung")
        gl.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        self.cmb_genre = QComboBox()
        self.cmb_genre.setMinimumHeight(32)
        self.cmb_genre.addItems(CONTENT_GENRES)
        g_col.addWidget(gl)
        g_col.addWidget(self.cmb_genre)

        s_col = QVBoxLayout()
        s_col.setSpacing(3)
        sl = QLabel("Ngôn ngữ thoại phim")
        sl.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        self.cmb_speech_lang = QComboBox()
        self.cmb_speech_lang.setMinimumHeight(32)
        self.cmb_speech_lang.addItems(SPEECH_LANGUAGES)
        s_col.addWidget(sl)
        s_col.addWidget(self.cmb_speech_lang)

        meta_row.addLayout(g_col, 1)
        meta_row.addLayout(s_col, 1)
        lay.addLayout(meta_row)

        # Hàng tiêu đề Văn phong + nút Mẫu của bạn
        sh = QHBoxLayout()
        lbl_vp = QLabel("Văn phong lời review")
        lbl_vp.setStyleSheet("background: transparent; color: #B4B4C0; font-size: 11.5px;")
        self.btn_my_prompts = QPushButton("✏  Mẫu của bạn")
        self.btn_my_prompts.setStyleSheet(
            f"QPushButton {{ background-color: rgba({tok.accent_rgb}, 0.14); color: #FFFFFF; "
            f"border: 1px solid rgba({tok.accent_rgb}, 0.45); border-radius: 12px; padding: 4px 12px; font-size: 11.5px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: rgba({tok.accent_rgb}, 0.28); }}"
        )
        self.btn_my_prompts.clicked.connect(self._open_prompt_manager)
        sh.addWidget(lbl_vp)
        sh.addStretch()
        sh.addWidget(self.btn_my_prompts)
        lay.addLayout(sh)

        # Lưới 2 cột 21 Card Văn phong (gồm Demo98 Review ★)
        sgrid = QGridLayout()
        sgrid.setSpacing(8)
        for idx, spec in enumerate(REVIEW_STYLE_LIBRARY):
            pill = "Mẫu riêng" if spec.id == "demo98_review" else ""
            card = _SelectableCard(spec.id, spec.name, spec.short_desc, self._select_style, pill_text=pill, pill_color=tok.accent)
            self._style_cards[spec.id] = card
            sgrid.addWidget(card, idx // 2, idx % 2)
        lay.addLayout(sgrid)

        # 3. TÙY CHỈNH KỊCH BẢN NÂNG CAO & THÔNG TIN PHIM (THU GỌN)
        adv_card = QFrame()
        adv_card.setObjectName("ProSubCard")
        adv_card.setStyleSheet(
            "QFrame#ProSubCard { background-color: rgba(18, 18, 22, 0.84); "
            "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 12px; }"
        )
        adv_outer = QVBoxLayout(adv_card)
        adv_outer.setContentsMargins(10, 8, 10, 8)

        self.btn_toggle_adv = QPushButton("▸  Tùy chỉnh kịch bản nâng cao, Thông tin phim & Chọn cảnh thông minh")
        self.btn_toggle_adv.setCheckable(True)
        self.btn_toggle_adv.setChecked(False)
        self.btn_toggle_adv.setStyleSheet("text-align: left; font-weight: 600; border: none; background: transparent;")
        self.btn_toggle_adv.toggled.connect(self._toggle_advanced)
        adv_outer.addWidget(self.btn_toggle_adv)

        self.adv_body = QWidget()
        self.adv_body.setVisible(False)
        self.adv_body.setStyleSheet("background: transparent;")
        af = QFormLayout(self.adv_body)

        self.edt_movie_title = QLineEdit()
        self.edt_movie_title.setPlaceholderText("VD: S01E010 — Tổng tài ẩn danh...")
        self.edt_channel = QLineEdit()
        self.edt_channel.setPlaceholderText("Demo98 Review")
        self.edt_notes = QLineEdit()
        self.edt_notes.setPlaceholderText("Nhân vật chính, cú twist cần nhấn mạnh...")

        self.cmb_duration = QComboBox()
        for code, lbl in REVIEW_DURATIONS:
            self.cmb_duration.addItem(lbl, code)
        self.cmb_duration.currentIndexChanged.connect(self._update_word_estimate)

        self.lbl_word_est = QLabel("")
        self.lbl_word_est.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")

        self.cmb_method = QComboBox()
        self.cmb_method.addItem("Phân tích phụ đề / Transcript (Tiết kiệm Token)", "subtitle")
        self.cmb_method.addItem("Phân tích Keyframe hình ảnh + phụ đề", "image")
        self.cmb_method.addItem("Phân tích video trực tiếp (Chỉ model hỗ trợ)", "video")

        self.sp_stretch_min = QDoubleSpinBox()
        self.sp_stretch_min.setRange(0.5, 1.0)
        self.sp_stretch_min.setSingleStep(0.05)
        self.sp_stretch_min.setSuffix("x")
        self.sp_stretch_max = QDoubleSpinBox()
        self.sp_stretch_max.setRange(1.0, 2.5)
        self.sp_stretch_max.setSingleStep(0.05)
        self.sp_stretch_max.setSuffix("x")
        self.sp_scene_min = QDoubleSpinBox()
        self.sp_scene_min.setRange(0.5, 10.0)
        self.sp_scene_min.setSuffix("s")
        self.sp_scene_max = QDoubleSpinBox()
        self.sp_scene_max.setRange(2.0, 30.0)
        self.sp_scene_max.setSuffix("s")

        self.sp_hook_sec = QSpinBox()
        self.sp_hook_sec.setRange(2, 15)
        self.sp_hook_sec.setSuffix(" giây")

        self.sl_humor = QSlider(Qt.Orientation.Horizontal)
        self.sl_humor.setRange(0, 100)
        self.sl_drama = QSlider(Qt.Orientation.Horizontal)
        self.sl_drama.setRange(0, 100)
        self.sl_detail = QSlider(Qt.Orientation.Horizontal)
        self.sl_detail.setRange(0, 100)

        self.chk_greeting = QCheckBox("Bật lời chào mở đầu")
        self.chk_cta = QCheckBox("Bật lời kêu gọi đăng ký kênh (CTA)")
        self.chk_question = QCheckBox("Bật câu hỏi tương tác cuối video")
        self.chk_spoiler = QCheckBox("Cho phép tiết lộ kết phim (Spoiler)")
        self.chk_keep_quotes = QCheckBox("Giữ lời thoại gốc đắt giá")
        self.chk_keep_climax = QCheckBox("Giữ nguyên cảnh cao trào")

        af.addRow("Tên phim / tập:", self.edt_movie_title)
        af.addRow("Tên kênh Review:", self.edt_channel)
        af.addRow("Ghi chú đạo diễn:", self.edt_notes)
        af.addRow("Phương thức AI:", self.cmb_method)
        af.addRow("Thời lượng mục tiêu:", self.cmb_duration)
        af.addRow("Ước tính kịch bản:", self.lbl_word_est)
        af.addRow("Độ dài Hook:", self.sp_hook_sec)
        af.addRow("Co giãn min / max:", self._pair_row(self.sp_stretch_min, self.sp_stretch_max))
        af.addRow("Cảnh min / max:", self._pair_row(self.sp_scene_min, self.sp_scene_max))
        af.addRow("Độ hài hước:", self.sl_humor)
        af.addRow("Độ kịch tính:", self.sl_drama)
        af.addRow("Độ chi tiết:", self.sl_detail)
        for chk in (self.chk_greeting, self.chk_cta, self.chk_question, self.chk_spoiler, self.chk_keep_quotes, self.chk_keep_climax):
            af.addRow("", chk)
        adv_outer.addWidget(self.adv_body)
        lay.addWidget(adv_card)
        lay.addStretch()

        scroll.setWidget(body)
        return scroll

    @staticmethod
    def _pair_row(w1: QWidget, w2: QWidget) -> QWidget:
        box = QWidget()
        box.setStyleSheet("background: transparent;")
        r = QHBoxLayout(box)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(w1)
        r.addWidget(w2)
        return box

    # ------------------------------------------------------------------
    # THANH XUẤT VIDEO 3 CỘT + FOOTER HÀNH ĐỘNG (GIỐNG ẢNH THAM CHIẾU)
    # ------------------------------------------------------------------
    def _build_export_strip(self) -> QFrame:
        strip = QFrame()
        strip.setObjectName("ProSubCard")
        strip.setStyleSheet(
            "QFrame#ProSubCard { background-color: rgba(18, 18, 22, 0.90); "
            "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 12px; }"
        )
        row = QHBoxLayout(strip)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(14)

        self.cmb_fps = QComboBox()
        self.cmb_fps.setMinimumHeight(32)
        for fps_v, lbl in EXPORT_FPS_OPTIONS:
            self.cmb_fps.addItem(lbl, fps_v)

        self.cmb_smooth = QComboBox()
        self.cmb_smooth.setMinimumHeight(32)
        for code, lbl in MOTION_SMOOTH_MODES:
            self.cmb_smooth.addItem(lbl, code)

        self.cmb_aspect = QComboBox()
        self.cmb_aspect.setMinimumHeight(32)
        for code, lbl in ASPECT_RATIOS:
            self.cmb_aspect.addItem(lbl, code)

        for title_txt, widget in (
            ("FPS xuất video", self.cmb_fps),
            ("Làm mượt chuyển động", self.cmb_smooth),
            ("Tỷ lệ khung hình", self.cmb_aspect),
        ):
            col = QVBoxLayout()
            col.setSpacing(4)
            lb = QLabel(title_txt)
            lb.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11px;")
            col.addWidget(lb)
            col.addWidget(widget)
            row.addLayout(col, 1)
        return strip

    def _build_footer_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(2, 2, 2, 0)
        row.setSpacing(8)

        note = QLabel("Lưu để áp dụng cho các video trong hàng đợi.")
        note.setStyleSheet("background: transparent; color: #9A9AA6; font-size: 11.5px;")
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("Video đang chọn", "current")
        self.cmb_scope.addItem("Toàn bộ hàng đợi", "all_queue")
        self.cmb_scope.addItem("Đặt làm mặc định", "default")

        row.addWidget(note)
        row.addWidget(self.cmb_scope)
        row.addStretch()

        btn_reset = QPushButton("Đặt lại")
        btn_reset.clicked.connect(self._reset_defaults)
        btn_save_tpl = QPushButton("Lưu mẫu")
        btn_save_tpl.clicked.connect(self._save_as_preset)
        btn_cancel = QPushButton("✕  Hủy")
        btn_cancel.clicked.connect(self._cancel_restore)
        btn_save = QPushButton("✓  Lưu cấu hình")
        btn_save.setProperty("primary", True)
        btn_save.setMinimumHeight(34)
        btn_save.setMinimumWidth(140)
        btn_save.clicked.connect(self.accept)

        for b in (btn_reset, btn_save_tpl, btn_cancel, btn_save):
            row.addWidget(b)
        return row

    # ------------------------------------------------------------------
    # Đồng bộ trạng thái UI <-> ReviewProConfig (dữ liệu thực tế 100%)
    # ------------------------------------------------------------------
    def _populate_from_config(self, cfg: ReviewProConfig) -> None:
        self._select_build_mode(cfg.build_mode)
        self._select_style(cfg.style_id)

        self.sp_stretch_min.setValue(cfg.min_stretch_speed)
        self.sp_stretch_max.setValue(cfg.max_stretch_speed)
        self.sp_scene_min.setValue(cfg.min_scene_sec)
        self.sp_scene_max.setValue(cfg.max_scene_sec)

        idx_p = self.cmb_provider.findData(cfg.provider_id)
        if idx_p >= 0:
            self.cmb_provider.setCurrentIndex(idx_p)
        self._reload_models(select_model=cfg.model_id)
        idx_m = self.cmb_method.findData(cfg.analysis_method)
        if idx_m >= 0:
            self.cmb_method.setCurrentIndex(idx_m)

        self.chk_parallel.setChecked(cfg.parallel_enabled)
        idx_ch = self.cmb_chunk.findData(cfg.chunk_minutes)
        if idx_ch >= 0:
            self.cmb_chunk.setCurrentIndex(idx_ch)
        idx_w = self.cmb_wait.findData(cfg.max_wait_minutes)
        if idx_w >= 0:
            self.cmb_wait.setCurrentIndex(idx_w)
        self.sp_workers.setValue(cfg.max_concurrent_tasks)
        self.sp_per_acc.setValue(cfg.per_account_concurrency)
        self._update_parallel_caption()

        idx_rl = self.cmb_review_lang.findText(cfg.voice.language)
        if idx_rl >= 0:
            self.cmb_review_lang.setCurrentIndex(idx_rl)
        idx_g = self.cmb_genre.findText(cfg.content_genre)
        if idx_g >= 0:
            self.cmb_genre.setCurrentIndex(idx_g)
        idx_sl = self.cmb_speech_lang.findText(cfg.speech_language)
        if idx_sl >= 0:
            self.cmb_speech_lang.setCurrentIndex(idx_sl)
        self.edt_movie_title.setText(cfg.movie_title)
        self.edt_channel.setText(cfg.channel_name)
        self.edt_notes.setText(cfg.director_notes)

        idx_d = self.cmb_duration.findData(cfg.target_duration)
        if idx_d >= 0:
            self.cmb_duration.setCurrentIndex(idx_d)
        self.sp_hook_sec.setValue(cfg.hook_seconds)
        self.sl_humor.setValue(cfg.humor_level)
        self.sl_drama.setValue(cfg.drama_level)
        self.sl_detail.setValue(cfg.detail_level)
        self.chk_greeting.setChecked(cfg.enable_greeting)
        self.chk_cta.setChecked(cfg.enable_cta)
        self.chk_question.setChecked(cfg.enable_question)
        self.chk_spoiler.setChecked(cfg.enable_spoiler)
        self.chk_keep_quotes.setChecked(cfg.keep_orig_quotes)
        self.chk_keep_climax.setChecked(cfg.keep_climax_scenes)

        idx_fps = self.cmb_fps.findData(cfg.export_fps)
        if idx_fps >= 0:
            self.cmb_fps.setCurrentIndex(idx_fps)
        idx_sm = self.cmb_smooth.findData(cfg.motion_smooth)
        if idx_sm >= 0:
            self.cmb_smooth.setCurrentIndex(idx_sm)
        idx_ar = self.cmb_aspect.findData(cfg.aspect_ratio)
        if idx_ar >= 0:
            self.cmb_aspect.setCurrentIndex(idx_ar)

        self._update_voice_summary()
        self._update_account_card()
        self._update_word_estimate()

    def _select_build_mode(self, mode_id: str) -> None:
        self._cfg.build_mode = mode_id
        for k, card in self._build_mode_cards.items():
            card.set_selected(k == mode_id)

    def _select_style(self, style_id: str) -> None:
        self._cfg.style_id = style_id
        for k, card in self._style_cards.items():
            card.set_selected(k == style_id)

    def _toggle_advanced(self, checked: bool) -> None:
        self.adv_body.setVisible(checked)
        self.btn_toggle_adv.setText(
            ("▾  " if checked else "▸  ") + "Tùy chỉnh kịch bản nâng cao, Thông tin phim & Chọn cảnh thông minh"
        )

    def _update_parallel_caption(self) -> None:
        if self.chk_parallel.isChecked():
            self.lbl_parallel_mode.setText(f"Xử lý song song · tối đa {self.sp_workers.value()} tác vụ cùng lúc")
        else:
            self.lbl_parallel_mode.setText("Xử lý lần lượt")

    def _on_provider_changed(self) -> None:
        self._reload_models()
        self._update_account_card()

    def _reload_models(self, select_model: str = "") -> None:
        self.cmb_model.clear()
        pid = str(self.cmb_provider.currentData() or "")
        caps = PROVIDER_CAPABILITIES.get(pid, ["subtitle", "script"])
        if self.cmb_method.currentData() == "video" and "video" not in caps:
            self.cmb_method.setCurrentIndex(0)
        if not pid:
            return
        try:
            prov = self.registry.get_translate_provider(pid)
            models = prov.list_models()
            for m in models:
                self.cmb_model.addItem(m.name, m.id)
            if not models:
                self.cmb_model.addItem("Chưa có model Review được phép", "")
        except ProviderNotImplementedError as exc:
            self.cmb_model.addItem(str(exc), "")
        except Exception as exc:
            self.cmb_model.addItem(f"Lỗi tải model: {exc}", "")
        if select_model:
            idx = self.cmb_model.findData(select_model)
            if idx >= 0:
                self.cmb_model.setCurrentIndex(idx)

    def _update_account_card(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        self.cmb_account.clear()
        connected_count = 0
        status_msg = "Bấm Kết nối (🔗) để kiểm tra phiên đăng nhập hoặc API Key."

        if self.session_manager is not None:
            for sp in self.registry.list_specs(kind="translate"):
                if sp.implemented:
                    st, _ = self.session_manager.get_status(sp)
                    if st == ConnectionStatus.CONNECTED:
                        connected_count += 1
            spec = next((s for s in self.registry.list_specs(kind="translate") if s.id == pid), None)
            if spec is not None:
                st, msg = self.session_manager.get_status(spec)
                if st == ConnectionStatus.CONNECTED:
                    self.cmb_account.addItem(f"Đã kết nối · {spec.name}", spec.id)
                    self.lbl_acc_warn.setVisible(False)
                else:
                    self.cmb_account.addItem("Chưa có tài khoản đã đăng nhập", "")
                    self.lbl_acc_warn.setVisible(True)
                status_msg = msg or f"Trạng thái: {st.value}"
        else:
            self.cmb_account.addItem("Chưa có tài khoản đã đăng nhập", "")
            self.lbl_acc_warn.setVisible(True)

        self.lbl_acc_count.setText(f"Tài khoản · {connected_count}")
        self.lbl_account_info.setText(status_msg)

    def _check_provider_conn(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        if not pid:
            return
        try:
            prov = self.registry.get_translate_provider(pid)
            res = prov.check_connection()
            if self.session_manager is not None:
                self.session_manager.set_status(pid, res.status, res.message)
            self._update_account_card()
            self._reload_models()
            QMessageBox.information(self, "Kiểm tra kết nối AI", res.message)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi kiểm tra kết nối", str(exc))

    def _enter_api_key_quick(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        if not pid or self.session_manager is None:
            return
        key, ok = QInputDialog.getText(
            self,
            f"Nhập API Key — {pid}",
            "Dán API Key (lưu an toàn bằng Windows Credential Manager, không lưu văn bản thường):",
            QLineEdit.EchoMode.Password,
        )
        if ok and key.strip():
            self.session_manager.save_api_key(pid, key.strip())
            self._check_provider_conn()

    def _disconnect_quick(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        if pid and self.session_manager is not None:
            self.session_manager.disconnect(pid, wipe_profile=False)
            self._update_account_card()

    def _show_provider_caps_info(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        caps = PROVIDER_CAPABILITIES.get(pid, ["subtitle", "script"])
        QMessageBox.information(
            self,
            f"Khả năng & Hạn mức — {pid}",
            f"Nguồn AI: {pid}\nKhả năng hỗ trợ thực tế: {', '.join(caps)}\n\n"
            "Lưu ý: Thanh hạn mức 5 giờ / Tuần chỉ hiển thị khi nhà cung cấp trả về số liệu thật.",
        )

    def _on_review_lang_changed(self, lang: str) -> None:
        self._cfg.voice.language = lang
        self._update_voice_summary()

    def _open_voice_picker(self) -> None:
        dlg = ReviewVoicePickerDialog(self.registry, self._cfg.voice, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._cfg.voice = dlg.result_voice()
            idx_rl = self.cmb_review_lang.findText(self._cfg.voice.language)
            if idx_rl >= 0:
                self.cmb_review_lang.setCurrentIndex(idx_rl)
            self._update_voice_summary()
            self._update_word_estimate()

    def _update_voice_summary(self) -> None:
        v = self._cfg.voice
        speed_delta = int(round((v.speed - 1.0) * 100))
        sign = "+" if speed_delta >= 0 else ""
        self.lbl_voice_summary.setText(
            f"{v.provider_id} · {v.voice_name} · tốc độ {sign}{speed_delta}% · âm lượng {v.volume_pct}%"
        )

    def _update_word_estimate(self) -> None:
        self._cfg.target_duration = str(self.cmb_duration.currentData() or "3m")
        est = self._cfg.estimate_word_count()
        self.lbl_word_est.setText(f"Khoảng ~{est} từ (tính theo tốc độ đọc {self._cfg.voice.speed:.2f}x của giọng Review)")

    def _open_prompt_manager(self) -> None:
        dlg = PromptLibraryDialog(self.prompt_mgr, self._cfg.custom_prompt_id, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._cfg.custom_prompt_id = dlg.selected_id

    def _reset_defaults(self) -> None:
        self._cfg = ReviewProConfig()
        self._populate_from_config(self._cfg)

    def _save_as_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Lưu mẫu cấu hình Review", "Nhập tên mẫu cấu hình:")
        if ok and name.strip():
            QMessageBox.information(self, "Đã lưu mẫu", f"Đã lưu mẫu cấu hình '{name.strip()}'.")

    def _cancel_restore(self) -> None:
        self._cfg = copy.deepcopy(self._original_snapshot)
        self.reject()

    def result_config(self) -> ReviewProConfig:
        c = copy.deepcopy(self._cfg)
        c.provider_id = str(self.cmb_provider.currentData() or "gemini_web")
        c.model_id = str(self.cmb_model.currentData() or "")
        c.analysis_method = str(self.cmb_method.currentData() or "subtitle")
        c.parallel_enabled = self.chk_parallel.isChecked()
        c.chunk_minutes = int(self.cmb_chunk.currentData() or 10)
        c.max_wait_minutes = int(self.cmb_wait.currentData() or 15)
        c.max_concurrent_tasks = int(self.sp_workers.value())
        c.per_account_concurrency = int(self.sp_per_acc.value())
        c.execution_mode = "parallel" if c.parallel_enabled else "sequential"
        c.min_stretch_speed = float(self.sp_stretch_min.value())
        c.max_stretch_speed = float(self.sp_stretch_max.value())
        c.min_scene_sec = float(self.sp_scene_min.value())
        c.max_scene_sec = float(self.sp_scene_max.value())
        c.voice.language = self.cmb_review_lang.currentText()
        c.content_genre = self.cmb_genre.currentText()
        c.speech_language = self.cmb_speech_lang.currentText()
        c.movie_title = self.edt_movie_title.text().strip()
        c.channel_name = self.edt_channel.text().strip() or "Demo98 Review"
        c.director_notes = self.edt_notes.text().strip()
        c.target_duration = str(self.cmb_duration.currentData() or "3m")
        c.hook_seconds = int(self.sp_hook_sec.value())
        c.humor_level = int(self.sl_humor.value())
        c.drama_level = int(self.sl_drama.value())
        c.detail_level = int(self.sl_detail.value())
        c.enable_greeting = self.chk_greeting.isChecked()
        c.enable_cta = self.chk_cta.isChecked()
        c.enable_question = self.chk_question.isChecked()
        c.enable_spoiler = self.chk_spoiler.isChecked()
        c.keep_orig_quotes = self.chk_keep_quotes.isChecked()
        c.keep_climax_scenes = self.chk_keep_climax.isChecked()
        c.export_fps = int(self.cmb_fps.currentData() or 0)
        c.motion_smooth = str(self.cmb_smooth.currentData() or "cfr_standard")
        c.aspect_ratio = str(self.cmb_aspect.currentData() or "original")
        self._apply_scope = str(self.cmb_scope.currentData() or "current")
        return c

    def apply_scope(self) -> str:
        return self._apply_scope
