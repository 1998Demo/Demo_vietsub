from __future__ import annotations

import threading
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.audio_studio_service import (
    VoicePresetManager,
    VoiceSampleAnalysis,
    analyze_voice_sample,
    compute_text_stats,
    export_processed_audio_ffmpeg,
    normalize_vietnamese_tts_text,
    run_audio_ai_benchmark,
    validate_tts_audio_file,
)
from core.hv_tracks import extract_audio_waveform_peaks
from core.models import Segment, SubtitleDocument, SynthesisOptions
from core.subtitle_io import export_subtitle, load_subtitle, ms_to_srt_time
from core.task_queue import TaskCancelledError, TaskControl
from core.video_stt import VideoSRTExtractor
from providers.registry import ProviderRegistry
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme
from ui.widgets.premium_ui_kit import show_toast

_AUDIO_STUDIO_QSS = """
QWidget#AudioStudioRoot { background-color: #0D0A14; color: #F8F7FB; }
QWidget#AudioStudioRoot QLabel { color: #AAA3B8; font-size: 12px; background: transparent; }
QFrame#AudioCard { background-color: #171320; border: 1px solid #30263C; border-radius: 12px; }
QComboBox, QLineEdit, QPlainTextEdit, QListWidget, QSpinBox, QDoubleSpinBox {
    background-color: #110E1B; color: #F8F7FB;
    border: 1px solid #30263C; border-radius: 8px; padding: 5px 9px; font-size: 12px;
}
QComboBox:hover, QLineEdit:focus, QPlainTextEdit:focus { border-color: #9333EA; }
QPushButton#AudioBtnPrimary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9333EA, stop:1 #EC4899);
    color: #FFFFFF; border: none; border-radius: 9px; padding: 0 18px; font-size: 13px; font-weight: 700; min-height: 38px;
}
QPushButton#AudioBtnPrimary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #A855F7, stop:1 #F472B6); }
QPushButton#AudioBtnPrimary:disabled { background: #2D243C; color: #7E7690; }
QPushButton#AudioBtnSec {
    background-color: #211A30; color: #F8F7FB; border: 1px solid #30263C;
    border-radius: 8px; padding: 5px 11px; font-size: 12px; font-weight: 600; min-height: 32px;
}
QPushButton#AudioBtnSec:hover { border-color: #9333EA; }
QPushButton#AudioBtnCyan {
    background-color: #22D3EE; color: #061418; border: none;
    border-radius: 8px; padding: 5px 12px; font-size: 12px; font-weight: 700; min-height: 34px;
}
QSlider::groove:horizontal { height: 4px; background: #30263C; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #9333EA; border-radius: 2px; }
QSlider::handle:horizontal { background: #F8F7FB; border: 2px solid #9333EA; width: 12px; height: 12px; margin: -5px 0; border-radius: 7px; }
QProgressBar { background-color: #110E1B; border: none; border-radius: 4px; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9333EA, stop:1 #22D3EE); border-radius: 4px; }
QSplitter::handle { background-color: #241D33; border-radius: 2px; }
QSplitter::handle:hover { background-color: #9333EA; }
"""


class _WaveformCanvas(QWidget):
    """Vẽ sóng âm thực tế màu xanh Cyan (#22D3EE) trên nền tím đen."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._peaks: list[float] = []
        self.setMinimumHeight(56)
        self.setMaximumHeight(74)

    def set_peaks(self, peaks: list[float]) -> None:
        self._peaks = list(peaks)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#110E1B"))
        mid = h / 2.0
        p.setPen(QColor("#2A223B"))
        p.drawLine(0, int(mid), w, int(mid))
        if not self._peaks:
            p.setPen(QColor("#7D7492"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Chưa có sóng âm — Chọn file hoặc tạo giọng để hiển thị Waveform")
            p.end()
            return
        n = len(self._peaks)
        step = max(2.0, w / max(1, n))
        p.setPen(QPen(QColor("#22D3EE"), max(1.5, step * 0.55)))
        for i, pk in enumerate(self._peaks):
            x = i * step + step * 0.5
            if x > w:
                break
            amp = max(2.0, min(mid - 4.0, float(pk) * (mid - 4.0)))
            p.drawLine(QPointF(x, mid - amp), QPointF(x, mid + amp))
        p.end()


class SharedAudioPlayerWidget(QFrame):
    """Trình phát & hiển thị Waveform dùng chung cho cả 3 module (Clone giọng · STT · TTS)."""

    def __init__(self, play_audio_fn: Callable[[Path], None] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AudioCard")
        self._play_audio_fn = play_audio_fn
        self._audio_path: Path | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        self.waveform = _WaveformCanvas()
        lay.addWidget(self.waveform)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.btn_play = QPushButton(" Phát thử")
        self.btn_play.setObjectName("AudioBtnSec")
        self.btn_play.setIcon(make_svg_icon("play", "#22D3EE", 14))
        self.btn_play.clicked.connect(self._on_play)
        self.lbl_file = QLabel("Chưa nạp tệp âm thanh")
        self.lbl_file.setStyleSheet("color: #F8F7FB; font-size: 11.5px; font-weight: 600;")
        ctrl.addWidget(self.btn_play)
        ctrl.addWidget(self.lbl_file, 1)
        lay.addLayout(ctrl)

    def load_audio(self, path: Path) -> None:
        self._audio_path = Path(path)
        self.lbl_file.setText(self._audio_path.name)
        try:
            peaks = extract_audio_waveform_peaks(str(self._audio_path), num_bars=120)
            self.waveform.set_peaks(peaks)
        except Exception:
            self.waveform.set_peaks([])

    def _on_play(self) -> None:
        if self._audio_path and self._audio_path.is_file() and self._play_audio_fn:
            self._play_audio_fn(self._audio_path)


# ==============================================================================
# 01. CLONE GIỌNG AI (2 CỘT: GIỌNG MẪU + THIẾT LẬP GIỌNG & QUYỀN SỬ DỤNG)
# ==============================================================================
class VoiceCloneStudioView(QWidget):
    """01. Clone giọng AI — Phân tích chất lượng mẫu, xác nhận quyền sở hữu, lưu vào Thư viện giọng chung."""

    voice_saved_to_library = Signal(str, str)  # (name, sample_wav_path)
    use_for_dubbing_requested = Signal()
    _analyzed_sig = Signal(bool, object, str)

    def __init__(
        self,
        audio_engine: AudioEngine,
        on_save_clone_voice: Callable[[str, Path, float, float, bool, bool], None] | None = None,
        play_audio_fn: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.audio_engine = audio_engine
        self.on_save_clone_voice = on_save_clone_voice
        self._sample_path: Path | None = None
        self._last_analysis: VoiceSampleAnalysis | None = None
        self._analyzed_sig.connect(self._on_analyzed, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("AudioStudioRoot")
        self.setStyleSheet(_AUDIO_STUDIO_QSS)
        self._build_ui(play_audio_fn)

    def _build_ui(self, play_audio_fn: Callable[[Path], None] | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        hdr = QFrame()
        hdr.setObjectName("AudioCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.addWidget(QLabel("<b style='font-size:18px; color:#F8F7FB;'>Clone giọng AI</b> · <span style='color:#AAA3B8;'>Tạo và quản lý giọng đọc cá nhân · VieNeu-TTS v3 Turbo (Local) & ElevenLabs (Cloud)</span>"), 1)
        btn_use_dub = QPushButton(" Dùng để lồng tiếng")
        btn_use_dub.setObjectName("AudioBtnSec")
        btn_use_dub.setIcon(make_svg_icon("mic", "#22D3EE", 15))
        btn_use_dub.clicked.connect(self.use_for_dubbing_requested.emit)
        hl.addWidget(btn_use_dub)
        root.addWidget(hdr)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(6)

        # CỘT TRÁI: GIỌNG MẪU
        left = QFrame()
        left.setObjectName("AudioCard")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(10)
        ll.addWidget(QLabel("<b style='color:#F8F7FB; font-size:14px;'>1. Giọng mẫu đầu vào (Audio / Video)</b>"))

        r_pick = QHBoxLayout()
        btn_pick = QPushButton(" Chọn file âm thanh / video")
        btn_pick.setObjectName("AudioBtnCyan")
        btn_pick.setIcon(make_svg_icon("upload", "#061418", 15))
        btn_pick.clicked.connect(self._pick_sample)
        btn_analyze = QPushButton(" Phân tích giọng")
        btn_analyze.setObjectName("AudioBtnSec")
        btn_analyze.setIcon(make_svg_icon("audio_waveform", "#A855F7", 15))
        btn_analyze.clicked.connect(self._analyze_sample)
        r_pick.addWidget(btn_pick)
        r_pick.addWidget(btn_analyze)
        r_pick.addStretch()
        ll.addLayout(r_pick)

        self.player = SharedAudioPlayerWidget(play_audio_fn=play_audio_fn)
        ll.addWidget(self.player)

        trim_row = QHBoxLayout()
        self.spn_trim_start = QDoubleSpinBox()
        self.spn_trim_start.setRange(0.0, 3600.0)
        self.spn_trim_start.setSuffix("s")
        self.spn_trim_end = QDoubleSpinBox()
        self.spn_trim_end.setRange(0.0, 3600.0)
        self.spn_trim_end.setValue(15.0)
        self.spn_trim_end.setSuffix("s")
        self.chk_denoise = QCheckBox("Khử nhiễu")
        self.chk_denoise.setChecked(True)
        self.chk_denoise.setStyleSheet("color:#F8F7FB;")
        self.chk_rem_sil = QCheckBox("Loại bỏ khoảng lặng")
        self.chk_rem_sil.setStyleSheet("color:#F8F7FB;")
        trim_row.addWidget(QLabel("Cắt mẫu từ:"))
        trim_row.addWidget(self.spn_trim_start)
        trim_row.addWidget(QLabel("đến:"))
        trim_row.addWidget(self.spn_trim_end)
        trim_row.addWidget(self.chk_denoise)
        trim_row.addWidget(self.chk_rem_sil)
        ll.addLayout(trim_row)

        self.lbl_quality = QLabel("Trạng thái chất lượng mẫu: Chưa phân tích")
        self.lbl_quality.setStyleSheet("color: #22D3EE; font-size: 13px; font-weight: 700;")
        ll.addWidget(self.lbl_quality)

        self.txt_quality_detail = QPlainTextEdit()
        self.txt_quality_detail.setReadOnly(True)
        self.txt_quality_detail.setMaximumHeight(120)
        self.txt_quality_detail.setPlaceholderText("Kết quả đo thời lượng tiếng nói, RMS, Peak, Clipping & đề xuất cải thiện...")
        ll.addWidget(self.txt_quality_detail)
        ll.addStretch()
        split.addWidget(left)

        # CỘT PHẢI: THIẾT LẬP GIỌNG
        right = QFrame()
        right.setObjectName("AudioCard")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(10)
        rl.addWidget(QLabel("<b style='color:#F8F7FB; font-size:14px;'>2. Thiết lập & Lưu giọng Clone</b>"))

        grid = QGridLayout()
        grid.setSpacing(8)
        self.edt_voice_name = QLineEdit()
        self.edt_voice_name.setPlaceholderText("VD: Giọng Reviewer Nam 01")
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItems(["Tiếng Việt (vi-VN)", "Tiếng Anh (en-US)", "Tiếng Trung (zh-CN)", "Đa ngôn ngữ"])
        self.cmb_backend = QComboBox()
        self.cmb_backend.addItem("Local — VieNeu-TTS v3 Turbo (Ưu tiên Offline)", "local_vieneu_v3")
        self.cmb_backend.addItem("Cloud — ElevenLabs Voice Cloning (Yêu cầu API Key)", "cloud_elevenlabs")
        grid.addWidget(QLabel("Tên giọng:"), 0, 0)
        grid.addWidget(self.edt_voice_name, 0, 1)
        grid.addWidget(QLabel("Ngôn ngữ:"), 1, 0)
        grid.addWidget(self.cmb_lang, 1, 1)
        grid.addWidget(QLabel("Model / Chế độ:"), 2, 0)
        grid.addWidget(self.cmb_backend, 2, 1)
        rl.addLayout(grid)

        self.edt_preview_text = QPlainTextEdit("Xin chào, đây là mẫu nghe thử giọng đọc cá nhân trên Demo98 VietSub.")
        self.edt_preview_text.setMaximumHeight(78)
        rl.addWidget(QLabel("Nội dung nghe thử:"))
        rl.addWidget(self.edt_preview_text)

        self.chk_consent = QCheckBox(
            "Tôi xác nhận đây là giọng của tôi hoặc đã được chủ sở hữu cho phép sử dụng hợp pháp (không tự tải lên Cloud khi chưa đồng ý)."
        )
        self.chk_consent.setStyleSheet("color: #F59E0B; font-size: 11.5px; font-weight: 600;")
        rl.addWidget(self.chk_consent)

        btn_row = QHBoxLayout()
        self.btn_save_voice = QPushButton(" Lưu vào Thư viện giọng")
        self.btn_save_voice.setObjectName("AudioBtnPrimary")
        self.btn_save_voice.setIcon(make_svg_icon("save", "#FFFFFF", 15))
        self.btn_save_voice.clicked.connect(self._save_voice)
        btn_row.addWidget(self.btn_save_voice)
        rl.addLayout(btn_row)
        rl.addStretch()
        split.addWidget(right)
        split.setSizes([640, 520])
        root.addWidget(split, 1)

    def _pick_sample(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file giọng mẫu (Audio hoặc Video)",
            "",
            "Âm thanh & Video (*.wav *.mp3 *.m4a *.flac *.aac *.ogg *.mp4 *.mov *.mkv)",
        )
        if not p:
            return
        self._sample_path = Path(p)
        if not self.edt_voice_name.text().strip():
            self.edt_voice_name.setText(self._sample_path.stem[:28])
        self._analyze_sample()

    def _analyze_sample(self) -> None:
        if not self._sample_path or not self._sample_path.is_file():
            QMessageBox.information(self, "Chưa chọn mẫu", "Vui lòng chọn tệp âm thanh hoặc video mẫu trước.")
            return
        src = self._sample_path
        self.lbl_quality.setText("Đang trích xuất & phân tích chất lượng mẫu...")

        def _worker() -> None:
            try:
                res = analyze_voice_sample(src, audio_engine=self.audio_engine)
                self._analyzed_sig.emit(True, res, "")
            except Exception as exc:
                self._analyzed_sig.emit(False, None, str(exc))

        threading.Thread(target=_worker, name="d98-voice-analyze", daemon=True).start()

    def _on_analyzed(self, ok: bool, res: object, err: str) -> None:
        if not ok or not isinstance(res, VoiceSampleAnalysis):
            self.lbl_quality.setText(f"Lỗi phân tích: {err}")
            return
        self._last_analysis = res
        self.player.load_audio(Path(res.extracted_wav_path))
        self.spn_trim_end.setValue(min(30.0, res.total_duration_sec))
        color_map = {"good": "#14B8A6", "usable": "#22D3EE", "needs_improvement": "#F59E0B", "insufficient": "#F05265"}
        self.lbl_quality.setStyleSheet(f"color: {color_map.get(res.quality_code, '#22D3EE')}; font-size: 13px; font-weight: 700;")
        self.lbl_quality.setText(f"Đánh giá mẫu: {res.quality_label} (Tiếng nói thực: {res.speech_duration_sec:.1f}s / {res.total_duration_sec:.1f}s)")
        lines = [
            f"• RMS: {res.rms_dbfs:.1f} dBFS  |  Peak: {res.peak_dbfs:.1f} dBFS",
            f"• Tỷ lệ vỡ tiếng (Clipping): {res.clipping_ratio * 100:.2f}%  |  Khoảng lặng: {res.silence_ratio * 100:.0f}%",
            "• Nhận xét:",
        ] + [f"  - {r}" for r in res.recommendations]
        self.txt_quality_detail.setPlainText("\n".join(lines))

    def _save_voice(self) -> None:
        if not self.chk_consent.isChecked():
            QMessageBox.warning(self, "Cần xác nhận quyền sử dụng", "Vui lòng tick xác nhận quyền sử dụng hợp pháp giọng mẫu trước khi tạo/lưu.")
            return
        if not self._sample_path or not self._sample_path.is_file():
            QMessageBox.information(self, "Chưa chọn mẫu", "Vui lòng chọn file giọng mẫu trước.")
            return
        name = self.edt_voice_name.text().strip() or self._sample_path.stem
        src = Path(self._last_analysis.extracted_wav_path) if self._last_analysis else self._sample_path
        if self.on_save_clone_voice is not None:
            self.on_save_clone_voice(
                name,
                src,
                float(self.spn_trim_start.value()),
                float(self.spn_trim_end.value()),
                self.chk_denoise.isChecked(),
                True,
            )
        self.voice_saved_to_library.emit(name, str(src))
        show_toast(self, f"Đã lưu giọng Clone '{name}' vào Thư viện giọng chung.", "success")


# ==============================================================================
# 02. SPEECH TO TEXT (NHẬN DIỆN GIỌNG NÓI AI — FASTER-WHISPER + CHUYỂN TIẾP TRỰC TIẾP)
# ==============================================================================
class SpeechToTextStudioView(QWidget):
    """02. Speech to Text — Nhận diện lời thoại AI, sửa trực tiếp và chuyển thẳng sang Dịch SRT / TTS / Lồng tiếng."""

    segments_ready = Signal(list)  # list[Segment]
    send_to_translate_requested = Signal(list)
    send_to_tts_requested = Signal(str)
    send_to_dubbing_requested = Signal(list)
    _prog_sig = Signal(int, int, str)
    _done_sig = Signal(bool, list, str)

    def __init__(
        self,
        video_extractor: VideoSRTExtractor,
        play_audio_fn: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.video_extractor = video_extractor
        self._files: list[Path] = []
        self._segments: list[Segment] = []
        self._control: TaskControl | None = None

        self._prog_sig.connect(self._on_prog, Qt.ConnectionType.QueuedConnection)
        self._done_sig.connect(self._on_done, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("AudioStudioRoot")
        self.setStyleSheet(_AUDIO_STUDIO_QSS)
        self._build_ui(play_audio_fn)

    def _build_ui(self, play_audio_fn: Callable[[Path], None] | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        hdr = QFrame()
        hdr.setObjectName("AudioCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.addWidget(QLabel("<b style='font-size:18px; color:#F8F7FB;'>Nhận diện giọng nói AI (Speech to Text)</b> · <span style='color:#AAA3B8;'>Faster-Whisper · Tự nhận ngôn ngữ · Timestamp chuẩn</span>"), 1)
        self.btn_start_stt = QPushButton(" Bắt đầu nhận diện")
        self.btn_start_stt.setObjectName("AudioBtnPrimary")
        self.btn_start_stt.setIcon(make_svg_icon("captions", "#FFFFFF", 15))
        self.btn_start_stt.clicked.connect(self._start_stt)
        hl.addWidget(self.btn_start_stt)
        root.addWidget(hdr)

        top_split = QSplitter(Qt.Orientation.Horizontal)
        top_split.setHandleWidth(6)

        # Trái: Danh sách file + Audio Player
        left = QFrame()
        left.setObjectName("AudioCard")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 10, 12, 10)
        ll.setSpacing(8)
        r_f = QHBoxLayout()
        btn_add = QPushButton(" + Thêm Audio / Video")
        btn_add.setObjectName("AudioBtnCyan")
        btn_add.clicked.connect(self._pick_files)
        btn_clr = QPushButton("Xóa hết")
        btn_clr.setObjectName("AudioBtnSec")
        btn_clr.clicked.connect(self._clear_files)
        r_f.addWidget(btn_add)
        r_f.addWidget(btn_clr)
        r_f.addStretch()
        ll.addLayout(r_f)

        self.file_list = QListWidget()
        self.file_list.setMaximumHeight(110)
        self.file_list.currentRowChanged.connect(self._on_file_selected)
        ll.addWidget(self.file_list)
        self.player = SharedAudioPlayerWidget(play_audio_fn=play_audio_fn)
        ll.addWidget(self.player)
        top_split.addWidget(left)

        # Phải: Cấu hình nhận diện
        right = QFrame()
        right.setObjectName("AudioCard")
        rl = QGridLayout(right)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(8)
        self.cmb_lang = QComboBox()
        for code, lbl in (("auto", "Tự động nhận diện"), ("vi", "Tiếng Việt"), ("zh", "Tiếng Trung"), ("en", "Tiếng Anh"), ("ja", "Tiếng Nhật"), ("ko", "Tiếng Hàn")):
            self.cmb_lang.addItem(lbl, code)
        self.cmb_model = QComboBox()
        for mid, lbl in (("base", "Nhanh — Faster-Whisper Base"), ("small", "Cân bằng — Faster-Whisper Small"), ("medium", "Chính xác — Faster-Whisper Medium"), ("large-v3", "Chính xác cao — Faster-Whisper Large-v3")):
            self.cmb_model.addItem(lbl, mid)
        self.cmb_quality = QComboBox()
        self.cmb_quality.addItems(["Cân bằng (Mặc định)", "Nhanh (Tiết kiệm RAM/VRAM)", "Chính xác cao (Word Alignment)"])
        self.chk_vad = QCheckBox("Bật lọc khoảng lặng (VAD)")
        self.chk_vad.setChecked(True)
        self.chk_vad.setStyleSheet("color:#F8F7FB;")
        self.chk_diar = QCheckBox("Nhận diện nhiều người nói")
        self.chk_diar.setStyleSheet("color:#F8F7FB;")

        rl.addWidget(QLabel("Ngôn ngữ nguồn:"), 0, 0)
        rl.addWidget(self.cmb_lang, 0, 1)
        rl.addWidget(QLabel("Model Whisper:"), 1, 0)
        rl.addWidget(self.cmb_model, 1, 1)
        rl.addWidget(QLabel("Chế độ hiệu suất:"), 2, 0)
        rl.addWidget(self.cmb_quality, 2, 1)
        rl.addWidget(self.chk_vad, 3, 0, 1, 2)
        rl.addWidget(self.chk_diar, 4, 0, 1, 2)
        top_split.addWidget(right)
        top_split.setSizes([640, 480])
        root.addWidget(top_split)

        # Phía dưới: Bảng kết quả chỉnh sửa trực tiếp + Chuyển tiếp module
        bot = QFrame()
        bot.setObjectName("AudioCard")
        bl = QVBoxLayout(bot)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(6)

        bh = QHBoxLayout()
        bh.addWidget(QLabel("<b style='color:#F8F7FB;'>Kết quả nhận diện (nhấp đúp để chỉnh sửa trực tiếp)</b>"), 1)
        btn_exp = QPushButton("Xuất SRT/VTT/TXT")
        btn_exp.setObjectName("AudioBtnSec")
        btn_exp.clicked.connect(self._export_result)
        btn_to_tr = QPushButton("Chuyển sang Dịch SRT")
        btn_to_tr.setObjectName("AudioBtnSec")
        btn_to_tr.clicked.connect(lambda: self.send_to_translate_requested.emit(list(self._segments)))
        btn_to_tts = QPushButton("Chuyển sang TTS")
        btn_to_tts.setObjectName("AudioBtnSec")
        btn_to_tts.clicked.connect(lambda: self.send_to_tts_requested.emit("\n".join(s.source_text for s in self._segments)))
        btn_to_dub = QPushButton("Chuyển sang Lồng tiếng")
        btn_to_dub.setObjectName("AudioBtnSec")
        btn_to_dub.clicked.connect(lambda: self.send_to_dubbing_requested.emit(list(self._segments)))
        for b in (btn_exp, btn_to_tr, btn_to_tts, btn_to_dub):
            bh.addWidget(b)
        bl.addLayout(bh)

        self.tbl_res = QTableWidget(0, 6)
        self.tbl_res.setHorizontalHeaderLabels(["STT", "Bắt đầu", "Kết thúc", "Thời lượng", "Người nói", "Nội dung nhận diện"])
        apply_dark_table_theme(self.tbl_res)
        self.tbl_res.verticalHeader().setVisible(False)
        self.tbl_res.horizontalHeader().setStretchLastSection(True)
        self.tbl_res.itemChanged.connect(self._on_cell_edited)
        bl.addWidget(self.tbl_res, 1)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setFixedHeight(8)
        self.prog.setTextVisible(False)
        self.lbl_status = QLabel("Sẵn sàng.")
        bl.addWidget(self.prog)
        bl.addWidget(self.lbl_status)
        root.addWidget(bot, 1)

    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Chọn file Audio / Video nhận diện lời thoại", "", "Media (*.mp4 *.mkv *.mov *.wav *.mp3 *.m4a *.flac *.ogg)"
        )
        for p in paths:
            fp = Path(p)
            if fp not in self._files:
                self._files.append(fp)
                self.file_list.addItem(fp.name)
        if self._files and self.file_list.currentRow() < 0:
            self.file_list.setCurrentRow(0)

    def _clear_files(self) -> None:
        self._files.clear()
        self.file_list.clear()

    def _on_file_selected(self, row: int) -> None:
        if 0 <= row < len(self._files):
            self.player.load_audio(self._files[row])

    def set_segments(self, segs: list[Segment]) -> None:
        self._segments = list(segs)
        self.tbl_res.blockSignals(True)
        self.tbl_res.setRowCount(len(self._segments))
        for r, s in enumerate(self._segments):
            self.tbl_res.setItem(r, 0, QTableWidgetItem(str(s.index)))
            self.tbl_res.setItem(r, 1, QTableWidgetItem(ms_to_srt_time(s.start_ms)))
            self.tbl_res.setItem(r, 2, QTableWidgetItem(ms_to_srt_time(s.end_ms)))
            self.tbl_res.setItem(r, 3, QTableWidgetItem(f"{(s.end_ms - s.start_ms) / 1000:.2f}s"))
            self.tbl_res.setItem(r, 4, QTableWidgetItem(s.speaker_id or "NV1"))
            self.tbl_res.setItem(r, 5, QTableWidgetItem(s.source_text))
        self.tbl_res.blockSignals(False)

    def _on_cell_edited(self, item: QTableWidgetItem) -> None:
        r = item.row()
        if 0 <= r < len(self._segments):
            if item.column() == 4:
                self._segments[r].speaker_id = item.text().strip() or "NV1"
            elif item.column() == 5:
                self._segments[r].source_text = item.text()

    def _start_stt(self) -> None:
        if not self._files:
            QMessageBox.information(self, "Chưa chọn tệp", "Vui lòng thêm ít nhất 1 tệp âm thanh hoặc video trước.")
            return
        media = self._files[max(0, self.file_list.currentRow())]
        lang = str(self.cmb_lang.currentData() or "auto")
        model_ref = str(self.cmb_model.currentData() or "base")
        ctrl = TaskControl()
        self._control = ctrl
        self.btn_start_stt.setEnabled(False)

        def _worker() -> None:
            try:
                out_srt = Path(tempfile.gettempdir()) / f"d98_stt_{media.stem}.srt"
                self.video_extractor.transcribe_to_srt(
                    media_path=media,
                    output_srt=out_srt,
                    model_ref=model_ref,
                    language=lang,
                    control=ctrl,
                    on_progress=lambda c, t, m: self._prog_sig.emit(c, t, m),
                )
                doc = load_subtitle(out_srt)
                self._done_sig.emit(True, doc.segments, f"Nhận diện hoàn tất {len(doc.segments)} câu thoại.")
            except TaskCancelledError:
                self._done_sig.emit(False, [], "Đã hủy nhận diện.")
            except Exception as exc:
                self._done_sig.emit(False, [], str(exc))

        threading.Thread(target=_worker, name="d98-stt-studio", daemon=True).start()

    def _on_prog(self, c: int, t: int, m: str) -> None:
        self.prog.setValue(max(0, min(100, int(round(c * 100 / max(1, t))))))
        self.lbl_status.setText(m)

    def _on_done(self, ok: bool, segs: list, msg: str) -> None:
        self.btn_start_stt.setEnabled(True)
        self.lbl_status.setText(msg)
        if ok:
            self.prog.setValue(100)
            self.set_segments(segs)
            self.segments_ready.emit(segs)
            show_toast(self, msg, "success")
        else:
            QMessageBox.warning(self, "Lỗi nhận diện giọng nói", msg)

    def _export_result(self) -> None:
        if not self._segments:
            return
        p, _ = QFileDialog.getSaveFileName(self, "Xuất kết quả nhận diện", "transcript.srt", "SRT (*.srt);;VTT (*.vtt);;ASS (*.ass);;TXT (*.txt)")
        if p:
            doc = SubtitleDocument(format=Path(p).suffix.lstrip(".") or "srt", source_path=p, segments=self._segments)
            export_subtitle(doc, Path(p), use_translated=False)
            show_toast(self, f"Đã xuất {Path(p).name}", "success")


# ==============================================================================
# 03. TEXT TO SPEECH (CHUYỂN VĂN BẢN THÀNH GIỌNG NÓI AI — 12 PRESET + CHUẨN HÓA + BENCHMARK)
# ==============================================================================
class TextToSpeechStudioView(QWidget):
    """03. Text to Speech — Soạn thảo + Chuẩn hóa tiếng Việt + 12 Preset thật + Xuất WAV/MP3/FLAC/AAC/M4A + Benchmark."""

    _synth_done_sig = Signal(bool, str, str)

    def __init__(
        self,
        registry: ProviderRegistry,
        audio_engine: AudioEngine,
        play_audio_fn: Callable[[Path], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.audio_engine = audio_engine
        self.preset_mgr = VoicePresetManager()
        self._last_audio_path: Path | None = None
        self._synth_done_sig.connect(self._on_synth_done, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("AudioStudioRoot")
        self.setStyleSheet(_AUDIO_STUDIO_QSS)
        self._build_ui(play_audio_fn)
        self._reload_providers()

    def _build_ui(self, play_audio_fn: Callable[[Path], None] | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        hdr = QFrame()
        hdr.setObjectName("AudioCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.addWidget(QLabel("<b style='font-size:18px; color:#F8F7FB;'>Chuyển văn bản thành giọng nói AI (Text to Speech)</b> · <span style='color:#AAA3B8;'>12 Preset thật · Chuẩn hóa tiếng Việt · Xuất 48kHz -16 LUFS</span>"), 1)
        btn_bench = QPushButton(" Kiểm tra hiệu suất AI")
        btn_bench.setObjectName("AudioBtnSec")
        btn_bench.setIcon(make_svg_icon("gauge", "#22D3EE", 15))
        btn_bench.clicked.connect(self._run_benchmark)
        hl.addWidget(btn_bench)
        root.addWidget(hdr)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(6)

        # CỘT TRÁI: SOẠN THẢO & CHUẨN HÓA TIẾNG VIỆT
        left = QFrame()
        left.setObjectName("AudioCard")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)

        lt = QHBoxLayout()
        btn_imp = QPushButton(" Nhập TXT / SRT / VTT")
        btn_imp.setObjectName("AudioBtnCyan")
        btn_imp.clicked.connect(self._import_text_file)
        btn_norm = QPushButton(" Chuẩn hóa số / ngày / tiền tệ")
        btn_norm.setObjectName("AudioBtnSec")
        btn_norm.clicked.connect(self._normalize_editor_text)
        lt.addWidget(btn_imp)
        lt.addWidget(btn_norm)
        lt.addStretch()
        ll.addLayout(lt)

        self.edt_text = QPlainTextEdit()
        self.edt_text.setPlaceholderText("Nhập hoặc dán văn bản tiếng Việt cần tạo giọng đọc tại đây...")
        self.edt_text.textChanged.connect(self._update_text_stats)
        ll.addWidget(self.edt_text, 1)

        self.lbl_stats = QLabel("0 ký tự · 0 từ · 0 câu · Thời lượng dự kiến: 0.0s")
        self.lbl_stats.setStyleSheet("color: #22D3EE; font-family: 'Consolas', monospace; font-size: 11.5px;")
        ll.addWidget(self.lbl_stats)

        self.player = SharedAudioPlayerWidget(play_audio_fn=play_audio_fn)
        ll.addWidget(self.player)
        split.addWidget(left)

        # CỘT PHẢI: CÀI ĐẶT GIỌNG & 12 PRESET
        right = QFrame()
        right.setObjectName("AudioCard")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)
        rl.addWidget(QLabel("<b style='color:#F8F7FB; font-size:14px;'>Cài đặt giọng đọc & 12 Preset AI</b>"))

        grid = QGridLayout()
        grid.setSpacing(8)
        self.cmb_provider = QComboBox()
        self.cmb_provider.currentIndexChanged.connect(self._reload_voices)
        self.cmb_voice = QComboBox()
        self.cmb_preset = QComboBox()
        for p in self.preset_mgr.list_presets():
            self.cmb_preset.addItem(p.name, p.id)
        self.cmb_preset.currentIndexChanged.connect(self._apply_selected_preset)

        self.sld_speed = QSlider(Qt.Orientation.Horizontal)
        self.sld_speed.setRange(50, 200)
        self.sld_speed.setValue(100)
        self.lbl_speed = QLabel("1.00x")
        self.sld_speed.valueChanged.connect(lambda v: (self.lbl_speed.setText(f"{v / 100:.2f}x"), self._update_text_stats()))

        self.sld_pitch = QSlider(Qt.Orientation.Horizontal)
        self.sld_pitch.setRange(-60, 60)
        self.sld_pitch.setValue(0)
        self.lbl_pitch = QLabel("0.0 st")
        self.sld_pitch.valueChanged.connect(lambda v: self.lbl_pitch.setText(f"{v / 10:+.1f} st"))

        self.spn_pause = QSpinBox()
        self.spn_pause.setRange(0, 2000)
        self.spn_pause.setValue(260)
        self.spn_pause.setSuffix(" ms")

        self.cmb_export_fmt = QComboBox()
        for f_code, f_lbl in (("wav", "WAV (PCM 48kHz)"), ("mp3", "MP3 (192 kbps)"), ("flac", "FLAC (Lossless)"), ("aac", "AAC (192 kbps)"), ("m4a", "M4A (192 kbps)")):
            self.cmb_export_fmt.addItem(f_lbl, f_code)

        self.chk_norm_lufs = QCheckBox("Chuẩn hóa âm lượng -16 LUFS / -1 dBTP")
        self.chk_norm_lufs.setChecked(True)
        self.chk_norm_lufs.setStyleSheet("color:#F8F7FB;")

        grid.addWidget(QLabel("Nhà cung cấp:"), 0, 0)
        grid.addWidget(self.cmb_provider, 0, 1, 1, 2)
        grid.addWidget(QLabel("Giọng đọc:"), 1, 0)
        grid.addWidget(self.cmb_voice, 1, 1, 1, 2)
        grid.addWidget(QLabel("Preset giọng:"), 2, 0)
        grid.addWidget(self.cmb_preset, 2, 1, 1, 2)
        grid.addWidget(QLabel("Tốc độ:"), 3, 0)
        grid.addWidget(self.sld_speed, 3, 1)
        grid.addWidget(self.lbl_speed, 3, 2)
        grid.addWidget(QLabel("Cao độ:"), 4, 0)
        grid.addWidget(self.sld_pitch, 4, 1)
        grid.addWidget(self.lbl_pitch, 4, 2)
        grid.addWidget(QLabel("Khoảng nghỉ:"), 5, 0)
        grid.addWidget(self.spn_pause, 5, 1, 1, 2)
        grid.addWidget(QLabel("Định dạng xuất:"), 6, 0)
        grid.addWidget(self.cmb_export_fmt, 6, 1, 1, 2)
        rl.addLayout(grid)
        rl.addWidget(self.chk_norm_lufs)

        btns = QHBoxLayout()
        self.btn_synthesize = QPushButton(" Tạo giọng đọc AI")
        self.btn_synthesize.setObjectName("AudioBtnPrimary")
        self.btn_synthesize.setIcon(make_svg_icon("mic", "#FFFFFF", 15))
        self.btn_synthesize.clicked.connect(self._synthesize_now)
        self.btn_export = QPushButton(" Xuất âm thanh")
        self.btn_export.setObjectName("AudioBtnSec")
        self.btn_export.setIcon(make_svg_icon("download", "#22D3EE", 15))
        self.btn_export.clicked.connect(self._export_audio)
        btns.addWidget(self.btn_synthesize, 1)
        btns.addWidget(self.btn_export)
        rl.addLayout(btns)
        rl.addStretch()
        split.addWidget(right)
        split.setSizes([660, 480])
        root.addWidget(split, 1)

    def set_text_content(self, text: str) -> None:
        self.edt_text.setPlainText(text)
        self._update_text_stats()

    def _reload_providers(self) -> None:
        self.cmb_provider.blockSignals(True)
        self.cmb_provider.clear()
        for spec in self.registry.list_specs("tts"):
            if spec.implemented:
                self.cmb_provider.addItem(spec.name, spec.id)
        self.cmb_provider.blockSignals(False)
        self._reload_voices()

    def _reload_voices(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        self.cmb_voice.clear()
        if not pid:
            return
        try:
            prov = self.registry.get_tts_provider(pid)
            for v in prov.list_voices():
                self.cmb_voice.addItem(f"{v.name} ({v.language})", v.id)
        except Exception as exc:
            self.cmb_voice.addItem(f"(Lỗi tải giọng: {exc})", "")

    def _apply_selected_preset(self) -> None:
        pid = str(self.cmb_preset.currentData() or "")
        preset = self.preset_mgr.get(pid)
        if preset is None:
            return
        self.sld_speed.setValue(int(round(preset.speed * 100)))
        self.sld_pitch.setValue(int(round(preset.pitch_semitones * 10)))
        self.spn_pause.setValue(int(preset.pause_ms))

    def _update_text_stats(self) -> None:
        st = compute_text_stats(self.edt_text.toPlainText(), speed=self.sld_speed.value() / 100.0)
        self.lbl_stats.setText(
            f"{st['chars']} ký tự · {st['words']} từ · {st['sentences']} câu · Thời lượng dự kiến: {st['est_duration_sec']:.1f}s"
        )

    def _import_text_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Nhập văn bản / phụ đề", "", "Tệp chữ (*.txt *.srt *.vtt *.ass)")
        if not p:
            return
        fp = Path(p)
        if fp.suffix.lower() in (".srt", ".vtt", ".ass"):
            doc = load_subtitle(fp)
            self.set_text_content("\n".join(s.translated_text or s.source_text for s in doc.segments))
        else:
            self.set_text_content(fp.read_text(encoding="utf-8-sig", errors="replace"))

    def _normalize_editor_text(self) -> None:
        norm = normalize_vietnamese_tts_text(self.edt_text.toPlainText())
        self.edt_text.setPlainText(norm)
        show_toast(self, "Đã chuẩn hóa số, ngày tháng & đơn vị tiền tệ tiếng Việt.", "success")

    def _synthesize_now(self) -> None:
        txt = self.edt_text.toPlainText().strip()
        if not txt:
            QMessageBox.information(self, "Chưa có văn bản", "Vui lòng nhập hoặc dán nội dung văn bản cần đọc.")
            return
        pid = str(self.cmb_provider.currentData() or "")
        vid = str(self.cmb_voice.currentData() or "")
        speed = self.sld_speed.value() / 100.0
        pitch = self.sld_pitch.value() / 10.0
        self.btn_synthesize.setEnabled(False)

        def _worker() -> None:
            try:
                prov = self.registry.get_tts_provider(pid)
                raw, ext = prov.synthesize(txt, vid, SynthesisOptions(speed=speed, pitch=pitch))
                out_p = Path(tempfile.gettempdir()) / f"d98_tts_studio_{int(speed * 100)}{ext}"
                out_p.write_bytes(raw)
                vr = validate_tts_audio_file(out_p, job_id="tts_studio", segment_id=1, audio_engine=self.audio_engine)
                if not vr.valid:
                    raise RuntimeError(vr.reason)
                self._synth_done_sig.emit(True, str(out_p), f"Tạo giọng thành công ({vr.duration_sec:.1f}s · RMS {vr.rms_dbfs:.1f} dBFS).")
            except Exception as exc:
                self._synth_done_sig.emit(False, "", str(exc))

        threading.Thread(target=_worker, name="d98-tts-studio", daemon=True).start()

    def _on_synth_done(self, ok: bool, audio_path: str, msg: str) -> None:
        self.btn_synthesize.setEnabled(True)
        if ok and audio_path:
            self._last_audio_path = Path(audio_path)
            self.player.load_audio(self._last_audio_path)
            show_toast(self, msg, "success")
        else:
            QMessageBox.warning(self, "Không thể tạo giọng đọc", msg)

    def _export_audio(self) -> None:
        if not self._last_audio_path or not self._last_audio_path.is_file():
            QMessageBox.information(self, "Chưa có âm thanh", "Hãy nhấn 'Tạo giọng đọc AI' trước khi xuất file.")
            return
        fmt = str(self.cmb_export_fmt.currentData() or "wav")
        p, _ = QFileDialog.getSaveFileName(self, "Xuất file âm thanh", f"demo98_voice.{fmt}", f"{fmt.upper()} (*.{fmt})")
        if not p:
            return
        try:
            export_processed_audio_ffmpeg(
                self._last_audio_path,
                Path(p),
                audio_engine=self.audio_engine,
                fmt=fmt,
                sample_rate=48000,
                normalize_lufs=self.chk_norm_lufs.isChecked(),
            )
            show_toast(self, f"Đã xuất âm thanh chuẩn 48kHz: {Path(p).name}", "success")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi xuất âm thanh", str(exc))

    def _run_benchmark(self) -> None:
        pid = str(self.cmb_provider.currentData() or "")
        vid = str(self.cmb_voice.currentData() or "")
        if not pid:
            return
        try:
            prov = self.registry.get_tts_provider(pid)
            res = run_audio_ai_benchmark(prov, vid, audio_engine=self.audio_engine)
            QMessageBox.information(
                self,
                "Kết quả Benchmark AI thực tế",
                f"• Trạng thái âm thanh: {'Hợp lệ' if res['valid'] else 'Lỗi'} ({res['reason']})\n"
                f"• Thời gian tạo giọng: {res['latency_ms']:.1f} ms\n"
                f"• Thời lượng đầu ra: {res['audio_duration_sec']:.2f} s\n"
                f"• Hệ số tốc độ (RTF): {res['rtf']}x\n"
                f"• RMS / Peak: {res['rms_dbfs']:.1f} / {res['peak_dbfs']:.1f} dBFS\n\n"
                f"Lưu ý: {res['subjective_note']}",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi Benchmark", str(exc))
