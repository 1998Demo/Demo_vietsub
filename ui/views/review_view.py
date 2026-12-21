from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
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


class ReviewView(QWidget):
    """Màn hình Review Phim AI: tạo kịch bản review từ phụ đề, sửa phân cảnh, đẩy sang TTS và cắt ghép video."""

    def __init__(
        self,
        registry: ProviderRegistry,
        on_generate_review: Callable[[str, str, str, int, str, str], None],
        on_send_to_tts: Callable[[ReviewScript], None],
        on_export_script: Callable[[ReviewScript, Path], None],
        on_render_video: Callable[[Path, ReviewScript, Path], None],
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

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Review Phim AI</h2>"))

        desc = QLabel(
            "Tự động phân tích phụ đề dự án đang mở để viết kịch bản <b>Review Phim tiếng Việt</b> "
            "(có tiêu đề, Hook 3 giây và từng phân cảnh khớp mốc thời gian), đẩy thẳng sang <b>Lồng tiếng TTS</b> "
            "hoặc cắt ghép video highlight bằng FFmpeg."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # Cấu hình AI & Phong cách
        cfg_row = QHBoxLayout()
        cfg_row.addWidget(QLabel("Nguồn AI:"))
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumWidth(190)
        cfg_row.addWidget(self.provider_combo)

        cfg_row.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(175)
        cfg_row.addWidget(self.model_combo)

        cfg_row.addWidget(QLabel("Phong cách:"))
        self.style_combo = QComboBox()
        for code, label in REVIEW_STYLES:
            self.style_combo.addItem(label, code)
        cfg_row.addWidget(self.style_combo, 1)

        cfg_row.addWidget(QLabel("Thời lượng (phút):"))
        self.minutes_spin = QSpinBox()
        self.minutes_spin.setRange(1, 15)
        self.minutes_spin.setValue(3)
        cfg_row.addWidget(self.minutes_spin)
        layout.addLayout(cfg_row)

        # Thông tin phim & Video gốc
        form = QFormLayout()
        self.movie_title_edit = QLineEdit()
        self.movie_title_edit.setPlaceholderText("VD: S01E009 — Đại gia ẩn danh...")
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Tùy chọn: nhân vật chính, điểm twist cần nhấn mạnh, giọng văn...")

        vid_row = QHBoxLayout()
        self.video_path_edit = QLineEdit()
        self.video_path_edit.setPlaceholderText("Tùy chọn: chọn video gốc (.mp4/.mkv) để cắt ghép video Review...")
        self.video_path_edit.setReadOnly(True)
        btn_pick_vid = QPushButton(" Chọn video gốc...")
        btn_pick_vid.setIcon(make_svg_icon("video_srt", "#c8c0da", 16))
        btn_pick_vid.clicked.connect(self._pick_video)
        vid_row.addWidget(self.video_path_edit)
        vid_row.addWidget(btn_pick_vid)

        form.addRow("Tên phim / tập:", self.movie_title_edit)
        form.addRow("Ghi chú đạo diễn:", self.notes_edit)
        form.addRow("Video gốc (cắt ghép):", vid_row)
        layout.addLayout(form)

        # Thanh nút hành động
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
        layout.addLayout(act_row)

        # Kết quả Tiêu đề & Hook 3s
        res_form = QFormLayout()
        self.title_out = QLineEdit()
        self.title_out.setPlaceholderText("Tiêu đề gợi ý sẽ hiện ở đây...")
        self.hook_out = QLineEdit()
        self.hook_out.setPlaceholderText("Câu mở đầu (Hook 3 giây) sẽ hiện ở đây...")
        res_form.addRow("Tiêu đề Review:", self.title_out)
        res_form.addRow("Hook 3 giây đầu:", self.hook_out)
        layout.addLayout(res_form)

        # Bảng phân cảnh Review (sửa trực tiếp)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Mốc video gốc", "Nhịp / Phân cảnh", "Lời dẫn Review (sửa trực tiếp)"])
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 185)
        self.table.setColumnWidth(2, 160)
        self.table.itemChanged.connect(self._on_scene_edited)
        layout.addWidget(self.table, 1)

        self.provider_combo.currentIndexChanged.connect(self.reload_models)
        self.reload_providers()

    def reload_providers(self) -> None:
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for spec in self.registry.list_specs(kind="translate"):
            if spec.implemented:
                self.provider_combo.addItem(spec.name, spec.id)
        # Ưu tiên chọn Gemini nếu có trong danh sách
        idx_gem = self.provider_combo.findData("gemini")
        if idx_gem >= 0:
            self.provider_combo.setCurrentIndex(idx_gem)
        self.provider_combo.blockSignals(False)
        self.reload_models()

    def reload_models(self) -> None:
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

    def set_default_movie_title(self, name: str) -> None:
        if not self.movie_title_edit.text().strip():
            self.movie_title_edit.setText(name)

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

    def _pick_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp video gốc",
            "",
            "Video (*.mp4 *.mkv *.mov *.avi *.webm)",
        )
        if path:
            self.video_path_edit.setText(path)

    def _trigger_generate(self) -> None:
        pid = str(self.provider_combo.currentData() or "")
        mid = str(self.model_combo.currentData() or "")
        style = str(self.style_combo.currentData() or "youtube_hook")
        minutes = int(self.minutes_spin.value())
        title = self.movie_title_edit.text().strip()
        notes = self.notes_edit.text().strip()
        self.on_generate_review(pid, mid, style, minutes, title, notes)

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
        vid = self.video_path_edit.text().strip()
        if not vid:
            self._pick_video()
            vid = self.video_path_edit.text().strip()
        if not vid:
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Video Review hoàn chỉnh",
            f"{Path(vid).stem}_review.mp4",
            "Video MP4 (*.mp4)",
        )
        if out_path:
            self.on_render_video(Path(vid), script, Path(out_path))
