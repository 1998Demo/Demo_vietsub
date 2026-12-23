from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.uvr_engine import (
    DEVICE_MODES,
    UVR_MODES,
    Demo98AudioSeparator,
    SeparationOptions,
    SeparationResult,
)
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager


class UVRModelManagerDialog(QDialog):
    """Trình quản lý Model AI (DEMO98 AI AUDIO SEPARATOR) hỗ trợ đọc file JSON UVR & kiểm tra khởi tạo thật."""

    def __init__(self, separator: Demo98AudioSeparator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.separator = separator
        self.selected_model_name: str = ""
        self.setWindowTitle("Quản lý Model AI — DEMO98 AI AUDIO SEPARATOR (UVR)")
        self.resize(980, 560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        lbl = QLabel("<b>Danh mục Model Tách Âm Thanh AI (UVR · MDX-Net · Demucs v4 · RoFormer)</b>")
        lbl.setStyleSheet("font-size: 14px; color: #FFFFFF;")
        top.addWidget(lbl, 1)

        btn_import_json = QPushButton("  Nạp file JSON cấu hình UVR...")
        btn_import_json.setIcon(make_svg_icon("folder_open", "#E4E4E7", 16))
        btn_import_json.clicked.connect(self._import_uvr_json)
        top.addWidget(btn_import_json)

        btn_verify = QPushButton("  Kiểm tra khởi tạo Inference")
        btn_verify.setProperty("primary", True)
        btn_verify.setIcon(make_svg_icon("refresh_cw", "#FFFFFF", 16))
        btn_verify.clicked.connect(lambda: self._populate_table(verify_init=True))
        top.addWidget(btn_verify)
        lay.addLayout(top)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([
            "Tên model",
            "Công nghệ",
            "Chức năng",
            "Dung lượng",
            "Trạng thái",
            "Thiết bị hỗ trợ",
            "Ghi chú",
        ])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 225)
        self.table.setColumnWidth(1, 105)
        self.table.setColumnWidth(2, 210)
        self.table.setColumnWidth(3, 85)
        self.table.setColumnWidth(4, 145)
        self.table.setColumnWidth(5, 115)
        apply_dark_table_theme(self.table, get_theme_manager().tokens())
        lay.addWidget(self.table, 1)

        bot = QHBoxLayout()
        self.lbl_dir = QLabel(f"Thư mục model: {self.separator.models_root}")
        self.lbl_dir.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        bot.addWidget(self.lbl_dir, 1)

        btn_open = QPushButton("  Mở thư mục model")
        btn_open.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        btn_open.clicked.connect(self._open_models_dir)
        btn_use = QPushButton("  Chọn sử dụng model này")
        btn_use.setProperty("primary", True)
        btn_use.setIcon(make_svg_icon("check", "#FFFFFF", 15))
        btn_use.clicked.connect(self._select_current)
        btn_close = QPushButton("Đóng")
        btn_close.clicked.connect(self.reject)
        bot.addWidget(btn_open)
        bot.addWidget(btn_use)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self._statuses: list[Any] = []
        self._populate_table(verify_init=False)

    def _populate_table(self, verify_init: bool = False) -> None:
        self._statuses = self.separator.catalog.list_statuses(verify_init=verify_init)
        self.table.setRowCount(0)
        for st in self._statuses:
            r = self.table.rowCount()
            self.table.insertRow(r)
            e = st.entry
            sz = f"{e.size_mb:.0f} MB" if e.size_mb > 0 else "—"
            vals = (e.name, e.arch, e.function, sz, st.status_label, st.device_support, st.note or e.group)
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, it)

    def _import_uvr_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file JSON cấu hình UVR", "", "JSON (*.json)")
        if not path:
            return
        try:
            self.separator.catalog.reload(Path(path))
            self._populate_table(verify_init=False)
            QMessageBox.information(
                self,
                "Đã nạp danh mục UVR",
                f"Đã đọc {len(self._statuses)} model từ file JSON cấu hình.",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi đọc JSON UVR", str(exc))

    def _open_models_dir(self) -> None:
        d = self.separator.models_root / "audio_sep"
        d.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(d))  # type: ignore[attr-defined]

    def _select_current(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._statuses):
            st = self._statuses[row]
            if st.status != "ready":
                QMessageBox.warning(
                    self,
                    "Model chưa sẵn sàng",
                    f"Model '{st.entry.name}' đang ở trạng thái: {st.status_label}.\n"
                    "Chỉ có thể chọn model đã tải đủ dữ liệu và ở trạng thái 'Sẵn sàng'.",
                )
                return
            self.selected_model_name = st.entry.name
            self.accept()


class AIAudioSeparatorPanel(QWidget):
    """Khu vực XỬ LÝ ÂM THANH AI (DEMO98 AI AUDIO SEPARATOR) gắn trực tiếp vào module Dịch & Lồng tiếng."""

    separate_requested = Signal(object)  # SeparationOptions
    play_audio_requested = Signal(Path)

    def __init__(self, models_root: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.models_root = Path(models_root)
        self.separator = Demo98AudioSeparator(self.models_root)
        self._last_result: SeparationResult | None = None
        self._dub_wav: Path | None = None
        self._final_mix_wav: Path | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        # --- NHÓM 1: CÔNG NGHỆ XỬ LÝ ÂM THANH ---
        g1 = QFrame()
        g1.setProperty("class", "Card")
        g1l = QVBoxLayout(g1)
        g1l.setContentsMargins(10, 8, 10, 8)
        g1l.setSpacing(5)
        g1l.addWidget(QLabel("<b>1. Công nghệ xử lý âm thanh AI (UVR)</b>"))

        self.chk_auto_sep = QCheckBox("Tự động tách giọng gốc")
        self.chk_auto_sep.setChecked(True)
        self.chk_keep_bgm = QCheckBox("Giữ nhạc nền")
        self.chk_keep_bgm.setChecked(True)
        self.chk_prio_sfx = QCheckBox("Ưu tiên giữ hiệu ứng âm thanh phim")
        self.chk_prio_sfx.setChecked(True)
        self.chk_denoise = QCheckBox("Lọc tiếng ồn AI (DeNoise)")
        self.chk_denoise.setChecked(True)
        self.chk_dereverb = QCheckBox("Khử tiếng vang & vọng (DeReverb)")
        self.chk_dereverb.setChecked(False)
        self.chk_lufs = QCheckBox("Cân bằng âm lượng (-16 LUFS)")
        self.chk_lufs.setChecked(True)
        self.chk_limiter = QCheckBox("Chống vỡ tiếng (Limiter -1 dBTP)")
        self.chk_limiter.setChecked(True)
        self.chk_auto_dev = QCheckBox("Tự động tối ưu CPU / GPU")
        self.chk_auto_dev.setChecked(True)
        self.chk_export_stems = QCheckBox("Xuất riêng các track âm thanh")
        self.chk_export_stems.setChecked(False)

        grid1 = QGridLayout()
        grid1.setSpacing(4)
        chks = (
            self.chk_auto_sep, self.chk_keep_bgm, self.chk_prio_sfx,
            self.chk_denoise, self.chk_dereverb, self.chk_lufs,
            self.chk_limiter, self.chk_auto_dev, self.chk_export_stems,
        )
        for i, cb in enumerate(chks):
            grid1.addWidget(cb, i // 2, i % 2)
        g1l.addLayout(grid1)
        lay.addWidget(g1)

        # --- NHÓM 2: CHẾ ĐỘ XỬ LÝ ---
        g2 = QFrame()
        g2.setProperty("class", "Card")
        g2l = QVBoxLayout(g2)
        g2l.setContentsMargins(10, 8, 10, 8)
        g2l.setSpacing(6)
        g2l.addWidget(QLabel("<b>2. Chế độ tách âm thanh AI</b>"))

        row_m = QHBoxLayout()
        self.cmb_mode = QComboBox()
        for code, lbl in UVR_MODES:
            self.cmb_mode.addItem(lbl, code)
        row_m.addWidget(self.cmb_mode, 1)

        self.btn_models = QPushButton(" AI Model Center")
        self.btn_models.setIcon(make_svg_icon("package", "#E4E4E7", 15))
        self.btn_models.clicked.connect(self._open_model_manager)
        row_m.addWidget(self.btn_models)
        g2l.addLayout(row_m)

        row_dev = QHBoxLayout()
        row_dev.addWidget(QLabel("Thiết bị:"))
        self.cmb_device_mode = QComboBox()
        for code, lbl in DEVICE_MODES:
            self.cmb_device_mode.addItem(lbl, code)
        row_dev.addWidget(self.cmb_device_mode, 1)

        row_dev.addWidget(QLabel("Đoạn thử:"))
        self.cmb_preview_sec = QComboBox()
        for sec in (5, 10, 15, 30):
            self.cmb_preview_sec.addItem(f"{sec} giây", float(sec))
        self.cmb_preview_sec.setCurrentIndex(2)  # Mặc định 15 giây
        row_dev.addWidget(self.cmb_preview_sec)
        g2l.addLayout(row_dev)

        self.lbl_active_model = QLabel("Model sẵn sàng: đang kiểm tra...")
        self.lbl_active_model.setStyleSheet("color: #A1A1AA; font-size: 11px;")
        g2l.addWidget(self.lbl_active_model)
        self._custom_model_name = ""
        self._ab_toggle_after = False
        self._refresh_ready_label()

        row_run = QHBoxLayout()
        self.btn_sep_preview15 = QPushButton(" Tách thử đoạn mẫu")
        self.btn_sep_preview15.setIcon(make_svg_icon("play", "#E4E4E7", 15))
        self.btn_sep_preview15.clicked.connect(
            lambda: self.separate_requested.emit(self.current_options(preview_sec=float(self.cmb_preview_sec.currentData() or 15.0)))
        )

        self.btn_sep_full = QPushButton(" Tách âm toàn bộ video")
        self.btn_sep_full.setProperty("primary", True)
        self.btn_sep_full.setIcon(make_svg_icon("sparkles", "#FFFFFF", 15))
        self.btn_sep_full.clicked.connect(lambda: self.separate_requested.emit(self.current_options(preview_sec=0.0)))
        row_run.addWidget(self.btn_sep_preview15)
        row_run.addWidget(self.btn_sep_full, 1)
        g2l.addLayout(row_run)
        lay.addWidget(g2)

        # --- NHÓM 3: ĐIỀU CHỈNH ÂM LƯỢNG & NGHE THỬ ---
        g3 = QFrame()
        g3.setProperty("class", "Card")
        g3l = QVBoxLayout(g3)
        g3l.setContentsMargins(10, 8, 10, 8)
        g3l.setSpacing(6)
        g3l.addWidget(QLabel("<b>3. Điều chỉnh âm lượng & Nghe thử</b>"))

        def _mk_slider(title: str, hi: int, default_v: int) -> tuple[QSlider, QLabel]:
            r = QHBoxLayout()
            l_t = QLabel(title)
            l_t.setFixedWidth(135)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(0, hi)
            sl.setValue(default_v)
            l_v = QLabel(f"{default_v}%")
            l_v.setFixedWidth(40)
            sl.valueChanged.connect(lambda v, lv=l_v: lv.setText(f"{v}%"))
            r.addWidget(l_t)
            r.addWidget(sl, 1)
            r.addWidget(l_v)
            g3l.addLayout(r)
            return sl, l_v

        self.sl_vi_voice, _ = _mk_slider("Giọng lồng Việt:", 200, 100)
        self.sl_orig_voice, _ = _mk_slider("Giọng nhân vật gốc:", 100, 0)
        self.sl_bgm, _ = _mk_slider("Nhạc nền & Hiệu ứng:", 150, 35)
        self.sl_denoise_str, _ = _mk_slider("Cường độ lọc nhiễu:", 100, 50)
        self.sl_dereverb_str, _ = _mk_slider("Cường độ khử vang:", 100, 0)
        self.sl_master, _ = _mk_slider("Âm lượng tổng:", 150, 100)

        # 5 nút nghe thử + So sánh A/B + tiện ích
        p_grid = QGridLayout()
        p_grid.setSpacing(6)
        self.btn_play_orig = QPushButton(" Nghe bản gốc")
        self.btn_play_voc = QPushButton(" Nghe giọng tách")
        self.btn_play_bgm = QPushButton(" Nghe nhạc nền")
        self.btn_play_dub = QPushButton(" Nghe lồng tiếng")
        self.btn_play_mix = QPushButton(" Nghe bản phối")
        self.btn_compare_ab = QPushButton(" So sánh A/B")
        self.btn_reset_def = QPushButton(" Đặt lại mặc định")
        self.btn_open_out = QPushButton(" Mở thư mục kết quả")

        self.btn_play_orig.clicked.connect(lambda: self._play_if_exists(self._last_result.original_audio if self._last_result else None, "bản gốc"))
        self.btn_play_voc.clicked.connect(lambda: self._play_if_exists(self._last_result.clean_vocals_wav if self._last_result else None, "giọng đã tách"))
        self.btn_play_bgm.clicked.connect(lambda: self._play_if_exists(self._last_result.background_wav if self._last_result else None, "nhạc nền"))
        self.btn_play_dub.clicked.connect(lambda: self._play_if_exists(self._dub_wav, "lồng tiếng Việt"))
        self.btn_play_mix.clicked.connect(lambda: self._play_if_exists(self._final_mix_wav, "bản phối hoàn chỉnh"))
        self.btn_compare_ab.clicked.connect(self._play_ab_compare)
        self.btn_reset_def.clicked.connect(self._reset_defaults)
        self.btn_open_out.clicked.connect(self._open_result_folder)

        for i, b in enumerate((
            self.btn_play_orig, self.btn_play_voc, self.btn_play_bgm,
            self.btn_play_dub, self.btn_play_mix, self.btn_compare_ab,
            self.btn_reset_def, self.btn_open_out,
        )):
            b.setFixedHeight(30)
            p_grid.addWidget(b, i // 2, i % 2)
        g3l.addLayout(p_grid)
        lay.addWidget(g3)
        lay.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll)

    def _refresh_ready_label(self) -> None:
        chosen = self.separator.select_best_ready_model(str(self.cmb_mode.currentData() or "auto"), self._custom_model_name)
        if chosen:
            self.lbl_active_model.setText(f"● Model sẵn sàng: {chosen[0].name} ({chosen[0].arch})")
        else:
            self.lbl_active_model.setText("○ Chưa có model UVR ONNX sẵn sàng trong models/audio_sep")

    def _open_model_manager(self) -> None:
        from ui.widgets.ai_model_center_dialog import AIModelCenterDialog

        dlg = AIModelCenterDialog(models_root=self.models_root, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_model_name:
            self._custom_model_name = dlg.selected_model_name
            idx = self.cmb_mode.findData("custom")
            if idx >= 0:
                self.cmb_mode.setCurrentIndex(idx)
            self._refresh_ready_label()

    def current_options(self, preview_sec: float = 0.0) -> SeparationOptions:
        return SeparationOptions(
            mode=str(self.cmb_mode.currentData() or "auto"),
            custom_model_name=self._custom_model_name,
            auto_separate_vocals=self.chk_auto_sep.isChecked(),
            keep_bgm=self.chk_keep_bgm.isChecked(),
            prioritize_sfx=self.chk_prio_sfx.isChecked(),
            denoise_ai=self.chk_denoise.isChecked(),
            denoise_strength=int(self.sl_denoise_str.value()),
            dereverb_ai=self.chk_dereverb.isChecked(),
            dereverb_strength=int(self.sl_dereverb_str.value()),
            normalize_lufs=self.chk_lufs.isChecked(),
            anti_clipping=self.chk_limiter.isChecked(),
            auto_device=self.chk_auto_dev.isChecked(),
            device_mode=str(self.cmb_device_mode.currentData() or "auto_device"),
            export_stems=self.chk_export_stems.isChecked(),
            preview_duration_sec=preview_sec,
        )

    def _play_ab_compare(self) -> None:
        if not self._last_result:
            QMessageBox.information(self, "So sánh A/B", "Hãy chạy tách thử đoạn mẫu trước khi so sánh A/B.")
            return
        self._ab_toggle_after = not self._ab_toggle_after
        if self._ab_toggle_after:
            self.btn_compare_ab.setText(" So sánh A/B (Đang phát: Sau)")
            self.play_audio_requested.emit(self._last_result.clean_vocals_wav)
        else:
            self.btn_compare_ab.setText(" So sánh A/B (Đang phát: Gốc)")
            self.play_audio_requested.emit(self._last_result.original_audio)

    def set_separation_result(self, result: SeparationResult | None) -> None:
        self._last_result = result
        if result is not None:
            self.lbl_active_model.setText(
                f"● Đã tách: {result.model_used} ({result.device_used} · {result.duration_sec:.1f}s)"
            )

    def set_dub_tracks(self, dub_wav: Path | None, final_mix_wav: Path | None) -> None:
        self._dub_wav = dub_wav
        self._final_mix_wav = final_mix_wav

    def _play_if_exists(self, path: Path | None, label: str) -> None:
        if path and path.is_file():
            self.play_audio_requested.emit(path)
        else:
            QMessageBox.information(self, "Chưa có âm thanh", f"Chưa có file {label}. Hãy chạy bước tách âm hoặc lồng tiếng trước.")

    def _reset_defaults(self) -> None:
        self.sl_vi_voice.setValue(100)
        self.sl_orig_voice.setValue(0)
        self.sl_bgm.setValue(35)
        self.sl_master.setValue(100)
        self.chk_auto_sep.setChecked(True)
        self.chk_keep_bgm.setChecked(True)
        self.chk_prio_sfx.setChecked(True)
        self.chk_denoise.setChecked(True)
        self.chk_dereverb.setChecked(False)
        self.chk_lufs.setChecked(True)
        self.chk_limiter.setChecked(True)

    def _open_result_folder(self) -> None:
        if self._last_result and self._last_result.background_wav.parent.exists():
            if hasattr(os, "startfile"):
                os.startfile(str(self._last_result.background_wav.parent))  # type: ignore[attr-defined]
        else:
            QMessageBox.information(self, "Chưa có kết quả", "Hãy chạy tách âm thanh AI trước để mở thư mục kết quả.")
