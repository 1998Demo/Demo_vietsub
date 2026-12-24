from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.video_export_service import (
    EXPORT_PRESETS,
    ExportOptions,
    ExportVerificationReport,
    VideoExportService,
)
from ui.widgets.premium_ui_kit import GradientProgressBar


class _ExportWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)

    def __init__(self, svc: VideoExportService, opts: ExportOptions) -> None:
        super().__init__()
        self._svc = svc
        self._opts = opts

    def run(self) -> None:
        rep = self._svc.export_video(self._opts, on_progress=lambda p, m: self.progress.emit(p, m))
        self.finished.emit(rep)


class ExportVideoDialog(QDialog):
    """Cửa sổ Xuất Video tối giản (6 Preset, mặc định MP4 H.264 CRF 18 AAC 192k 48kHz + Hậu kiểm FFprobe)."""

    def __init__(
        self,
        input_video: Path | None = None,
        subtitle_path: Path | None = None,
        dub_audio_path: Path | None = None,
        default_out_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.svc = VideoExportService()
        self._live_threads: list[tuple[QThread, QObject]] = []
        self._subtitle_path = subtitle_path
        self._dub_audio_path = dub_audio_path

        self.setWindowTitle("Xuất Video — Demo98 VietSub Pro")
        self.setMinimumWidth(540)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        lbl_h = QLabel("<b style='font-size:18px;'>Xuất Video Hoàn Chỉnh</b><br>"
                       "<span style='color:#A6B0C3; font-size:12px;'>Mặc định: MP4 · H.264 CRF 18 · AAC 192kbps 48kHz · Tự động hậu kiểm FFprobe.</span>")
        lay.addWidget(lbl_h)

        form = QFormLayout()
        form.setSpacing(8)

        # Chọn video nguồn
        in_row = QHBoxLayout()
        self.edt_input = QLineEdit(str(input_video) if input_video else "")
        self.edt_input.setPlaceholderText("Chọn tệp video nguồn...")
        btn_in = QPushButton("Chọn...")
        btn_in.clicked.connect(self._pick_input)
        in_row.addWidget(self.edt_input, 1)
        in_row.addWidget(btn_in)
        form.addRow("Video nguồn:", in_row)

        # Tên file & thư mục lưu
        out_dir = Path(default_out_dir or "exports")
        stem = input_video.stem if input_video else "Demo98_Output"
        out_row = QHBoxLayout()
        self.edt_output = QLineEdit(str(out_dir / f"{stem}_vietsub.mp4"))
        btn_out = QPushButton("Lưu tại...")
        btn_out.clicked.connect(self._pick_output)
        out_row.addWidget(self.edt_output, 1)
        out_row.addWidget(btn_out)
        form.addRow("Tệp đầu ra:", out_row)

        # 6 Preset
        self.cmb_preset = QComboBox()
        for pid, pr in EXPORT_PRESETS.items():
            self.cmb_preset.addItem(pr.name, pid)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("Preset xuất:", self.cmb_preset)

        self.cmb_res = QComboBox()
        for lbl, val in [
            ("Theo nguồn (Khuyên dùng)", "source"),
            ("4K (3840×2160)", "3840x2160"),
            ("2K (2560×1440)", "2560x1440"),
            ("Full HD (1920×1080)", "1920x1080"),
            ("HD (1280×720)", "1280x720"),
            ("Video dọc 9:16 (1080×1920)", "1080x1920"),
        ]:
            self.cmb_res.addItem(lbl, val)
        form.addRow("Độ phân giải:", self.cmb_res)

        self.cmb_fps = QComboBox()
        for lbl, val in [("Theo nguồn (Khuyên dùng)", "source"), ("24 FPS", "24"), ("30 FPS", "30"), ("60 FPS", "60")]:
            self.cmb_fps.addItem(lbl, val)
        form.addRow("FPS:", self.cmb_fps)

        self.chk_hardsub = QCheckBox("Gắn phụ đề cứng trực tiếp lên video (HardSub Unicode)")
        self.chk_hardsub.setChecked(bool(subtitle_path))
        self.chk_gpu = QCheckBox("Tăng tốc phần cứng GPU (NVIDIA NVENC / QSV / AMF — tự động fallback CPU)")
        self.chk_gpu.setChecked(True)
        form.addRow("", self.chk_hardsub)
        form.addRow("", self.chk_gpu)
        lay.addLayout(form)

        # Khu vực cài đặt nâng cao thu gọn
        self.btn_adv = QPushButton("▸ Cài đặt nâng cao (Codec · CRF · Audio Bitrate · Sample Rate)")
        self.btn_adv.clicked.connect(self._toggle_adv)
        lay.addWidget(self.btn_adv)

        self.adv_frame = QFrame()
        self.adv_frame.setVisible(False)
        af = QFormLayout(self.adv_frame)
        self.cmb_codec = QComboBox()
        self.cmb_codec.addItem("H.264 (Tương thích cao nhất)", "h264")
        self.cmb_codec.addItem("H.265 / HEVC (Tiết kiệm dung lượng)", "hevc")
        self.spn_crf = QSpinBox()
        self.spn_crf.setRange(12, 32)
        self.spn_crf.setValue(18)
        self.cmb_abitrate = QComboBox()
        for b in ("128k", "192k", "256k", "320k"):
            self.cmb_abitrate.addItem(b, b)
        self.cmb_abitrate.setCurrentText("192k")
        self.cmb_sr = QComboBox()
        for sr in (44100, 48000):
            self.cmb_sr.addItem(f"{sr} Hz", sr)
        self.cmb_sr.setCurrentIndex(1)
        af.addRow("Video Codec:", self.cmb_codec)
        af.addRow("Chất lượng CRF (nhỏ = nét hơn):", self.spn_crf)
        af.addRow("Audio Bitrate:", self.cmb_abitrate)
        af.addRow("Sample Rate:", self.cmb_sr)
        lay.addWidget(self.adv_frame)

        self.bar_export = GradientProgressBar("#3478F6", "#22C7D9", height=8)
        self.bar_export.setVisible(False)
        self.lbl_status = QLabel("Sẵn sàng xuất video.")
        self.lbl_status.setStyleSheet("color: #A6B0C3; font-size: 12px;")
        lay.addWidget(self.bar_export)
        lay.addWidget(self.lbl_status)

        btns = QHBoxLayout()
        self.btn_export = QPushButton("Bắt đầu Xuất Video")
        self.btn_export.setProperty("primary", True)
        self.btn_export.setFixedHeight(40)
        self.btn_export.clicked.connect(self._start_export)
        btn_close = QPushButton("Đóng")
        btn_close.setFixedHeight(40)
        btn_close.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        btns.addWidget(self.btn_export)
        lay.addLayout(btns)

    def _toggle_adv(self) -> None:
        v = not self.adv_frame.isVisible()
        self.adv_frame.setVisible(v)
        self.btn_adv.setText(("▾ " if v else "▸ ") + "Cài đặt nâng cao (Codec · CRF · Audio Bitrate · Sample Rate)")

    def _on_preset_changed(self) -> None:
        pid = str(self.cmb_preset.currentData() or "source")
        pr = EXPORT_PRESETS.get(pid)
        if pr is None:
            return
        idx_r = self.cmb_res.findData(pr.resolution)
        if idx_r >= 0:
            self.cmb_res.setCurrentIndex(idx_r)
        self.spn_crf.setValue(pr.crf)
        self.cmb_abitrate.setCurrentText(pr.audio_bitrate)

    def _pick_input(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn video nguồn", "", "Video (*.mp4 *.mkv *.mov *.webm *.avi)")
        if p:
            self.edt_input.setText(p)
            self.edt_output.setText(str(Path("exports") / f"{Path(p).stem}_vietsub.mp4"))

    def _pick_output(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Lưu video đầu ra", self.edt_output.text(), "MP4 Video (*.mp4)")
        if p:
            self.edt_output.setText(p)

    def _start_export(self) -> None:
        in_p = Path(self.edt_input.text().strip())
        out_p = Path(self.edt_output.text().strip())
        if not in_p.is_file():
            QMessageBox.warning(self, "Thiếu video nguồn", "Vui lòng chọn tệp video nguồn hợp lệ trước khi xuất.")
            return
        opts = ExportOptions(
            input_video=in_p,
            output_path=out_p,
            preset_id=str(self.cmb_preset.currentData() or "source"),
            dub_audio_path=self._dub_audio_path,
            subtitle_path=self._subtitle_path,
            hardsub=self.chk_hardsub.isChecked(),
            use_gpu=self.chk_gpu.isChecked(),
            video_codec=str(self.cmb_codec.currentData() or "h264"),
            crf=int(self.spn_crf.value()),
            audio_bitrate=str(self.cmb_abitrate.currentData() or "192k"),
            sample_rate=int(self.cmb_sr.currentData() or 48000),
            resolution=str(self.cmb_res.currentData() or "source"),
            fps=str(self.cmb_fps.currentData() or "source"),
        )
        self.btn_export.setEnabled(False)
        self.bar_export.setVisible(True)
        self.bar_export.set_value(5.0)
        self.bar_export.set_shimmer(True)

        th = QThread()
        worker = _ExportWorker(self.svc, opts)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[ExportVerificationReport] = []

        def _prog(pct: int, msg: str) -> None:
            self.bar_export.set_value(float(pct))
            self.lbl_status.setText(f"{msg} ({pct}%)")

        def _done(rep: ExportVerificationReport) -> None:
            holder.append(rep)
            if th.isRunning():
                th.quit()

        def _th_done() -> None:
            self._live_threads = [x for x in self._live_threads if x[0] is not th]
            worker.deleteLater()
            th.deleteLater()
            self.btn_export.setEnabled(True)
            self.bar_export.set_shimmer(False)
            rep = holder[0] if holder else ExportVerificationReport(ok=False, output_path=str(out_p), error="Xuất video bị gián đoạn.")
            if rep.ok:
                self.bar_export.set_value(100.0)
                msg = (
                    f"Xuất video & hậu kiểm FFprobe thành công!\n"
                    f"• Tệp: {rep.output_path}\n"
                    f"• Độ phân giải: {rep.width}×{rep.height} · Thời lượng: {rep.duration_sec:.2f}s\n"
                    f"• Bộ mã hóa: {rep.encoder_used} · Âm thanh: {'Có' if rep.has_audio else 'Không'}"
                )
                QMessageBox.information(self, "Xuất video thành công", msg)
                self.accept()
            else:
                QMessageBox.warning(self, "Lỗi xuất video", rep.error)

        worker.progress.connect(_prog)
        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()
