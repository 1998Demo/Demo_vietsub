from __future__ import annotations

import getpass
import platform
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ConfigManager
from core.branding import get_branding, render_brand_logo_pixmap
from ui.icons import get_icon_manager
from ui.theme import get_theme_manager


def strip_vi_accents(text: str) -> str:
    """Chuẩn hóa chuỗi tiếng Việt không dấu để tìm kiếm nhanh cả có dấu & không dấu."""
    s = (text or "").lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


@dataclass(frozen=True)
class SubMenuItemSpec:
    id: str
    label: str
    icon: str
    enabled: bool = True
    badge: str = ""  # VD: "Đang phát triển" nếu chưa triển khai


@dataclass(frozen=True)
class MenuItemSpec:
    id: str
    group: str
    label: str
    icon: str
    enabled: bool = True
    badge: str = ""
    children: tuple[SubMenuItemSpec, ...] = ()


# Menu Registry tập trung cho toàn bộ thanh chức năng bên trái của HVSub Studio
SIDEBAR_MENU_GROUPS: list[tuple[str, str]] = [
    ("creative", "SÁNG TẠO VIDEO"),
    ("audio_sub", "ÂM THANH & PHỤ ĐỀ"),
    ("download_auto", "TẢI & TỰ ĐỘNG"),
    ("system", "HỆ THỐNG"),
]

SIDEBAR_MENU_REGISTRY: list[MenuItemSpec] = [
    # --- 0. TRANG CHỦ ---
    MenuItemSpec("home", "creative", "Trang chủ", "sparkles", True),
    # --- 1. NHÓM SÁNG TẠO VIDEO ---
    MenuItemSpec("ai_dubbing", "creative", "Lồng tiếng AI", "mic", True),
    MenuItemSpec("review_ai", "creative", "Review Phim AI", "clapperboard", True),
    MenuItemSpec("tiktok_threads", "creative", "Video TikTok / Threads", "smartphone", True),
    MenuItemSpec(
        "cut_merge",
        "creative",
        "Cắt & Ghép Video",
        "scissors",
        True,
        children=(
            SubMenuItemSpec("cut_editor", "Trình chỉnh sửa video", "clapperboard", True),
            SubMenuItemSpec("cut_filter", "Bộ lọc màu", "sliders_horizontal", True),
            SubMenuItemSpec("cut_text", "Thêm Text", "type", True),
            SubMenuItemSpec("cut_chesub", "Che Sub", "blend", True),
            SubMenuItemSpec("cut_watermark", "Thêm Watermark", "stamp", True),
            SubMenuItemSpec("cut_thumb", "Tạo Thumbnail", "image", True),
            SubMenuItemSpec("cut_speed", "Điều chỉnh tốc độ", "gauge", True),
            SubMenuItemSpec("cut_extract_audio", "Tách âm thanh", "audio_lines", True),
            SubMenuItemSpec("cut_merge_batch", "Ghép video", "film_merge", True),
        ),
    ),
    # --- 2. NHÓM ÂM THANH & PHỤ ĐỀ ---
    MenuItemSpec(
        "voice_text",
        "audio_sub",
        "Giọng nói & Chữ",
        "audio_lines",
        True,
        children=(
            SubMenuItemSpec("vt_tts", "Văn bản thành giọng nói (TTS)", "mic", True),
            SubMenuItemSpec("vt_stt", "Giọng nói thành văn bản (STT)", "captions", True),
            SubMenuItemSpec("vt_clone", "Clone giọng nói", "audio_waveform", True),
            SubMenuItemSpec("vt_voices", "Kho giọng đọc", "headphones", True),
            SubMenuItemSpec("vt_sep", "Tách giọng & nhạc nền", "music", True),
            SubMenuItemSpec("vt_export", "Xuất MP3, WAV, AAC", "download", True),
            SubMenuItemSpec("vt_mic_rec", "Thu âm Microphone", "mic_vocal", False, "Đang phát triển"),
        ),
    ),
    MenuItemSpec("translate_srt", "audio_sub", "Dịch SRT đa ngôn ngữ", "languages", True),
    MenuItemSpec("extract_sub", "audio_sub", "Tách phụ đề", "captions", True),
    # --- 3. NHÓM TẢI & TỰ ĐỘNG ---
    MenuItemSpec("download_video", "download_auto", "Tải Video", "download", True),
    MenuItemSpec("download_novel", "download_auto", "Tải Tiểu thuyết", "book_open", False, "Đang phát triển"),
    MenuItemSpec("download_comic", "download_auto", "Tải Truyện tranh", "images", False, "Đang phát triển"),
    MenuItemSpec("auto_post", "download_auto", "Tự động đăng", "upload", False, "Đang phát triển"),
    MenuItemSpec(
        "automation",
        "download_auto",
        "Tự động hóa",
        "zap",
        False,
        "Đang phát triển",
        children=(
            SubMenuItemSpec("auto_flow", "Quy trình tự động", "zap", False, "Đang phát triển"),
            SubMenuItemSpec("auto_queue", "Quản lý hàng đợi", "list_ordered", True),
            SubMenuItemSpec("auto_schedule", "Lịch chạy tác vụ", "history", False, "Đang phát triển"),
        ),
    ),
    # --- 4. NHÓM HỆ THỐNG ---
    MenuItemSpec("resource_manager", "system", "Quản lý tài nguyên", "package", True),
    MenuItemSpec("provider_connections", "system", "Kết nối nhà cung cấp", "cable", True),
    MenuItemSpec("disk_cleanup", "system", "Dọn dung lượng", "eraser", True),
    MenuItemSpec("general_settings", "system", "Cài đặt chung", "settings", True),
    MenuItemSpec("support_contact", "system", "Liên hệ hỗ trợ", "headphones", True),
    MenuItemSpec("account", "system", "Tài khoản", "user_round", True),
]


class _NavRowButton(QPushButton):
    """Nút chức năng Flat 2D (38px, bo góc 8px, đổi màu nhẹ khi Hover, Active có thanh 3px bên trái)."""

    def __init__(self, item_id: str, label: str, icon_name: str, is_sub: bool = False, enabled: bool = True, badge: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item_id = item_id
        self.base_label = label
        self.icon_name = icon_name
        self.is_sub = is_sub
        self.badge_text = badge
        self._active = False
        self._hovered = False
        self._collapsed = False
        self._has_children = False
        self._expanded_sub = False

        self.setEnabled(enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.setFixedHeight(34 if is_sub else 38)
        self.setIconSize(QSize(16 if is_sub else 20, 16 if is_sub else 20))
        self.setToolTip(f"{label} ({badge})" if badge else label)
        self._refresh_visual()

    def set_has_children(self, has_children: bool, expanded: bool = False) -> None:
        self._has_children = has_children
        self._expanded_sub = expanded
        self._refresh_visual()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self._refresh_visual()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._refresh_visual()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self._refresh_visual()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self._refresh_visual()
        super().leaveEvent(event)

    def _refresh_visual(self) -> None:
        tok = get_theme_manager().tokens()
        mgr = get_icon_manager()
        ic_sz = 16 if self.is_sub else 20

        if not self.isEnabled():
            ic_col = "#63636D"
            fg_col = "#63636D"
        elif self._active:
            ic_col = tok.accent
            fg_col = "#FFFFFF"
        elif self._hovered:
            ic_col = "#FFFFFF"
            fg_col = "#FFFFFF"
        else:
            ic_col = "#B8BCC8"
            fg_col = "#D4D4DC"

        self.setIcon(mgr.icon(self.icon_name, color=ic_col, size=ic_sz))

        if self._collapsed and not self.is_sub:
            self.setText("")
            align_css = "text-align: center; padding: 0px;"
        else:
            suffix = ""
            if self.badge_text:
                suffix = f"  [{self.badge_text}]"
            elif self._has_children:
                suffix = "  ▾" if self._expanded_sub else "  ▸"
            self.setText(f"  {self.base_label}{suffix}")
            pad_l = 28 if self.is_sub else 10
            align_css = f"text-align: left; padding: 0px 8px 0px {pad_l}px;"

        font_sz = 12 if self.is_sub else 13
        weight = "600" if self._active else "500"
        if self._active:
            bg = f"rgba({tok.accent_rgb}, 0.12)"
            border = f"1px solid rgba({tok.accent_rgb}, 0.30)"
            left_b = f"3px solid {tok.accent}"
        elif self._hovered and self.isEnabled():
            bg = "rgba(255, 255, 255, 0.06)"
            border = "1px solid transparent"
            left_b = "3px solid transparent"
        else:
            bg = "transparent"
            border = "1px solid transparent"
            left_b = "3px solid transparent"

        self.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: {bg}; color: {fg_col}; border: {border}; border-left: {left_b};"
            f"  border-radius: 8px; font-size: {font_sz}px; font-weight: {weight}; {align_css}"
            f"}}"
        )


class HVSubSidebar(QFrame):
    """Thanh chức năng bên trái HVSub Studio (240px / thu gọn 64px, tìm kiếm Ctrl+K, menu con & Flyout, thẻ tài khoản)."""

    action_triggered = Signal(str)       # item_id hoặc sub_item_id
    collapse_toggled = Signal(bool)      # True = collapsed (64px), False = expanded (240px)

    def __init__(
        self,
        config: ConfigManager,
        app_version: str = "2.4.0",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.config = config
        self.app_version = app_version
        self._collapsed = bool(config.get("sidebar_collapsed", False))
        self._open_submenus: set[str] = set(config.get("sidebar_open_submenus", []) or [])
        self._active_id: str = "review_ai"

        self._main_buttons: dict[str, _NavRowButton] = {}
        self._sub_containers: dict[str, QWidget] = {}
        self._sub_buttons: dict[str, _NavRowButton] = {}
        self._group_labels: list[QLabel] = []
        self._dividers: list[QFrame] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # ===== 1. HEADER THƯƠNG HIỆU DEMO98 VIETSUB (CỐ ĐỊNH) =====
        brand = get_branding()
        self._header_row = QHBoxLayout()
        self._header_row.setContentsMargins(2, 2, 2, 4)
        self._header_row.setSpacing(8)

        self.lbl_logo = QLabel("")
        self.lbl_logo.setFixedSize(40, 40)
        self.lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._brand_col = QWidget()
        self._brand_col.setStyleSheet("background: transparent;")
        bc = QVBoxLayout(self._brand_col)
        bc.setContentsMargins(0, 0, 0, 0)
        bc.setSpacing(1)
        title_line = QHBoxLayout()
        title_line.setContentsMargins(0, 0, 0, 0)
        title_line.setSpacing(5)
        self.lbl_brand = QLabel(f"<b>{brand.app_name}</b>")
        self.lbl_brand.setStyleSheet("font-size: 13px; color: #FFFFFF; background: transparent;")
        self.lbl_ver_badge = QLabel(f"v{app_version}")
        title_line.addWidget(self.lbl_brand)
        title_line.addWidget(self.lbl_ver_badge)
        title_line.addStretch()
        self.lbl_sub = QLabel(brand.slogan)
        self.lbl_sub.setStyleSheet("font-size: 9.5px; color: #9A9AA6; background: transparent;")
        bc.addLayout(title_line)
        bc.addWidget(self.lbl_sub)

        self.btn_collapse = QPushButton("")
        self.btn_collapse.setFixedSize(28, 28)
        self.btn_collapse.setToolTip("Thu gọn / Mở rộng thanh chức năng")
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.clicked.connect(self.toggle_collapsed)

        self._header_row.addWidget(self.lbl_logo)
        self._header_row.addWidget(self._brand_col, 1)
        self._header_row.addWidget(self.btn_collapse)
        root.addLayout(self._header_row)

        # ===== 2. Ô TÌM KIẾM CHỨC NĂNG NHANH (Ctrl+K) =====
        search_row = QHBoxLayout()
        search_row.setContentsMargins(2, 0, 2, 2)
        search_row.setSpacing(4)
        self.btn_search_icon = QPushButton("")
        self.btn_search_icon.setFixedSize(32, 32)
        self.btn_search_icon.setToolTip("Tìm chức năng nhanh (Ctrl+K)")
        self.btn_search_icon.clicked.connect(self.focus_search)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("Tìm chức năng... (Ctrl+K)")
        self.edt_search.setFixedHeight(32)
        self.edt_search.textChanged.connect(self._apply_search_filter)
        self.edt_search.returnPressed.connect(self._open_first_search_match)
        search_row.addWidget(self.btn_search_icon)
        search_row.addWidget(self.edt_search, 1)
        root.addLayout(search_row)

        # ===== 3. VÙNG ĐIỀU HƯỚNG CUỘN Ở GIỮA =====
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        nav_body = QWidget()
        nav_body.setStyleSheet("background: transparent;")
        self._nav_layout = QVBoxLayout(nav_body)
        self._nav_layout.setContentsMargins(0, 2, 0, 2)
        self._nav_layout.setSpacing(3)

        for g_idx, (g_key, g_title) in enumerate(SIDEBAR_MENU_GROUPS):
            if g_idx > 0:
                div = QFrame()
                div.setObjectName("SidebarDivider")
                self._nav_layout.addWidget(div)
                self._dividers.append(div)
            gl = QLabel(g_title)
            gl.setStyleSheet("color: #7A7A86; font-size: 10px; font-weight: 700; letter-spacing: 0.8px; padding: 6px 8px 2px 8px; background: transparent;")
            self._nav_layout.addWidget(gl)
            self._group_labels.append(gl)

            for spec in SIDEBAR_MENU_REGISTRY:
                if spec.group != g_key:
                    continue
                btn = _NavRowButton(spec.id, spec.label, spec.icon, is_sub=False, enabled=spec.enabled, badge=spec.badge)
                if spec.children:
                    btn.set_has_children(True, spec.id in self._open_submenus)
                    btn.clicked.connect(lambda _=False, s=spec: self._on_parent_clicked(s))
                else:
                    btn.clicked.connect(lambda _=False, iid=spec.id: self._trigger_item(iid))
                self._nav_layout.addWidget(btn)
                self._main_buttons[spec.id] = btn

                if spec.children:
                    sub_w = QWidget()
                    sub_w.setStyleSheet("background: transparent;")
                    sub_l = QVBoxLayout(sub_w)
                    sub_l.setContentsMargins(0, 2, 0, 2)
                    sub_l.setSpacing(2)
                    for ch in spec.children:
                        sb = _NavRowButton(ch.id, ch.label, ch.icon, is_sub=True, enabled=ch.enabled, badge=ch.badge)
                        sb.clicked.connect(lambda _=False, cid=ch.id: self._trigger_item(cid))
                        sub_l.addWidget(sb)
                        self._sub_buttons[ch.id] = sb
                    sub_w.setVisible((spec.id in self._open_submenus) and not self._collapsed)
                    self._nav_layout.addWidget(sub_w)
                    self._sub_containers[spec.id] = sub_w

        self._nav_layout.addStretch()
        self.scroll.setWidget(nav_body)
        root.addWidget(self.scroll, 1)

        # ===== 4. THẺ TÀI KHOẢN CỐ ĐỊNH CUỐI SIDEBAR =====
        self.account_card = QFrame()
        self.account_card.setObjectName("SidebarAccountCard")
        self.account_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_card.mousePressEvent = lambda _ev: self._trigger_item("account")  # type: ignore[assignment]
        ac_row = QHBoxLayout(self.account_card)
        ac_row.setContentsMargins(8, 8, 8, 8)
        ac_row.setSpacing(8)

        user_name = getpass.getuser() or "User"
        initials = (user_name[:2]).upper()
        self.lbl_avatar = QLabel(initials)
        self.lbl_avatar.setFixedSize(36, 36)
        self.lbl_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._acc_text_col = QWidget()
        self._acc_text_col.setStyleSheet("background: transparent;")
        atc = QVBoxLayout(self._acc_text_col)
        atc.setContentsMargins(0, 0, 0, 0)
        atc.setSpacing(1)
        self.lbl_acc_name = QLabel(f"<b>{user_name}</b>")
        self.lbl_acc_name.setStyleSheet("font-size: 12.5px; color: #F5F5F5; background: transparent;")
        self.lbl_acc_sub = QLabel(f"● v{app_version} · {platform.node()[:14]}")
        self.lbl_acc_sub.setStyleSheet("font-size: 10.5px; color: #22C55E; background: transparent;")
        atc.addWidget(self.lbl_acc_name)
        atc.addWidget(self.lbl_acc_sub)

        self.lbl_acc_arrow = QLabel()
        self.lbl_acc_arrow.setFixedSize(16, 16)
        self.lbl_acc_arrow.setStyleSheet("background: transparent;")

        ac_row.addWidget(self.lbl_avatar)
        ac_row.addWidget(self._acc_text_col, 1)
        ac_row.addWidget(self.lbl_acc_arrow)
        root.addWidget(self.account_card)

        # Phím tắt Ctrl+K & ESC
        sc_k = QShortcut(QKeySequence("Ctrl+K"), self)
        sc_k.activated.connect(self.focus_search)
        sc_esc = QShortcut(QKeySequence("Escape"), self.edt_search)
        sc_esc.activated.connect(self._clear_search)

        self.apply_theme_refresh()
        self._apply_collapsed_layout()

    def update_license_card(self, snap: Any) -> None:
        """Cập nhật thông tin Tài khoản & Gói bản quyền thương mại ngay trên Account Card cuối Sidebar."""
        if snap is None:
            return
        if getattr(snap, "signed_in", False):
            name = str(getattr(snap, "full_name", "Khách hàng"))
            initials = "".join(w[0].upper() for w in name.split()[:2]) or "D98"
            self.lbl_avatar.setText(initials[:2])
            self.lbl_acc_name.setText(f"<b>{name}</b>")
            plan = str(getattr(snap, "plan_name", "Chưa kích hoạt"))
            cd = str(getattr(snap, "countdown_text", ""))
            self.lbl_acc_sub.setText(f"● {plan} · {cd}")
            col = "#EF4444" if getattr(snap, "is_expired", True) else "#22C55E"
            self.lbl_acc_sub.setStyleSheet(f"font-size: 10.5px; color: {col}; background: transparent;")
        else:
            self.lbl_acc_name.setText("<b>Khách · Đăng nhập</b>")
            self.lbl_acc_sub.setText("● Nhấn để quản lý bản quyền")
            self.lbl_acc_sub.setStyleSheet("font-size: 10.5px; color: #A6B0C3; background: transparent;")

    def is_collapsed(self) -> bool:
        return self._collapsed

    def apply_theme_refresh(self) -> None:
        tok = get_theme_manager().tokens()
        mgr = get_icon_manager()

        self.setStyleSheet(
            f"QFrame#Sidebar {{"
            f"  background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(22, 21, 26, 0.94), stop:1 rgba(13, 13, 16, 0.96));"
            f"  border: 1px solid rgba(255, 255, 255, 0.08);"
            f"  border-radius: 14px;"
            f"}}"
        )
        self.lbl_logo.setStyleSheet(
            "background-color: #080808; border: 1px solid #26262C; border-radius: 10px;"
        )
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(38, variant="icon"))
        self.lbl_ver_badge.setStyleSheet(
            f"background-color: rgba({tok.accent_rgb}, 0.16); color: {tok.accent_hover};"
            f"border-radius: 6px; padding: 1px 5px; font-size: 10px; font-weight: 700;"
        )
        self.btn_collapse.setIcon(mgr.icon("chevron_right" if self._collapsed else "chevron_left", color="#B8BCC8", size=16))
        self.btn_search_icon.setIcon(mgr.icon("search", color="#B8BCC8", size=16))
        self.lbl_avatar.setStyleSheet(
            f"background-color: rgba({tok.accent_rgb}, 0.20); color: {tok.accent_hover};"
            f"border: 1px solid rgba({tok.accent_rgb}, 0.45); border-radius: 18px; font-size: 12px; font-weight: 700;"
        )
        self.lbl_acc_arrow.setPixmap(mgr.pixmap("chevron_right", color="#9A9AA6", size=15))
        self.account_card.setStyleSheet(
            "QFrame#SidebarAccountCard { background-color: rgba(255, 255, 255, 0.04); "
            "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 12px; }"
            f"QFrame#SidebarAccountCard:hover {{ border-color: rgba({tok.accent_rgb}, 0.45); }}"
        )
        for btn in self._main_buttons.values():
            btn._refresh_visual()
        for sb in self._sub_buttons.values():
            sb._refresh_visual()

    def toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        self.config.set("sidebar_collapsed", self._collapsed, save=True)
        self._apply_collapsed_layout()
        self.collapse_toggled.emit(self._collapsed)

    def _apply_collapsed_layout(self) -> None:
        c = self._collapsed
        self._brand_col.setVisible(not c)
        self.edt_search.setVisible(not c)
        self.btn_search_icon.setVisible(c)
        self._acc_text_col.setVisible(not c)
        self.lbl_acc_arrow.setVisible(not c)
        for gl in self._group_labels:
            gl.setVisible(not c)
        for btn in self._main_buttons.values():
            btn.set_collapsed(c)
        for sid, sw in self._sub_containers.items():
            sw.setVisible((not c) and (sid in self._open_submenus))
        if c:
            self.setMinimumWidth(64)
            self.setMaximumWidth(64)
        else:
            self.setMinimumWidth(200)
            self.setMaximumWidth(300)
        self.apply_theme_refresh()

    def set_active_item(self, item_id: str) -> None:
        self._active_id = item_id
        for iid, btn in self._main_buttons.items():
            btn.set_active(iid == item_id)
        for sid, sb in self._sub_buttons.items():
            sb.set_active(sid == item_id)

    def _trigger_item(self, item_id: str) -> None:
        self.set_active_item(item_id)
        self.action_triggered.emit(item_id)

    def _on_parent_clicked(self, spec: MenuItemSpec) -> None:
        if self._collapsed:
            # Hiển thị menu con dạng Flyout khi Sidebar đang thu gọn
            menu = QMenu(self)
            mgr = get_icon_manager()
            for ch in spec.children:
                lbl = f"{ch.label} ({ch.badge})" if ch.badge else ch.label
                act = QAction(mgr.icon(ch.icon, color="#B8BCC8" if ch.enabled else "#63636D", size=15), lbl, menu)
                act.setEnabled(ch.enabled)
                act.triggered.connect(lambda _=False, cid=ch.id: self._trigger_item(cid))
                menu.addAction(act)
            btn = self._main_buttons[spec.id]
            menu.exec(btn.mapToGlobal(QPoint(btn.width() + 6, 0)))
            return

        if spec.id in self._open_submenus:
            self._open_submenus.remove(spec.id)
        else:
            self._open_submenus.add(spec.id)
        self.config.set("sidebar_open_submenus", sorted(self._open_submenus), save=True)
        is_open = spec.id in self._open_submenus
        self._sub_containers[spec.id].setVisible(is_open)
        self._main_buttons[spec.id].set_has_children(True, is_open)

    def focus_search(self) -> None:
        if self._collapsed:
            self.toggle_collapsed()
        self.edt_search.setFocus()
        self.edt_search.selectAll()

    def _clear_search(self) -> None:
        self.edt_search.clear()
        self.edt_search.clearFocus()

    def _apply_search_filter(self, raw_query: str) -> None:
        q = strip_vi_accents(raw_query.strip())
        for spec in SIDEBAR_MENU_REGISTRY:
            btn = self._main_buttons[spec.id]
            if not q:
                btn.setVisible(True)
                if spec.id in self._sub_containers:
                    for ch in spec.children:
                        self._sub_buttons[ch.id].setVisible(True)
                    self._sub_containers[spec.id].setVisible((not self._collapsed) and (spec.id in self._open_submenus))
                continue

            parent_hit = q in strip_vi_accents(spec.label)
            any_child_hit = False
            if spec.children:
                for ch in spec.children:
                    c_hit = parent_hit or (q in strip_vi_accents(ch.label))
                    self._sub_buttons[ch.id].setVisible(c_hit)
                    if c_hit:
                        any_child_hit = True
                self._sub_containers[spec.id].setVisible(any_child_hit and not self._collapsed)
            btn.setVisible(parent_hit or any_child_hit)

    def _open_first_search_match(self) -> None:
        q = strip_vi_accents(self.edt_search.text().strip())
        if not q:
            return
        for spec in SIDEBAR_MENU_REGISTRY:
            if spec.enabled and self._main_buttons[spec.id].isVisible() and not spec.children:
                self._trigger_item(spec.id)
                self._clear_search()
                return
            for ch in spec.children:
                if ch.enabled and self._sub_buttons[ch.id].isVisible():
                    self._trigger_item(ch.id)
                    self._clear_search()
                    return
