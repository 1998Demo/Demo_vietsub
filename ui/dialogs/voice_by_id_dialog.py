from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import CharacterVoiceConfig, SynthesisOptions
from providers.registry import ProviderNotImplementedError, ProviderRegistry
from ui.dialogs.clone_consent_dialog import CloneConsentDialog


class VoiceByIdDialog(QDialog):
    """Hộp thoại Cấu hình Giọng theo ID nhân vật (chọn nguồn, giọng, tốc độ/cao độ, clone có xác nhận, nghe thử)."""

    def __init__(
        self,
        speaker_ids: list[str],
        voice_map: dict[str, CharacterVoiceConfig],
        registry: ProviderRegistry,
        on_play_audio: Callable[[Path], None] | None = None,
        on_record_consent: Callable[[str, str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Giọng theo ID nhân vật")
        self.resize(840, 520)

        self.registry = registry
        self.on_play_audio = on_play_audio
        self.on_record_consent = on_record_consent
        self._configs: dict[str, CharacterVoiceConfig] = {}
        self._consent_confirmed: dict[str, bool] = {}

        all_ids = sorted(set(speaker_ids) | set(voice_map.keys()) | {"NV1"})
        for sid in all_ids:
            if sid in voice_map:
                existing = voice_map[sid]
                self._configs[sid] = CharacterVoiceConfig(
                    speaker_id=existing.speaker_id,
                    display_name=existing.display_name,
                    provider_id=existing.provider_id,
                    voice_id=existing.voice_id,
                    speed=existing.speed,
                    pitch=existing.pitch,
                    extra_options=dict(existing.extra_options),
                )
            else:
                self._configs[sid] = CharacterVoiceConfig(
                    speaker_id=sid,
                    display_name=sid,
                    provider_id="mock_tts",
                    voice_id="mock_vi_female_1",
                )

        root = QVBoxLayout(self)
        body = QHBoxLayout()
        root.addLayout(body, 1)

        # Cột trái: danh sách ID nhân vật
        left = QVBoxLayout()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["ID nhân vật", "Nguồn TTS", "Giọng đã chọn"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(self._on_row_selected)
        left.addWidget(self.table)

        add_row = QHBoxLayout()
        self.new_id_input = QLineEdit()
        self.new_id_input.setPlaceholderText("Thêm ID nhân vật (VD: NV2, Dẫn chuyện)...")
        btn_add_id = QPushButton("+ Thêm ID")
        btn_add_id.clicked.connect(self._add_new_speaker_id)
        add_row.addWidget(self.new_id_input)
        add_row.addWidget(btn_add_id)
        left.addLayout(add_row)
        body.addLayout(left, 3)

        # Cột phải: chi tiết cấu hình cho ID đang chọn
        right = QVBoxLayout()
        form = QFormLayout()

        self.lbl_current_id = QLabel("—")
        self.display_name_edit = QLineEdit()
        self.provider_combo = QComboBox()
        for spec in self.registry.list_specs(kind="tts"):
            tag = "" if spec.implemented else f" [GĐ{spec.stage}]"
            self.provider_combo.addItem(f"{spec.name}{tag}", spec.id)

        self.voice_combo = QComboBox()
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.5, 2.0)
        self.speed_spin.setSingleStep(0.05)
        self.speed_spin.setValue(1.0)

        self.pitch_spin = QDoubleSpinBox()
        self.pitch_spin.setRange(-6.0, 6.0)
        self.pitch_spin.setSingleStep(0.5)
        self.pitch_spin.setSuffix(" bán cung")

        clone_row = QHBoxLayout()
        self.clone_path_edit = QLineEdit()
        self.clone_path_edit.setPlaceholderText("Tùy chọn: tệp WAV/MP3 giọng mẫu để clone...")
        self.clone_path_edit.setReadOnly(True)
        btn_pick_clone = QPushButton("Chọn mẫu...")
        btn_clear_clone = QPushButton("Xóa")
        btn_pick_clone.clicked.connect(self._pick_clone_sample)
        btn_clear_clone.clicked.connect(self._clear_clone_sample)
        clone_row.addWidget(self.clone_path_edit)
        clone_row.addWidget(btn_pick_clone)
        clone_row.addWidget(btn_clear_clone)

        form.addRow("ID nhân vật:", self.lbl_current_id)
        form.addRow("Tên hiển thị:", self.display_name_edit)
        form.addRow("Nguồn TTS:", self.provider_combo)
        form.addRow("Giọng đọc:", self.voice_combo)
        form.addRow("Tốc độ mặc định:", self.speed_spin)
        form.addRow("Cao độ:", self.pitch_spin)
        form.addRow("Giọng mẫu (Clone):", clone_row)
        right.addLayout(form)

        preview_row = QHBoxLayout()
        self.preview_text = QLineEdit("Xin chào, đây là giọng lồng tiếng thử nghiệm từ Demo98 VietSub.")
        self.btn_preview = QPushButton("Nghe thử giọng")
        self.btn_preview.setProperty("primary", True)
        self.btn_preview.clicked.connect(self._preview_current_voice)
        preview_row.addWidget(self.preview_text)
        preview_row.addWidget(self.btn_preview)
        right.addLayout(preview_row)

        btn_apply = QPushButton("Cập nhật cho ID này")
        btn_apply.clicked.connect(self._save_current_form_to_map)
        right.addWidget(btn_apply)
        right.addStretch()
        body.addLayout(right, 4)

        self.provider_combo.currentIndexChanged.connect(self._reload_voices_for_selected_provider)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Lưu toàn bộ")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Đóng")
        buttons.accepted.connect(self._accept_all)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._current_sid: str | None = None
        self._refresh_table()
        if self.table.rowCount() > 0:
            self.table.selectRow(0)

    def _refresh_table(self) -> None:
        self.table.setRowCount(0)
        for sid, cfg in sorted(self._configs.items()):
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(sid))
            self.table.setItem(r, 1, QTableWidgetItem(cfg.provider_id))
            self.table.setItem(r, 2, QTableWidgetItem(cfg.voice_id))

    def _add_new_speaker_id(self) -> None:
        sid = self.new_id_input.text().strip()
        if not sid:
            return
        if sid not in self._configs:
            self._configs[sid] = CharacterVoiceConfig(speaker_id=sid, display_name=sid)
            self._refresh_table()
        self.new_id_input.clear()

    def _on_row_selected(self, row: int, _col: int, _prev_row: int, _prev_col: int) -> None:
        if self._current_sid is not None:
            self._save_current_form_to_map(refresh_table=False)
        if row < 0:
            return
        item = self.table.item(row, 0)
        if not item:
            return
        sid = item.text()
        self._current_sid = sid
        cfg = self._configs[sid]
        self.lbl_current_id.setText(sid)
        self.display_name_edit.setText(cfg.display_name)
        idx = self.provider_combo.findData(cfg.provider_id)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self._reload_voices_for_selected_provider(select_voice_id=cfg.voice_id)
        self.speed_spin.setValue(cfg.speed)
        self.pitch_spin.setValue(cfg.pitch)
        self.clone_path_edit.setText(str(cfg.extra_options.get("clone_reference_path", "")))

    def _reload_voices_for_selected_provider(self, _index: int = 0, select_voice_id: str | None = None) -> None:
        self.voice_combo.clear()
        provider_id = self.provider_combo.currentData()
        if not provider_id:
            return
        try:
            provider = self.registry.get_tts_provider(provider_id)
            voices = provider.list_voices()
            for v in voices:
                self.voice_combo.addItem(f"{v.name} ({v.language} - {v.gender})", v.id)
        except ProviderNotImplementedError as exc:
            self.voice_combo.addItem(str(exc), "")
        except Exception as exc:
            self.voice_combo.addItem(f"Lỗi tải giọng: {exc}", "")

        if select_voice_id:
            v_idx = self.voice_combo.findData(select_voice_id)
            if v_idx >= 0:
                self.voice_combo.setCurrentIndex(v_idx)

    def _pick_clone_sample(self) -> None:
        if not self._current_sid:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp âm thanh giọng mẫu",
            "",
            "Âm thanh (*.wav *.mp3 *.flac *.m4a)",
        )
        if not path:
            return
        dlg = CloneConsentDialog(self._current_sid, path, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.is_confirmed:
            self.clone_path_edit.setText(path)
            self._consent_confirmed[self._current_sid] = True
            if self.on_record_consent:
                ref_hash = hashlib.sha256(Path(path).read_bytes()).hexdigest()
                self.on_record_consent(ref_hash, self._current_sid)
        else:
            QMessageBox.information(
                self,
                "Chưa xác nhận",
                "Không gắn tệp giọng mẫu vì chưa có xác nhận được chủ giọng cho phép.",
            )

    def _clear_clone_sample(self) -> None:
        self.clone_path_edit.clear()
        if self._current_sid:
            self._consent_confirmed.pop(self._current_sid, None)

    def _save_current_form_to_map(self, refresh_table: bool = True) -> None:
        if not self._current_sid:
            return
        cfg = self._configs[self._current_sid]
        cfg.display_name = self.display_name_edit.text().strip() or self._current_sid
        cfg.provider_id = str(self.provider_combo.currentData() or cfg.provider_id)
        vid = str(self.voice_combo.currentData() or "")
        if vid:
            cfg.voice_id = vid
        cfg.speed = float(self.speed_spin.value())
        cfg.pitch = float(self.pitch_spin.value())
        clone_path = self.clone_path_edit.text().strip()
        if clone_path:
            cfg.extra_options["clone_reference_path"] = clone_path
        else:
            cfg.extra_options.pop("clone_reference_path", None)
        if refresh_table:
            cur_row = self.table.currentRow()
            self._refresh_table()
            if 0 <= cur_row < self.table.rowCount():
                self.table.selectRow(cur_row)

    def _preview_current_voice(self) -> None:
        self._save_current_form_to_map(refresh_table=False)
        if not self._current_sid:
            return
        cfg = self._configs[self._current_sid]
        try:
            provider = self.registry.get_tts_provider(cfg.provider_id)
            opts = SynthesisOptions(
                speed=cfg.speed,
                pitch=cfg.pitch,
                clone_reference_path=str(cfg.extra_options.get("clone_reference_path", "")),
                clone_consent_confirmed=self._consent_confirmed.get(self._current_sid, False),
            )
            audio_bytes, ext = provider.synthesize(self.preview_text.text().strip() or "Xin chào", cfg.voice_id, opts)
            tmp_path = Path(tempfile.gettempdir()) / f"hvsub_preview_{cfg.speaker_id}{ext}"
            tmp_path.write_bytes(audio_bytes)
            if self.on_play_audio:
                self.on_play_audio(tmp_path)
            else:
                QMessageBox.information(self, "Nghe thử", f"Đã tạo tệp nghe thử tại:\n{tmp_path}")
        except Exception as exc:
            QMessageBox.warning(self, "Không thể nghe thử", str(exc))

    def _accept_all(self) -> None:
        self._save_current_form_to_map(refresh_table=False)
        self.accept()

    def get_voice_map(self) -> dict[str, CharacterVoiceConfig]:
        return dict(self._configs)

    def is_any_clone_confirmed(self) -> bool:
        return any(self._consent_confirmed.values())
