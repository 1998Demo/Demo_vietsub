from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.review_pipeline import REVIEW_STYLES, ReviewScene, ReviewScript
from core.subtitle_io import ms_to_srt_time
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.icons import make_svg_icon


def natural_sort_key(path_str: str) -> list[int | str]:
    """Khóa sắp xếp tự nhiên 1→9 (ví dụ Tập 2 đứng trước Tập 10)."""
    parts = re.split(r"(\d+)", Path(path_str).name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


class ReviewConfigDialog(QDialog):
    """Hộp thoại Cấu hình Review (Nguồn AI, Model, Phong cách, Thời lượng, Tên phim & Ghi chú)."""

    def __init__(
        self,
        registry: ProviderRegistry,
        provider_id: str,
        model_id: str,
        style: str,
        minutes: int,
        movie_title: str,
        notes: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Review Phim AI")
        self.setMinimumWidth(520)
        self.registry = registry

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.provider_combo = QComboBox()
        for spec in self.registry.list_specs(kind="translate"):
            if spec.implemented:
                self.provider_combo.addItem(spec.name, spec.id)
        p_idx = self.provider_combo.findData(provider_id)
        if p_idx >= 0:
            self.provider_combo.setCurrentIndex(p_idx)

        self.model_combo = QComboBox()
        self.style_combo = QComboBox()
        for code, label in REVIEW_STYLES:
            self.style_combo.addItem(label, code)
        s_idx = self.style_combo.findData(style)
        if s_idx >= 0:
            self.style_combo.setCurrentIndex(s_idx)

        self.minutes_spin = QSpinBox()
        self.minutes_spin.setRange(1, 15)
        self.minutes_spin.setValue(minutes)
        self.minutes_spin.setSuffix(" phút")

        self.title_edit = QLineEdit(movie_title)
        self.title_edit.setPlaceholderText("VD: S01E009 — Đại gia ẩn danh...")
        self.notes_edit = QLineEdit(notes)
        self.notes_edit.setPlaceholderText("Nhân vật chính, cú twist cần nhấn mạnh, phong cách kể...")

        form.addRow("Nguồn AI viết kịch bản:", self.provider_combo)
        form.addRow("Model AI:", self.model_combo)
        form.addRow("Phong cách Review:", self.style_combo)
        form.addRow("Thời lượng mục tiêu:", self.minutes_spin)
        form.addRow("Tên phim / tập:", self.title_edit)
        form.addRow("Ghi chú đạo diễn:", self.notes_edit)
        layout.addLayout(form)

        self.provider_combo.currentIndexChanged.connect(lambda: self._reload_models())
        self._reload_models(select_model=model_id)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Lưu cấu hình")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Đóng")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _reload_models(self, select_model: str = "") -> None:
        self.model_combo.clear()
        pid = self.provider_combo.currentData()
        if not pid:
            return
        try:
            prov = self.registry.get_translate_provider(pid)
            models = prov.list_models()
            for m in models:
                self.model_combo.addItem(m.name, m.id)
            if not models:
                self.model_combo.addItem("(Cần nhập API key / chạy Ollama)", "")
        except ProviderNotImplementedError as exc:
            self.model_combo.addItem(str(exc), "")
        except Exception as exc:
            self.model_combo.addItem(f"Lỗi: {exc}", "")
        if select_model:
            m_idx = self.model_combo.findData(select_model)
            if m_idx >= 0:
                self.model_combo.setCurrentIndex(m_idx)

    def values(self) -> dict:
        return {
            "provider_id": str(self.provider_combo.currentData() or "gemini"),
            "model_id": str(self.model_combo.currentData() or ""),
            "style": str(self.style_combo.currentData() or "youtube_hook"),
            "minutes": int(self.minutes_spin.value()),
            "movie_title": self.title_edit.text().strip(),
            "notes": self.notes_edit.text().strip(),
        }


class ReviewView(QWidget):
    """Màn hình Review Phim AI gồm bảng điều khiển trái (Cấu hình Review, Nhạc nền bổ sung, Hàng đợi video)
    và vùng biên tập kịch bản / xuất video bên phải.
    """

    def __init__(
        self,
        registry: ProviderRegistry,
        on_generate_review: Callable[[str, str, str, int, str, str], None],
        on_send_to_tts: Callable[[ReviewScript], None],
        on_export_script: Callable[[ReviewScript, Path], None],
        on_render_video: Callable[[Path, ReviewScript, Path, Path | None, float], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.on_generate_review = on_generate_review
        self.on_send_to_tts = on_send_to_tts
        self.on_export_script = on_export_script
        self.on_render_video = on_render_video

        self._script: ReviewScript | None = None
        self._suppress_edit = False
        self._bgm_path: Path | None = None
        self._video_queue: list[Path] = []

        # Trạng thái cấu hình Review
        self._cfg_provider_id = "gemini"
        self._cfg_model_id = ""
        self._cfg_style = "youtube_hook"
        self._cfg_minutes = 3
        self._cfg_movie_title = ""
        self._cfg_notes = ""

        root = QHBoxLayout(self)
        root.setSpacing(14)

        # ================= CỘT TRÁI: ĐIỀU KHIỂN REVIEW PHIM AI =================
        left_panel = QWidget()
        left_panel.setFixedWidth(300)
        left_col = QVBoxLayout(left_panel)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(12)

        lbl_head = QLabel("<h2 style='margin:0;'>Review phim AI</h2>")
        lbl_head.setToolTip("Tạo video review từ phim dài bằng AI")
        left_col.addWidget(lbl_head)

        # Nút Cấu hình Review
        self.btn_config_review = QPushButton("  Cấu hình Review")
        self.btn_config_review.setIcon(make_svg_icon("sliders", "#818cf8", 18))
        self.btn_config_review.setMinimumHeight(42)
        self.btn_config_review.setStyleSheet(
            "QPushButton { background-color: rgba(124, 58, 237, 0.22); border: 1px solid #7c3aed; "
            "border-radius: 12px; font-weight: 600; font-size: 13px; }"
            "QPushButton:hover { background-color: rgba(124, 58, 237, 0.36); }"
        )
        self.btn_config_review.clicked.connect(self._open_config_dialog)
        left_col.addWidget(self.btn_config_review)

        # Thẻ 1: NHẠC NỀN BỔ SUNG
        bgm_card = QFrame()
        bgm_card.setProperty("class", "Card")
        bgm_card.setObjectName("ReviewCard")
        bgm_card.setStyleSheet("QFrame#ReviewCard { border: 1px solid #302845; border-radius: 12px; padding: 10px; }")
        bgm_layout = QVBoxLayout(bgm_card)
        bgm_layout.setSpacing(10)

        bgm_hdr = QHBoxLayout()
        bgm_ico = QLabel()
        bgm_ico.setPixmap(make_svg_icon("music", "#a78bfa", 16).pixmap(16, 16))
        bgm_title = QLabel("<b>NHẠC NỀN BỔ SUNG</b>")
        bgm_hdr.addWidget(bgm_ico)
        bgm_hdr.addWidget(bgm_title)
        bgm_hdr.addStretch()
        bgm_layout.addLayout(bgm_hdr)

        bgm_btn_row = QHBoxLayout()
        btn_add_bgm = QPushButton("  Thêm âm thanh")
        btn_add_bgm.setIcon(make_svg_icon("music", "#f472b6", 16))
        btn_add_bgm.setMinimumHeight(34)
        btn_add_bgm.clicked.connect(self._pick_bgm)

        btn_clear_bgm = QPushButton()
        btn_clear_bgm.setIcon(make_svg_icon("trash", "#fb7185", 16))
        btn_clear_bgm.setFixedSize(36, 34)
        btn_clear_bgm.setProperty("danger", True)
        btn_clear_bgm.setToolTip("Xóa nhạc nền")
        btn_clear_bgm.clicked.connect(self._clear_bgm)

        bgm_btn_row.addWidget(btn_add_bgm, 1)
        bgm_btn_row.addWidget(btn_clear_bgm)
        bgm_layout.addLayout(bgm_btn_row)

        self.bgm_name_edit = QLineEdit()
        self.bgm_name_edit.setReadOnly(True)
        self.bgm_name_edit.setPlaceholderText("Chưa thêm nhạc nền")
        bgm_layout.addWidget(self.bgm_name_edit)

        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("Âm lượng"))
        self.bgm_slider = QSlider(Qt.Orientation.Horizontal)
        self.bgm_slider.setRange(0, 100)
        self.bgm_slider.setValue(30)
        self.bgm_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 5px; background: #2d2542; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #a855f7; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #c084fc; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }"
        )
        self.lbl_bgm_vol = QLabel("30%")
        self.lbl_bgm_vol.setFixedWidth(36)
        self.lbl_bgm_vol.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.bgm_slider.valueChanged.connect(lambda v: self.lbl_bgm_vol.setText(f"{v}%"))
        vol_row.addWidget(self.bgm_slider, 1)
        vol_row.addWidget(self.lbl_bgm_vol)
        bgm_layout.addLayout(vol_row)
        left_col.addWidget(bgm_card)

        # Thẻ 2: HÀNG ĐỢI VIDEO
        q_card = QFrame()
        q_card.setProperty("class", "Card")
        q_card.setObjectName("ReviewQueueCard")
        q_card.setStyleSheet("QFrame#ReviewQueueCard { border: 1px solid #302845; border-radius: 12px; padding: 10px; }")
        q_layout = QVBoxLayout(q_card)
        q_layout.setSpacing(10)

        q_hdr = QHBoxLayout()
        q_ico = QLabel()
        q_ico.setPixmap(make_svg_icon("sliders", "#38bdf8", 16).pixmap(16, 16))
        q_title = QLabel("<b>HÀNG ĐỢI</b>")
        self.lbl_queue_badge = QLabel("0 video")
        self.lbl_queue_badge.setStyleSheet(
            "QLabel { background-color: rgba(124, 58, 237, 0.25); border: 1px solid #6d28d9; "
            "border-radius: 10px; padding: 2px 10px; color: #c4b5fd; font-weight: 600; font-size: 12px; }"
        )
        q_hdr.addWidget(q_ico)
        q_hdr.addWidget(q_title)
        q_hdr.addStretch()
        q_hdr.addWidget(self.lbl_queue_badge)
        q_layout.addLayout(q_hdr)

        q_top_btns = QHBoxLayout()
        btn_add_vid = QPushButton("+ Thêm video")
        btn_add_vid.setMinimumHeight(34)
        btn_add_vid.clicked.connect(self._add_videos_to_queue)

        btn_clear_q = QPushButton(" Xóa hết")
        btn_clear_q.setIcon(make_svg_icon("trash", "#fb7185", 15))
        btn_clear_q.setProperty("danger", True)
        btn_clear_q.setMinimumHeight(34)
        btn_clear_q.clicked.connect(self._clear_queue)
        q_top_btns.addWidget(btn_add_vid, 1)
        q_top_btns.addWidget(btn_clear_q, 1)
        q_layout.addLayout(q_top_btns)

        q_ord_btns = QHBoxLayout()
        q_ord_btns.setSpacing(5)
        btn_up = QPushButton("▲ Lên")
        btn_down = QPushButton("▼ Xuống")
        btn_top = QPushButton("⬆ Đầu")
        btn_sort = QPushButton("↕ 1→9")
        btn_up.clicked.connect(self._move_queue_up)
        btn_down.clicked.connect(self._move_queue_down)
        btn_top.clicked.connect(self._move_queue_top)
        btn_sort.clicked.connect(self._sort_queue_natural)
        for b in (btn_up, btn_down, btn_top, btn_sort):
            b.setStyleSheet("QPushButton { padding: 5px 6px; font-size: 12px; }")
            q_ord_btns.addWidget(b)
        q_layout.addLayout(q_ord_btns)

        self.queue_list = QListWidget()
        self.queue_list.setAlternatingRowColors(True)
        q_layout.addWidget(self.queue_list, 1)

        left_col.addWidget(q_card, 1)
        root.addWidget(left_panel)

        # ================= CỘT PHẢI: KỊCH BẢN & XUẤT VIDEO REVIEW =================
        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        self.lbl_cfg_summary = QLabel()
        self.lbl_cfg_summary.setWordWrap(True)
        right_col.addWidget(self.lbl_cfg_summary)

        act_row = QHBoxLayout()
        btn_gen = QPushButton(" Tạo kịch bản Review AI")
        btn_gen.setIcon(make_svg_icon("review", "#ffffff", 16))
        btn_gen.setProperty("primary", True)
        btn_gen.clicked.connect(self._trigger_generate)
        act_row.addWidget(btn_gen)

        btn_tts = QPushButton(" Đẩy sang Lồng tiếng TTS")
        btn_tts.setIcon(make_svg_icon("tts", "#c8c0da", 16))
        btn_tts.clicked.connect(self._trigger_send_to_tts)
        act_row.addWidget(btn_tts)

        btn_save = QPushButton(" Lưu kịch bản (.txt / .srt)")
        btn_save.setIcon(make_svg_icon("export", "#c8c0da", 16))
        btn_save.clicked.connect(self._trigger_export_script)
        act_row.addWidget(btn_save)

        btn_render = QPushButton(" Xuất Video Review (.mp4)")
        btn_render.setIcon(make_svg_icon("video_srt", "#c8c0da", 16))
        btn_render.clicked.connect(self._trigger_render_video)
        act_row.addWidget(btn_render)
        act_row.addStretch()
        right_col.addLayout(act_row)

        res_form = QFormLayout()
        self.title_out = QLineEdit()
        self.title_out.setPlaceholderText("Tiêu đề gợi ý sẽ hiện ở đây...")
        self.hook_out = QLineEdit()
        self.hook_out.setPlaceholderText("Câu mở đầu (Hook 3 giây) sẽ hiện ở đây...")
        res_form.addRow("Tiêu đề Review:", self.title_out)
        res_form.addRow("Hook 3 giây đầu:", self.hook_out)
        right_col.addLayout(res_form)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Mốc video gốc", "Nhịp / Phân cảnh", "Lời dẫn Review (sửa trực tiếp)"])
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 185)
        self.table.setColumnWidth(2, 160)
        self.table.itemChanged.connect(self._on_scene_edited)
        right_col.addWidget(self.table, 1)

        root.addLayout(right_col, 1)
        self._update_cfg_summary()

    # --- Cấu hình Review ---
    def _open_config_dialog(self) -> None:
        dlg = ReviewConfigDialog(
            registry=self.registry,
            provider_id=self._cfg_provider_id,
            model_id=self._cfg_model_id,
            style=self._cfg_style,
            minutes=self._cfg_minutes,
            movie_title=self._cfg_movie_title,
            notes=self._cfg_notes,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            self._cfg_provider_id = vals["provider_id"]
            self._cfg_model_id = vals["model_id"]
            self._cfg_style = vals["style"]
            self._cfg_minutes = vals["minutes"]
            self._cfg_movie_title = vals["movie_title"]
            self._cfg_notes = vals["notes"]
            self._update_cfg_summary()

    def _update_cfg_summary(self) -> None:
        style_name = dict(REVIEW_STYLES).get(self._cfg_style, self._cfg_style)
        model_txt = self._cfg_model_id or "mặc định"
        self.lbl_cfg_summary.setText(
            f"<b>Cấu hình hiện tại:</b> Nguồn <code>{self._cfg_provider_id}</code> ({model_txt}) · "
            f"{style_name} · ~{self._cfg_minutes} phút"
        )

    def set_default_movie_title(self, name: str) -> None:
        if not self._cfg_movie_title:
            self._cfg_movie_title = name

    # --- Nhạc nền bổ sung ---
    def _pick_bgm(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp nhạc nền bổ sung",
            "",
            "Âm thanh (*.mp3 *.wav *.m4a *.flac *.ogg)",
        )
        if path:
            self._bgm_path = Path(path)
            self.bgm_name_edit.setText(self._bgm_path.name)

    def _clear_bgm(self) -> None:
        self._bgm_path = None
        self.bgm_name_edit.clear()

    @property
    def bgm_path(self) -> Path | None:
        return self._bgm_path

    @property
    def bgm_volume(self) -> float:
        return self.bgm_slider.value() / 100.0

    # --- Hàng đợi video ---
    def _refresh_queue_ui(self, select_row: int | None = None) -> None:
        self.queue_list.clear()
        for idx, p in enumerate(self._video_queue, start=1):
            self.queue_list.addItem(f"{idx}. {p.name}")
        self.lbl_queue_badge.setText(f"{len(self._video_queue)} video")
        if select_row is not None and 0 <= select_row < len(self._video_queue):
            self.queue_list.setCurrentRow(select_row)

    def _add_videos_to_queue(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Thêm video vào hàng đợi Review",
            "",
            "Video (*.mp4 *.mkv *.mov *.avi *.webm *.ts *.flv)",
        )
        if not paths:
            return
        for p in paths:
            path_obj = Path(p)
            if path_obj not in self._video_queue:
                self._video_queue.append(path_obj)
        self._refresh_queue_ui(select_row=0 if self.queue_list.currentRow() < 0 else self.queue_list.currentRow())

    def _clear_queue(self) -> None:
        self._video_queue.clear()
        self._refresh_queue_ui()

    def _move_queue_up(self) -> None:
        row = self.queue_list.currentRow()
        if row > 0:
            self._video_queue[row - 1], self._video_queue[row] = self._video_queue[row], self._video_queue[row - 1]
            self._refresh_queue_ui(select_row=row - 1)

    def _move_queue_down(self) -> None:
        row = self.queue_list.currentRow()
        if 0 <= row < len(self._video_queue) - 1:
            self._video_queue[row + 1], self._video_queue[row] = self._video_queue[row], self._video_queue[row + 1]
            self._refresh_queue_ui(select_row=row + 1)

    def _move_queue_top(self) -> None:
        row = self.queue_list.currentRow()
        if row > 0:
            item = self._video_queue.pop(row)
            self._video_queue.insert(0, item)
            self._refresh_queue_ui(select_row=0)

    def _sort_queue_natural(self) -> None:
        self._video_queue.sort(key=lambda p: natural_sort_key(str(p)))
        self._refresh_queue_ui(select_row=0 if self._video_queue else None)

    def _active_queue_video(self) -> Path | None:
        row = self.queue_list.currentRow()
        if 0 <= row < len(self._video_queue):
            return self._video_queue[row]
        return self._video_queue[0] if self._video_queue else None

    # --- Kịch bản ---
    def set_script(self, script: ReviewScript) -> None:
        self._script = script
        self._suppress_edit = True
        self.title_out.setText(script.title)
        self.hook_out.setText(script.hook)
        self.table.setRowCount(0)
        for sc in script.scenes:
            r = self.table.rowCount()
            self.table.insertRow(r)
            it_idx = QTableWidgetItem(str(sc.index))
            it_idx.setFlags(it_idx.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_time = QTableWidgetItem(f"{ms_to_srt_time(sc.start_ms)} → {ms_to_srt_time(sc.end_ms)}")
            it_time.setFlags(it_time.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_beat = QTableWidgetItem(sc.beat_title)
            it_nar = QTableWidgetItem(sc.narration)
            self.table.setItem(r, 0, it_idx)
            self.table.setItem(r, 1, it_time)
            self.table.setItem(r, 2, it_beat)
            self.table.setItem(r, 3, it_nar)
        self._suppress_edit = False

    def _sync_script_from_ui(self) -> ReviewScript | None:
        if self._script is None:
            return None
        self._script.title = self.title_out.text().strip()
        self._script.hook = self.hook_out.text().strip()
        return self._script

    def _on_scene_edited(self, item: QTableWidgetItem) -> None:
        if self._suppress_edit or self._script is None:
            return
        row = item.row()
        if 0 <= row < len(self._script.scenes):
            sc: ReviewScene = self._script.scenes[row]
            if item.column() == 2:
                sc.beat_title = item.text().strip()
            elif item.column() == 3:
                sc.narration = item.text().strip()

    def _trigger_generate(self) -> None:
        self.on_generate_review(
            self._cfg_provider_id,
            self._cfg_model_id,
            self._cfg_style,
            self._cfg_minutes,
            self._cfg_movie_title,
            self._cfg_notes,
        )

    def _trigger_send_to_tts(self) -> None:
        script = self._sync_script_from_ui()
        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng bấm 'Tạo kịch bản Review AI' trước.")
            return
        self.on_send_to_tts(script)

    def _trigger_export_script(self) -> None:
        script = self._sync_script_from_ui()
        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng tạo kịch bản Review trước.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu kịch bản Review Phim",
            "review_phim.txt",
            "Kịch bản TXT (*.txt);;Phụ đề SRT (*.srt)",
        )
        if path:
            self.on_export_script(script, Path(path))

    def _trigger_render_video(self) -> None:
        script = self._sync_script_from_ui()
        if not script or not script.scenes:
            QMessageBox.information(self, "Chưa có kịch bản", "Vui lòng tạo kịch bản Review trước.")
            return
        vid = self._active_queue_video()
        if vid is None:
            self._add_videos_to_queue()
            vid = self._active_queue_video()
        if vid is None:
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Video Review hoàn chỉnh",
            f"{vid.stem}_review.mp4",
            "Video MP4 (*.mp4)",
        )
        if out_path:
            self.on_render_video(vid, script, Path(out_path), self.bgm_path, self.bgm_volume)
