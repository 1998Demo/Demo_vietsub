from __future__ import annotations

import getpass
import os
import platform
import shutil
import tempfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.branding import get_app_icon, get_branding, render_brand_logo_pixmap
from core.config_manager import ConfigManager
from core.models import ConnectionStatus
from core.provider_setup import format_bytes
from core.resource_manager import load_app_version
from core.resource_manager.manager import dir_size_bytes


class DiskCleanupDialog(QDialog):
    """Công cụ Dọn dung lượng thực tế: thống kê Cache, file tạm, thumbnail, log; tuyệt đối không xóa video gốc/dự án/model AI."""

    def __init__(self, config: ConfigManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dọn dung lượng — {get_branding().app_name}")
        self.resize(560, 400)
        self.config = config

        root = QVBoxLayout(self)
        root.setSpacing(10)

        usage = shutil.disk_usage(str(config.data_root))
        gb = 1024.0 ** 3
        lbl_disk = QLabel(
            f"<b>Ổ đĩa làm việc:</b> Còn trống <b>{usage.free / gb:.1f} GB</b> / {usage.total / gb:.1f} GB"
        )
        root.addWidget(lbl_disk)

        warn = QLabel(
            "Chỉ chọn dọn bộ nhớ đệm & tệp tạm. Hệ thống <b>không bao giờ</b> xóa video gốc, dự án đang làm hay model AI đã tải."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        root.addWidget(warn)

        cache_dir = config.resolve_path("cache_dir")
        thumbs_dir = config.data_root / "data" / "thumbnails"
        rev_cache = config.data_root / "data" / "review_cache"
        tmp_hvsub = Path(tempfile.gettempdir())

        self._targets: list[tuple[QCheckBox, str, Path, str]] = []
        items = [
            ("Bộ nhớ đệm âm thanh TTS (data/cache)", cache_dir, "dir"),
            ("Cache Thumbnail & ảnh xem trước (data/thumbnails)", thumbs_dir, "dir"),
            ("Cache phân tích Review AI (data/review_cache)", rev_cache, "dir"),
            (f"Tệp tạm {get_branding().app_name} trong thư mục Temp Windows (hvsub_*)", tmp_hvsub, "temp_glob"),
        ]

        card = QFrame()
        card.setProperty("class", "Card")
        cl = QVBoxLayout(card)
        for label, path, mode in items:
            sz = self._calc_size(path, mode)
            chk = QCheckBox(f"{label} — {format_bytes(sz)}")
            chk.setChecked(sz > 0)
            chk.toggled.connect(self._update_preview)
            cl.addWidget(chk)
            self._targets.append((chk, label, path, mode))
        root.addWidget(card)

        self.lbl_preview = QLabel("")
        self.lbl_preview.setStyleSheet("font-weight: 600;")
        root.addWidget(self.lbl_preview)
        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_close = QPushButton("Đóng")
        btn_close.clicked.connect(self.reject)
        btn_clean = QPushButton("Dọn các mục đã chọn")
        btn_clean.setProperty("primary", True)
        btn_clean.clicked.connect(self._run_cleanup)
        btns.addWidget(btn_close)
        btns.addWidget(btn_clean)
        root.addLayout(btns)

        self._update_preview()

    @staticmethod
    def _calc_size(path: Path, mode: str) -> int:
        if mode == "temp_glob":
            total = 0
            for p in path.glob("hvsub_*"):
                total += dir_size_bytes(p)
            return total
        return dir_size_bytes(path)

    def _update_preview(self) -> None:
        total = sum(self._calc_size(p, m) for chk, _, p, m in self._targets if chk.isChecked())
        self.lbl_preview.setText(f"Dự kiến giải phóng: {format_bytes(total)}")

    def _run_cleanup(self) -> None:
        freed = 0
        for chk, _, path, mode in self._targets:
            if not chk.isChecked():
                continue
            freed += self._calc_size(path, mode)
            if mode == "temp_glob":
                for p in path.glob("hvsub_*"):
                    try:
                        if p.is_dir():
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            p.unlink(missing_ok=True)
                    except OSError:
                        pass
            elif path.is_dir():
                for child in list(path.iterdir()):
                    try:
                        if child.is_dir():
                            shutil.rmtree(child, ignore_errors=True)
                        else:
                            child.unlink(missing_ok=True)
                    except OSError:
                        pass
        QMessageBox.information(self, "Đã dọn dung lượng", f"Đã giải phóng khoảng {format_bytes(freed)} dữ liệu tạm.")
        self.accept()


class SupportDialog(QDialog):
    """Hộp thoại Liên hệ hỗ trợ, hướng dẫn sử dụng, mở thư mục nhật ký lỗi & giới thiệu phần mềm."""

    def __init__(self, config: ConfigManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        brand = get_branding()
        self.setWindowTitle(f"Liên hệ hỗ trợ & Giới thiệu — {brand.app_name}")
        self.setWindowIcon(get_app_icon())
        self.resize(520, 340)
        self.config = config
        vinfo = load_app_version(config.root_dir)

        root = QVBoxLayout(self)
        root.setSpacing(12)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(14)
        logo_lbl = QLabel()
        logo_lbl.setFixedSize(68, 68)
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_lbl.setStyleSheet("background: transparent; border: none;")
        logo_lbl.setPixmap(render_brand_logo_pixmap(68))
        title_lbl = QLabel(
            f"<h3 style='margin:0;'>{brand.app_name} v{vinfo.get('version', '2.4.0')}</h3>"
            f"<p style='color:#D4D4DC; margin:4px 0 2px 0;'>{brand.slogan} · Phát triển bởi <b>{brand.developer}</b></p>"
            f"<p style='color:#A1A1AA; margin:0;'>Phiên bản phát hành: {vinfo.get('release_date', '—')} · "
            f"Môi trường: {platform.system()} {platform.release()} · Python {platform.python_version()}</p>"
        )
        brand_row.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        brand_row.addWidget(title_lbl, 1, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(brand_row)
        guide = QLabel(
            "<b>Hướng dẫn nhanh:</b><br>"
            "• Nhấn <b>Ctrl + K</b> để tìm nhanh mọi chức năng trên thanh bên.<br>"
            "• Nếu gặp lỗi khởi động hoặc tác vụ nền, hãy mở thư mục nhật ký <code>logs/</code> để xem chi tiết.<br>"
            "• Dùng mục <b>Quản lý tài nguyên → Sửa chữa tự động</b> để tự kiểm tra FFmpeg, Ollama và thư viện Python."
        )
        guide.setWordWrap(True)
        root.addWidget(guide)
        root.addStretch()

        btns = QHBoxLayout()
        btn_logs = QPushButton("Mở thư mục nhật ký (logs/)")
        btn_logs.clicked.connect(self._open_logs)
        btn_close = QPushButton("Đóng")
        btn_close.setProperty("primary", True)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_logs)
        btns.addStretch()
        btns.addWidget(btn_close)
        root.addLayout(btns)

    def _open_logs(self) -> None:
        logs = self.config.data_root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(logs))  # type: ignore[attr-defined]


class AccountInfoDialog(QDialog):
    """Hộp thoại Tài khoản & Thiết bị (chỉ hiển thị thông tin thật của máy và kết nối, không tạo gói Pro giả)."""

    def __init__(
        self,
        config: ConfigManager,
        registry: Any | None = None,
        session_manager: Any | None = None,
        on_open_connections=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        brand = get_branding()
        self.setWindowTitle(f"Tài khoản & Thiết bị — {brand.app_name}")
        self.resize(480, 300)
        vinfo = load_app_version(config.root_dir)
        user_name = getpass.getuser() or "Local User"
        host_name = platform.node() or "Windows PC"

        connected = 0
        if registry is not None and session_manager is not None:
            for sp in list(registry.list_specs(kind="translate")) + list(registry.list_specs(kind="tts")):
                if sp.implemented:
                    st, _ = session_manager.get_status(sp)
                    if st == ConnectionStatus.CONNECTED:
                        connected += 1

        root = QVBoxLayout(self)
        root.setSpacing(10)
        card = QFrame()
        card.setProperty("class", "Card")
        cl = QVBoxLayout(card)
        cl.addWidget(QLabel(f"<b>Người dùng:</b> {user_name}"))
        cl.addWidget(QLabel(f"<b>Thiết bị:</b> {host_name} ({platform.system()} {platform.release()})"))
        cl.addWidget(QLabel(f"<b>Phiên bản ứng dụng:</b> {brand.app_name} v{vinfo.get('version', '2.4.0')}"))
        cl.addWidget(QLabel(f"<b>Nhà cung cấp AI đã kết nối:</b> {connected}"))
        cl.addWidget(QLabel("<span style='color:#A1A1AA; font-size:11.5px;'>Chế độ cục bộ · API Key được bảo vệ bởi Windows Credential Manager.</span>"))
        root.addWidget(card)
        root.addStretch()

        btns = QHBoxLayout()
        if on_open_connections is not None:
            btn_conn = QPushButton("Quản lý kết nối AI")
            btn_conn.clicked.connect(lambda: (self.accept(), on_open_connections()))
            btns.addWidget(btn_conn)
        btns.addStretch()
        btn_ok = QPushButton("Đóng")
        btn_ok.setProperty("primary", True)
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_ok)
        root.addLayout(btns)
