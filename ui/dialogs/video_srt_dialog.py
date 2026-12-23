from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from core.video_stt import EmbeddedSubtitleStream, VideoSRTExtractor
from ui.icons import make_svg_icon


class VideoExtractSRTDialog(QDialog):
    """Hộp thoại Tải video để tách SRT (phụ đề nhúng FFmpeg hoặc nhận dạng AI Whisper STT)."""

    def __init__(self, extractor: VideoSRTExtractor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.extractor = extractor
        self.setWindowTitle("Tải video để tách phụ đề SRT")
        self.setMinimumWidth(560)
        self._embedded_streams: list[EmbeddedSubtitleStream] = []

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Chọn tệp video hoặc âm thanh để tách phụ đề <b>.srt</b>. "
            "Sau khi tách xong, Demo98 VietSub sẽ tự động tạo dự án mới và mở ngay trong mục <b>Dịch</b>."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        file_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Chọn tệp video (.mp4, .mkv, .mov, .avi, .webm) hoặc âm thanh...")
        self.path_edit.setReadOnly(True)
        btn_browse = QPushButton(" Chọn video...")
        btn_browse.setIcon(make_svg_icon("film_play", "#D4D4D8", 16))
        btn_browse.clicked.connect(self._browse_video)
        file_row.addWidget(self.path_edit)
        file_row.addWidget(btn_browse)
        form.addRow("Tệp video / âm thanh:", file_row)

        self.radio_whisper = QRadioButton("Nhận dạng giọng nói AI Offline (Whisper STT — tạo SRT từ tiếng nói)")
        self.radio_embedded = QRadioButton("Tách phụ đề nhúng có sẵn trong video (FFmpeg — siêu nhanh)")
        self.radio_whisper.setChecked(True)
        self.radio_embedded.setEnabled(False)
        self.radio_whisper.toggled.connect(self._sync_mode_state)

        form.addRow("Phương thức:", self.radio_whisper)
        form.addRow("", self.radio_embedded)

        self.embedded_combo = QComboBox()
        self.embedded_combo.addItem("(Chưa phát hiện track phụ đề nhúng)", -1)
        self.embedded_combo.setEnabled(False)
        form.addRow("Track phụ đề nhúng:", self.embedded_combo)

        self.model_combo = QComboBox()
        for label, model_ref in self.extractor.list_available_whisper_models():
            self.model_combo.addItem(label, model_ref)
        form.addRow("Model Whisper:", self.model_combo)

        self.lang_combo = QComboBox()
        for label, code in [
            ("Tự động nhận diện ngôn ngữ", "auto"),
            ("Tiếng Trung (zh)", "zh"),
            ("Tiếng Anh (en)", "en"),
            ("Tiếng Nhật (ja)", "ja"),
            ("Tiếng Hàn (ko)", "ko"),
            ("Tiếng Việt (vi)", "vi"),
        ]:
            self.lang_combo.addItem(label, code)
        form.addRow("Ngôn ngữ trong video:", self.lang_combo)

        layout.addLayout(form)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText(" Bắt đầu tách SRT")
        self.ok_btn.setIcon(make_svg_icon("captions", "#FFFFFF", 16))
        self.ok_btn.setProperty("primary", True)
        self.ok_btn.setEnabled(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _browse_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp video hoặc âm thanh",
            "",
            "Video & Âm thanh (*.mp4 *.mkv *.mov *.avi *.webm *.ts *.flv *.mp3 *.wav *.m4a *.flac)",
        )
        if not path:
            return
        self.path_edit.setText(path)
        self.ok_btn.setEnabled(True)

        self._embedded_streams = self.extractor.probe_subtitle_streams(Path(path))
        self.embedded_combo.clear()
        if self._embedded_streams:
            for st in self._embedded_streams:
                self.embedded_combo.addItem(st.label, st.stream_index)
            self.radio_embedded.setEnabled(True)
        else:
            self.embedded_combo.addItem("(Video không có track phụ đề mềm nhúng)", -1)
            self.radio_embedded.setEnabled(False)
            self.radio_whisper.setChecked(True)
        self._sync_mode_state()

    def _sync_mode_state(self) -> None:
        use_whisper = self.radio_whisper.isChecked()
        self.model_combo.setEnabled(use_whisper)
        self.lang_combo.setEnabled(use_whisper)
        self.embedded_combo.setEnabled((not use_whisper) and bool(self._embedded_streams))

    @property
    def selected_video(self) -> Path:
        return Path(self.path_edit.text().strip())

    @property
    def use_embedded(self) -> bool:
        return self.radio_embedded.isChecked() and bool(self._embedded_streams)

    @property
    def selected_stream_index(self) -> int:
        return int(self.embedded_combo.currentData() or -1)

    @property
    def selected_model_ref(self) -> str:
        return str(self.model_combo.currentData() or "small")

    @property
    def selected_language(self) -> str:
        return str(self.lang_combo.currentData() or "auto")
