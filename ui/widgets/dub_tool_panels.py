from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from ui.icons import make_svg_icon


def _scroll_wrap(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setFrameShape(QScrollArea.Shape.NoFrame)
    sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    sc.setWidget(inner)
    return sc


# ======================================================================
# 1. THUMBNAIL STUDIO PANEL
# ======================================================================
@dataclass
class ThumbnailConfig:
    source_image: str = ""
    title_text: str = ""
    subtitle_text: str = ""
    font_family: str = "Segoe UI"
    font_size: int = 52
    text_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_px: int = 4
    shadow_enabled: bool = True
    logo_path: str = ""
    aspect_ratio: str = "16:9"  # "16:9" | "9:16" | "1:1"


class ThumbnailStudioPanel(QWidget):
    """Panel tạo ảnh bìa Thumbnail: chụp khung Playhead, chọn ảnh, chèn chữ/logo, cắt 16:9/9:16/1:1, xuất PNG/JPG, lưu mẫu."""

    config_changed = Signal(object)

    def __init__(self, get_video_info_fn=None, preset_file: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._get_video_info = get_video_info_fn
        self._preset_file = preset_file or (Path(__file__).resolve().parent.parent.parent / "data" / "thumbnail_presets.json")
        self._cfg = ThumbnailConfig()
        self._audio_engine = AudioEngine()

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(8)

        # Preview ảnh bìa
        self.lbl_preview = QLabel("Chưa có ảnh bìa · Bấm 'Chụp Playhead' hoặc 'Chọn ảnh'")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setFixedHeight(160)
        self.lbl_preview.setStyleSheet("background-color: #101114; border: 1px solid #303236; border-radius: 8px; color: #A1A1AA; font-size: 11px;")
        lay.addWidget(self.lbl_preview)

        # Nút nguồn ảnh
        src_row = QHBoxLayout()
        btn_cap = QPushButton(" Chụp Playhead")
        btn_cap.setIcon(make_svg_icon("image", "#D4D4DC", 14))
        btn_cap.clicked.connect(self.capture_at_playhead)
        btn_pick = QPushButton(" Chọn ảnh...")
        btn_pick.setIcon(make_svg_icon("folder_open", "#D4D4DC", 14))
        btn_pick.clicked.connect(self._pick_image)
        btn_auto = QPushButton(" Đề xuất")
        btn_auto.setIcon(make_svg_icon("sparkles", "#D4D4DC", 14))
        btn_auto.setToolTip("Tự động chọn khung hình nổi bật ở ~20% thời lượng video")
        btn_auto.clicked.connect(self.suggest_highlight_frame)
        for b in (btn_cap, btn_pick, btn_auto):
            src_row.addWidget(b)
        lay.addLayout(src_row)

        form = QFormLayout()
        form.setSpacing(6)
        self.edt_title = QLineEdit()
        self.edt_title.setPlaceholderText("Tiêu đề nổi bật trên ảnh bìa...")
        self.edt_title.textChanged.connect(self._sync_and_render)

        self.edt_sub = QLineEdit()
        self.edt_sub.setPlaceholderText("Dòng phụ / số tập...")
        self.edt_sub.textChanged.connect(self._sync_and_render)

        self.cmb_ratio = QComboBox()
        self.cmb_ratio.addItems(["16:9", "9:16", "1:1"])
        self.cmb_ratio.currentTextChanged.connect(self._sync_and_render)

        self.cmb_font = QComboBox()
        self.cmb_font.addItems(["Segoe UI", "Arial", "Impact", "Tahoma", "Montserrat", "Roboto"])
        self.cmb_font.currentTextChanged.connect(self._sync_and_render)

        self.sp_size = QSpinBox()
        self.sp_size.setRange(16, 160)
        self.sp_size.setValue(52)
        self.sp_size.setSuffix(" px")
        self.sp_size.valueChanged.connect(self._sync_and_render)

        col_row = QHBoxLayout()
        self.btn_text_col = QPushButton("Màu chữ")
        self.btn_text_col.clicked.connect(lambda: self._pick_color("text_color"))
        self.btn_out_col = QPushButton("Màu viền")
        self.btn_out_col.clicked.connect(lambda: self._pick_color("outline_color"))
        col_row.addWidget(self.btn_text_col)
        col_row.addWidget(self.btn_out_col)

        self.chk_shadow = QCheckBox("Bật bóng chữ")
        self.chk_shadow.setChecked(True)
        self.chk_shadow.toggled.connect(self._sync_and_render)

        logo_row = QHBoxLayout()
        btn_logo = QPushButton(" Thêm logo kênh...")
        btn_logo.setIcon(make_svg_icon("stamp", "#D4D4DC", 14))
        btn_logo.clicked.connect(self._pick_logo)
        btn_clr_logo = QPushButton("")
        btn_clr_logo.setIcon(make_svg_icon("x", "#A1A1AA", 13))
        btn_clr_logo.setFixedSize(26, 26)
        btn_clr_logo.clicked.connect(self._clear_logo)
        logo_row.addWidget(btn_logo, 1)
        logo_row.addWidget(btn_clr_logo)

        form.addRow("Tiêu đề:", self.edt_title)
        form.addRow("Nội dung phụ:", self.edt_sub)
        form.addRow("Tỷ lệ cắt:", self.cmb_ratio)
        form.addRow("Font chữ:", self.cmb_font)
        form.addRow("Cỡ chữ:", self.sp_size)
        form.addRow("Màu sắc:", col_row)
        form.addRow("", self.chk_shadow)
        form.addRow("Logo kênh:", logo_row)
        lay.addLayout(form)

        # Xuất PNG/JPG & Lưu mẫu
        exp_row = QHBoxLayout()
        btn_exp_png = QPushButton(" Xuất PNG")
        btn_exp_png.setIcon(make_svg_icon("download", "#FFFFFF", 14))
        btn_exp_png.setProperty("primary", True)
        btn_exp_png.clicked.connect(lambda: self.export_thumbnail("PNG"))
        btn_exp_jpg = QPushButton(" Xuất JPG")
        btn_exp_jpg.setIcon(make_svg_icon("download", "#D4D4DC", 14))
        btn_exp_jpg.clicked.connect(lambda: self.export_thumbnail("JPG"))
        btn_save_p = QPushButton(" Lưu mẫu")
        btn_save_p.clicked.connect(self.save_preset)
        for b in (btn_exp_png, btn_exp_jpg, btn_save_p):
            exp_row.addWidget(b)
        lay.addLayout(exp_row)
        lay.addStretch()
        root.addWidget(_scroll_wrap(inner), 1)

    def _capture_frame_at(self, sec: float) -> None:
        if not self._get_video_info:
            return
        vpath, _pos_ms, _dur_ms = self._get_video_info()
        if not vpath or not Path(vpath).is_file():
            QMessageBox.information(self, "Chưa có video", "Vui lòng nhập video trước khi chụp Thumbnail.")
            return
        ff = self._audio_engine._resolve_ffmpeg()
        if not ff:
            return
        out = Path(vpath).parent / f".hvsub_thumb_tmp_{Path(vpath).stem}.png"
        # Chạy FFmpeg chụp khung hình ở luồng nền — không chặn UI Thread (§04)
        import threading
        from PySide6.QtCore import QTimer
        from core.subprocess_utils import run_managed_subprocess

        def _bg_capture() -> None:
            try:
                run_managed_subprocess(
                    [ff, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, sec):.2f}", "-i", str(vpath), "-frames:v", "1", str(out)],
                    label="thumb-capture",
                    timeout=15.0,
                    text=False,
                )
            except Exception:
                return
            if out.is_file():
                def _apply() -> None:
                    self._cfg.source_image = str(out)
                    self._sync_and_render()
                QTimer.singleShot(0, self, _apply)

        threading.Thread(target=_bg_capture, name="dm-thumb-capture", daemon=True).start()

    def capture_at_playhead(self) -> None:
        if not self._get_video_info:
            return
        _vpath, pos_ms, _dur_ms = self._get_video_info()
        self._capture_frame_at(pos_ms / 1000.0)

    def suggest_highlight_frame(self) -> None:
        if not self._get_video_info:
            return
        _vpath, _pos_ms, dur_ms = self._get_video_info()
        self._capture_frame_at(max(1.5, (dur_ms / 1000.0) * 0.22))

    def _pick_image(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh bìa", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
        if p:
            self._cfg.source_image = p
            self._sync_and_render()

    def _pick_logo(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn logo kênh", "", "Logo (*.png *.jpg *.svg *.webp)")
        if p:
            self._cfg.logo_path = p
            self._sync_and_render()

    def _clear_logo(self) -> None:
        self._cfg.logo_path = ""
        self._sync_and_render()

    def _pick_color(self, field_name: str) -> None:
        c = QColorDialog.getColor(QColor(getattr(self._cfg, field_name)), self)
        if c.isValid():
            setattr(self._cfg, field_name, c.name())
            self._sync_and_render()

    def _sync_and_render(self) -> None:
        self._cfg.title_text = self.edt_title.text()
        self._cfg.subtitle_text = self.edt_sub.text()
        self._cfg.aspect_ratio = self.cmb_ratio.currentText()
        self._cfg.font_family = self.cmb_font.currentText()
        self._cfg.font_size = int(self.sp_size.value())
        self._cfg.shadow_enabled = self.chk_shadow.isChecked()
        pm = self.render_thumbnail_pixmap(preview=True)
        if not pm.isNull():
            self.lbl_preview.setPixmap(pm.scaled(self.lbl_preview.width() - 8, self.lbl_preview.height() - 8, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.config_changed.emit(self._cfg)

    def render_thumbnail_pixmap(self, preview: bool = False) -> QPixmap:
        dims = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1080, 1080)}.get(self._cfg.aspect_ratio, (1280, 720))
        w, h = (dims[0] // 2, dims[1] // 2) if preview else dims
        pm = QPixmap(w, h)
        pm.fill(QColor("#111216"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self._cfg.source_image and Path(self._cfg.source_image).is_file():
            src = QPixmap(self._cfg.source_image)
            if not src.isNull():
                scaled = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                x = (w - scaled.width()) // 2
                y = (h - scaled.height()) // 2
                p.drawPixmap(x, y, scaled)

        if self._cfg.logo_path and Path(self._cfg.logo_path).is_file():
            lg = QPixmap(self._cfg.logo_path)
            if not lg.isNull():
                lw = int(w * 0.14)
                lgs = lg.scaledToWidth(lw, Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap(w - lgs.width() - 20, 20, lgs)

        scale = 0.5 if preview else 1.0
        if self._cfg.title_text.strip():
            f = QFont(self._cfg.font_family, max(12, int(self._cfg.font_size * scale)), QFont.Weight.Bold)
            p.setFont(f)
            rect = pm.rect().adjusted(20, int(h * 0.58), -20, -20)
            if self._cfg.shadow_enabled:
                p.setPen(QColor(0, 0, 0, 190))
                p.drawText(rect.translated(3, 3), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self._cfg.title_text)
            p.setPen(QColor(self._cfg.text_color))
            p.drawText(rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self._cfg.title_text)
        if self._cfg.subtitle_text.strip():
            f2 = QFont(self._cfg.font_family, max(10, int(self._cfg.font_size * 0.55 * scale)), QFont.Weight.DemiBold)
            p.setFont(f2)
            rect2 = pm.rect().adjusted(20, int(h * 0.80), -20, -12)
            p.setPen(QColor("#FACC15"))
            p.drawText(rect2, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self._cfg.subtitle_text)
        p.end()
        return pm

    def export_thumbnail(self, fmt: str = "PNG") -> Path | None:
        ext = "png" if fmt.upper() == "PNG" else "jpg"
        path, _ = QFileDialog.getSaveFileName(self, f"Xuất Thumbnail {fmt}", f"thumbnail.{ext}", f"{fmt} (*.{ext})")
        if not path:
            return None
        pm = self.render_thumbnail_pixmap(preview=False)
        pm.save(path, "PNG" if ext == "png" else "JPEG", 95)
        QMessageBox.information(self, "Xuất Thumbnail thành công", f"Đã lưu ảnh bìa tại:\n{path}")
        return Path(path)

    def save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Lưu mẫu Thumbnail", "Nhập tên mẫu:")
        if not ok or not name.strip():
            return
        self._preset_file.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(self._preset_file.read_text(encoding="utf-8")) if self._preset_file.is_file() else {}
        data[name.strip()] = asdict(self._cfg)
        self._preset_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Đã lưu mẫu", f"Đã lưu mẫu Thumbnail '{name.strip()}'.")

    def reset_defaults(self) -> None:
        self._cfg = ThumbnailConfig()
        self.edt_title.clear()
        self.edt_sub.clear()
        self.cmb_ratio.setCurrentIndex(0)
        self.sp_size.setValue(52)
        self.chk_shadow.setChecked(True)
        self.lbl_preview.setText("Chưa có ảnh bìa · Bấm 'Chụp Playhead' hoặc 'Chọn ảnh'")


# ======================================================================
# 2. SUBTITLE STUDIO PANEL
# ======================================================================
@dataclass
class SubtitleStyleConfig:
    enabled: bool = True
    bilingual: bool = False
    auto_wrap: bool = True
    max_chars_per_line: int = 42
    max_lines: int = 2
    font_family: str = "Segoe UI"
    font_size: int = 28
    bold: bool = True
    italic: bool = False
    underline: bool = False
    text_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_width: int = 2
    shadow: bool = True
    bg_color: str = "#000000"
    bg_opacity_pct: int = 45
    corner_radius: int = 6
    line_spacing: float = 1.2
    letter_spacing: int = 0
    align: str = "center"
    bottom_margin_pct: int = 8
    safe_zone: bool = True
    effect: str = "none"  # none | karaoke | word_highlight | speaker_color | fade | popup | word_appear | marquee


class SubtitleStudioPanel(QWidget):
    """Panel Phụ đề Studio: bật/tắt, nhập SRT/ASS/VTT/TXT, song ngữ, định dạng đầy đủ, hiệu ứng Karaoke & Safe Zone."""

    import_requested = Signal()
    sync_translate_requested = Signal()
    open_editor_requested = Signal()
    style_changed = Signal(object)

    def __init__(self, preset_file: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._preset_file = preset_file or (Path(__file__).resolve().parent.parent.parent / "data" / "subtitle_presets.json")
        self._cfg = SubtitleStyleConfig()

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(7)

        self.chk_enabled = QCheckBox("Bật hiển thị phụ đề trên Video")
        self.chk_enabled.setChecked(True)
        self.chk_enabled.toggled.connect(self._emit_style)
        lay.addWidget(self.chk_enabled)

        act_row = QHBoxLayout()
        btn_imp = QPushButton(" Nhập SRT")
        btn_imp.setIcon(make_svg_icon("upload", "#D4D4DC", 14))
        btn_imp.clicked.connect(self.import_requested.emit)
        btn_sync = QPushButton(" Lấy từ Dịch")
        btn_sync.setIcon(make_svg_icon("languages", "#D4D4DC", 14))
        btn_sync.clicked.connect(self.sync_translate_requested.emit)
        btn_edit = QPushButton(" Sửa dòng")
        btn_edit.clicked.connect(self.open_editor_requested.emit)
        for b in (btn_imp, btn_sync, btn_edit):
            act_row.addWidget(b)
        lay.addLayout(act_row)

        opts_row = QHBoxLayout()
        self.chk_bilingual = QCheckBox("Phụ đề song ngữ")
        self.chk_autowrap = QCheckBox("Tự xuống dòng")
        self.chk_autowrap.setChecked(True)
        self.chk_safezone = QCheckBox("Safe Zone")
        self.chk_safezone.setChecked(True)
        for c in (self.chk_bilingual, self.chk_autowrap, self.chk_safezone):
            c.toggled.connect(self._emit_style)
            opts_row.addWidget(c)
        lay.addLayout(opts_row)

        form = QFormLayout()
        form.setSpacing(5)
        self.cmb_font = QComboBox()
        self.cmb_font.addItems(["Segoe UI", "Arial", "Roboto", "Montserrat", "Be Vietnam Pro", "Tahoma"])
        self.cmb_font.currentTextChanged.connect(self._emit_style)

        self.sp_size = QSpinBox()
        self.sp_size.setRange(12, 120)
        self.sp_size.setValue(28)
        self.sp_size.setSuffix(" px")
        self.sp_size.valueChanged.connect(self._emit_style)

        style_row = QHBoxLayout()
        self.chk_b = QCheckBox("Đậm")
        self.chk_b.setChecked(True)
        self.chk_i = QCheckBox("Nghiêng")
        self.chk_u = QCheckBox("Gạch chân")
        self.chk_sh = QCheckBox("Bóng")
        self.chk_sh.setChecked(True)
        for c in (self.chk_b, self.chk_i, self.chk_u, self.chk_sh):
            c.toggled.connect(self._emit_style)
            style_row.addWidget(c)

        self.sp_outline = QSpinBox()
        self.sp_outline.setRange(0, 12)
        self.sp_outline.setValue(2)
        self.sp_outline.setSuffix(" px")
        self.sp_outline.valueChanged.connect(self._emit_style)

        self.sp_bg_op = QSpinBox()
        self.sp_bg_op.setRange(0, 100)
        self.sp_bg_op.setValue(45)
        self.sp_bg_op.setSuffix("%")
        self.sp_bg_op.valueChanged.connect(self._emit_style)

        self.sp_margin = QSpinBox()
        self.sp_margin.setRange(0, 85)
        self.sp_margin.setValue(8)
        self.sp_margin.setSuffix("%")
        self.sp_margin.valueChanged.connect(self._emit_style)

        self.sp_max_chars = QSpinBox()
        self.sp_max_chars.setRange(16, 90)
        self.sp_max_chars.setValue(42)
        self.sp_max_chars.valueChanged.connect(self._emit_style)

        self.cmb_align = QComboBox()
        for lbl, code in (("Căn giữa", "center"), ("Căn trái", "left"), ("Căn phải", "right")):
            self.cmb_align.addItem(lbl, code)
        self.cmb_align.currentIndexChanged.connect(self._emit_style)

        self.cmb_effect = QComboBox()
        for lbl, code in (
            ("Không hiệu ứng", "none"),
            ("Phụ đề Karaoke", "karaoke"),
            ("Highlight từng từ", "word_highlight"),
            ("Đổi màu theo lời thoại", "speaker_color"),
            ("Fade In / Out", "fade"),
            ("Pop Up", "popup"),
            ("Xuất hiện từng từ", "word_appear"),
            ("Chữ chạy theo câu thoại", "marquee"),
        ):
            self.cmb_effect.addItem(lbl, code)
        self.cmb_effect.currentIndexChanged.connect(self._emit_style)

        form.addRow("Font chữ:", self.cmb_font)
        form.addRow("Cỡ chữ:", self.sp_size)
        form.addRow("Kiểu chữ:", style_row)
        form.addRow("Độ dày viền:", self.sp_outline)
        form.addRow("Độ mờ nền:", self.sp_bg_op)
        form.addRow("Cách mép dưới:", self.sp_margin)
        form.addRow("Ký tự tối đa/dòng:", self.sp_max_chars)
        form.addRow("Căn lề:", self.cmb_align)
        form.addRow("Hiệu ứng:", self.cmb_effect)
        lay.addLayout(form)

        btn_save_p = QPushButton(" Lưu Preset phụ đề")
        btn_save_p.clicked.connect(self.save_preset)
        lay.addWidget(btn_save_p)
        lay.addStretch()
        root.addWidget(_scroll_wrap(inner), 1)

    def set_margin_bottom_pct(self, pct: float) -> None:
        """Đồng bộ vị trí lên/xuống từ thao tác kéo trực tiếp trên Video Preview mà không gây lặp tín hiệu."""
        val = max(0, min(85, int(round(float(pct)))))
        self._cfg.bottom_margin_pct = val
        self.sp_margin.blockSignals(True)
        self.sp_margin.setValue(val)
        self.sp_margin.blockSignals(False)

    def _emit_style(self) -> None:
        self._cfg.enabled = self.chk_enabled.isChecked()
        self._cfg.bilingual = self.chk_bilingual.isChecked()
        self._cfg.auto_wrap = self.chk_autowrap.isChecked()
        self._cfg.safe_zone = self.chk_safezone.isChecked()
        self._cfg.font_family = self.cmb_font.currentText()
        self._cfg.font_size = int(self.sp_size.value())
        self._cfg.bold = self.chk_b.isChecked()
        self._cfg.italic = self.chk_i.isChecked()
        self._cfg.underline = self.chk_u.isChecked()
        self._cfg.shadow = self.chk_sh.isChecked()
        self._cfg.outline_width = int(self.sp_outline.value())
        self._cfg.bg_opacity_pct = int(self.sp_bg_op.value())
        self._cfg.bottom_margin_pct = int(self.sp_margin.value())
        self._cfg.max_chars_per_line = int(self.sp_max_chars.value())
        self._cfg.align = str(self.cmb_align.currentData() or "center")
        self._cfg.effect = str(self.cmb_effect.currentData() or "none")
        self.style_changed.emit(self._cfg)

    def save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Lưu Preset phụ đề", "Nhập tên Preset:")
        if not ok or not name.strip():
            return
        self._preset_file.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(self._preset_file.read_text(encoding="utf-8")) if self._preset_file.is_file() else {}
        data[name.strip()] = asdict(self._cfg)
        self._preset_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Đã lưu Preset", f"Đã lưu Preset phụ đề '{name.strip()}'.")

    def reset_defaults(self) -> None:
        self._cfg = SubtitleStyleConfig()
        self.chk_enabled.setChecked(True)
        self.chk_bilingual.setChecked(False)
        self.sp_size.setValue(28)
        self.sp_outline.setValue(2)
        self.sp_bg_op.setValue(45)
        self.sp_margin.setValue(8)
        self.cmb_effect.setCurrentIndex(0)
        self._emit_style()


# ======================================================================
# 3. WATERMARK STUDIO PANEL
# ======================================================================
@dataclass
class WatermarkItem:
    id: str
    kind: str = "text"  # "image" | "text"
    source: str = ""    # file path hoặc nội dung chữ
    scale_pct: int = 18
    lock_ratio: bool = True
    opacity_pct: int = 80
    rotation_deg: int = 0
    margin_px: int = 24
    position_9: str = "top_right"  # top_left..bottom_right
    motion: str = "fixed"  # fixed | float | fade
    start_sec: float = 0.0
    end_sec: float = 0.0  # 0 = toàn bộ video


class WatermarkStudioPanel(QWidget):
    """Panel Watermark thương hiệu: mặc định TẮT, hỗ trợ nhiều logo PNG/JPG/SVG/WEBP hoặc chữ, lưới 9 vị trí."""

    watermarks_changed = Signal(bool, list)  # (enabled, list[WatermarkItem])

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[WatermarkItem] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(7)

        self.chk_enabled = QCheckBox("Bật chèn Watermark thương hiệu (Mặc định TẮT)")
        self.chk_enabled.setChecked(False)
        self.chk_enabled.toggled.connect(self._emit_all)
        lay.addWidget(self.chk_enabled)

        add_row = QHBoxLayout()
        btn_img = QPushButton(" + Logo ảnh")
        btn_img.setIcon(make_svg_icon("image", "#D4D4DC", 14))
        btn_img.clicked.connect(self._add_image_wm)
        btn_txt = QPushButton(" + Chữ")
        btn_txt.setIcon(make_svg_icon("type", "#D4D4DC", 14))
        btn_txt.clicked.connect(self._add_text_wm)
        btn_del = QPushButton("")
        btn_del.setIcon(make_svg_icon("trash_2", "#EF4444", 14))
        btn_del.setFixedSize(28, 28)
        btn_del.clicked.connect(self._delete_selected)
        for b in (btn_img, btn_txt, btn_del):
            add_row.addWidget(b)
        lay.addLayout(add_row)

        self.list_w = QListWidget()
        self.list_w.setFixedHeight(88)
        self.list_w.currentRowChanged.connect(self._load_selected_to_form)
        lay.addWidget(self.list_w)

        # Lưới 9 vị trí nhanh (3x3)
        lay.addWidget(QLabel("<b>Chọn nhanh 9 vị trí:</b>"))
        pos_grid = QGridLayout()
        pos_grid.setSpacing(4)
        self._pos_btns: dict[str, QPushButton] = {}
        positions = [
            ("top_left", "↖ Trên trái"), ("top_center", "↑ Trên giữa"), ("top_right", "↗ Trên phải"),
            ("mid_left", "← Giữa trái"), ("center", "● Chính giữa"), ("mid_right", "→ Giữa phải"),
            ("bottom_left", "↙ Dưới trái"), ("bottom_center", "↓ Dưới giữa"), ("bottom_right", "↘ Dưới phải"),
        ]
        for idx, (code, lbl) in enumerate(positions):
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setStyleSheet("font-size: 10.5px; padding: 3px;")
            b.clicked.connect(lambda _=False, c=code: self._set_pos(c))
            self._pos_btns[code] = b
            pos_grid.addWidget(b, idx // 3, idx % 3)
        lay.addLayout(pos_grid)

        form = QFormLayout()
        self.sp_scale = QSpinBox()
        self.sp_scale.setRange(5, 100)
        self.sp_scale.setValue(18)
        self.sp_scale.setSuffix("%")
        self.sp_scale.valueChanged.connect(self._update_selected_from_form)

        self.sp_opacity = QSpinBox()
        self.sp_opacity.setRange(0, 100)
        self.sp_opacity.setValue(80)
        self.sp_opacity.setSuffix("%")
        self.sp_opacity.valueChanged.connect(self._update_selected_from_form)

        self.sp_rot = QSpinBox()
        self.sp_rot.setRange(-180, 180)
        self.sp_rot.setSuffix("°")
        self.sp_rot.valueChanged.connect(self._update_selected_from_form)

        self.sp_margin = QSpinBox()
        self.sp_margin.setRange(0, 200)
        self.sp_margin.setValue(24)
        self.sp_margin.setSuffix(" px")
        self.sp_margin.valueChanged.connect(self._update_selected_from_form)

        self.cmb_motion = QComboBox()
        for lbl, code in (("Cố định", "fixed"), ("Chuyển động nhẹ", "float"), ("Fade In / Out", "fade")):
            self.cmb_motion.addItem(lbl, code)
        self.cmb_motion.currentIndexChanged.connect(self._update_selected_from_form)

        form.addRow("Kích thước:", self.sp_scale)
        form.addRow("Độ trong suốt:", self.sp_opacity)
        form.addRow("Góc xoay:", self.sp_rot)
        form.addRow("Khoảng cách lề:", self.sp_margin)
        form.addRow("Chuyển động:", self.cmb_motion)
        lay.addLayout(form)
        lay.addStretch()
        root.addWidget(_scroll_wrap(inner), 1)

    def _add_image_wm(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn Logo Watermark", "", "Ảnh (*.png *.jpg *.svg *.webp)")
        if not p:
            return
        self._items.append(WatermarkItem(id=f"wm_{len(self._items) + 1}", kind="image", source=p))
        self.chk_enabled.setChecked(True)
        self._refresh_list(select_last=True)

    def _add_text_wm(self) -> None:
        txt, ok = QInputDialog.getText(self, "Thêm Watermark chữ", "Nhập nội dung thương hiệu (VD: @Demo98):")
        if not ok or not txt.strip():
            return
        self._items.append(WatermarkItem(id=f"wm_{len(self._items) + 1}", kind="text", source=txt.strip()))
        self.chk_enabled.setChecked(True)
        self._refresh_list(select_last=True)

    def _delete_selected(self) -> None:
        r = self.list_w.currentRow()
        if 0 <= r < len(self._items):
            self._items.pop(r)
            self._refresh_list()

    def _refresh_list(self, select_last: bool = False) -> None:
        self.list_w.clear()
        for it in self._items:
            name = Path(it.source).name if it.kind == "image" else it.source
            self.list_w.addItem(f"[{'Ảnh' if it.kind == 'image' else 'Chữ'}] {name}")
        if select_last and self._items:
            self.list_w.setCurrentRow(len(self._items) - 1)
        self._emit_all()

    def _load_selected_to_form(self, row: int) -> None:
        if not (0 <= row < len(self._items)):
            return
        it = self._items[row]
        self.sp_scale.setValue(it.scale_pct)
        self.sp_opacity.setValue(it.opacity_pct)
        self.sp_rot.setValue(it.rotation_deg)
        self.sp_margin.setValue(it.margin_px)
        for code, b in self._pos_btns.items():
            b.setChecked(code == it.position_9)

    def _set_pos(self, code: str) -> None:
        for c, b in self._pos_btns.items():
            b.setChecked(c == code)
        r = self.list_w.currentRow()
        if 0 <= r < len(self._items):
            self._items[r].position_9 = code
            self._emit_all()

    def _update_selected_from_form(self) -> None:
        r = self.list_w.currentRow()
        if not (0 <= r < len(self._items)):
            return
        it = self._items[r]
        it.scale_pct = int(self.sp_scale.value())
        it.opacity_pct = int(self.sp_opacity.value())
        it.rotation_deg = int(self.sp_rot.value())
        it.margin_px = int(self.sp_margin.value())
        it.motion = str(self.cmb_motion.currentData() or "fixed")
        self._emit_all()

    def _emit_all(self) -> None:
        self.watermarks_changed.emit(self.chk_enabled.isChecked(), list(self._items))

    def reset_defaults(self) -> None:
        self._items.clear()
        self.chk_enabled.setChecked(False)
        self._refresh_list()


# ======================================================================
# 4. OVERLAY STUDIO PANEL (LỚP PHỦ · PIP · CHROMA KEY · BLEND MODES)
# ======================================================================
@dataclass
class OverlayLayerItem:
    id: str
    path: str
    mode: str = "pip"  # pip | frame | bg_image | bg_video | blur_vertical_bg
    blend_mode: str = "normal"  # normal | multiply | screen | overlay | soft_light
    opacity_pct: int = 100
    corner_radius: int = 8
    rotation_deg: int = 0
    flip_h: bool = False
    flip_v: bool = False
    chroma_key: bool = False
    speed: float = 1.0
    audio_enabled: bool = False


class OverlayStudioPanel(QWidget):
    """Panel Lớp phủ Overlay: PIP, Khung trang trí, Làm mờ nền dọc, Chroma Key, 5 Blend Mode, nhiều lớp độc lập."""

    overlays_changed = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layers: list[OverlayLayerItem] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(7)

        top = QHBoxLayout()
        btn_add = QPushButton(" + Thêm Ảnh / Video / GIF")
        btn_add.setIcon(make_svg_icon("layers", "#FFFFFF", 14))
        btn_add.setProperty("primary", True)
        btn_add.clicked.connect(self._add_overlay)
        btn_del = QPushButton("")
        btn_del.setIcon(make_svg_icon("trash_2", "#EF4444", 14))
        btn_del.setFixedSize(28, 28)
        btn_del.clicked.connect(self._del_overlay)
        top.addWidget(btn_add, 1)
        top.addWidget(btn_del)
        lay.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.setFixedHeight(96)
        self.list_w.currentRowChanged.connect(self._load_layer)
        lay.addWidget(self.list_w)

        form = QFormLayout()
        self.cmb_mode = QComboBox()
        for lbl, code in (
            ("Picture in Picture (PIP)", "pip"),
            ("Khung trang trí", "frame"),
            ("Hình nền", "bg_image"),
            ("Video nền", "bg_video"),
            ("Làm mờ nền video dọc", "blur_vertical_bg"),
        ):
            self.cmb_mode.addItem(lbl, code)
        self.cmb_mode.currentIndexChanged.connect(self._save_layer)

        self.cmb_blend = QComboBox()
        for lbl, code in (("Normal", "normal"), ("Multiply", "multiply"), ("Screen", "screen"), ("Overlay", "overlay"), ("Soft Light", "soft_light")):
            self.cmb_blend.addItem(lbl, code)
        self.cmb_blend.currentIndexChanged.connect(self._save_layer)

        self.sp_op = QSpinBox()
        self.sp_op.setRange(0, 100)
        self.sp_op.setValue(100)
        self.sp_op.setSuffix("%")
        self.sp_op.valueChanged.connect(self._save_layer)

        self.sp_rad = QSpinBox()
        self.sp_rad.setRange(0, 100)
        self.sp_rad.setValue(8)
        self.sp_rad.setSuffix(" px")
        self.sp_rad.valueChanged.connect(self._save_layer)

        self.sp_rot = QSpinBox()
        self.sp_rot.setRange(-180, 180)
        self.sp_rot.setSuffix("°")
        self.sp_rot.valueChanged.connect(self._save_layer)

        self.sp_spd = QDoubleSpinBox()
        self.sp_spd.setRange(0.25, 4.0)
        self.sp_spd.setValue(1.0)
        self.sp_spd.setSuffix("x")
        self.sp_spd.valueChanged.connect(self._save_layer)

        self.chk_chroma = QCheckBox("Xóa phông xanh (Chroma Key)")
        self.chk_flip_h = QCheckBox("Lật ngang")
        self.chk_flip_v = QCheckBox("Lật dọc")
        self.chk_audio = QCheckBox("Bật âm thanh lớp phủ")
        for c in (self.chk_chroma, self.chk_flip_h, self.chk_flip_v, self.chk_audio):
            c.toggled.connect(self._save_layer)

        form.addRow("Chế độ lớp phủ:", self.cmb_mode)
        form.addRow("Blend Mode:", self.cmb_blend)
        form.addRow("Độ trong suốt:", self.sp_op)
        form.addRow("Bo góc:", self.sp_rad)
        form.addRow("Góc xoay:", self.sp_rot)
        form.addRow("Tốc độ:", self.sp_spd)
        for c in (self.chk_chroma, self.chk_flip_h, self.chk_flip_v, self.chk_audio):
            form.addRow("", c)
        lay.addLayout(form)
        lay.addStretch()
        root.addWidget(_scroll_wrap(inner), 1)

    def _add_overlay(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Chọn tệp lớp phủ", "", "Media (*.png *.jpg *.webp *.gif *.mp4 *.mov *.webm)")
        if not p:
            return
        self._layers.append(OverlayLayerItem(id=f"ov_{len(self._layers) + 1}", path=p))
        self._refresh_list(select_last=True)

    def _del_overlay(self) -> None:
        r = self.list_w.currentRow()
        if 0 <= r < len(self._layers):
            self._layers.pop(r)
            self._refresh_list()

    def _refresh_list(self, select_last: bool = False) -> None:
        self.list_w.clear()
        for ly in self._layers:
            self.list_w.addItem(f"[{ly.mode.upper()}] {Path(ly.path).name}")
        if select_last and self._layers:
            self.list_w.setCurrentRow(len(self._layers) - 1)
        self.overlays_changed.emit(list(self._layers))

    def _load_layer(self, row: int) -> None:
        if not (0 <= row < len(self._layers)):
            return
        ly = self._layers[row]
        self.sp_op.setValue(ly.opacity_pct)
        self.sp_rad.setValue(ly.corner_radius)
        self.sp_rot.setValue(ly.rotation_deg)
        self.sp_spd.setValue(ly.speed)
        self.chk_chroma.setChecked(ly.chroma_key)
        self.chk_flip_h.setChecked(ly.flip_h)
        self.chk_flip_v.setChecked(ly.flip_v)
        self.chk_audio.setChecked(ly.audio_enabled)

    def _save_layer(self) -> None:
        r = self.list_w.currentRow()
        if not (0 <= r < len(self._layers)):
            return
        ly = self._layers[r]
        ly.mode = str(self.cmb_mode.currentData() or "pip")
        ly.blend_mode = str(self.cmb_blend.currentData() or "normal")
        ly.opacity_pct = int(self.sp_op.value())
        ly.corner_radius = int(self.sp_rad.value())
        ly.rotation_deg = int(self.sp_rot.value())
        ly.speed = float(self.sp_spd.value())
        ly.chroma_key = self.chk_chroma.isChecked()
        ly.flip_h = self.chk_flip_h.isChecked()
        ly.flip_v = self.chk_flip_v.isChecked()
        ly.audio_enabled = self.chk_audio.isChecked()
        self.overlays_changed.emit(list(self._layers))

    def reset_defaults(self) -> None:
        self._layers.clear()
        self._refresh_list()
