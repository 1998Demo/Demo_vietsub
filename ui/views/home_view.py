from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.branding import get_branding, render_brand_logo_pixmap
from core.models import Project
from ui.icons import make_svg_icon
from ui.theme import get_theme_manager


class HomeView(QWidget):
    """Trang chủ Demo98 VietSub Pro — tinh gọn, ít thao tác, chỉ hiển thị số liệu phần cứng & dự án thực tế."""

    def __init__(
        self,
        on_new_project: Callable[[], None],
        on_add_video: Callable[[], None],
        on_open_downloader: Callable[[], None],
        on_open_project: Callable[[int], None],
        on_open_ai_manager: Callable[[], None],
        on_open_settings: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_new_project = on_new_project
        self.on_add_video = on_add_video
        self.on_open_downloader = on_open_downloader
        self.on_open_project = on_open_project
        self.on_open_ai_manager = on_open_ai_manager
        self.on_open_settings = on_open_settings
        self._projects: list[Project] = []

        self.setObjectName("HomeViewRoot")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(20)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        # ---- 1. TIÊU ĐỀ CHÀO MỪNG KÈM LOGO DM TOOL ----
        brand = get_branding()
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(14)
        self.lbl_home_logo = QLabel()
        self.lbl_home_logo.setFixedSize(52, 52)
        self.lbl_home_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_home_logo.setStyleSheet("background: transparent; border: none;")
        self.lbl_home_logo.setPixmap(render_brand_logo_pixmap(52))
        hdr = QVBoxLayout()
        hdr.setSpacing(4)
        self.lbl_welcome = QLabel(f"Chào mừng đến với {brand.app_name}")
        self.lbl_welcome.setObjectName("HomeTitle")
        self.lbl_sub = QLabel("Chọn nhanh một thao tác bên dưới hoặc tiếp tục dự án gần đây của bạn.")
        self.lbl_sub.setObjectName("HomeSub")
        hdr.addWidget(self.lbl_welcome)
        hdr.addWidget(self.lbl_sub)
        hdr_row.addWidget(self.lbl_home_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr_row.addLayout(hdr, 1)
        lay.addLayout(hdr_row)

        # ---- 2. 4 HÀNH ĐỘNG CHÍNH ----
        act_grid = QGridLayout()
        act_grid.setSpacing(12)
        actions = [
            ("Tạo dự án mới", "Mở quy trình Dịch & Lồng tiếng AI cho video mới", "sparkles", True, self.on_new_project),
            ("Thêm video từ máy tính", "Chọn tệp MP4, MKV, MOV để tách phụ đề hoặc lồng tiếng", "film_play", False, self.on_add_video),
            ("Tải video từ đường dẫn", "Phân tích link, chọn chất lượng 4K/1080p/720p & tải hàng loạt", "download", False, self.on_open_downloader),
            ("Mở dự án đã lưu", "Quản lý danh sách dự án phụ đề & bản dịch cục bộ", "folder_open", False, lambda: self.on_open_project(-1)),
        ]
        self._action_cards: list[QPushButton] = []
        for idx, (title, desc, ico, is_pri, fn) in enumerate(actions):
            btn = QPushButton()
            btn.setObjectName("HomeActionPrimary" if is_pri else "HomeActionCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(96)
            bl = QVBoxLayout(btn)
            bl.setContentsMargins(16, 14, 16, 14)
            bl.setSpacing(6)
            top = QHBoxLayout()
            top.setSpacing(10)
            i_lbl = QLabel()
            i_lbl.setPixmap(make_svg_icon(ico, "#FFFFFF" if is_pri else "#3478F6", 22).pixmap(QSize(22, 22)))
            i_lbl.setStyleSheet("background: transparent; border: none;")
            t_lbl = QLabel(title)
            t_lbl.setStyleSheet(
                f"color: {'#FFFFFF' if is_pri else '#F3F5F9'}; font-size: 15px; font-weight: 700; background: transparent; border: none;"
            )
            top.addWidget(i_lbl)
            top.addWidget(t_lbl, 1)
            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet(
                f"color: {'rgba(255,255,255,0.85)' if is_pri else '#A6B0C3'}; font-size: 12px; background: transparent; border: none;"
            )
            bl.addLayout(top)
            bl.addWidget(d_lbl)
            btn.clicked.connect(fn)
            act_grid.addWidget(btn, 0, idx)
            self._action_cards.append(btn)
        lay.addLayout(act_grid)

        # ---- 3. DỰ ÁN GẦN ĐÂY ----
        rec_hdr = QHBoxLayout()
        lbl_rec = QLabel("Dự án gần đây")
        lbl_rec.setObjectName("HomeSection")
        rec_hdr.addWidget(lbl_rec, 1)
        lay.addLayout(rec_hdr)

        self.recent_container = QFrame()
        self.recent_container.setObjectName("HomePanel")
        self.recent_layout = QVBoxLayout(self.recent_container)
        self.recent_layout.setContentsMargins(14, 12, 14, 12)
        self.recent_layout.setSpacing(8)
        lay.addWidget(self.recent_container)

        # ---- 4. TRẠNG THÁI HỆ THỐNG THU GỌN (THÔNG SỐ THỰC TẾ) ----
        sys_hdr = QHBoxLayout()
        lbl_sys = QLabel("Trạng thái hệ thống")
        lbl_sys.setObjectName("HomeSection")
        btn_ai = QPushButton("Quản lý AI →")
        btn_ai.setObjectName("HomeMiniBtn")
        btn_ai.setFixedHeight(30)
        btn_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ai.clicked.connect(self.on_open_ai_manager)
        btn_api = QPushButton("Cài đặt API →")
        btn_api.setObjectName("HomeMiniBtn")
        btn_api.setFixedHeight(30)
        btn_api.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_api.clicked.connect(self.on_open_settings)
        sys_hdr.addWidget(lbl_sys, 1)
        sys_hdr.addWidget(btn_ai)
        sys_hdr.addWidget(btn_api)
        lay.addLayout(sys_hdr)

        self.sys_card = QFrame()
        self.sys_card.setObjectName("HomePanel")
        sys_grid = QGridLayout(self.sys_card)
        sys_grid.setContentsMargins(16, 14, 16, 14)
        sys_grid.setSpacing(12)

        self._sys_labels: dict[str, QLabel] = {}
        metrics = [
            ("cpu", "CPU"),
            ("ram", "RAM"),
            ("gpu", "GPU / VRAM"),
            ("disk", "Ổ đĩa trống"),
            ("ai", "Trạng thái AI"),
            ("api", "Trạng thái API"),
        ]
        for idx, (k, title) in enumerate(metrics):
            cell = QVBoxLayout()
            cell.setSpacing(2)
            lk = QLabel(title)
            lk.setObjectName("HomeMetricKey")
            lv = QLabel("Đang đọc...")
            lv.setObjectName("HomeMetricVal")
            cell.addWidget(lk)
            cell.addWidget(lv)
            self._sys_labels[k] = lv
            sys_grid.addLayout(cell, idx // 3, idx % 3)
        lay.addWidget(self.sys_card)
        lay.addStretch(1)

        tm = get_theme_manager()
        tm.theme_changed.connect(self._apply_theme)
        self._apply_theme(tm.tokens())
        self.set_projects([])
        self.refresh_system_status()

    def _apply_theme(self, tokens) -> None:
        self.setStyleSheet(
            f"""
            QWidget#HomeViewRoot {{
                background: transparent;
                color: {tokens.text_primary};
            }}
            QLabel#HomeTitle {{
                color: {tokens.text_primary};
                font-size: 24px;
                font-weight: 700;
            }}
            QLabel#HomeSub {{
                color: {tokens.text_muted};
                font-size: 14px;
            }}
            QLabel#HomeSection {{
                color: {tokens.text_primary};
                font-size: 17px;
                font-weight: 700;
            }}
            QFrame#HomePanel {{
                background-color: {tokens.bg_panel};
                border: 1px solid {tokens.border};
                border-radius: 12px;
            }}
            QPushButton#HomeActionPrimary {{
                background-color: {tokens.accent};
                border: 1px solid {tokens.accent_hover};
                border-radius: 12px;
                text-align: left;
            }}
            QPushButton#HomeActionPrimary:hover {{
                background-color: {tokens.accent_hover};
            }}
            QPushButton#HomeActionCard {{
                background-color: {tokens.bg_card};
                border: 1px solid {tokens.border};
                border-radius: 12px;
                text-align: left;
            }}
            QPushButton#HomeActionCard:hover {{
                background-color: {tokens.bg_hover};
                border-color: {tokens.accent};
            }}
            QPushButton#HomeMiniBtn {{
                background-color: {tokens.bg_card};
                color: {tokens.text_primary};
                border: 1px solid {tokens.border};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#HomeMiniBtn:hover {{
                background-color: {tokens.bg_hover};
                border-color: {tokens.accent};
            }}
            QLabel#HomeMetricKey {{
                color: {tokens.text_muted};
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#HomeMetricVal {{
                color: {tokens.text_primary};
                font-size: 14px;
                font-weight: 700;
            }}
            """
        )

    def set_projects(self, projects: list[Project]) -> None:
        self._projects = list(projects)
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self._projects:
            lbl = QLabel("Chưa có dự án nào được lưu. Nhấn 'Tạo dự án mới' hoặc 'Thêm video từ máy tính' để bắt đầu.")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #A6B0C3; font-size: 13px; padding: 12px 4px;")
            self.recent_layout.addWidget(lbl)
            return

        for p in self._projects[:6]:
            row = QFrame()
            row.setStyleSheet("QFrame { background-color: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.07); border-radius: 10px; } QLabel { border: none; background: transparent; }")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 10, 14, 10)
            rl.setSpacing(12)

            ico = QLabel()
            ico.setPixmap(make_svg_icon("film_play", "#3478F6", 20).pixmap(QSize(20, 20)))

            info = QLabel(
                f"<b style='font-size:14px;'>{p.name}</b><br>"
                f"<span style='color:#A6B0C3; font-size:12px;'>Định dạng: {p.source_format.upper()} · Cập nhật: {p.updated_at[:19].replace('T', ' ')}</span>"
            )
            info.setWordWrap(True)

            btn_cont = QPushButton("Tiếp tục")
            btn_cont.setObjectName("HomeMiniBtn")
            btn_cont.setFixedHeight(32)
            btn_cont.setCursor(Qt.CursorShape.PointingHandCursor)
            pid = p.id if p.id is not None else -1
            btn_cont.clicked.connect(lambda _c=False, _id=pid: self.on_open_project(_id))

            rl.addWidget(ico)
            rl.addWidget(info, 1)
            rl.addWidget(btn_cont)
            self.recent_layout.addWidget(row)

    def refresh_system_status(
        self,
        *,
        gpu_text: str | None = None,
        ai_text: str | None = None,
        api_text: str | None = None,
    ) -> None:
        cores = os.cpu_count() or 0
        self._sys_labels["cpu"].setText(f"{cores} luồng xử lý")
        try:
            du = shutil.disk_usage(str(Path.cwd()))
            self._sys_labels["disk"].setText(f"{du.free / (1024**3):.1f} GB / {du.total / (1024**3):.0f} GB")
        except Exception:
            self._sys_labels["disk"].setText("Không xác định")
        try:
            import ctypes
            import sys as _sys

            if _sys.platform == "win32":
                class _MS(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                ms = _MS()
                ms.dwLength = ctypes.sizeof(_MS)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                    tot = ms.ullTotalPhys / (1024**3)
                    avail = ms.ullAvailPhys / (1024**3)
                    self._sys_labels["ram"].setText(f"Trống {avail:.1f} / {tot:.1f} GB")
        except Exception:
            self._sys_labels["ram"].setText("Sẵn sàng")

        self._sys_labels["gpu"].setText(gpu_text or "Tự động (CUDA / NVENC)")
        self._sys_labels["ai"].setText(ai_text or ("FFmpeg & Whisper sẵn sàng" if shutil.which("ffmpeg") else "Cần kiểm tra FFmpeg"))
        self._sys_labels["api"].setText(api_text or "Kiểm tra trong Cài đặt → AI & API")
