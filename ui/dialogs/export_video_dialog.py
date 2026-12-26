from __future__ import annotations

from pathlib import Path
from typing import Any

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
    """Hộp thiết lập Xuất Video / Công đoạn 07 Render (§10):
    - KHÔNG hiển thị trường 'Video nguồn' trong hộp thiết lập xuất.
    - Đầy đủ: Tên video, Thư mục xuất, Độ phân giải (Gốc / 720p / 1080p / 1440p / 2160p / Tùy chỉnh),
      FPS (Gốc / 24 / 25 / 30 / 50 / 60), Codec, Bitrate, Chất lượng (CRF), Thiết bị mã hóa (GPU/CPU).
    - Tự động chạy kiểm tra tiền Render 10 tiêu chí + hậu kiểm FFprobe sau khi xuất.
    """

    render_progress_changed = Signal(int, str)
    render_finished = Signal(object)

    def __init__(
        self,
        input_video: Path | None = None,
        subtitle_path: Path | None = None,
        dub_audio_path: Path | None = None,
        default_out_dir: Path | None = None,
        segments: list[Any] | None = None,
        video_duration_ms: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.svc = VideoExportService()
        self._live_threads: list[tuple[QThread, QObject]] = []
        self._input_video: Path | None = Path(input_video) if input_video else None
        self._subtitle_path = subtitle_path
        self._dub_audio_path = dub_audio_path
        self._segments = list(segments or [])
        self._video_duration_ms = int(video_duration_ms or 0)

        self.setWindowTitle("Render Video — DM Tool")
        self.setMinimumWidth(540)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        lbl_h = QLabel(
            "<b style='font-size:18px; color:#F5F6FA;'>Công đoạn 07 · Render Video</b><br>"
            "<span style='color:#A0A3B1; font-size:12px;'>"
            "Sử dụng dữ liệu mới nhất trên Timeline · Kiểm tra an toàn tiền xuất & hậu kiểm FFprobe."
            "</span>"
        )
        lay.addWidget(lbl_h)

        form = QFormLayout()
        form.setSpacing(8)

        # 1. Tên video (KHÔNG hiển thị trường Video nguồn theo §10)
        stem = self._input_video.stem if self._input_video else "DM_Tool_Output"
        self.edt_video_name = QLineEdit(f"{stem}_vietsub.mp4")
        self.edt_video_name.setPlaceholderText("Nhập tên tệp video đầu ra...")
        form.addRow("Tên video:", self.edt_video_name)

        # 2. Thư mục xuất
        out_dir = Path(default_out_dir or "exports")
        dir_row = QHBoxLayout()
        self.edt_output_dir = QLineEdit(str(out_dir))
        btn_dir = QPushButton("Chọn thư mục...")
        btn_dir.clicked.connect(self._pick_output_dir)
        dir_row.addWidget(self.edt_output_dir, 1)
        dir_row.addWidget(btn_dir)
        form.addRow("Thư mục xuất:", dir_row)

        # 3. Preset xuất
        self.cmb_preset = QComboBox()
        for pid, pr in EXPORT_PRESETS.items():
            self.cmb_preset.addItem(pr.name, pid)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("Preset nhanh:", self.cmb_preset)

        # 4. Độ phân giải (Gốc / 720p / 1080p / 1440p / 2160p / Tùy chỉnh)
        self.cmb_res = QComboBox()
        for lbl, val in [
            ("Độ phân giải gốc (Khuyên dùng)", "source"),
            ("720p (1280×720)", "1280x720"),
            ("1080p (1920×1080)", "1920x1080"),
            ("1440p / 2K (2560×1440)", "2560x1440"),
            ("2160p / 4K (3840×2160)", "3840x2160"),
            ("Video dọc 9:16 (1080×1920)", "1080x1920"),
            ("Độ phân giải tùy chỉnh...", "custom"),
        ]:
            self.cmb_res.addItem(lbl, val)
        self.cmb_res.currentIndexChanged.connect(self._on_res_changed)
        form.addRow("Độ phân giải:", self.cmb_res)

        self.custom_res_wrap = QWidget()
        crl = QHBoxLayout(self.custom_res_wrap)
        crl.setContentsMargins(0, 0, 0, 0)
        self.spn_custom_w = QSpinBox()
        self.spn_custom_w.setRange(256, 7680)
        self.spn_custom_w.setSingleStep(2)
        self.spn_custom_w.setValue(1080)
        self.spn_custom_h = QSpinBox()
        self.spn_custom_h.setRange(256, 7680)
        self.spn_custom_h.setSingleStep(2)
        self.spn_custom_h.setValue(1920)
        crl.addWidget(QLabel("Rộng:"))
        crl.addWidget(self.spn_custom_w)
        crl.addWidget(QLabel("× Cao:"))
        crl.addWidget(self.spn_custom_h)
        self.custom_res_wrap.setVisible(False)
        form.addRow("Tùy chỉnh W×H:", self.custom_res_wrap)

        # 5. FPS (Gốc / 24 / 25 / 30 / 50 / 60)
        self.cmb_fps = QComboBox()
        for lbl, val in [
            ("FPS gốc (Khuyên dùng)", "source"),
            ("24 FPS", "24"),
            ("25 FPS", "25"),
            ("30 FPS", "30"),
            ("50 FPS", "50"),
            ("60 FPS", "60"),
        ]:
            self.cmb_fps.addItem(lbl, val)
        form.addRow("Tốc độ khung hình (FPS):", self.cmb_fps)

        # 6. Thiết bị mã hóa (GPU / CPU)
        self.cmb_device = QComboBox()
        self.cmb_device.addItem("GPU tăng tốc phần cứng (NVENC / QSV / AMF — tự fallback CPU)", True)
        self.cmb_device.addItem("CPU (libx264 / libx265 — ổn định tối đa)", False)
        form.addRow("Thiết bị mã hóa:", self.cmb_device)

        self.cmb_sub_mode = QComboBox()
        self.cmb_sub_mode.addItem("Video có phụ đề gắn cứng (HardSub giữ định dạng)", "hardsub")
        self.cmb_sub_mode.addItem("Video không phụ đề (NoSub)", "nosub")
        self.cmb_sub_mode.addItem("Video có subtitle track bật tắt (SoftSub)", "softsub")
        self.cmb_sub_mode.setCurrentIndex(0 if subtitle_path else 1)
        form.addRow("Chế độ phụ đề:", self.cmb_sub_mode)

        # Chọn Track phụ đề & Track âm thanh muốn xuất (§14 — không bắt buộc TTS khi xuất Vietsub!)
        self.cmb_sub_track = QComboBox()
        self.cmb_sub_track.addItem("Track S2 — Phụ đề dịch (Vietsub)", "S2")
        self.cmb_sub_track.addItem("Track S1 — Phụ đề gốc", "S1")
        self.cmb_sub_track.addItem("Song ngữ (S1 + S2)", "bilingual")
        self.cmb_sub_track.addItem("Không xuất phụ đề", "none")
        form.addRow("Track phụ đề xuất:", self.cmb_sub_track)

        aud_row = QHBoxLayout()
        self.chk_inc_dub = QCheckBox("Giọng lồng tiếng AI (A1)")
        self.chk_inc_dub.setChecked(bool(dub_audio_path and Path(dub_audio_path).is_file()))
        self.chk_inc_orig = QCheckBox("Âm thanh gốc (A2)")
        self.chk_inc_orig.setChecked(True)
        self.chk_inc_bgm = QCheckBox("Nhạc nền (A3)")
        self.chk_inc_bgm.setChecked(False)
        aud_row.addWidget(self.chk_inc_dub)
        aud_row.addWidget(self.chk_inc_orig)
        aud_row.addWidget(self.chk_inc_bgm)
        form.addRow("Track âm thanh xuất:", aud_row)

        # Xuất kèm tệp độc lập (§12)
        side_row1 = QHBoxLayout()
        self.chk_exp_orig_srt = QCheckBox("SRT gốc")
        self.chk_exp_vi_srt = QCheckBox("SRT dịch")
        self.chk_exp_ass = QCheckBox("ASS định dạng")
        side_row1.addWidget(self.chk_exp_orig_srt)
        side_row1.addWidget(self.chk_exp_vi_srt)
        side_row1.addWidget(self.chk_exp_ass)
        form.addRow("Xuất kèm phụ đề:", side_row1)

        side_row2 = QHBoxLayout()
        self.chk_exp_ai_aud = QCheckBox("Audio giọng AI")
        self.chk_exp_orig_aud = QCheckBox("Audio gốc")
        self.chk_exp_tl_json = QCheckBox("Timeline JSON")
        side_row2.addWidget(self.chk_exp_ai_aud)
        side_row2.addWidget(self.chk_exp_orig_aud)
        side_row2.addWidget(self.chk_exp_tl_json)
        form.addRow("Xuất kèm tài nguyên:", side_row2)
        lay.addLayout(form)

        # Cài đặt Codec / Bitrate / Chất lượng
        self.btn_adv = QPushButton("▸ Codec · Bitrate · Chất lượng (CRF) · Sample Rate")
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
        af.addRow("Codec khả dụng:", self.cmb_codec)
        af.addRow("Chất lượng CRF (nhỏ = nét hơn):", self.spn_crf)
        af.addRow("Bitrate âm thanh:", self.cmb_abitrate)
        af.addRow("Sample Rate:", self.cmb_sr)
        lay.addWidget(self.adv_frame)

        self.bar_export = GradientProgressBar("#FF1744", "#FF365F", height=8)
        self.bar_export.setVisible(False)
        self.lbl_status = QLabel("Sẵn sàng kiểm tra tiền Render và xuất video.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #A0A3B1; font-size: 12px;")
        lay.addWidget(self.bar_export)
        lay.addWidget(self.lbl_status)

        btns = QHBoxLayout()
        self.btn_export = QPushButton("Render video")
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
        self.btn_adv.setText(("▾ " if v else "▸ ") + "Codec · Bitrate · Chất lượng (CRF) · Sample Rate")

    def _on_res_changed(self) -> None:
        self.custom_res_wrap.setVisible(str(self.cmb_res.currentData() or "") == "custom")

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

    def _pick_output_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất video", self.edt_output_dir.text())
        if d:
            self.edt_output_dir.setText(d)

    def _resolved_resolution(self) -> str:
        val = str(self.cmb_res.currentData() or "source")
        if val == "custom":
            w = int(self.spn_custom_w.value())
            h = int(self.spn_custom_h.value())
            return f"{w - (w % 2)}x{h - (h % 2)}"
        return val

    def _start_export(self) -> None:
        if self._input_video is None or not self._input_video.is_file():
            QMessageBox.warning(self, "Chưa có video", "Không tìm thấy tệp video đang chỉnh sửa để Render.")
            return

        out_dir = Path(self.edt_output_dir.text().strip() or "exports")
        ok_name, resolved_out, name_err = VideoExportService.normalize_export_filename(
            self.edt_video_name.text(),
            ext="mp4",
            target_dir=out_dir,
            source_video=self._input_video,
        )
        if not ok_name or not isinstance(resolved_out, Path):
            QMessageBox.warning(self, "Tên tệp không hợp lệ", name_err or "Vui lòng kiểm tra lại tên video.")
            return

        sub_mode = str(self.cmb_sub_mode.currentData() or "hardsub")
        sub_track = str(self.cmb_sub_track.currentData() or "S2")
        if sub_track == "none":
            sub_mode = "nosub"
        inc_dub = self.chk_inc_dub.isChecked()
        opts = ExportOptions(
            input_video=self._input_video,
            output_path=resolved_out,
            preset_id=str(self.cmb_preset.currentData() or "source"),
            dub_audio_path=(self._dub_audio_path if inc_dub else None),
            subtitle_path=(self._subtitle_path if sub_mode != "nosub" else None),
            hardsub=(sub_mode == "hardsub"),
            subtitle_embed_mode=sub_mode,
            subtitle_track_choice=sub_track,
            include_dub_audio=inc_dub,
            include_original_audio=self.chk_inc_orig.isChecked(),
            include_bgm=self.chk_inc_bgm.isChecked(),
            export_orig_srt=self.chk_exp_orig_srt.isChecked(),
            export_vi_srt=self.chk_exp_vi_srt.isChecked(),
            export_styled_ass=self.chk_exp_ass.isChecked(),
            export_ai_audio=self.chk_exp_ai_aud.isChecked(),
            export_orig_audio=self.chk_exp_orig_aud.isChecked(),
            export_timeline_json=self.chk_exp_tl_json.isChecked(),
            segments=list(self._segments),
            use_gpu=bool(self.cmb_device.currentData()),
            video_codec=str(self.cmb_codec.currentData() or "h264"),
            crf=int(self.spn_crf.value()),
            audio_bitrate=str(self.cmb_abitrate.currentData() or "192k"),
            sample_rate=int(self.cmb_sr.currentData() or 48000),
            resolution=self._resolved_resolution(),
            fps=str(self.cmb_fps.currentData() or "source"),
        )

        # Kiểm tra an toàn tiền Render 10 tiêu chí (§10)
        ok_pre, block_errs, warn_list = self.svc.preflight_render_check(
            opts,
            segments=self._segments if self._segments else None,
            video_duration_ms=self._video_duration_ms,
        )
        if not ok_pre:
            QMessageBox.critical(
                self,
                "Không thể Render — Còn lỗi nghiêm trọng",
                "Vui lòng xử lý các lỗi bắt buộc sau trước khi xuất video:\n\n• " + "\n• ".join(block_errs),
            )
            return
        if warn_list:
            ans = QMessageBox.question(
                self,
                "Cảnh báo chất lượng trước khi Render",
                "Phát hiện cảnh báo chất lượng:\n\n• " + "\n• ".join(warn_list) + "\n\nBạn vẫn muốn tiếp tục Render?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        self.btn_export.setEnabled(False)
        self.bar_export.setVisible(True)
        self.bar_export.set_value(2.0)
        self.bar_export.set_shimmer(True)

        th = QThread()
        worker = _ExportWorker(self.svc, opts)
        worker.moveToThread(th)
        th.started.connect(worker.run)
        holder: list[ExportVerificationReport] = []

        def _prog(pct: int, msg: str) -> None:
            self.bar_export.set_value(float(pct))
            self.lbl_status.setText(f"{msg} ({pct}%)")
            self.render_progress_changed.emit(int(pct), str(msg))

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
            rep = holder[0] if holder else ExportVerificationReport(ok=False, output_path=str(resolved_out), error="Xuất video bị gián đoạn.")
            self.render_finished.emit(rep)
            if rep.ok:
                self.bar_export.set_value(100.0)
                msg = (
                    f"Render & hậu kiểm FFprobe thành công!\n"
                    f"• Tệp: {rep.output_path}\n"
                    f"• Độ phân giải: {rep.width}×{rep.height} · Thời lượng: {rep.duration_sec:.2f}s\n"
                    f"• Bộ mã hóa: {rep.encoder_used} · Âm thanh: {'Có' if rep.has_audio else 'Không'}"
                )
                if rep.warnings:
                    msg += "\n• Lưu ý: " + "; ".join(rep.warnings)
                self.lbl_status.setText("Render hoàn tất và đã xác nhận bằng FFprobe!")
                QMessageBox.information(self, "Render video thành công", msg)
            else:
                self.lbl_status.setText(f"Lỗi xuất video: {rep.error}")
                QMessageBox.critical(self, "Lỗi Render video", rep.error or "Không thể xuất video.")

        worker.progress.connect(_prog)
        worker.finished.connect(_done)
        th.finished.connect(_th_done)
        self._live_threads.append((th, worker))
        th.start()
