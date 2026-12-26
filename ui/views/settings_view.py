from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from connectors.browser.tos_guard import WEB_SESSION_TOS_WARNING
from core.branding import get_branding
from core.config_manager import ConfigManager
from core.gpu_acceleration import (
    GPU_PERF_MODES,
    GPUAccelerationConfig,
    NvidiaTelemetry,
    build_vram_optimized_profile,
    probe_nvidia_gpu_telemetry,
)
from core.resource_manager import load_app_version
from ui.theme import ThemeAppearanceConfig, get_theme_manager
from ui.widgets.google_ai_settings_panel import GoogleAISettingsPanel
from ui.widgets.system_perf_panel import SystemPerformancePanel


class _GPUProbeWorker(QObject):
    done = Signal(object)

    def __init__(self, ffmpeg_path: str) -> None:
        super().__init__()
        self._ff = ffmpeg_path

    def run(self) -> None:
        tel = probe_nvidia_gpu_telemetry(ffmpeg_path=self._ff, check_nvenc=True)
        self.done.emit(tel)


class SettingsView(QWidget):
    """Màn hình Cài đặt: giao diện, Hiệu ứng giao diện (Gradient/Glass), GPU/CPU, khớp thời lượng, phiên web."""

    def __init__(
        self,
        config: ConfigManager,
        on_theme_changed: Callable[[str], None],
        on_settings_saved: Callable[[], None],
        on_clear_cache: Callable[[], int],
        on_appearance_changed: Callable[[ThemeAppearanceConfig], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.on_theme_changed = on_theme_changed
        self.on_settings_saved = on_settings_saved
        self.on_clear_cache = on_clear_cache
        self.on_appearance_changed = on_appearance_changed
        self._syncing_ui = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        layout.addWidget(QLabel("<h2>Cài đặt Ứng dụng</h2>"))

        # ===== 1. NHÓM GIAO DIỆN & TÀI NGUYÊN =====
        grp_gen = QGroupBox("Giao diện & Tài nguyên")
        form_gen = QFormLayout(grp_gen)

        self.theme_combo = QComboBox()
        for tok in get_theme_manager().list_themes():
            self.theme_combo.addItem(tok.name, tok.id)
        idx_t = self.theme_combo.findData(self.config.get("theme", "dark"))
        if idx_t >= 0:
            self.theme_combo.setCurrentIndex(idx_t)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)

        self.compute_combo = QComboBox()
        self.compute_combo.addItem("GPU (Khóa tối đa 1 model local / lần — an toàn 4 GB VRAM)", "gpu")
        self.compute_combo.addItem("CPU (Tiết kiệm VRAM, chạy ổn định mọi máy)", "cpu")
        idx_c = self.compute_combo.findData(self.config.get("compute_mode", "gpu"))
        if idx_c >= 0:
            self.compute_combo.setCurrentIndex(idx_c)

        self.ffmpeg_edit = QLineEdit(str(self.config.get("ffmpeg_path", "ffmpeg")))

        form_gen.addRow("Chủ đề giao diện:", self.theme_combo)
        form_gen.addRow("Chế độ tính toán model local:", self.compute_combo)
        form_gen.addRow("Đường dẫn FFmpeg:", self.ffmpeg_edit)
        layout.addWidget(grp_gen)

        # ===== 1B. HIỆU NĂNG & TĂNG TỐC GPU (NVIDIA CUDA · NVENC · NVDEC) =====
        self._gpu_threads: list[tuple[QThread, QObject]] = []
        grp_gpu = QGroupBox("Hiệu năng & Tăng tốc GPU (NVIDIA Hardware Acceleration)")
        gpu_lay = QVBoxLayout(grp_gpu)
        gpu_lay.setSpacing(8)

        self.lbl_gpu_telemetry = QLabel("Đang quét thông số NVIDIA GPU / NVENC / VRAM ở luồng nền...")
        self.lbl_gpu_telemetry.setWordWrap(True)
        self.lbl_gpu_telemetry.setStyleSheet("color: #D4D4D8; font-size: 12px;")
        gpu_lay.addWidget(self.lbl_gpu_telemetry)

        gpu_mode_row = QHBoxLayout()
        gpu_mode_row.addWidget(QLabel("Chế độ hiệu năng GPU:"))
        gcfg = GPUAccelerationConfig.from_config(self.config)
        self.cmb_gpu_perf = QComboBox()
        for code, lbl in GPU_PERF_MODES:
            self.cmb_gpu_perf.addItem(lbl, code)
        idx_gp = self.cmb_gpu_perf.findData(gcfg.perf_mode)
        if idx_gp >= 0:
            self.cmb_gpu_perf.setCurrentIndex(idx_gp)
        gpu_mode_row.addWidget(self.cmb_gpu_perf, 1)

        self.btn_refresh_gpu = QPushButton("Làm mới thông số GPU")
        self.btn_refresh_gpu.clicked.connect(self.refresh_gpu_telemetry_async)
        gpu_mode_row.addWidget(self.btn_refresh_gpu)
        gpu_lay.addLayout(gpu_mode_row)

        self.chk_hw_accel = QCheckBox("Tự động tăng tốc phần cứng")
        self.chk_hw_accel.setChecked(gcfg.hw_accel_enabled)
        self.chk_prefer_nv = QCheckBox("Ưu tiên NVIDIA GPU")
        self.chk_prefer_nv.setChecked(gcfg.prefer_nvidia)
        self.chk_gui_accel = QCheckBox("Tăng tốc giao diện (Qt6 RHI/D3D11)")
        self.chk_gui_accel.setChecked(gcfg.gpu_gui_accel)
        self.chk_splash_accel = QCheckBox("Tăng tốc trình khởi động (Texture Cache 60 FPS)")
        self.chk_splash_accel.setChecked(gcfg.gpu_splash_accel)
        self.chk_ai_accel = QCheckBox("Tăng tốc xử lý AI (CUDA/ONNX)")
        self.chk_ai_accel.setChecked(gcfg.gpu_ai_accel)
        self.chk_nvenc_ren = QCheckBox("Tăng tốc render video NVENC")
        self.chk_nvenc_ren.setChecked(gcfg.gpu_nvenc_render)
        self.chk_vram_opt = QCheckBox("Tự động tối ưu VRAM")
        self.chk_vram_opt.setChecked(gcfg.gpu_auto_vram_opt)
        self.chk_cpu_fb = QCheckBox("Tự động chuyển CPU khi GPU lỗi")
        self.chk_cpu_fb.setChecked(gcfg.gpu_auto_cpu_fallback)
        self.chk_auto_unload = QCheckBox("Giải phóng bộ nhớ GPU giữa các công đoạn")
        self.chk_auto_unload.setChecked(gcfg.gpu_auto_unload)

        gpu_grid = QGridLayout()
        gpu_grid.setSpacing(4)
        for i, cb in enumerate((
            self.chk_hw_accel, self.chk_prefer_nv, self.chk_gui_accel,
            self.chk_splash_accel, self.chk_ai_accel, self.chk_nvenc_ren,
            self.chk_vram_opt, self.chk_cpu_fb, self.chk_auto_unload,
        )):
            gpu_grid.addWidget(cb, i // 3, i % 3)
        gpu_lay.addLayout(gpu_grid)
        layout.addWidget(grp_gpu)

        # ===== 1B-2. BẢNG GIÁM SÁT HIỆU NĂNG HỆ THỐNG TRỰC TIẾP (THU GỌN · §16) =====
        self.perf_panel = SystemPerformancePanel(
            ffmpeg_path=str(self.config.get("ffmpeg_path", "ffmpeg")),
            data_root=self.config.data_root,
            on_clear_cache=self.on_clear_cache,
            start_expanded=False,
            compact=False,
            parent=self,
        )
        self.perf_panel.resource_mode_changed.connect(lambda m: self.config.set("resource_perf_mode", m, save=True))
        self.perf_panel.preview_quality_changed.connect(lambda q: self.config.set("preview_quality_mode", q, save=True))
        layout.addWidget(self.perf_panel)

        # ===== 1C. TÀI KHOẢN GOOGLE & GEMINI AI (OAUTH 2.0 PKCE · API KEY MANAGER · AUTO DIAGNOSTIC) =====
        self.google_ai_panel = GoogleAISettingsPanel(self.config, parent=self)
        self.google_ai_panel.config_synced.connect(self.on_settings_saved)
        layout.addWidget(self.google_ai_panel)

        # ===== 2. NHÓM HIỆU ỨNG GIAO DIỆN (DYNAMIC GRADIENT & GLASSMORPHISM) =====
        grp_fx = QGroupBox("Hiệu ứng giao diện (Dynamic Gradient & Glassmorphism)")
        form_fx = QFormLayout(grp_fx)
        form_fx.setSpacing(8)

        ap = ThemeAppearanceConfig.from_config(self.config)

        self.style_mode_combo = QComboBox()
        self.style_mode_combo.addItem("Solid Dark — Nền đen đơn sắc", "solid_dark")
        self.style_mode_combo.addItem("Gradient Dark — Nền chuyển sắc hiện đại (Mặc định)", "gradient_dark")
        self.style_mode_combo.addItem("Glass Dark — Nền chuyển sắc kết hợp kính mờ", "glass_dark")
        idx_m = self.style_mode_combo.findData(ap.style_mode)
        if idx_m >= 0:
            self.style_mode_combo.setCurrentIndex(idx_m)
        self.style_mode_combo.currentIndexChanged.connect(self._on_style_mode_selected)

        self.chk_gradient = QCheckBox("Bật nền Gradient đa lớp (Linear + Radial Ambient Glow)")
        self.chk_gradient.setChecked(ap.gradient_enabled)
        self.chk_gradient.toggled.connect(self._emit_live_appearance)

        self.sl_grad_intensity, self.lbl_grad_intensity, row_grad = self._make_slider_row(0, 100, ap.gradient_intensity, "%")
        self.sl_glow_intensity, self.lbl_glow_intensity, row_glow = self._make_slider_row(0, 100, ap.glow_intensity, "%")
        self.sl_panel_opacity, self.lbl_panel_opacity, row_opacity = self._make_slider_row(80, 100, ap.panel_opacity, "%")

        self.chk_glass = QCheckBox("Bật hiệu ứng kính mờ (Glassmorphism bán trong suốt cho Sidebar, Panel, Card)")
        self.chk_glass.setChecked(ap.glass_enabled)
        self.chk_glass.toggled.connect(self._emit_live_appearance)

        self.chk_bg_motion = QCheckBox("Bật chuyển động ánh sáng nền nhẹ (tắt mặc định để tiết kiệm CPU)")
        self.chk_bg_motion.setChecked(ap.bg_motion_enabled)
        self.chk_bg_motion.toggled.connect(self._emit_live_appearance)

        self.chk_reduced_motion = QCheckBox("Chế độ giảm chuyển động (Reduced Motion)")
        self.chk_reduced_motion.setChecked(ap.reduced_motion)
        self.chk_reduced_motion.toggled.connect(self._emit_live_appearance)

        btn_reset_fx = QPushButton("Khôi phục mặc định hiệu ứng")
        btn_reset_fx.clicked.connect(self._reset_appearance_defaults)

        form_fx.addRow("Phong cách nền:", self.style_mode_combo)
        form_fx.addRow("", self.chk_gradient)
        form_fx.addRow("Cường độ Gradient:", row_grad)
        form_fx.addRow("Cường độ ánh sáng Glow:", row_glow)
        form_fx.addRow("Độ trong suốt Panel:", row_opacity)
        form_fx.addRow("", self.chk_glass)
        form_fx.addRow("", self.chk_bg_motion)
        form_fx.addRow("", self.chk_reduced_motion)
        form_fx.addRow("", btn_reset_fx)
        layout.addWidget(grp_fx)

        # ===== 3. NHÓM DỊCH & TTS =====
        grp_pipe = QGroupBox("Dịch theo lô & Khớp thời lượng TTS")
        form_pipe = QFormLayout(grp_pipe)

        self.batch_spin = QSpinBox()
        self.batch_spin.setRange(1, 100)
        self.batch_spin.setValue(int(self.config.get("translate_batch_size", 15)))

        self.context_spin = QSpinBox()
        self.context_spin.setRange(0, 10)
        self.context_spin.setValue(int(self.config.get("translate_context_window", 3)))

        self.speed_min_spin = QDoubleSpinBox()
        self.speed_min_spin.setRange(0.5, 1.0)
        self.speed_min_spin.setSingleStep(0.05)
        self.speed_min_spin.setValue(float(self.config.get("tts_speed_min", 0.85)))

        self.speed_max_spin = QDoubleSpinBox()
        self.speed_max_spin.setRange(1.0, 2.5)
        self.speed_max_spin.setSingleStep(0.05)
        self.speed_max_spin.setValue(float(self.config.get("tts_speed_max", 1.35)))

        form_pipe.addRow("Số dòng mỗi lô dịch:", self.batch_spin)
        form_pipe.addRow("Số dòng ngữ cảnh trước/sau:", self.context_spin)
        form_pipe.addRow("Tốc độ khớp phụ đề tối thiểu:", self.speed_min_spin)
        form_pipe.addRow("Tốc độ khớp phụ đề tối đa:", self.speed_max_spin)
        layout.addWidget(grp_pipe)

        # ===== 4. NHÓM CHẾ ĐỘ PHIÊN WEB =====
        grp_web = QGroupBox("Chế độ phiên web không qua API (Nâng cao — Mặc định TẮT)")
        web_layout = QVBoxLayout(grp_web)
        self.web_session_chk = QCheckBox("Bật chế độ dùng phiên web (có nguy cơ vi phạm điều khoản dịch vụ)")
        self.web_session_chk.setChecked(bool(self.config.get("web_session_mode_enabled", False)))
        self.web_session_chk.toggled.connect(self._on_web_session_toggled)
        web_layout.addWidget(self.web_session_chk)
        layout.addWidget(grp_web)

        # ===== 5. GIỚI THIỆU & CẬP NHẬT PHẦN MỀM =====
        vinfo = load_app_version(self.config.root_dir)
        brand = get_branding()
        grp_about = QGroupBox(f"Giới thiệu & Cập nhật {brand.app_name}")
        ab_lay = QVBoxLayout(grp_about)
        ab_lay.addWidget(
            QLabel(
                f"<b>{brand.app_name} v{vinfo.get('version', '2.4.0')}</b> — {brand.slogan}<br>"
                f"<span style='color:#A1A1AA;'>Nhà phát triển: {brand.developer} · Kênh: {vinfo.get('channel', 'stable')} · Phát hành: {vinfo.get('release_date', '—')}</span>"
            )
        )
        self.chk_auto_check_upd = QCheckBox("Tự động kiểm tra bản cập nhật mới khi khởi động ứng dụng")
        self.chk_auto_check_upd.setChecked(bool(self.config.get("auto_check_update_on_startup", True)))
        ab_lay.addWidget(self.chk_auto_check_upd)
        layout.addWidget(grp_about)

        # Nút thao tác
        btn_row = QHBoxLayout()
        btn_clear_cache = QPushButton("Xóa cache âm thanh TTS")
        btn_clear_cache.clicked.connect(self._clear_cache)
        btn_save = QPushButton("Lưu cài đặt")
        btn_save.setProperty("primary", True)
        btn_save.clicked.connect(self._save)
        btn_row.addWidget(btn_clear_cache)
        btn_row.addStretch()
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)
        layout.addStretch()

    def _make_slider_row(self, lo: int, hi: int, val: int, suffix: str) -> tuple[QSlider, QLabel, QWidget]:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(val)
        lbl = QLabel(f"{val}{suffix}")
        lbl.setFixedWidth(44)
        lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sl.valueChanged.connect(lambda v, l=lbl, s=suffix: (l.setText(f"{v}{s}"), self._emit_live_appearance()))
        row.addWidget(sl, 1)
        row.addWidget(lbl)
        return sl, lbl, wrap

    def current_appearance(self) -> ThemeAppearanceConfig:
        return ThemeAppearanceConfig(
            style_mode=str(self.style_mode_combo.currentData() or "gradient_dark"),
            gradient_enabled=self.chk_gradient.isChecked(),
            gradient_intensity=int(self.sl_grad_intensity.value()),
            glow_intensity=int(self.sl_glow_intensity.value()),
            panel_opacity=int(self.sl_panel_opacity.value()),
            glass_enabled=self.chk_glass.isChecked(),
            bg_motion_enabled=self.chk_bg_motion.isChecked(),
            reduced_motion=self.chk_reduced_motion.isChecked(),
        )

    def _on_theme_combo_changed(self) -> None:
        if self._syncing_ui:
            return
        theme = str(self.theme_combo.currentData() or "dark")
        self.config.set("theme", theme, save=True)
        self.on_theme_changed(theme)

    def _on_style_mode_selected(self) -> None:
        if self._syncing_ui:
            return
        mode = str(self.style_mode_combo.currentData() or "gradient_dark")
        self._syncing_ui = True
        try:
            if mode == "solid_dark":
                self.chk_gradient.setChecked(False)
                self.chk_glass.setChecked(False)
                self.sl_panel_opacity.setValue(100)
            elif mode == "gradient_dark":
                self.chk_gradient.setChecked(True)
                self.chk_glass.setChecked(False)
                self.sl_grad_intensity.setValue(75)
                self.sl_glow_intensity.setValue(65)
                self.sl_panel_opacity.setValue(92)
            elif mode == "glass_dark":
                self.chk_gradient.setChecked(True)
                self.chk_glass.setChecked(True)
                self.sl_grad_intensity.setValue(85)
                self.sl_glow_intensity.setValue(78)
                self.sl_panel_opacity.setValue(86)
        finally:
            self._syncing_ui = False
        self._emit_live_appearance()

    def _emit_live_appearance(self, *_args) -> None:
        if self._syncing_ui:
            return
        ap = self.current_appearance()
        ap.save_to_config(self.config, save=True)
        if self.on_appearance_changed is not None:
            self.on_appearance_changed(ap)

    def _reset_appearance_defaults(self) -> None:
        ap = ThemeAppearanceConfig.defaults()
        self._syncing_ui = True
        try:
            idx = self.style_mode_combo.findData(ap.style_mode)
            if idx >= 0:
                self.style_mode_combo.setCurrentIndex(idx)
            self.chk_gradient.setChecked(ap.gradient_enabled)
            self.sl_grad_intensity.setValue(ap.gradient_intensity)
            self.sl_glow_intensity.setValue(ap.glow_intensity)
            self.sl_panel_opacity.setValue(ap.panel_opacity)
            self.chk_glass.setChecked(ap.glass_enabled)
            self.chk_bg_motion.setChecked(ap.bg_motion_enabled)
            self.chk_reduced_motion.setChecked(ap.reduced_motion)
        finally:
            self._syncing_ui = False
        self._emit_live_appearance()

    def _on_web_session_toggled(self, checked: bool) -> None:
        if not checked:
            return
        ans = QMessageBox.warning(
            self,
            "Cảnh báo điều khoản dịch vụ",
            WEB_SESSION_TOS_WARNING,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            self.web_session_chk.blockSignals(True)
            self.web_session_chk.setChecked(False)
            self.web_session_chk.blockSignals(False)

    def _clear_cache(self) -> None:
        removed = self.on_clear_cache()
        QMessageBox.information(self, "Đã dọn cache", f"Đã xóa {removed} tệp âm thanh trong bộ nhớ đệm.")

    def refresh_gpu_telemetry_async(self) -> None:
        """Đọc thông số NVIDIA GPU / NVENC / VRAM trên luồng nền (không khóa Main Thread)."""
        self.btn_refresh_gpu.setEnabled(False)
        th = QThread()
        worker = _GPUProbeWorker(self.ffmpeg_edit.text().strip() or "ffmpeg")
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _on_done(tel: NvidiaTelemetry) -> None:
            prof = build_vram_optimized_profile(tel, self.current_gpu_config())
            temp_txt = f"{tel.temperature_c}°C" if tel.temperature_c is not None else "—"
            nvenc_txt = "H.264 + HEVC Sẵn sàng" if (tel.nvenc_h264 and tel.nvenc_hevc) else ("H.264 Sẵn sàng" if tel.nvenc_h264 else "Chưa khả dụng (dùng CPU)")
            self.lbl_gpu_telemetry.setText(
                f"• <b>GPU:</b> {tel.gpu_name} · <b>Driver:</b> {tel.driver_version} · <b>Nhiệt độ:</b> {temp_txt} · <b>GPU Usage:</b> {tel.gpu_util_pct}%<br>"
                f"• <b>VRAM:</b> Đã dùng {tel.vram_used_mb} MB / {tel.vram_total_mb} MB (Còn trống {tel.vram_free_mb} MB) · "
                f"<b>CPU:</b> {tel.cpu_util_pct}% · <b>RAM:</b> {tel.ram_used_gb}/{tel.ram_total_gb} GB<br>"
                f"• <b>NVENC:</b> {nvenc_txt} · <b>NVDEC CUDA:</b> {'Sẵn sàng' if tel.nvdec_cuda else 'Không'} · "
                f"<b>ONNX CUDA:</b> {'Có' if tel.onnx_cuda_available else 'CPU'} · <b>Render UI:</b> {tel.gui_render_backend}<br>"
                f"• <b>Hồ sơ áp dụng:</b> {prof.profile_name} (VRAM an toàn: {prof.safe_vram_budget_mb} MB · Context: {prof.llm_context_length})"
            )
            if th.isRunning():
                th.quit()

        def _on_fin() -> None:
            pair = (th, worker)
            if pair in self._gpu_threads:
                self._gpu_threads.remove(pair)
            worker.deleteLater()
            th.deleteLater()
            self.btn_refresh_gpu.setEnabled(True)

        worker.done.connect(_on_done)
        th.finished.connect(_on_fin)
        self._gpu_threads.append((th, worker))
        th.start()

    def current_gpu_config(self) -> GPUAccelerationConfig:
        return GPUAccelerationConfig(
            perf_mode=str(self.cmb_gpu_perf.currentData() or "auto_perf"),
            hw_accel_enabled=self.chk_hw_accel.isChecked(),
            prefer_nvidia=self.chk_prefer_nv.isChecked(),
            gpu_gui_accel=self.chk_gui_accel.isChecked(),
            gpu_splash_accel=self.chk_splash_accel.isChecked(),
            gpu_ai_accel=self.chk_ai_accel.isChecked(),
            gpu_nvenc_render=self.chk_nvenc_ren.isChecked(),
            gpu_auto_vram_opt=self.chk_vram_opt.isChecked(),
            gpu_auto_cpu_fallback=self.chk_cpu_fb.isChecked(),
            gpu_auto_unload=self.chk_auto_unload.isChecked(),
        )

    def _save(self) -> None:
        theme = str(self.theme_combo.currentData() or "dark")
        self.config.set("theme", theme, save=False)
        self.config.set("compute_mode", str(self.compute_combo.currentData() or "gpu"), save=False)
        self.config.set("ffmpeg_path", self.ffmpeg_edit.text().strip() or "ffmpeg", save=False)
        self.config.set("translate_batch_size", int(self.batch_spin.value()), save=False)
        self.config.set("translate_context_window", int(self.context_spin.value()), save=False)
        self.config.set("tts_speed_min", float(self.speed_min_spin.value()), save=False)
        self.config.set("tts_speed_max", float(self.speed_max_spin.value()), save=False)
        self.config.set("web_session_mode_enabled", self.web_session_chk.isChecked(), save=False)
        self.config.set("auto_check_update_on_startup", self.chk_auto_check_upd.isChecked(), save=False)
        self.current_gpu_config().save_to_config(self.config, save=False)
        ap = self.current_appearance()
        ap.save_to_config(self.config, save=True)

        if self.on_appearance_changed is not None:
            self.on_appearance_changed(ap)
        self.on_theme_changed(theme)
        self.on_settings_saved()
        QMessageBox.information(self, "Đã lưu", f"Đã lưu cấu hình {get_branding().app_name}.")
