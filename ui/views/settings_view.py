from __future__ import annotations

from collections.abc import Callable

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
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from connectors.browser.tos_guard import WEB_SESSION_TOS_WARNING
from core.config_manager import ConfigManager


class SettingsView(QWidget):
    """Màn hình Cài đặt: giao diện Sáng/Tối, GPU/CPU (RTX 3050 4 GB VRAM), khớp thời lượng, phiên web."""

    def __init__(
        self,
        config: ConfigManager,
        on_theme_changed: Callable[[str], None],
        on_settings_saved: Callable[[], None],
        on_clear_cache: Callable[[], int],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.on_theme_changed = on_theme_changed
        self.on_settings_saved = on_settings_saved
        self.on_clear_cache = on_clear_cache

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Cài đặt Ứng dụng</h2>"))

        # Nhóm Giao diện & Phần cứng
        grp_gen = QGroupBox("Giao diện & Tài nguyên (Máy đích RTX 3050 — 4 GB VRAM)")
        form_gen = QFormLayout(grp_gen)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Nền tối (Dark)", "dark")
        self.theme_combo.addItem("Nền sáng (Light)", "light")
        idx_t = self.theme_combo.findData(self.config.get("theme", "dark"))
        if idx_t >= 0:
            self.theme_combo.setCurrentIndex(idx_t)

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

        # Nhóm Dịch & TTS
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

        # Nhóm Chế độ phiên web (mặc định TẮT)
        grp_web = QGroupBox("Chế độ phiên web không qua API (Nâng cao — Mặc định TẮT)")
        web_layout = QVBoxLayout(grp_web)
        self.web_session_chk = QCheckBox("Bật chế độ dùng phiên web (có nguy cơ vi phạm điều khoản dịch vụ)")
        self.web_session_chk.setChecked(bool(self.config.get("web_session_mode_enabled", False)))
        self.web_session_chk.toggled.connect(self._on_web_session_toggled)
        web_layout.addWidget(self.web_session_chk)
        layout.addWidget(grp_web)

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
        self.config.set("web_session_mode_enabled", self.web_session_chk.isChecked(), save=True)

        self.on_theme_changed(theme)
        self.on_settings_saved()
        QMessageBox.information(self, "Đã lưu", "Đã lưu cấu hình Hikari Studio.")
