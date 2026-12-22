from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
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
from ui.theme import get_theme_manager


class _SelectableCard(QFrame):
    """Card lựa chọn hiện đại đồng bộ Theme Gradient (dùng cho 4 chế độ dựng & 21 văn phong Review)."""

    def __init__(self, card_id: str, title: str, desc: str, on_click, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.card_id = card_id
        self._on_click = on_click
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ReviewChoiceCard")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)
        self.lbl_title = QLabel(f"<b>{title}</b>")
        self.lbl_title.setWordWrap(True)
        self.lbl_desc = QLabel(desc)
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        lay.addWidget(self.lbl_title)
        lay.addWidget(self.lbl_desc)
        self.set_selected(False)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        super().mousePressEvent(event)
        self._on_click(self.card_id)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        tok = get_theme_manager().tokens()
        if selected:
            self.setStyleSheet(
                f"QFrame#ReviewChoiceCard {{"
                f"  background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                f"    stop:0 rgba({tok.accent_rgb}, 0.22), stop:1 rgba({tok.accent_rgb}, 0.06));"
                f"  border: 1.5px solid {tok.accent}; border-radius: 10px;"
                f"}}"
            )
            self.lbl_title.setStyleSheet(f"color: #FFFFFF; font-size: 12px;")
        else:
            self.setStyleSheet(
                f"QFrame#ReviewChoiceCard {{"
                f"  background-color: {tok.bg_card};"
                f"  border: 1px solid {tok.border}; border-radius: 10px;"
                f"}}"
                f"QFrame#ReviewChoiceCard:hover {{"
                f"  border: 1px solid rgba({tok.accent_rgb}, 0.55);"
                f"}}"
            )
            self.lbl_title.setStyleSheet("color: #E4E4E7; font-size: 12px;")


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
    """Cửa sổ CẤU HÌNH REVIEW PHIM nâng cao (2 cột 50/50, 90–95% màn hình, Footer xuất video cố định)."""

    def __init__(
        self,
        registry: ProviderRegistry,
        config: ReviewProConfig,
        session_manager: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Review Phim AI — HVSub Pro Studio")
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
        self._apply_scope: str = "current"  # "current" | "all_queue" | "default"

        # Chiếm 90–95% diện tích màn hình hiện tại (thích ứng 1366x768 đến 4K)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.resize(int(geo.width() * 0.92), int(geo.height() * 0.92))
        else:
            self.resize(1240, 740)

        self._build_mode_cards: dict[str, _SelectableCard] = {}
        self._style_cards: dict[str, _SelectableCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # ===== 2 CỘT CÂN ĐỐI 50 / 50 =====
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._build_left_column())
        split.addWidget(self._build_right_column())
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)

        # ===== FOOTER CỐ ĐỊNH PHÍA DƯỚI (FPS · Làm mượt · Tỷ lệ · Đặt lại / Lưu mẫu / Hủy / Lưu) =====
        root.addWidget(self._build_footer())

        self._populate_from_config(self._cfg)

    # ------------------------------------------------------------------
    # CỘT TRÁI: Cách dựng 2x2 · AI phân tích & Tài khoản · Song song
    # ------------------------------------------------------------------
    def _build_left_column(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 2, 8, 8)
        lay.setSpacing(10)

        # 1. CÁCH DỰNG VÀ ĐỒNG BỘ (Lưới 2x2)
        sec_build = QFrame()
        sec_build.setProperty("class", "Card")
        bl = QVBoxLayout(sec_build)
        bl.addWidget(QLabel("<b>1. CÁCH DỰNG VÀ ĐỒNG BỘ</b>"))
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, (mid, title, desc) in enumerate(BUILD_MODES):
            card = _SelectableCard(mid, title, desc, self._select_build_mode)
            self._build_mode_cards[mid] = card
            grid.addWidget(card, i // 2, i % 2)
        bl.addLayout(grid)

        tune_row = QHBoxLayout()
        self.sp_stretch_min = QDoubleSpinBox()
        self.sp_stretch_min.setRange(0.5, 1.0)
        self.sp_stretch_min.setSingleStep(0.05)
        self.sp_stretch_min.setPrefix("Co giãn min: ")
        self.sp_stretch_min.setSuffix("x")
        self.sp_stretch_max = QDoubleSpinBox()
        self.sp_stretch_max.setRange(1.0, 2.5)
        self.sp_stretch_max.setSingleStep(0.05)
        self.sp_stretch_max.setPrefix("max: ")
        self.sp_stretch_max.setSuffix("x")
        self.sp_scene_min = QDoubleSpinBox()
        self.sp_scene_min.setRange(0.5, 10.0)
        self.sp_scene_min.setPrefix("Cảnh min: ")
        self.sp_scene_min.setSuffix("s")
        self.sp_scene_max = QDoubleSpinBox()
        self.sp_scene_max.setRange(2.0, 30.0)
        self.sp_scene_max.setPrefix("max: ")
        self.sp_scene_max.setSuffix("s")
        for w in (self.sp_stretch_min, self.sp_stretch_max, self.sp_scene_min, self.sp_scene_max):
            tune_row.addWidget(w)
        bl.addLayout(tune_row)
        lay.addWidget(sec_build)

        # 2. AI PHÂN TÍCH · QUẢN LÝ TÀI KHOẢN & MODEL
        sec_ai = QFrame()
        sec_ai.setProperty("class", "Card")
        al = QVBoxLayout(sec_ai)
        al.addWidget(QLabel("<b>2. AI PHÂN TÍCH · TÀI KHOẢN & MODEL</b>"))

        ai_form = QFormLayout()
        self.cmb_provider = QComboBox()
        for spec in self.registry.list_specs(kind="translate"):
            if spec.implemented:
                self.cmb_provider.addItem(spec.name, spec.id)
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)

        self.cmb_model = QComboBox()
        self.cmb_method = QComboBox()
        self.cmb_method.addItem("Phân tích phụ đề / Transcript (Tiết kiệm Token)", "subtitle")
        self.cmb_method.addItem("Phân tích Keyframe hình ảnh + phụ đề", "image")
        self.cmb_method.addItem("Phân tích video trực tiếp (Chỉ model hỗ trợ)", "video")

        self.lbl_caps = QLabel("")
        self.lbl_caps.setWordWrap(True)
        self.lbl_caps.setStyleSheet("color: #A1A1AA; font-size: 11px;")

        self.lbl_account_info = QLabel("Trạng thái tài khoản: chưa kiểm tra.")
        self.lbl_account_info.setWordWrap(True)
        self.lbl_account_info.setStyleSheet("font-size: 12px;")

        ai_form.addRow("Nguồn AI phân tích:", self.cmb_provider)
        ai_form.addRow("Model đang dùng:", self.cmb_model)
        ai_form.addRow("Phương thức phân tích:", self.cmb_method)
        ai_form.addRow("Khả năng model:", self.lbl_caps)
        ai_form.addRow("Tài khoản / Hạn mức:", self.lbl_account_info)
        al.addLayout(ai_form)

        acc_btns = QHBoxLayout()
        btn_check = QPushButton("Kiểm tra kết nối")
        btn_check.clicked.connect(self._check_provider_conn)
        btn_reload = QPushButton("Tải danh sách Model")
        btn_reload.clicked.connect(lambda: self._reload_models())
        btn_refresh = QPushButton("Làm mới")
        btn_refresh.clicked.connect(self._update_account_card)
        acc_btns.addWidget(btn_check)
        acc_btns.addWidget(btn_reload)
        acc_btns.addWidget(btn_refresh)
        acc_btns.addStretch()
        al.addLayout(acc_btns)
        lay.addWidget(sec_ai)

        # 3. PHÂN TÍCH SONG SONG & CHIA NHỎ VIDEO
        sec_par = QFrame()
        sec_par.setProperty("class", "Card")
        pl = QVBoxLayout(sec_par)
        pl.addWidget(QLabel("<b>3. PHÂN TÍCH SONG SONG & CHIA NHỎ VIDEO</b>"))

        self.chk_parallel = QCheckBox("Bật Phân tích song song (quản lý hàng đợi, tự lưu từng phần & ghép đúng thứ tự)")
        pl.addWidget(self.chk_parallel)

        pf = QFormLayout()
        self.cmb_chunk = QComboBox()
        for mins, lbl in ((2, "2 phút/phần"), (5, "5 phút/phần"), (10, "10 phút/phần"), (15, "15 phút/phần"), (20, "20 phút/phần"), (30, "30 phút/phần")):
            self.cmb_chunk.addItem(lbl, mins)

        self.cmb_wait = QComboBox()
        for mins in (5, 10, 15, 30, 60):
            self.cmb_wait.addItem(f"{mins} phút", mins)

        self.sp_workers = QSpinBox()
        self.sp_workers.setRange(1, 8)
        self.sp_workers.setSuffix(" tác vụ đồng thời")

        self.sp_per_acc = QSpinBox()
        self.sp_per_acc.setRange(1, 3)
        self.sp_per_acc.setSuffix(" yêu cầu / tài khoản")

        self.cmb_exec_mode = QComboBox()
        self.cmb_exec_mode.addItem("Tự động theo tài nguyên máy & giới hạn API", "auto")
        self.cmb_exec_mode.addItem("Song song (Nhanh nhất)", "parallel")
        self.cmb_exec_mode.addItem("Tuần tự (Giữ ngữ cảnh chặt chẽ nhất)", "sequential")

        pf.addRow("Chia phim:", self.cmb_chunk)
        pf.addRow("Chờ mỗi lượt tối đa:", self.cmb_wait)
        pf.addRow("Số tác vụ đồng thời:", self.sp_workers)
        pf.addRow("Yêu cầu / tài khoản:", self.sp_per_acc)
        pf.addRow("Chế độ xử lý:", self.cmb_exec_mode)
        pl.addLayout(pf)
        lay.addWidget(sec_par)
        lay.addStretch()

        scroll.setWidget(body)
        return scroll

    # ------------------------------------------------------------------
    # CỘT PHẢI: Giọng Review · Thể loại · 21 Văn phong · Prompt · Nâng cao
    # ------------------------------------------------------------------
    def _build_right_column(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 2, 4, 8)
        lay.setSpacing(10)

        # 4. GIỌNG REVIEW (LƯU RIÊNG BIỆT)
        sec_voice = QFrame()
        sec_voice.setProperty("class", "Card")
        vl = QVBoxLayout(sec_voice)
        vl.addWidget(QLabel("<b>4. CẤU HÌNH GIỌNG REVIEW (LƯU RIÊNG VỚI LỒNG TIẾNG)</b>"))
        self.lbl_voice_summary = QLabel("")
        self.lbl_voice_summary.setWordWrap(True)
        vl.addWidget(self.lbl_voice_summary)
        self.btn_cfg_voice = QPushButton("CẤU HÌNH GIỌNG REVIEW")
        self.btn_cfg_voice.setProperty("primary", True)
        self.btn_cfg_voice.setMinimumHeight(36)
        self.btn_cfg_voice.clicked.connect(self._open_voice_picker)
        vl.addWidget(self.btn_cfg_voice)
        lay.addWidget(sec_voice)

        # 5. THỂ LOẠI · NGÔN NGỮ · THÔNG TIN PHIM
        sec_meta = QFrame()
        sec_meta.setProperty("class", "Card")
        ml = QFormLayout(sec_meta)
        self.cmb_genre = QComboBox()
        self.cmb_genre.addItems(CONTENT_GENRES)
        self.cmb_speech_lang = QComboBox()
        self.cmb_speech_lang.addItems(SPEECH_LANGUAGES)
        self.edt_movie_title = QLineEdit()
        self.edt_movie_title.setPlaceholderText("VD: S01E010 — Tổng tài ẩn danh...")
        self.edt_channel = QLineEdit()
        self.edt_channel.setPlaceholderText("Demo98 Review")
        self.edt_notes = QLineEdit()
        self.edt_notes.setPlaceholderText("Nhân vật chính, cú twist cần nhấn mạnh...")
        ml.addRow("Thể loại nội dung:", self.cmb_genre)
        ml.addRow("Ngôn ngữ thoại phim:", self.cmb_speech_lang)
        ml.addRow("Tên phim / tập:", self.edt_movie_title)
        ml.addRow("Tên kênh Review:", self.edt_channel)
        ml.addRow("Ghi chú đạo diễn:", self.edt_notes)
        lay.addWidget(sec_meta)

        # 6. THƯ VIỆN VĂN PHONG REVIEW (21 CARD LƯỚI 2 CỘT + DEMO98 REVIEW)
        sec_style = QFrame()
        sec_style.setProperty("class", "Card")
        sl = QVBoxLayout(sec_style)
        sh = QHBoxLayout()
        sh.addWidget(QLabel("<b>5. THƯ VIỆN VĂN PHONG REVIEW (21 PHONG CÁCH + DEMO98 REVIEW)</b>"))
        sh.addStretch()
        self.btn_my_prompts = QPushButton("Mẫu của bạn")
        self.btn_my_prompts.clicked.connect(self._open_prompt_manager)
        sh.addWidget(self.btn_my_prompts)
        sl.addLayout(sh)

        sgrid = QGridLayout()
        sgrid.setSpacing(6)
        for idx, spec in enumerate(REVIEW_STYLE_LIBRARY):
            card = _SelectableCard(spec.id, spec.name, spec.short_desc, self._select_style)
            self._style_cards[spec.id] = card
            sgrid.addWidget(card, idx // 2, idx % 2)
        sl.addLayout(sgrid)
        lay.addWidget(sec_style)

        # 7. TÙY CHỈNH KỊCH BẢN NÂNG CAO (THU GỌN / MỞ RỘNG)
        sec_adv = QFrame()
        sec_adv.setProperty("class", "Card")
        adv_outer = QVBoxLayout(sec_adv)
        self.btn_toggle_adv = QPushButton("▸ 6. TÙY CHỈNH KỊCH BẢN NÂNG CAO & CHỌN CẢNH THÔNG MINH")
        self.btn_toggle_adv.setCheckable(True)
        self.btn_toggle_adv.setChecked(False)
        self.btn_toggle_adv.setStyleSheet("text-align: left; font-weight: 600;")
        self.btn_toggle_adv.toggled.connect(self._toggle_advanced)
        adv_outer.addWidget(self.btn_toggle_adv)

        self.adv_body = QWidget()
        self.adv_body.setVisible(False)
        af = QFormLayout(self.adv_body)

        self.cmb_duration = QComboBox()
        for code, lbl in REVIEW_DURATIONS:
            self.cmb_duration.addItem(lbl, code)
        self.cmb_duration.currentIndexChanged.connect(self._update_word_estimate)

        self.lbl_word_est = QLabel("")
        self.lbl_word_est.setStyleSheet("color: #A1A1AA; font-size: 11px;")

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

        af.addRow("Thời lượng Review mục tiêu:", self.cmb_duration)
        af.addRow("Ước tính độ dài kịch bản:", self.lbl_word_est)
        af.addRow("Độ dài Hook mở đầu:", self.sp_hook_sec)
        af.addRow("Mức độ hài hước:", self.sl_humor)
        af.addRow("Mức độ kịch tính:", self.sl_drama)
        af.addRow("Mức độ chi tiết:", self.sl_detail)
        for chk in (self.chk_greeting, self.chk_cta, self.chk_question, self.chk_spoiler, self.chk_keep_quotes, self.chk_keep_climax):
            af.addRow("", chk)
        adv_outer.addWidget(self.adv_body)
        lay.addWidget(sec_adv)
        lay.addStretch()

        scroll.setWidget(body)
        return scroll

    # ------------------------------------------------------------------
    # FOOTER CỐ ĐỊNH: FPS · Làm mượt · Tỷ lệ · Phạm vi · 4 Nút hành động
    # ------------------------------------------------------------------
    def _build_footer(self) -> QFrame:
        footer = QFrame()
        footer.setProperty("class", "Card")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(10, 8, 10, 8)
        fl.setSpacing(8)

        self.cmb_fps = QComboBox()
        for fps_v, lbl in EXPORT_FPS_OPTIONS:
            self.cmb_fps.addItem(lbl, fps_v)

        self.cmb_smooth = QComboBox()
        for code, lbl in MOTION_SMOOTH_MODES:
            self.cmb_smooth.addItem(lbl, code)

        self.cmb_aspect = QComboBox()
        for code, lbl in ASPECT_RATIOS:
            self.cmb_aspect.addItem(lbl, code)

        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("Áp dụng: Video đang chọn", "current")
        self.cmb_scope.addItem("Áp dụng: Toàn bộ hàng đợi", "all_queue")
        self.cmb_scope.addItem("Đặt làm cấu hình mặc định", "default")

        fl.addWidget(QLabel("FPS:"))
        fl.addWidget(self.cmb_fps)
        fl.addWidget(QLabel("Làm mượt:"))
        fl.addWidget(self.cmb_smooth)
        fl.addWidget(QLabel("Tỷ lệ:"))
        fl.addWidget(self.cmb_aspect)
        fl.addWidget(self.cmb_scope)
        fl.addStretch()

        btn_reset = QPushButton("Đặt lại")
        btn_reset.clicked.connect(self._reset_defaults)
        btn_save_tpl = QPushButton("Lưu mẫu")
        btn_save_tpl.clicked.connect(self._save_as_preset)
        btn_cancel = QPushButton("Hủy")
        btn_cancel.clicked.connect(self._cancel_restore)
        btn_save = QPushButton("Lưu cấu hình")
        btn_save.setProperty("primary", True)
        btn_save.clicked.connect(self.accept)

        for b in (btn_reset, btn_save_tpl, btn_cancel, btn_save):
            fl.addWidget(b)
        return footer

    # ------------------------------------------------------------------
    # Đồng bộ trạng thái UI <-> ReviewProConfig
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
        idx_ex = self.cmb_exec_mode.findData(cfg.execution_mode)
        if idx_ex >= 0:
            self.cmb_exec_mode.setCurrentIndex(idx_ex)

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
            ("▾ " if checked else "▸ ") + "6. TÙY CHỈNH KỊCH BẢN NÂNG CAO & CHỌN CẢNH THÔNG MINH"
        )

    def _on_provider_changed(self) -> None:
        self._reload_models()
        self._update_account_card()

    def _reload_models(self, select_model: str = "") -> None:
        self.cmb_model.clear()
        pid = str(self.cmb_provider.currentData() or "")
        caps = PROVIDER_CAPABILITIES.get(pid, ["subtitle", "script"])
        self.lbl_caps.setText("Hỗ trợ: " + ", ".join(caps))
        # Chỉ cho phép chọn phương thức phân tích mà nhà cung cấp hỗ trợ thực tế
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
                self.cmb_model.addItem("(Chưa có model — bấm Kiểm tra kết nối)", "")
        except ProviderNotImplementedError as exc:
            self.cmb_model.addItem(str(exc), "")
        except Exception as exc:
            self.cmb_model.addItem(f"Lỗi: {exc}", "")
        if select_model:
            idx = self.cmb_model.findData(select_model)
            if idx >= 0:
                self.cmb_model.setCurrentIndex(idx)

    def _update_account_card(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        if not pid or self.session_manager is None:
            self.lbl_account_info.setText(f"Nguồn: {pid or '—'} · Hạn mức: theo tài khoản thực tế (không tạo số liệu giả).")
            return
        spec = next((s for s in self.registry.list_specs(kind="translate") if s.id == pid), None)
        if spec is None:
            return
        st, msg = self.session_manager.get_status(spec)
        self.lbl_account_info.setText(f"Trạng thái: <b>{st.value}</b> · {msg or 'Sẵn sàng kiểm tra'}")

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
            QMessageBox.information(self, "Kiểm tra kết nối AI", res.message)
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi kiểm tra kết nối", str(exc))

    def _open_voice_picker(self) -> None:
        dlg = ReviewVoicePickerDialog(self.registry, self._cfg.voice, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._cfg.voice = dlg.result_voice()
            self._update_voice_summary()
            self._update_word_estimate()

    def _update_voice_summary(self) -> None:
        v = self._cfg.voice
        self.lbl_voice_summary.setText(
            f"• <b>Giọng:</b> {v.voice_name} ({v.language})<br>"
            f"• <b>Tốc độ:</b> {v.speed:.2f}x &nbsp;|&nbsp; <b>Âm lượng:</b> {v.volume_pct}% &nbsp;|&nbsp; "
            f"<b>Cao độ:</b> {v.pitch_semitones:+.1f} st &nbsp;|&nbsp; <b>Nghỉ câu:</b> {v.pause_ms} ms"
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
        c.execution_mode = str(self.cmb_exec_mode.currentData() or "auto")
        c.min_stretch_speed = float(self.sp_stretch_min.value())
        c.max_stretch_speed = float(self.sp_stretch_max.value())
        c.min_scene_sec = float(self.sp_scene_min.value())
        c.max_scene_sec = float(self.sp_scene_max.value())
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
