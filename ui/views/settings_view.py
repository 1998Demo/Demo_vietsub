from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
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
from core.resource_manager import load_app_version
from ui.theme import ThemeAppearanceConfig, get_theme_manager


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
        grp_gen = QGroupBox("Giao diện & Tài nguyên (Máy đích RTX 3050 — 4 GB VRAM)")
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
        ap = self.current_appearance()
        ap.save_to_config(self.config, save=True)

        if self.on_appearance_changed is not None:
            self.on_appearance_changed(ap)
        self.on_theme_changed(theme)
        self.on_settings_saved()
        QMessageBox.information(self, "Đã lưu", f"Đã lưu cấu hình {get_branding().app_name}.")
