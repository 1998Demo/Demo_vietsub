from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.audio_engine import AudioEngine
from core.branding import get_branding, render_brand_logo_pixmap
from core.home_dashboard_service import (
    HOME_DESIGN_TOKENS as DT,
    HomeProjectPrefsStore,
    HomeThumbnailService,
    MediaMetadata,
    SystemMetricsSnapshot,
    VIDEO_EXTENSIONS,
    classify_project_media,
    collect_system_metrics,
    format_duration_hms,
    format_relative_time_vi,
)
from core.hv_tracks import extract_audio_waveform_peaks
from core.models import Project
from ui.icons import make_svg_icon


def _open_path_in_explorer(path: Path) -> None:
    try:
        target = path if path.is_dir() else path.parent
        if not target.exists():
            return
        if sys.platform == "win32":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception:
        pass


# ==============================================================================
# 01. HERO BANNER CÔNG NGHỆ AI (ĐEN THAN LOANG ĐỎ + HỌA TIẾT + MINH HỌA VECTOR)
# ==============================================================================
class _HeroTechBanner(QFrame):
    """Hero Banner 196px bo góc 20px, cache nền công nghệ vào QPixmap giúp render siêu nhẹ."""

    def __init__(
        self,
        on_new_project: Callable[[], None],
        on_continue_latest: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("HomeHeroBanner")
        self.setMinimumHeight(186)
        self.setMaximumHeight(206)
        self._bg_cache: QPixmap | None = None
        self._bg_size: tuple[int, int] = (0, 0)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(26, 20, 26, 20)
        lay.setSpacing(20)

        # Bên trái: Logo DM Tool (74px) + Text + 2 nút chính
        left = QHBoxLayout()
        left.setSpacing(18)

        self.lbl_logo = QLabel()
        self.lbl_logo.setFixedSize(74, 74)
        self.lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_logo.setStyleSheet("background: transparent; border: none;")
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(74, dpr=2.0))

        txt_col = QVBoxLayout()
        txt_col.setSpacing(4)
        lbl_hi = QLabel("CHÀO MỪNG TRỞ LẠI!")
        lbl_hi.setStyleSheet(
            f"color: {DT['red_highlight']}; font-size: 11px; font-weight: 800; letter-spacing: 1.4px; background: transparent;"
        )
        brand = get_branding()
        lbl_title = QLabel(brand.app_name)
        lbl_title.setStyleSheet("color: #FFFFFF; font-size: 28px; font-weight: 800; background: transparent;")
        lbl_desc = QLabel("Biến mọi video thành nội dung đa ngôn ngữ với sức mạnh AI.")
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 13.5px; background: transparent;")

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 8, 0, 0)
        btn_row.setSpacing(10)

        self.btn_new = QPushButton(" Tạo dự án mới")
        self.btn_new.setObjectName("HeroPrimaryBtn")
        self.btn_new.setIcon(make_svg_icon("sparkles", "#FFFFFF", 16))
        self.btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new.setFixedHeight(38)
        self.btn_new.clicked.connect(on_new_project)

        self.btn_continue = QPushButton(" Tiếp tục dự án gần nhất")
        self.btn_continue.setObjectName("HeroGhostBtn")
        self.btn_continue.setIcon(make_svg_icon("play", "#FFFFFF", 15))
        self.btn_continue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_continue.setFixedHeight(38)
        self.btn_continue.clicked.connect(on_continue_latest)

        btn_row.addWidget(self.btn_new)
        btn_row.addWidget(self.btn_continue)
        btn_row.addStretch()

        txt_col.addWidget(lbl_hi)
        txt_col.addWidget(lbl_title)
        txt_col.addWidget(lbl_desc)
        txt_col.addLayout(btn_row)

        left.addWidget(self.lbl_logo, 0, Qt.AlignmentFlag.AlignTop)
        left.addLayout(txt_col, 1)
        lay.addLayout(left, 3)

        # Khoảng dành cho hình minh họa vector công nghệ vẽ ở nửa phải
        right_spacer = QWidget()
        right_spacer.setMinimumWidth(230)
        right_spacer.setMaximumWidth(360)
        right_spacer.setStyleSheet("background: transparent;")
        lay.addWidget(right_spacer, 2)

    def set_latest_project_name(self, name: str | None) -> None:
        if name:
            short = name if len(name) <= 22 else f"{name[:20]}…"
            self.btn_continue.setText(f" Tiếp tục: {short}")
            self.btn_continue.setToolTip(f"Tiếp tục dự án gần nhất: {name}")
            self.btn_continue.setEnabled(True)
        else:
            self.btn_continue.setText(" Tiếp tục dự án gần nhất")
            self.btn_continue.setToolTip("Chưa có dự án gần đây")
            self.btn_continue.setEnabled(False)

    def _rebuild_bg_cache(self, w: int, h: int) -> QPixmap:
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, float(DT["radius_banner"]), float(DT["radius_banner"]))
        p.setClipPath(clip)

        # 1. Nền đen than loang đỏ sâu
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#0D0D13"))
        bg.setColorAt(0.55, QColor("#170C14"))
        bg.setColorAt(1.0, QColor("#2D0916"))
        p.fillRect(rect, bg)

        # 2. Ánh sáng đỏ phát từ bên phải
        orb = QRadialGradient(QPointF(w * 0.84, h * 0.45), max(220.0, w * 0.34))
        orb.setColorAt(0.0, QColor(255, 0, 60, 72))
        orb.setColorAt(0.48, QColor(139, 0, 38, 36))
        orb.setColorAt(1.0, QColor(9, 9, 13, 0))
        p.fillRect(rect, orb)

        # Ánh sáng tím phụ siêu nhẹ góc trái trên
        orb2 = QRadialGradient(QPointF(w * 0.12, 0.0), 210.0)
        orb2.setColorAt(0.0, QColor(149, 92, 255, 22))
        orb2.setColorAt(1.0, QColor(9, 9, 13, 0))
        p.fillRect(rect, orb2)

        # 3. Họa tiết Digital Grid mờ (5%)
        p.setPen(QPen(QColor(255, 255, 255, 11), 1.0))
        step = 28
        for x in range(0, w, step):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, step):
            p.drawLine(0, y, w, y)

        # 4. Dải Timeline + Film Strip cách điệu chạy ngang sát đáy
        p.setPen(QPen(QColor(255, 49, 95, 34), 1.0))
        p.drawLine(int(w * 0.46), h - 22, w - 24, h - 22)
        for i in range(18):
            tx = int(w * 0.48) + i * 24
            if tx > w - 28:
                break
            th = 9 if i % 4 == 0 else 4
            p.drawLine(tx, h - 22 - th, tx, h - 22)

        # 5. Hình minh họa công nghệ sáng tạo bên phải (khung video nổi + Play + Waveform đỏ + CC + AI Sparkles)
        cx = w - 165.0
        cy = h * 0.48
        if w >= 680:
            # Đường kết nối AI + hạt sáng
            p.setPen(QPen(QColor(255, 57, 117, 55), 1.2))
            p.drawLine(QPointF(cx - 125, cy - 35), QPointF(cx - 58, cy - 18))
            p.drawLine(QPointF(cx + 62, cy - 28), QPointF(cx + 120, cy - 52))
            p.drawLine(QPointF(cx - 110, cy + 42), QPointF(cx - 48, cy + 28))
            for dx, dy, r in ((-125, -35, 3), (120, -52, 3.5), (-110, 42, 2.5), (105, 46, 3)):
                p.setBrush(QColor(255, 49, 95, 160))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(cx + dx, cy + dy), r, r)

            # Lớp khung hình video xếp nổi (3 lớp glass)
            layers = [
                (QRectF(cx - 72, cy - 50, 144, 88), QColor(255, 255, 255, 14), QColor(255, 255, 255, 26)),
                (QRectF(cx - 60, cy - 42, 134, 82), QColor(27, 27, 38, 170), QColor(255, 23, 77, 75)),
            ]
            for lr, fill_c, brd_c in layers:
                p.setBrush(fill_c)
                p.setPen(QPen(brd_c, 1.2))
                p.drawRoundedRect(lr, 12, 12)

            # Nút Play đỏ cách điệu ở tâm khung video
            p.setBrush(QColor(255, 0, 60, 225))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx + 7, cy - 2), 20, 20)
            tri = QPainterPath()
            tri.moveTo(cx + 2, cy - 9)
            tri.lineTo(cx + 15, cy - 2)
            tri.lineTo(cx + 2, cy + 5)
            tri.closeSubpath()
            p.setBrush(QColor("#FFFFFF"))
            p.drawPath(tri)

            # Sóng âm thanh màu đỏ chạy ngang bên dưới khung
            bars = (0.35, 0.7, 1.0, 0.55, 0.85, 0.45, 0.95, 0.6, 0.4, 0.8, 0.5, 0.65, 0.3)
            p.setPen(QPen(QColor("#FF315F"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            start_x = cx - 56
            for idx, bv in enumerate(bars):
                bx = start_x + idx * 10
                bh = bv * 14.0
                p.drawLine(QPointF(bx, cy + 54 - bh), QPointF(bx, cy + 54 + bh))

            # Badge CC phụ đề nổi góc trên trái khung
            cc_rect = QRectF(cx - 94, cy - 58, 38, 22)
            p.setBrush(QColor(34, 211, 238, 42))
            p.setPen(QPen(QColor(34, 211, 238, 160), 1.0))
            p.drawRoundedRect(cc_rect, 6, 6)
            p.setPen(QColor("#22D3EE"))
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            p.drawText(cc_rect, Qt.AlignmentFlag.AlignCenter, "CC")

            # Badge AI Sparkle góc trên phải
            ai_rect = QRectF(cx + 58, cy - 60, 44, 22)
            p.setBrush(QColor(149, 92, 255, 48))
            p.setPen(QPen(QColor(149, 92, 255, 175), 1.0))
            p.drawRoundedRect(ai_rect, 6, 6)
            p.setPen(QColor("#E9D5FF"))
            p.drawText(ai_rect, Qt.AlignmentFlag.AlignCenter, "AI 4K")

        # Viền mảnh bo góc
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 23, 77, 68), 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, float(DT["radius_banner"]), float(DT["radius_banner"]))
        p.end()
        return pm

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        if self._bg_cache is None or self._bg_size != (w, h):
            self._bg_cache = self._rebuild_bg_cache(w, h)
            self._bg_size = (w, h)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._bg_cache)
        p.end()


# ==============================================================================
# 02. THANH ACTIVE PROCESSING (TỰ ĐỘNG ẨN KHI KHÔNG CÓ TÁC VỤ ĐANG CHẠY)
# ==============================================================================
class _ActiveProcessingBar(QFrame):
    """Hiển thị tác vụ đang xử lý trực tiếp ngay dưới Hero Banner."""

    open_requested = Signal()
    pause_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeActiveProcBar")
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)

        self.lbl_thumb = QLabel()
        self.lbl_thumb.setFixedSize(76, 44)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet("background-color: #101017; border: 1px solid #2C2C38; border-radius: 8px;")

        mid = QVBoxLayout()
        mid.setSpacing(4)
        top = QHBoxLayout()
        self.lbl_name = QLabel("Đang xử lý video...")
        self.lbl_name.setStyleSheet("color: #FFFFFF; font-size: 13.5px; font-weight: 700; background: transparent;")
        self.lbl_stage = QLabel("")
        self.lbl_stage.setStyleSheet(f"color: {DT['red_highlight']}; font-size: 12.5px; font-weight: 700; background: transparent;")
        self.lbl_eta = QLabel("")
        self.lbl_eta.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 12px; background: transparent;")
        top.addWidget(self.lbl_name)
        top.addWidget(self.lbl_stage)
        top.addStretch()
        top.addWidget(self.lbl_eta)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setFixedHeight(6)
        self.prog.setTextVisible(False)
        self.prog.setStyleSheet(
            f"QProgressBar {{ background-color: #252532; border: none; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {DT['brand_red']}, stop:1 {DT['pink_accent']}); border-radius: 3px; }}"
        )
        mid.addLayout(top)
        mid.addWidget(self.prog)

        btn_open = QPushButton("Mở bảng xử lý")
        btn_open.setObjectName("HomeGhostBtn")
        btn_open.setFixedHeight(32)
        btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open.clicked.connect(self.open_requested.emit)

        btn_pause = QPushButton("Tạm dừng")
        btn_pause.setObjectName("HomeGhostBtn")
        btn_pause.setFixedHeight(32)
        btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pause.clicked.connect(self.pause_requested.emit)

        lay.addWidget(self.lbl_thumb)
        lay.addLayout(mid, 1)
        lay.addWidget(btn_open)
        lay.addWidget(btn_pause)

    def update_state(
        self,
        *,
        active: bool,
        video_name: str = "",
        stage_text: str = "",
        percent: int = 0,
        eta_text: str = "",
        thumb_path: str = "",
    ) -> None:
        self.setVisible(bool(active))
        if not active:
            return
        self.lbl_name.setText(video_name or "Tác vụ đang chạy")
        pct = max(0, min(100, int(percent)))
        self.lbl_stage.setText(f"{stage_text} · {pct}%")
        self.lbl_eta.setText(f"Còn khoảng {eta_text}" if eta_text else "")
        self.prog.setValue(pct)
        if thumb_path and Path(thumb_path).is_file():
            pm = QPixmap(thumb_path).scaled(76, 44, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            self.lbl_thumb.setPixmap(pm)
        else:
            self.lbl_thumb.setPixmap(make_svg_icon("film_play", DT["red_highlight"], 22).pixmap(QSize(22, 22)))


# ==============================================================================
# 03. QUICK ACTION CARD (6 THẺ CHỨC NĂNG CHÍNH — HỌA TIẾT RIÊNG + ICON 42px)
# ==============================================================================
class _QuickActionCard(QFrame):
    """Thẻ thao tác nhanh hiện đại: nền tối + khối icon gradient 42px + họa tiết mờ riêng + mũi tên."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        desc: str,
        icon_name: str,
        grad_start: str,
        grad_end: str,
        pattern_kind: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._grad_start = grad_start
        self._grad_end = grad_end
        self._pattern_kind = pattern_kind
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(130)
        self.setMaximumHeight(150)
        self.setToolTip(f"{title} — {desc}")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 15, 16, 15)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)

        icon_box = QLabel()
        icon_box.setFixedSize(44, 44)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {grad_start}, stop:1 {grad_end});"
            "border-radius: 12px; border: none;"
        )
        icon_box.setPixmap(make_svg_icon(icon_name, "#FFFFFF", 22).pixmap(QSize(22, 22)))

        self.lbl_arrow = QLabel("→")
        self.lbl_arrow.setStyleSheet(f"color: {DT['text_muted']}; font-size: 16px; font-weight: 700; background: transparent;")

        top.addWidget(icon_box)
        top.addStretch()
        top.addWidget(self.lbl_arrow, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)

        lbl_t = QLabel(title)
        lbl_t.setStyleSheet("color: #FFFFFF; font-size: 15px; font-weight: 700; background: transparent;")
        lbl_d = QLabel(desc)
        lbl_d.setWordWrap(True)
        lbl_d.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 12px; background: transparent;")

        lay.addWidget(lbl_t)
        lay.addWidget(lbl_d)
        lay.addStretch()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.lbl_arrow.setStyleSheet(f"color: {self._grad_end}; font-size: 16px; font-weight: 700; background: transparent;")
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.lbl_arrow.setStyleSheet(f"color: {DT['text_muted']}; font-size: 16px; font-weight: 700; background: transparent;")
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, float(DT["radius_card"]), float(DT["radius_card"]))
        p.setClipPath(clip)

        # Nền tối + ánh sáng nhấn góc trên trái rất tinh tế
        p.fillRect(rect, QColor(DT["card_hover"] if self._hovered else DT["card_bg"]))
        accent_c = QColor(self._grad_end)
        glow = QRadialGradient(QPointF(34, 34), 145)
        glow.setColorAt(0.0, QColor(accent_c.red(), accent_c.green(), accent_c.blue(), 46 if self._hovered else 24))
        glow.setColorAt(1.0, QColor(accent_c.red(), accent_c.green(), accent_c.blue(), 0))
        p.fillRect(rect, glow)

        # Họa tiết công nghệ mờ riêng cho từng chức năng (góc dưới phải)
        pat_c = QColor(accent_c.red(), accent_c.green(), accent_c.blue(), 34 if self._hovered else 20)
        p.setPen(QPen(pat_c, 1.3))
        if self._pattern_kind == "audio":
            for i, amp in enumerate((8, 18, 12, 24, 14, 20, 10)):
                x = w - 68 + i * 8
                p.drawLine(x, h - 26 - amp // 2, x, h - 26 + amp // 2)
        elif self._pattern_kind == "film":
            p.drawRoundedRect(QRectF(w - 72, h - 46, 56, 32), 5, 5)
            for i in range(4):
                p.drawRect(QRectF(w - 66 + i * 12, h - 43, 6, 4))
                p.drawRect(QRectF(w - 66 + i * 12, h - 21, 6, 4))
        elif self._pattern_kind == "cloud":
            for i in range(4):
                p.drawLine(w - 58 + i * 12, h - 44, w - 58 + i * 12, h - 18)
        elif self._pattern_kind == "timeline":
            p.drawLine(w - 78, h - 30, w - 16, h - 30)
            p.drawRoundedRect(QRectF(w - 70, h - 40, 26, 8), 3, 3)
            p.drawRoundedRect(QRectF(w - 40, h - 26, 22, 8), 3, 3)
        elif self._pattern_kind == "sub":
            p.drawLine(w - 68, h - 36, w - 20, h - 36)
            p.drawLine(w - 68, h - 26, w - 30, h - 26)
            p.drawLine(w - 68, h - 16, w - 42, h - 16)
        else:  # ai network
            pts = [QPointF(w - 62, h - 38), QPointF(w - 38, h - 46), QPointF(w - 22, h - 26), QPointF(w - 48, h - 18)]
            for i in range(len(pts)):
                p.drawLine(pts[i], pts[(i + 1) % len(pts)])
                p.drawEllipse(pts[i], 2.5, 2.5)

        p.setClipping(False)
        brd = QColor(self._grad_end) if self._hovered else QColor(DT["border"])
        p.setPen(QPen(brd, 1.3 if self._hovered else 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, float(DT["radius_card"]), float(DT["radius_card"]))
        p.end()


# ==============================================================================
# 04. VIDEO / SRT / AUDIO PROJECT CARD (3 PHẦN + HOVER PREVIEW + MENU 14 MỤC)
# ==============================================================================
def _render_tech_placeholder_pixmap(
    w: int,
    h: int,
    media_type: str,
    title: str,
    subtitle_line: str,
    waveform_peaks: list[float] | None = None,
) -> QPixmap:
    """Tạo thumbnail công nghệ riêng cho dự án SRT độc lập, Audio Waveform hoặc Edit."""
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    rect = QRectF(0, 0, w, h)
    grad = QLinearGradient(0, 0, w, h)
    if media_type == "audio":
        grad.setColorAt(0.0, QColor("#0F172A"))
        grad.setColorAt(1.0, QColor("#2E1065"))
    elif media_type == "edit":
        grad.setColorAt(0.0, QColor("#151126"))
        grad.setColorAt(1.0, QColor("#31103B"))
    else:  # srt
        grad.setColorAt(0.0, QColor("#141122"))
        grad.setColorAt(1.0, QColor("#251335"))
    p.fillRect(rect, grad)

    if media_type == "audio":
        peaks = waveform_peaks or [0.25, 0.65, 0.85, 0.45, 0.92, 0.55, 0.35, 0.78, 0.6, 0.4] * 4
        mid = h * 0.52
        step = max(3.0, (w - 36) / max(1, len(peaks)))
        p.setPen(QPen(QColor("#22D3EE"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i, pk in enumerate(peaks):
            x = 18 + i * step
            if x > w - 18:
                break
            amp = max(4.0, float(pk) * (h * 0.28))
            p.drawLine(QPointF(x, mid - amp), QPointF(x, mid + amp))
    else:
        # Họa tiết dòng phụ đề mờ + badge CC
        p.setPen(QPen(QColor(149, 92, 255, 45), 1.5))
        for i, lw in enumerate((0.62, 0.46, 0.54)):
            y = h * 0.60 + i * 11
            p.drawLine(QPointF(18, y), QPointF(18 + w * lw, y))
        cc_r = QRectF(w / 2 - 26, h * 0.24, 52, 30)
        p.setBrush(QColor(149, 92, 255, 65))
        p.setPen(QPen(QColor("#A78BFA"), 1.2))
        p.drawRoundedRect(cc_r, 8, 8)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        p.drawText(cc_r, Qt.AlignmentFlag.AlignCenter, "EDIT" if media_type == "edit" else "CC")

    if subtitle_line:
        p.setPen(QColor("#D4D4E4"))
        p.setFont(QFont("Segoe UI", 9.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(12, h - 30, w - 24, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, subtitle_line)
    p.end()
    return pm


class _ProjectGalleryCard(QFrame):
    """Card dự án 3 phần chuẩn Video Thumbnail Gallery (Lưới / Danh sách) + Hover Preview."""

    open_project_requested = Signal(int)
    context_action_requested = Signal(int, str)  # (project_id, action_key)
    hover_preview_started = Signal(object)  # self
    selection_toggled = Signal(int, bool)  # (project_id, selected)
    _hover_frames_ready = Signal(list)  # list[str] file paths (chuyển sang QPixmap trên UI Thread)

    def __init__(
        self,
        project: Project,
        prefs: dict[str, Any],
        media_type: str,
        linked_video: Path | None,
        segment_count: int,
        thumb_service: HomeThumbnailService,
        list_mode: bool = False,
        hover_preview_enabled: bool = True,
        selected: bool = False,
        selection_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self.project_id = int(project.id if project.id is not None else -1)
        self.prefs = dict(prefs)
        self.media_type = media_type
        self.linked_video = linked_video
        self.segment_count = segment_count
        self.thumb_service = thumb_service
        self.list_mode = list_mode
        self.hover_preview_enabled = hover_preview_enabled
        self._selected = bool(selected)
        self._selection_mode = bool(selection_mode)
        self._hovered = False
        self._base_pixmap: QPixmap | None = None
        self._preview_pixmaps: list[QPixmap] = []
        self._preview_idx = 0
        self._meta: MediaMetadata | None = None

        self.setObjectName("ProjectGalleryCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{project.name}\n{project.source_path or 'Dự án cục bộ'}")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self._hover_delay_timer = QTimer(self)
        self._hover_delay_timer.setSingleShot(True)
        self._hover_delay_timer.setInterval(550)
        self._hover_delay_timer.timeout.connect(self._begin_hover_preview)
        self._hover_frames_ready.connect(self._on_hover_frames_ready, Qt.ConnectionType.QueuedConnection)
        self._hover_loading = False

        self._preview_cycle_timer = QTimer(self)
        self._preview_cycle_timer.setInterval(750)
        self._preview_cycle_timer.timeout.connect(self._advance_preview_frame)

        self._build_ui()

    def _build_ui(self) -> None:
        if self.list_mode:
            root = QHBoxLayout(self)
            root.setContentsMargins(10, 10, 12, 10)
            root.setSpacing(14)
            tw, th = 160, 90
        else:
            root = QVBoxLayout(self)
            root.setContentsMargins(10, 10, 10, 12)
            root.setSpacing(8)
            tw, th = 264, 148

        # PHẦN 1: THUMBNAIL 16:9 + BADGE + OVERLAY
        self.thumb_wrap = QFrame()
        self.thumb_wrap.setFixedSize(tw, th)
        self.thumb_wrap.setStyleSheet("background-color: #101017; border-radius: 12px; border: none;")

        self.lbl_thumb = QLabel(self.thumb_wrap)
        self.lbl_thumb.setGeometry(0, 0, tw, th)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet("background: transparent; border-radius: 12px;")

        # Badge góc trên trái
        src_missing = bool(self.project.source_path and not Path(self.project.source_path).is_file())
        if src_missing:
            b_txt, b_bg = "Không tìm thấy file", "rgba(239, 68, 68, 220)"
        elif self.prefs.get("status_badge"):
            b_txt = str(self.prefs["status_badge"])
            b_bg = "rgba(255, 0, 60, 215)" if "Đang" in b_txt else "rgba(45, 212, 191, 210)"
        elif self.media_type == "srt_with_video":
            b_txt, b_bg = "SRT + VIDEO", "rgba(149, 92, 255, 210)"
        elif self.media_type == "srt":
            b_txt, b_bg = "SRT", "rgba(149, 92, 255, 210)"
        elif self.media_type == "audio":
            b_txt, b_bg = "AUDIO", "rgba(34, 211, 238, 200)"
        elif self.media_type == "edit":
            b_txt, b_bg = "EDIT", "rgba(67, 139, 255, 210)"
        else:
            b_txt, b_bg = "VIDEO", "rgba(23, 23, 31, 205)"

        self.lbl_badge = QLabel(b_txt, self.thumb_wrap)
        self.lbl_badge.setStyleSheet(
            f"background-color: {b_bg}; color: #FFFFFF; font-size: 10px; font-weight: 700; "
            "border-radius: 6px; padding: 2px 7px;"
        )
        self.lbl_badge.adjustSize()
        self.lbl_badge.move(8, 8)

        # Cụm nút góc trên phải: Dấu tích chọn tròn tinh tế · Yêu thích · Menu 3 chấm
        pinned = bool(self.prefs.get("pinned", False))
        fav = bool(self.prefs.get("favorite", False))
        self.btn_select = QPushButton("", self.thumb_wrap)
        self.btn_select.setFixedSize(24, 24)
        self.btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select.setToolTip("Chọn / Bỏ chọn dự án này")
        self.btn_select.move(tw - 86, 7)
        self.btn_select.clicked.connect(self._on_select_clicked)

        self.btn_pin = QPushButton("★" if fav else "☆", self.thumb_wrap)
        self.btn_pin.setFixedSize(24, 24)
        self.btn_pin.setToolTip("Yêu thích")
        self.btn_pin.setStyleSheet(
            f"QPushButton {{ background: rgba(16,16,23,190); color: {'#FFAA45' if fav else '#CBD5E1'}; "
            "border: none; border-radius: 6px; font-size: 13px; } QPushButton:hover { background: rgba(255,0,60,210); color: #FFF; }"
        )
        self.btn_pin.move(tw - 58, 7)
        self.btn_pin.clicked.connect(lambda: self.context_action_requested.emit(self.project_id, "favorite"))

        self.btn_more = QPushButton("⋮", self.thumb_wrap)
        self.btn_more.setFixedSize(24, 24)
        self.btn_more.setToolTip("Tùy chọn dự án")
        self.btn_more.setStyleSheet(
            "QPushButton { background: rgba(16,16,23,190); color: #FFFFFF; border: none; border-radius: 6px; font-size: 14px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(255,0,60,210); }"
        )
        self.btn_more.move(tw - 30, 7)
        self.btn_more.clicked.connect(lambda: self._show_context_menu(self.btn_more.mapTo(self, self.btn_more.rect().bottomLeft())))

        if pinned:
            lbl_p = QLabel("GHIM", self.thumb_wrap)
            lbl_p.setStyleSheet(
                "background: rgba(255, 170, 69, 220); color: #09090D; font-size: 9px; font-weight: 800; border-radius: 5px; padding: 1px 5px;"
            )
            lbl_p.adjustSize()
            lbl_p.move(8, 30)

        # Thời lượng / số câu góc dưới phải
        dur_txt = f"{self.segment_count} câu" if self.media_type == "srt" else (self.project.source_format.upper() or "MEDIA")
        self.lbl_dur = QLabel(dur_txt, self.thumb_wrap)
        self.lbl_dur.setStyleSheet(
            "background-color: rgba(9, 9, 13, 210); color: #FFFFFF; font-size: 10.5px; "
            "font-family: 'Consolas', monospace; font-weight: 700; border-radius: 5px; padding: 2px 6px;"
        )
        self.lbl_dur.adjustSize()
        self.lbl_dur.move(tw - self.lbl_dur.width() - 8, th - 24)

        # Nút Play overlay khi hover
        self.lbl_play_ov = QLabel("▶", self.thumb_wrap)
        self.lbl_play_ov.setFixedSize(44, 44)
        self.lbl_play_ov.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_play_ov.setStyleSheet(
            "background-color: rgba(255, 0, 60, 220); color: #FFFFFF; font-size: 18px; border-radius: 22px;"
        )
        self.lbl_play_ov.move((tw - 44) // 2, (th - 44) // 2)
        self.lbl_play_ov.setVisible(False)

        # Đặt placeholder tức thì theo đúng loại dự án (không bị trống khi chờ FFmpeg)
        lang_pair = str(self.prefs.get("lang_pair") or "Trung → Việt")
        sub_line = f"{self.segment_count} câu · {lang_pair}" if self.segment_count > 0 else lang_pair
        init_pm = _render_tech_placeholder_pixmap(tw, th, self.media_type, self.project.name, sub_line)
        self._set_rounded_pixmap(init_pm)

        # PHẦN 2 + PHẦN 3: THANH TIẾN TRÌNH THẬT & THÔNG TIN 3 DÒNG
        info_col = QVBoxLayout()
        info_col.setSpacing(4)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setFixedHeight(4)
        self.prog.setTextVisible(False)
        real_pct = int(self.prefs.get("progress_percent", 0))
        self.prog.setValue(max(0, min(100, real_pct)))
        self.prog.setVisible(real_pct > 0)
        self.prog.setStyleSheet(
            f"QProgressBar {{ background: #262634; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {DT['brand_red'] if real_pct < 100 else DT['green_accent']}; border-radius: 2px; }}"
        )

        title = self.project.name
        if not self.list_mode and len(title) > 30:
            title = f"{title[:28]}…"
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #FFFFFF; font-size: 13.5px; font-weight: 700; background: transparent;")

        fmt_lbl = (self.project.source_format or "SRT").upper()
        meta_txt = f"{fmt_lbl} · {self.segment_count} câu" if self.segment_count > 0 else fmt_lbl
        self.lbl_meta = QLabel(meta_txt)
        self.lbl_meta.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 11.5px; background: transparent;")

        rel = format_relative_time_vi(self.project.updated_at or self.project.created_at)
        self.lbl_sub = QLabel(f"{lang_pair} · {rel}")
        self.lbl_sub.setStyleSheet(f"color: {DT['text_muted']}; font-size: 11px; background: transparent;")

        info_col.addWidget(self.prog)
        info_col.addWidget(self.lbl_title)
        info_col.addWidget(self.lbl_meta)
        info_col.addWidget(self.lbl_sub)
        if self.list_mode:
            info_col.addStretch()

        root.addWidget(self.thumb_wrap)
        root.addLayout(info_col, 1)
        self._refresh_selection_visual()

    def _on_select_clicked(self) -> None:
        self._selected = not self._selected
        self._refresh_selection_visual()
        self.selection_toggled.emit(self.project_id, self._selected)

    def set_selected(self, selected: bool, selection_mode: bool) -> None:
        self._selected = bool(selected)
        self._selection_mode = bool(selection_mode)
        self._refresh_selection_visual()

    def _refresh_selection_visual(self) -> None:
        show_chk = self._selection_mode or self._selected or self._hovered
        self.btn_select.setVisible(show_chk)
        if self._selected:
            self.btn_select.setIcon(make_svg_icon("check", "#FFFFFF", 14))
            self.btn_select.setIconSize(QSize(14, 14))
            self.btn_select.setStyleSheet(
                f"QPushButton {{ background-color: {DT['brand_red']}; border: 1.5px solid #FF5C82; border-radius: 12px; }}"
                "QPushButton:hover { background-color: #FF2958; border-color: #FFFFFF; }"
            )
            self.setStyleSheet(
                f"QFrame#ProjectGalleryCard {{ background-color: rgba(255, 0, 60, 0.10); "
                f"border: 1.5px solid {DT['brand_red']}; border-radius: 14px; }}"
            )
        else:
            self.btn_select.setIcon(make_svg_icon("check", "#CBD5E1", 13))
            self.btn_select.setIconSize(QSize(13, 13))
            self.btn_select.setStyleSheet(
                "QPushButton { background-color: rgba(16, 16, 23, 185); "
                "border: 1px solid rgba(255, 255, 255, 0.24); border-radius: 12px; }"
                f"QPushButton:hover {{ background-color: rgba(255, 0, 60, 0.30); border-color: {DT['brand_red']}; }}"
            )
            bg = DT["card_hover"] if self._hovered else DT["card_bg"]
            bd = DT["border_active"] if self._hovered else DT["border"]
            self.setStyleSheet(
                f"QFrame#ProjectGalleryCard {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 14px; }}"
            )

    def _set_rounded_pixmap(self, pm: QPixmap, store_as_base: bool = True) -> None:
        tw, th = self.thumb_wrap.width(), self.thumb_wrap.height()
        scaled = pm.scaled(tw, th, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        # Cắt tâm + bo góc 12px sắc nét
        out = QPixmap(tw, th)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, tw, th), 12, 12)
        p.setClipPath(clip)
        ox = (scaled.width() - tw) // 2
        oy = (scaled.height() - th) // 2
        p.drawPixmap(0, 0, scaled, ox, oy, tw, th)
        # Overlay gradient đen nhẹ phía dưới cho thời lượng dễ đọc
        ov = QLinearGradient(0, th * 0.55, 0, th)
        ov.setColorAt(0.0, QColor(0, 0, 0, 0))
        ov.setColorAt(1.0, QColor(9, 9, 13, 185))
        p.fillRect(QRectF(0, th * 0.55, tw, th * 0.45), ov)
        p.end()
        if store_as_base:
            self._base_pixmap = out
        self.lbl_thumb.setPixmap(out)

    def apply_loaded_media(self, thumb_path: Path | None, meta: MediaMetadata | None, waveform: list[float] | None = None) -> None:
        self._meta = meta
        tw, th = self.thumb_wrap.width(), self.thumb_wrap.height()
        if thumb_path is not None and thumb_path.is_file():
            pm = QPixmap(str(thumb_path))
            if not pm.isNull():
                self._set_rounded_pixmap(pm, store_as_base=True)
        elif self.media_type == "audio" and waveform:
            dur_s = format_duration_hms(meta.duration_sec) if (meta and meta.duration_sec > 0) else ""
            pm = _render_tech_placeholder_pixmap(tw, th, "audio", self.project.name, dur_s, waveform_peaks=waveform)
            self._set_rounded_pixmap(pm, store_as_base=True)

        if meta is not None:
            parts: list[str] = []
            if meta.resolution_label:
                parts.append(meta.resolution_label)
            if meta.format_label:
                parts.append(meta.format_label)
            if meta.duration_sec > 0:
                hms = format_duration_hms(meta.duration_sec)
                self.lbl_dur.setText(hms)
                self.lbl_dur.adjustSize()
                self.lbl_dur.move(tw - self.lbl_dur.width() - 8, th - 24)
                parts.append(hms)
            elif self.segment_count > 0:
                parts.append(f"{self.segment_count} câu")
            if parts:
                self.lbl_meta.setText(" · ".join(parts))

    def stop_hover_preview(self) -> None:
        self._hover_delay_timer.stop()
        self._preview_cycle_timer.stop()
        if self._base_pixmap is not None:
            self.lbl_thumb.setPixmap(self._base_pixmap)

    def _begin_hover_preview(self) -> None:
        if not self._hovered or not self.hover_preview_enabled or self.linked_video is None or not self.linked_video.is_file():
            return
        self.hover_preview_started.emit(self)
        if self._preview_pixmaps:
            self._preview_idx = 0
            self._preview_cycle_timer.start()
            return
        if self._hover_loading:
            return
        self._hover_loading = True
        vid = self.linked_video

        def _worker() -> None:
            try:
                frames = self.thumb_service.get_or_create_hover_preview_frames(vid, count=5)
                paths = [str(f) for f in frames if f.is_file()]
                try:
                    self._hover_frames_ready.emit(paths)
                except RuntimeError:
                    pass
            except Exception:
                self._hover_loading = False

        threading.Thread(target=_worker, name="d98-hover-preview", daemon=True).start()

    def _on_hover_frames_ready(self, paths: list[str]) -> None:
        self._hover_loading = False
        pms = [QPixmap(p) for p in paths if p and Path(p).is_file()]
        pms = [pm for pm in pms if not pm.isNull()]
        if pms:
            self._preview_pixmaps = pms
            self._start_cycle_if_hovered()

    def _start_cycle_if_hovered(self) -> None:
        if self._hovered and self._preview_pixmaps:
            self._preview_idx = 0
            self._preview_cycle_timer.start()

    def _advance_preview_frame(self) -> None:
        if not self._hovered or not self._preview_pixmaps:
            self.stop_hover_preview()
            return
        pm = self._preview_pixmaps[self._preview_idx % len(self._preview_pixmaps)]
        self._preview_idx += 1
        self._set_rounded_pixmap(pm, store_as_base=False)

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.lbl_play_ov.setVisible(not self._selection_mode)
        self._refresh_selection_visual()
        if not self._selection_mode and self.hover_preview_enabled and self.linked_video is not None and self.linked_video.is_file():
            self._hover_delay_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.lbl_play_ov.setVisible(False)
        self.stop_hover_preview()
        self._refresh_selection_visual()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child not in (self.btn_select, self.btn_pin, self.btn_more):
                if self._selection_mode:
                    self._on_select_clicked()
                else:
                    self.open_project_requested.emit(self.project_id)
        super().mouseReleaseEvent(event)

    def _show_context_menu(self, pos) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background-color: {DT['glass_surface']}; color: #FFFFFF; border: 1px solid {DT['border']}; border-radius: 10px; padding: 6px; }}"
            f"QMenu::item {{ padding: 6px 14px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background-color: {DT['brand_red']}; color: #FFFFFF; }}"
        )
        items = [
            ("continue", "Tiếp tục chỉnh sửa"),
            ("preview", "Xem trước"),
            ("open", "Mở dự án"),
            ("---", ""),
            ("rename", "Đổi tên"),
            ("duplicate", "Nhân bản dự án"),
            ("pin", "Bỏ ghim" if self.prefs.get("pinned") else "Ghim lên đầu"),
            ("favorite", "Bỏ yêu thích" if self.prefs.get("favorite") else "Thêm yêu thích"),
            ("pick_thumb", "Chọn lại ảnh đại diện từ video"),
            ("---", ""),
            ("retranslate", "Dịch lại"),
            ("dub", "Lồng tiếng"),
            ("edit", "Chuyển sang Edit"),
            ("export", "Xuất video"),
            ("---", ""),
            ("open_src", "Mở thư mục nguồn"),
            ("open_out", "Mở thư mục kết quả"),
            ("relink", "Liên kết lại file nguồn"),
            ("---", ""),
            ("hide_recent", "Ẩn khỏi danh sách gần đây"),
            ("delete_project", "Xóa dự án"),
        ]
        for key, label in items:
            if key == "---":
                menu.addSeparator()
                continue
            act = menu.addAction(label)
            if key == "pick_thumb" and (self.linked_video is None or not self.linked_video.is_file()):
                act.setEnabled(False)
            act.triggered.connect(lambda _c=False, k=key: self.context_action_requested.emit(self.project_id, k))
        menu.exec(self.mapToGlobal(pos))


# ==============================================================================
# 05. BIỂU ĐỒ SPARKLINE CPU & 4 SYSTEM MONITOR CARDS + THANH TRẠNG THÁI AI
# ==============================================================================
class _SparklineWidget(QWidget):
    """Biểu đồ đường thực tế siêu nhẹ cho CPU %."""

    def __init__(self, color_hex: str = "#22D3EE", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color_hex)
        self._values: list[float] = []
        self.setFixedHeight(28)

    def push_value(self, val: float) -> None:
        self._values.append(max(0.0, min(100.0, float(val))))
        if len(self._values) > 24:
            self._values.pop(0)
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#101017"))
        if len(self._values) < 2:
            p.setPen(QPen(QColor(self._color.red(), self._color.green(), self._color.blue(), 90), 1.5))
            p.drawLine(4, h - 6, w - 4, h - 6)
            p.end()
            return
        path = QPainterPath()
        fill = QPainterPath()
        n = len(self._values)
        step = (w - 8) / max(1, n - 1)
        for i, v in enumerate(self._values):
            x = 4.0 + i * step
            y = h - 4.0 - (v / 100.0) * (h - 8.0)
            if i == 0:
                path.moveTo(x, y)
                fill.moveTo(x, h - 2.0)
                fill.lineTo(x, y)
            else:
                path.lineTo(x, y)
                fill.lineTo(x, y)
        fill.lineTo(4.0 + (n - 1) * step, h - 2.0)
        fill.closeSubpath()

        fg = QLinearGradient(0, 0, 0, h)
        fg.setColorAt(0.0, QColor(self._color.red(), self._color.green(), self._color.blue(), 65))
        fg.setColorAt(1.0, QColor(self._color.red(), self._color.green(), self._color.blue(), 0))
        p.fillPath(fill, fg)
        p.setPen(QPen(self._color, 1.8))
        p.drawPath(path)
        p.end()


# ==============================================================================
# 06. EMPTY STATE CHUYÊN NGHIỆP (HỖ TRỢ KÉO THẢ VIDEO TRỰC TIẾP)
# ==============================================================================
class _EmptyGalleryState(QFrame):
    """Hiển thị khi người dùng mới chưa có dự án, hỗ trợ kéo thả file video trực tiếp."""

    video_dropped = Signal(str)

    def __init__(
        self,
        on_pick_video: Callable[[], None],
        on_open_project: Callable[[], None],
        on_download_url: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("HomeEmptyState")
        self.setAcceptDrops(True)
        self.setMinimumHeight(210)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 28, 24, 28)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ico = QLabel()
        ico.setFixedSize(58, 58)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 rgba(255,0,60,0.22), stop:1 rgba(149,92,255,0.22));"
            f"border: 1px solid rgba(255,23,77,0.45); border-radius: 16px;"
        )
        ico.setPixmap(make_svg_icon("upload", "#FF315F", 28).pixmap(QSize(28, 28)))

        lbl_t = QLabel("Bắt đầu dự án đầu tiên của bạn")
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_t.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 700; background: transparent;")

        lbl_d = QLabel("Kéo video vào đây để dịch, lồng tiếng hoặc biên tập với AI.")
        lbl_d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_d.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 13px; background: transparent;")

        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.setAlignment(Qt.AlignmentFlag.AlignCenter)

        b1 = QPushButton(" Chọn video")
        b1.setObjectName("HeroPrimaryBtn")
        b1.setIcon(make_svg_icon("film_play", "#FFFFFF", 15))
        b1.setFixedHeight(36)
        b1.setCursor(Qt.CursorShape.PointingHandCursor)
        b1.clicked.connect(on_pick_video)

        b2 = QPushButton(" Mở dự án")
        b2.setObjectName("HomeGhostBtn")
        b2.setIcon(make_svg_icon("folder_open", "#FFFFFF", 15))
        b2.setFixedHeight(36)
        b2.setCursor(Qt.CursorShape.PointingHandCursor)
        b2.clicked.connect(on_open_project)

        b3 = QPushButton(" Tải từ đường dẫn")
        b3.setObjectName("HomeGhostBtn")
        b3.setIcon(make_svg_icon("download", "#22D3EE", 15))
        b3.setFixedHeight(36)
        b3.setCursor(Qt.CursorShape.PointingHandCursor)
        b3.clicked.connect(on_download_url)

        for b in (b1, b2, b3):
            btns.addWidget(b)

        lay.addWidget(ico, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_d)
        lay.addLayout(btns)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if Path(u.toLocalFile()).suffix.lower() in VIDEO_EXTENSIONS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        for u in event.mimeData().urls():
            lp = u.toLocalFile()
            if Path(lp).suffix.lower() in VIDEO_EXTENSIONS:
                self.video_dropped.emit(lp)
                event.acceptProposedAction()
                return


# ==============================================================================
# 07. HOMEVIEW CHÍNH — AI VIDEO STUDIO DASHBOARD HOÀN CHỈNH
# ==============================================================================
class HomeView(QWidget):
    """Trang chủ Demo98 VietSub — AI Video Editing Dashboard hiện đại, mượt nhẹ & responsive."""

    _thumb_ready_sig = Signal(int, str, object, object)  # (project_id, thumb_path_str, MediaMetadata, waveform)
    _metrics_ready_sig = Signal(object)  # SystemMetricsSnapshot

    def __init__(
        self,
        on_new_project: Callable[[], None],
        on_add_video: Callable[[], None],
        on_open_downloader: Callable[[], None],
        on_open_project: Callable[[int], None],
        on_open_ai_manager: Callable[[], None],
        on_open_settings: Callable[[], None],
        *,
        on_open_edit_merge: Callable[[], None] | None = None,
        on_open_translate_srt: Callable[[], None] | None = None,
        on_open_voice_ai: Callable[[], None] | None = None,
        on_delete_project: Callable[[int], None] | None = None,
        on_delete_projects: Callable[[list[int]], None] | None = None,
        on_rename_project: Callable[[int, str], None] | None = None,
        on_duplicate_project: Callable[[int], None] | None = None,
        on_relink_project: Callable[[int, str], None] | None = None,
        on_drop_video: Callable[[str], None] | None = None,
        get_project_segment_count: Callable[[int], int] | None = None,
        audio_engine: AudioEngine | None = None,
        root_dir: Path | None = None,
        prefs_path: Path | None = None,
        thumb_cache_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_new_project = on_new_project
        self.on_add_video = on_add_video
        self.on_open_downloader = on_open_downloader
        self.on_open_project = on_open_project
        self.on_open_ai_manager = on_open_ai_manager
        self.on_open_settings = on_open_settings
        self.on_open_edit_merge = on_open_edit_merge or on_new_project
        self.on_open_translate_srt = on_open_translate_srt or on_new_project
        self.on_open_voice_ai = on_open_voice_ai or on_new_project
        self.on_delete_project = on_delete_project
        self.on_delete_projects = on_delete_projects
        self.on_rename_project = on_rename_project
        self.on_duplicate_project = on_duplicate_project
        self.on_relink_project = on_relink_project
        self.on_drop_video = on_drop_video
        self.get_project_segment_count = get_project_segment_count
        self.root_dir = Path(root_dir or Path.cwd())
        self.audio_engine = audio_engine or AudioEngine()

        self.prefs_store = HomeProjectPrefsStore(prefs_path)
        self.thumb_service = HomeThumbnailService(cache_dir=thumb_cache_dir, audio_engine=self.audio_engine)

        self._projects: list[Project] = []
        self._active_filter: str = "all"
        self._list_mode: bool = False
        self._show_all: bool = False
        self._hover_preview_enabled: bool = True
        self._selection_mode: bool = False
        self._selected_pids: set[int] = set()
        self._visible_pids: list[int] = []
        self._cards_by_pid: dict[int, _ProjectGalleryCard] = {}
        self._active_preview_card: _ProjectGalleryCard | None = None
        self._last_cols: int = 0
        self._metrics_running = False
        self._gallery_gen: int = 0
        self._thumb_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="d98-home-thumb")

        self._thumb_ready_sig.connect(self._on_thumb_ready, Qt.ConnectionType.QueuedConnection)
        self._metrics_ready_sig.connect(self._on_metrics_ready, Qt.ConnectionType.QueuedConnection)

        self.setObjectName("HomeViewRoot")
        self._apply_dashboard_qss()
        self._build_ui()

        # Timer cập nhật System Monitor 4 giây/lần (tự dừng khi ẩn trang để tiết kiệm CPU/GPU)
        self._monitor_timer = QTimer(self)
        self._monitor_timer.setInterval(4000)
        self._monitor_timer.timeout.connect(self.refresh_system_status)

        self.set_projects([])
        self.refresh_system_status()

    def _apply_dashboard_qss(self) -> None:
        self.setStyleSheet(
            f"""
            QWidget#HomeViewRoot {{
                background-color: {DT['main_bg']};
                color: {DT['text_primary']};
                font-family: {DT['font_family']};
            }}
            QPushButton#HeroPrimaryBtn {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {DT['brand_red']}, stop:1 {DT['pink_accent']});
                color: #FFFFFF; border: none; border-radius: {DT['radius_button']}px;
                padding: 0 18px; font-size: 13px; font-weight: 700;
            }}
            QPushButton#HeroPrimaryBtn:hover {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {DT['red_highlight']}, stop:1 #FF5C8D);
            }}
            QPushButton#HeroGhostBtn, QPushButton#HomeGhostBtn {{
                background-color: {DT['glass_surface']};
                color: #FFFFFF; border: 1px solid {DT['border']};
                border-radius: {DT['radius_button']}px; padding: 0 14px; font-size: 12.5px; font-weight: 600;
            }}
            QPushButton#HeroGhostBtn:hover, QPushButton#HomeGhostBtn:hover {{
                background-color: {DT['card_hover']}; border-color: {DT['border_active']};
            }}
            QPushButton#HeroGhostBtn:disabled {{
                color: {DT['text_muted']}; border-color: #20202A;
            }}
            QFrame#HomeActiveProcBar {{
                background-color: {DT['glass_surface']};
                border: 1px solid rgba(255, 23, 77, 0.45);
                border-radius: 14px;
            }}
            QFrame#ProjectGalleryCard {{
                background-color: {DT['card_bg']};
                border: 1px solid {DT['border']};
                border-radius: 14px;
            }}
            QFrame#HomeEmptyState {{
                background-color: {DT['bg_secondary']};
                border: 1.5px dashed {DT['border']};
                border-radius: 16px;
            }}
            QFrame#SysMonCard {{
                background-color: {DT['card_bg']};
                border: 1px solid {DT['border']};
                border-radius: 14px;
            }}
            QFrame#SysAiBar {{
                background-color: {DT['bg_secondary']};
                border: 1px solid {DT['border']};
                border-radius: 12px;
            }}
            QLineEdit#HomeSearchInput, QComboBox#HomeSortCombo {{
                background-color: {DT['bg_secondary']};
                color: #FFFFFF; border: 1px solid {DT['border']};
                border-radius: 9px; padding: 4px 10px; font-size: 12px; min-height: 30px;
            }}
            QLineEdit#HomeSearchInput:focus, QComboBox#HomeSortCombo:focus {{
                border-color: {DT['border_active']};
            }}
            QPushButton#HomeTabBtn {{
                background-color: transparent; color: {DT['text_secondary']};
                border: 1px solid transparent; border-radius: 8px;
                padding: 4px 11px; font-size: 12px; font-weight: 600;
            }}
            QPushButton#HomeTabBtn:hover {{
                background-color: {DT['card_bg']}; color: #FFFFFF;
            }}
            QPushButton#HomeTabBtn[active="true"] {{
                background-color: rgba(255, 0, 60, 0.16);
                color: #FFFFFF; border: 1px solid rgba(255, 23, 77, 0.55);
            }}
            """
        )

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")

        body = QWidget()
        self._body_lay = QVBoxLayout(body)
        self._body_lay.setContentsMargins(22, 18, 22, 24)
        self._body_lay.setSpacing(18)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)

        # ---- 1. HERO BANNER CÔNG NGHỆ AI ----
        self.hero_banner = _HeroTechBanner(
            on_new_project=self.on_new_project,
            on_continue_latest=self._continue_latest_project,
        )
        self.lbl_home_logo = self.hero_banner.lbl_logo
        self._body_lay.addWidget(self.hero_banner)

        # ---- 2. ACTIVE PROCESSING BAR (TỰ ẨN KHI KHÔNG CÓ JOB) ----
        self.active_proc_bar = _ActiveProcessingBar()
        self.active_proc_bar.open_requested.connect(self.on_new_project)
        self._body_lay.addWidget(self.active_proc_bar)

        # ---- 3. 6 QUICK ACTION CARDS ----
        qa_hdr = QLabel("Thao tác nhanh AI Studio")
        qa_hdr.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 700; background: transparent;")
        self._body_lay.addWidget(qa_hdr)

        self._qa_grid = QGridLayout()
        self._qa_grid.setSpacing(int(DT["grid_gap"]))
        qa_specs = [
            ("Dịch & Lồng tiếng AI", "Tự động dịch và lồng tiếng video.", "sparkles", "#FF003C", "#FF3975", "ai", self.on_new_project),
            ("Thêm video", "Nhập video từ máy tính.", "film_play", "#2563EB", "#438BFF", "film", self.on_add_video),
            ("Tải video", "Tải video từ đường dẫn.", "download", "#0891B2", "#22D3EE", "cloud", self.on_open_downloader),
            ("Edit & Ghép video", "Biên tập và ghép nhiều video.", "scissors", "#7C3AED", "#955CFF", "timeline", self.on_open_edit_merge),
            ("Dịch SRT", "Dịch phụ đề đa ngôn ngữ.", "languages", "#0D9488", "#2DD4BF", "sub", self.on_open_translate_srt),
            ("Giọng nói AI", "Tạo giọng đọc và nhận diện lời thoại.", "mic", "#D97706", "#FFAA45", "audio", self.on_open_voice_ai),
        ]
        self._qa_cards: list[_QuickActionCard] = []
        for idx, (t, d, ico, g1, g2, pat, cb) in enumerate(qa_specs):
            card = _QuickActionCard(t, d, ico, g1, g2, pat)
            card.clicked.connect(cb)
            self._qa_cards.append(card)
            self._qa_grid.addWidget(card, idx // 3, idx % 3)
        self._body_lay.addLayout(self._qa_grid)

        # ---- 4. THƯ VIỆN DỰ ÁN & VIDEO GẦN ĐÂY ----
        gal_top = QHBoxLayout()
        gal_top.setSpacing(10)
        lbl_gal = QLabel("Dự án gần đây")
        lbl_gal.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 700; background: transparent;")
        self.lbl_proj_count = QLabel("0")
        self.lbl_proj_count.setStyleSheet(
            f"background-color: rgba(255,0,60,0.18); color: {DT['red_highlight']}; "
            "border-radius: 10px; padding: 2px 9px; font-size: 12px; font-weight: 700;"
        )

        self.edt_search = QLineEdit()
        self.edt_search.setObjectName("HomeSearchInput")
        self.edt_search.setPlaceholderText("Tìm dự án, tên video...")
        self.edt_search.setFixedWidth(210)
        self.edt_search.textChanged.connect(self._render_gallery)

        self.cmb_sort = QComboBox()
        self.cmb_sort.setObjectName("HomeSortCombo")
        self.cmb_sort.addItem("Mới chỉnh sửa", "recent")
        self.cmb_sort.addItem("Tên A → Z", "name")
        self.cmb_sort.addItem("Ghim & Yêu thích", "pinned")
        self.cmb_sort.currentIndexChanged.connect(self._render_gallery)

        self.btn_select_mode = QPushButton(" Chọn")
        self.btn_select_mode.setObjectName("HomeGhostBtn")
        self.btn_select_mode.setIcon(make_svg_icon("check", "#E4E4EC", 14))
        self.btn_select_mode.setIconSize(QSize(14, 14))
        self.btn_select_mode.setCheckable(True)
        self.btn_select_mode.setFixedHeight(32)
        self.btn_select_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_mode.setToolTip("Bật / tắt chế độ chọn nhiều dự án để xóa nhanh")
        self.btn_select_mode.toggled.connect(self._toggle_selection_mode)

        self.btn_select_all = QPushButton(" Chọn tất cả")
        self.btn_select_all.setObjectName("HomeGhostBtn")
        self.btn_select_all.setIcon(make_svg_icon("check", "#E4E4EC", 14))
        self.btn_select_all.setIconSize(QSize(14, 14))
        self.btn_select_all.setFixedHeight(32)
        self.btn_select_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_all.setVisible(False)
        self.btn_select_all.clicked.connect(self._toggle_select_all)

        self.btn_delete_selected = QPushButton(" Xóa (0)")
        self.btn_delete_selected.setIcon(make_svg_icon("trash_2", "#FFFFFF", 14))
        self.btn_delete_selected.setIconSize(QSize(14, 14))
        self.btn_delete_selected.setFixedHeight(32)
        self.btn_delete_selected.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete_selected.setVisible(False)
        self.btn_delete_selected.setStyleSheet(
            f"QPushButton {{ background-color: {DT['brand_red']}; color: #FFFFFF; border: 1px solid #FF4D6D; "
            "border-radius: 10px; padding: 0 12px; font-size: 12.5px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FF2454; }"
        )
        self.btn_delete_selected.clicked.connect(self._delete_selected_projects)

        self.btn_view_mode = QPushButton("Lưới")
        self.btn_view_mode.setObjectName("HomeGhostBtn")
        self.btn_view_mode.setFixedHeight(32)
        self.btn_view_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_view_mode.clicked.connect(self._toggle_view_mode)

        self.btn_show_all = QPushButton("Xem tất cả")
        self.btn_show_all.setObjectName("HomeGhostBtn")
        self.btn_show_all.setFixedHeight(32)
        self.btn_show_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_show_all.clicked.connect(self._toggle_show_all)

        gal_top.addWidget(lbl_gal)
        gal_top.addWidget(self.lbl_proj_count)
        gal_top.addStretch()
        gal_top.addWidget(self.btn_select_mode)
        gal_top.addWidget(self.btn_select_all)
        gal_top.addWidget(self.btn_delete_selected)
        gal_top.addWidget(self.edt_search)
        gal_top.addWidget(self.cmb_sort)
        gal_top.addWidget(self.btn_view_mode)
        gal_top.addWidget(self.btn_show_all)
        self._body_lay.addLayout(gal_top)

        # 7 Tab lọc nhanh
        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        self._filter_btns: dict[str, QPushButton] = {}
        for f_key, f_lbl in (
            ("all", "Tất cả"),
            ("video", "Video"),
            ("srt", "Phụ đề"),
            ("audio", "Âm thanh"),
            ("processing", "Đang xử lý"),
            ("done", "Đã hoàn thành"),
            ("favorite", "Yêu thích"),
        ):
            tb = QPushButton(f_lbl)
            tb.setObjectName("HomeTabBtn")
            tb.setProperty("active", f_key == "all")
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _c=False, k=f_key: self._set_filter(k))
            self._filter_btns[f_key] = tb
            tab_row.addWidget(tb)
        tab_row.addStretch()
        self._body_lay.addLayout(tab_row)

        # Container thư viện dự án
        self.gallery_host = QWidget()
        self.gallery_host.setStyleSheet("background: transparent;")
        self.gallery_grid = QGridLayout(self.gallery_host)
        self.gallery_grid.setContentsMargins(0, 0, 0, 0)
        self.gallery_grid.setSpacing(14)
        self._body_lay.addWidget(self.gallery_host)

        # ---- 5. SYSTEM MONITOR CARDS (4 THẺ + THANH TRẠNG THÁI AI 5 MỤC) ----
        sys_hdr = QHBoxLayout()
        lbl_sys = QLabel("Trạng thái hệ thống & AI")
        lbl_sys.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 700; background: transparent;")
        btn_ai = QPushButton("Quản lý AI →")
        btn_ai.setObjectName("HomeGhostBtn")
        btn_ai.setFixedHeight(30)
        btn_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ai.clicked.connect(self.on_open_ai_manager)
        btn_api = QPushButton("Cài đặt API →")
        btn_api.setObjectName("HomeGhostBtn")
        btn_api.setFixedHeight(30)
        btn_api.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_api.clicked.connect(self.on_open_settings)
        sys_hdr.addWidget(lbl_sys, 1)
        sys_hdr.addWidget(btn_ai)
        sys_hdr.addWidget(btn_api)
        self._body_lay.addLayout(sys_hdr)

        self._sys_grid = QGridLayout()
        self._sys_grid.setSpacing(14)
        self._sys_cards: list[QFrame] = []

        # Card 1: CPU (Cyan + Sparkline)
        c_cpu, self.lbl_cpu_val, self.lbl_cpu_sub = self._make_sys_card("CPU", "cpu", DT["cyan_accent"])
        self.cpu_spark = _SparklineWidget(DT["cyan_accent"])
        c_cpu.layout().addWidget(self.cpu_spark)  # type: ignore[union-attr]

        # Card 2: RAM (Tím + Progress)
        c_ram, self.lbl_ram_val, self.lbl_ram_sub = self._make_sys_card("RAM", "gauge", DT["purple_accent"])
        self.bar_ram = self._make_sys_bar(DT["purple_accent"])
        c_ram.layout().addWidget(self.bar_ram)  # type: ignore[union-attr]

        # Card 3: GPU & VRAM (Xanh ngọc + Progress)
        c_gpu, self.lbl_gpu_val, self.lbl_gpu_sub = self._make_sys_card("GPU & VRAM", "sparkles", DT["green_accent"])
        self.bar_gpu = self._make_sys_bar(DT["green_accent"])
        c_gpu.layout().addWidget(self.bar_gpu)  # type: ignore[union-attr]

        # Card 4: Ổ đĩa (Cam + Progress)
        c_disk, self.lbl_disk_val, self.lbl_disk_sub = self._make_sys_card("Ổ đĩa", "hard_drive", DT["orange_accent"])
        self.bar_disk = self._make_sys_bar(DT["orange_accent"])
        c_disk.layout().addWidget(self.bar_disk)  # type: ignore[union-attr]

        for idx, card in enumerate((c_cpu, c_ram, c_gpu, c_disk)):
            self._sys_cards.append(card)
            self._sys_grid.addWidget(card, 0, idx)
        self._body_lay.addLayout(self._sys_grid)

        # Thanh trạng thái 5 thành phần AI
        ai_bar = QFrame()
        ai_bar.setObjectName("SysAiBar")
        ai_lay = QHBoxLayout(ai_bar)
        ai_lay.setContentsMargins(14, 10, 14, 10)
        ai_lay.setSpacing(16)
        self._ai_pills: dict[str, QLabel] = {}
        for k in ("FFmpeg", "Whisper", "Translation API", "TTS Engine", "GPU Acceleration"):
            pill = QLabel(f"● {k}: Đang kiểm tra...")
            pill.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 12px; font-weight: 600; background: transparent;")
            self._ai_pills[k] = pill
            ai_lay.addWidget(pill)
        ai_lay.addStretch()
        self._body_lay.addWidget(ai_bar)
        self._body_lay.addStretch(1)

    @staticmethod
    def _make_sys_card(title: str, icon_name: str, accent: str) -> tuple[QFrame, QLabel, QLabel]:
        f = QFrame()
        f.setObjectName("SysMonCard")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(make_svg_icon(icon_name, accent, 17).pixmap(QSize(17, 17)))
        ic.setStyleSheet("background: transparent;")
        lt = QLabel(title)
        lt.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 12px; font-weight: 700; background: transparent;")
        val = QLabel("—")
        val.setStyleSheet(f"color: {accent}; font-size: 15px; font-weight: 800; background: transparent;")
        top.addWidget(ic)
        top.addWidget(lt)
        top.addStretch()
        top.addWidget(val)
        sub = QLabel("Đang đọc thông số thực tế...")
        sub.setStyleSheet(f"color: {DT['text_muted']}; font-size: 11px; background: transparent;")
        lay.addLayout(top)
        lay.addWidget(sub)
        return f, val, sub

    @staticmethod
    def _make_sys_bar(accent: str) -> QProgressBar:
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setFixedHeight(6)
        bar.setTextVisible(False)
        bar.setStyleSheet(
            f"QProgressBar {{ background-color: #232330; border: none; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background-color: {accent}; border-radius: 3px; }}"
        )
        return bar

    # ------------------------------------------------------------------
    # API CÔNG KHAI & LIFECYCLE
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._monitor_timer.isActive():
            self._monitor_timer.start()
        self.refresh_system_status()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._monitor_timer.stop()
        if self._active_preview_card is not None:
            self._active_preview_card.stop_hover_preview()
            self._active_preview_card = None
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._relayout_responsive()

    def _relayout_responsive(self) -> None:
        w = max(600, self.width())
        # Quick Actions: 3 cột khi rộng >= 860px, 2 cột khi hẹp hơn
        qa_cols = 3 if w >= 860 else 2
        for idx, card in enumerate(self._qa_cards):
            self._qa_grid.addWidget(card, idx // qa_cols, idx % qa_cols)
        # System Monitor: 4 cột khi rộng >= 1020px, 2x2 khi hẹp hơn
        sys_cols = 4 if w >= 1020 else 2
        for idx, card in enumerate(self._sys_cards):
            self._sys_grid.addWidget(card, idx // sys_cols, idx % sys_cols)
        # Gallery columns: 3 (nhỏ) / 4 (FHD) / 5 (2K+)
        gal_cols = 5 if w >= 1580 else (4 if w >= 1180 else (3 if w >= 860 else 2))
        if gal_cols != self._last_cols and not self._list_mode:
            self._last_cols = gal_cols
            self._render_gallery()

    def set_active_processing(
        self,
        *,
        active: bool,
        video_name: str = "",
        stage_text: str = "",
        percent: int = 0,
        eta_text: str = "",
        thumb_path: str = "",
    ) -> None:
        self.active_proc_bar.update_state(
            active=active,
            video_name=video_name,
            stage_text=stage_text,
            percent=percent,
            eta_text=eta_text,
            thumb_path=thumb_path,
        )

    def set_projects(self, projects: list[Project]) -> None:
        self._projects = list(projects)
        valid_ids = {int(p.id) for p in self._projects if p.id is not None}
        self._selected_pids.intersection_update(valid_ids)
        if not valid_ids and self._selection_mode:
            self._selection_mode = False
            self.btn_select_mode.blockSignals(True)
            self.btn_select_mode.setChecked(False)
            self.btn_select_mode.blockSignals(False)
        visible = [p for p in self._projects if not self.prefs_store.get(str(p.id)).get("hidden", False)]
        self.hero_banner.set_latest_project_name(visible[0].name if visible else None)
        self._render_gallery()

    def _toggle_selection_mode(self, checked: bool) -> None:
        self._selection_mode = bool(checked)
        if not self._selection_mode:
            self._selected_pids.clear()
        for pid, card in self._cards_by_pid.items():
            card.set_selected(pid in self._selected_pids, self._selection_mode)
        self._sync_selection_bar()

    def _on_card_selection_toggled(self, pid: int, selected: bool) -> None:
        if pid < 0:
            return
        if selected:
            self._selected_pids.add(pid)
            if not self._selection_mode:
                self._selection_mode = True
                self.btn_select_mode.blockSignals(True)
                self.btn_select_mode.setChecked(True)
                self.btn_select_mode.blockSignals(False)
                for c_pid, card in self._cards_by_pid.items():
                    card.set_selected(c_pid in self._selected_pids, True)
        else:
            self._selected_pids.discard(pid)
        self._sync_selection_bar()

    def _toggle_select_all(self) -> None:
        if not self._visible_pids:
            return
        all_selected = all(pid in self._selected_pids for pid in self._visible_pids)
        if all_selected:
            for pid in self._visible_pids:
                self._selected_pids.discard(pid)
        else:
            self._selection_mode = True
            self.btn_select_mode.blockSignals(True)
            self.btn_select_mode.setChecked(True)
            self.btn_select_mode.blockSignals(False)
            self._selected_pids.update(self._visible_pids)
        for pid, card in self._cards_by_pid.items():
            card.set_selected(pid in self._selected_pids, self._selection_mode)
        self._sync_selection_bar()

    def _sync_selection_bar(self) -> None:
        sel_cnt = len(self._selected_pids)
        show_controls = (self._selection_mode or sel_cnt > 0) and bool(self._visible_pids)
        self.btn_select_mode.setText(" Xong" if self._selection_mode else " Chọn")
        self.btn_select_all.setVisible(show_controls)
        if show_controls:
            all_sel = bool(self._visible_pids) and all(pid in self._selected_pids for pid in self._visible_pids)
            self.btn_select_all.setText(" Bỏ chọn tất cả" if all_sel else f" Chọn tất cả ({len(self._visible_pids)})")
        self.btn_delete_selected.setVisible(sel_cnt > 0)
        self.btn_delete_selected.setText(f" Xóa ({sel_cnt})")

    def _delete_selected_projects(self) -> None:
        pids = sorted(self._selected_pids)
        if not pids:
            return
        ans = QMessageBox.question(
            self,
            "Xóa các dự án đã chọn",
            f"Bạn có chắc muốn xóa {len(pids)} dự án đã chọn khỏi cơ sở dữ liệu?\n"
            "(Các tệp video gốc trên máy vẫn được giữ nguyên.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._selected_pids.clear()
        self._selection_mode = False
        self.btn_select_mode.blockSignals(True)
        self.btn_select_mode.setChecked(False)
        self.btn_select_mode.blockSignals(False)
        if self.on_delete_projects is not None:
            self.on_delete_projects(pids)
        elif self.on_delete_project is not None:
            for pid in pids:
                self.on_delete_project(pid)

    def _continue_latest_project(self) -> None:
        visible = [p for p in self._projects if not self.prefs_store.get(str(p.id)).get("hidden", False)]
        if visible and visible[0].id is not None:
            self.on_open_project(int(visible[0].id))

    def _set_filter(self, key: str) -> None:
        self._active_filter = key
        for k, btn in self._filter_btns.items():
            btn.setProperty("active", k == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._render_gallery()

    def _toggle_view_mode(self) -> None:
        self._list_mode = not self._list_mode
        self.btn_view_mode.setText("Danh sách" if self._list_mode else "Lưới")
        self._render_gallery()

    def _toggle_show_all(self) -> None:
        self._show_all = not self._show_all
        self.btn_show_all.setText("Thu gọn" if self._show_all else "Xem tất cả")
        self._render_gallery()

    def _render_gallery(self) -> None:
        self._gallery_gen += 1
        self._cards_by_pid.clear()
        self._active_preview_card = None
        while self.gallery_grid.count():
            item = self.gallery_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        query = self.edt_search.text().strip().lower()
        sort_mode = str(self.cmb_sort.currentData() or "recent")

        filtered: list[tuple[Project, dict[str, Any], str, Path | None]] = []
        for p in self._projects:
            prefs = self.prefs_store.get(str(p.id))
            if prefs.get("hidden", False):
                continue
            mtype, _src, linked_vid = classify_project_media(p)
            if query and query not in p.name.lower() and query not in (p.source_path or "").lower():
                continue
            if self._active_filter == "video" and mtype not in ("video", "srt_with_video", "edit"):
                continue
            if self._active_filter == "srt" and mtype not in ("srt", "srt_with_video"):
                continue
            if self._active_filter == "audio" and mtype != "audio":
                continue
            if self._active_filter == "favorite" and not prefs.get("favorite", False):
                continue
            if self._active_filter == "processing" and "Đang" not in str(prefs.get("status_badge", "")):
                continue
            if self._active_filter == "done" and str(prefs.get("status_badge", "")) != "Hoàn thành":
                continue
            filtered.append((p, prefs, mtype, linked_vid))

        if sort_mode == "name":
            filtered.sort(key=lambda x: (not bool(x[1].get("pinned", False)), x[0].name.lower()))
        elif sort_mode == "pinned":
            filtered.sort(key=lambda x: (not bool(x[1].get("pinned", False)), not bool(x[1].get("favorite", False)), x[0].updated_at), reverse=False)
        else:
            filtered.sort(key=lambda x: (bool(x[1].get("pinned", False)), x[0].updated_at or ""), reverse=True)

        self.lbl_proj_count.setText(str(len(filtered)))
        self._visible_pids = [int(p.id) for p, _pr, _mt, _lv in filtered if p.id is not None]
        self._sync_selection_bar()

        if not filtered:
            if not self._projects:
                empty = _EmptyGalleryState(
                    on_pick_video=self.on_add_video,
                    on_open_project=lambda: self.on_open_project(-1),
                    on_download_url=self.on_open_downloader,
                )
                if self.on_drop_video is not None:
                    empty.video_dropped.connect(self.on_drop_video)
                self.gallery_grid.addWidget(empty, 0, 0, 1, max(1, self._last_cols or 3))
            else:
                lbl_no = QLabel("Không có dự án phù hợp bộ lọc hiện tại.")
                lbl_no.setStyleSheet(f"color: {DT['text_secondary']}; font-size: 13px; padding: 24px;")
                lbl_no.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.gallery_grid.addWidget(lbl_no, 0, 0, 1, max(1, self._last_cols or 3))
            return

        w = max(600, self.width())
        cols = 1 if self._list_mode else (5 if w >= 1580 else (4 if w >= 1180 else (3 if w >= 860 else 2)))
        self._last_cols = cols
        limit = len(filtered) if self._show_all else max(cols * 2, 8)

        for idx, (proj, prefs, mtype, linked_vid) in enumerate(filtered[:limit]):
            pid = int(proj.id if proj.id is not None else -1)
            seg_cnt = 0
            if self.get_project_segment_count is not None and pid >= 0:
                try:
                    seg_cnt = int(self.get_project_segment_count(pid))
                except Exception:
                    seg_cnt = 0
            card = _ProjectGalleryCard(
                project=proj,
                prefs=prefs,
                media_type=mtype,
                linked_video=linked_vid,
                segment_count=seg_cnt,
                thumb_service=self.thumb_service,
                list_mode=self._list_mode,
                hover_preview_enabled=self._hover_preview_enabled,
                selected=(pid in self._selected_pids),
                selection_mode=self._selection_mode,
            )
            card.open_project_requested.connect(self.on_open_project)
            card.context_action_requested.connect(self._handle_project_context_action)
            card.hover_preview_started.connect(self._on_card_preview_started)
            card.selection_toggled.connect(self._on_card_selection_toggled)
            self._cards_by_pid[pid] = card
            self.gallery_grid.addWidget(card, idx // cols, idx % cols)

            # Tải bất đồng bộ thumbnail video / waveform audio thực tế
            custom_thumb = str(prefs.get("custom_thumb") or "")
            if custom_thumb and Path(custom_thumb).is_file():
                meta = self.thumb_service.probe_media(linked_vid) if (linked_vid and linked_vid.is_file()) else None
                card.apply_loaded_media(Path(custom_thumb), meta)
            elif linked_vid is not None and linked_vid.is_file():
                self._schedule_async_media_load(pid, linked_vid, mtype)
            elif mtype == "audio" and proj.source_path and Path(proj.source_path).is_file():
                self._schedule_async_media_load(pid, Path(proj.source_path), "audio")

    def _schedule_async_media_load(self, pid: int, media_path: Path, mtype: str) -> None:
        gen = self._gallery_gen

        def _worker() -> None:
            if gen != self._gallery_gen:
                return
            try:
                if mtype == "audio":
                    meta = self.thumb_service.probe_media(media_path)
                    peaks = extract_audio_waveform_peaks(media_path, num_bins=44)
                    if gen == self._gallery_gen:
                        try:
                            self._thumb_ready_sig.emit(pid, "", meta, peaks)
                        except RuntimeError:
                            pass
                else:
                    thumb, meta = self.thumb_service.get_or_create_video_thumbnail(media_path)
                    if gen == self._gallery_gen:
                        try:
                            self._thumb_ready_sig.emit(pid, str(thumb) if thumb else "", meta, None)
                        except RuntimeError:
                            pass
            except Exception:
                pass

        try:
            self._thumb_pool.submit(_worker)
        except Exception:
            pass

    def _on_thumb_ready(self, pid: int, thumb_str: str, meta: Any, waveform: Any) -> None:
        card = self._cards_by_pid.get(pid)
        if card is not None:
            card.apply_loaded_media(Path(thumb_str) if thumb_str else None, meta, waveform=waveform)

    def _on_card_preview_started(self, card: _ProjectGalleryCard) -> None:
        if self._active_preview_card is not None and self._active_preview_card is not card:
            self._active_preview_card.stop_hover_preview()
        self._active_preview_card = card

    def _handle_project_context_action(self, pid: int, action: str) -> None:
        proj = next((p for p in self._projects if p.id == pid), None)
        if proj is None:
            return
        if action in ("continue", "open", "preview"):
            self.on_open_project(pid)
        elif action == "retranslate":
            self.on_open_project(pid)
            self.on_open_translate_srt()
        elif action in ("dub", "export"):
            self.on_open_project(pid)
            self.on_new_project()
        elif action == "edit":
            self.on_open_project(pid)
            self.on_open_edit_merge()
        elif action == "pin":
            self.prefs_store.toggle_flag(str(pid), "pinned")
            self._render_gallery()
        elif action == "favorite":
            self.prefs_store.toggle_flag(str(pid), "favorite")
            self._render_gallery()
        elif action == "hide_recent":
            self.prefs_store.update(str(pid), hidden=True)
            self._render_gallery()
        elif action == "rename":
            new_name, ok = QInputDialog.getText(self, "Đổi tên dự án", "Nhập tên mới:", text=proj.name)
            if ok and new_name.strip():
                proj.name = new_name.strip()
                if self.on_rename_project is not None:
                    self.on_rename_project(pid, proj.name)
                self._render_gallery()
        elif action == "duplicate":
            if self.on_duplicate_project is not None:
                self.on_duplicate_project(pid)
        elif action == "delete_project":
            ans = QMessageBox.question(
                self,
                "Xóa dự án",
                f"Bạn có chắc muốn xóa dự án '{proj.name}' khỏi cơ sở dữ liệu?\n(Video gốc trên máy vẫn được giữ nguyên.)",
            )
            if ans == QMessageBox.StandardButton.Yes and self.on_delete_project is not None:
                self.on_delete_project(pid)
        elif action == "open_src" and proj.source_path:
            _open_path_in_explorer(Path(proj.source_path))
        elif action == "open_out":
            _open_path_in_explorer(self.root_dir / "exports")
        elif action == "relink":
            p, _ = QFileDialog.getOpenFileName(self, "Liên kết lại tệp nguồn", "", "Media & Phụ đề (*.mp4 *.mkv *.mov *.srt *.ass *.vtt *.wav *.mp3)")
            if p:
                proj.source_path = p
                if self.on_relink_project is not None:
                    self.on_relink_project(pid, p)
                self._render_gallery()
        elif action == "pick_thumb":
            card = self._cards_by_pid.get(pid)
            if card and card.linked_video and card.linked_video.is_file():
                dur = card._meta.duration_sec if card._meta else 60.0
                sec, ok = QInputDialog.getDouble(self, "Chọn khung hình đại diện", "Nhập vị trí giây muốn chụp:", min(5.0, dur * 0.25), 0.0, max(1.0, dur), 1)
                if ok:
                    out = self.thumb_service.extract_thumbnail_at_sec(
                        card.linked_video, sec, is_vertical=bool(card._meta.is_vertical if card._meta else False)
                    )
                    if out is not None:
                        self.prefs_store.update(str(pid), custom_thumb=str(out))
                        self._render_gallery()

    # ------------------------------------------------------------------
    # SYSTEM MONITOR BẤT ĐỒNG BỘ (KHÔNG LOAD MODEL AI)
    # ------------------------------------------------------------------
    def refresh_system_status(
        self,
        *,
        gpu_text: str | None = None,
        ai_text: str | None = None,
        api_text: str | None = None,
    ) -> None:
        del gpu_text, ai_text, api_text
        if self._metrics_running:
            return
        self._metrics_running = True

        def _worker() -> None:
            try:
                snap = collect_system_metrics(self.root_dir, audio_engine=self.audio_engine)
                try:
                    self._metrics_ready_sig.emit(snap)
                except RuntimeError:
                    pass
            finally:
                self._metrics_running = False

        threading.Thread(target=_worker, name="d98-home-sysmon", daemon=True).start()

    def _on_metrics_ready(self, snap: SystemMetricsSnapshot) -> None:
        self.lbl_cpu_val.setText(f"{snap.cpu_percent:.0f}%")
        short_cpu = snap.cpu_name if len(snap.cpu_name) <= 30 else f"{snap.cpu_name[:28]}…"
        self.lbl_cpu_sub.setText(f"{short_cpu} · {snap.cpu_cores}C/{snap.cpu_threads}T")
        self.cpu_spark.push_value(snap.cpu_percent)

        self.lbl_ram_val.setText(f"{snap.ram_percent:.0f}%")
        self.lbl_ram_sub.setText(f"Dùng {snap.ram_used_gb:.1f} GB · Trống {snap.ram_free_gb:.1f} / {snap.ram_total_gb:.1f} GB")
        self.bar_ram.setValue(int(round(snap.ram_percent)))

        if snap.gpu_accel_ready:
            g_pct = f"{snap.gpu_percent:.0f}%" if snap.gpu_percent is not None else "CUDA"
            self.lbl_gpu_val.setText(g_pct)
            self.lbl_gpu_sub.setText(f"{snap.gpu_name} · VRAM {snap.vram_used_gb:.1f}/{snap.vram_total_gb:.1f} GB")
            vram_pct = int(round(snap.vram_used_gb * 100.0 / max(0.1, snap.vram_total_gb)))
            self.bar_gpu.setValue(max(0, min(100, vram_pct)))
        else:
            self.lbl_gpu_val.setText("CPU")
            self.lbl_gpu_sub.setText(snap.gpu_name)
            self.bar_gpu.setValue(0)

        self.lbl_disk_val.setText(f"{snap.disk_percent:.0f}%")
        self.lbl_disk_sub.setText(f"Trống {snap.disk_free_gb:.1f} GB / Tổng {snap.disk_total_gb:.0f} GB")
        self.bar_disk.setValue(int(round(snap.disk_percent)))

        dot_colors = {"ok": "#2DD4BF", "warn": "#FFAA45", "error": "#FF315F", "none": "#818199"}
        for name, (code, lbl) in snap.ai_statuses.items():
            pill = self._ai_pills.get(name)
            if pill is not None:
                c = dot_colors.get(code, "#818199")
                pill.setText(f"<span style='color:{c};'>●</span> <b style='color:#FFFFFF;'>{name}</b>: <span style='color:#A8A8BA;'>{lbl}</span>")
