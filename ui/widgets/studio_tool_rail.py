from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.icons import make_svg_icon
from ui.widgets.robot_assistant import RobotAvatarWidget


class StudioToolRail(QFrame):
    """Thanh công cụ dọc 82px bên trái gồm đúng 4 công cụ biên tập (Bộ lọc · Text · Che sub · Lớp phủ)
    và nút thứ 5 bên dưới là Robot 'Trợ lý AI' (§3.1 & §9).
    """

    tool_selected = Signal(str)  # "filter" | "text" | "sub_mask" | "overlay" | ""
    robot_toggled = Signal()

    PRIMARY_TOOLS: tuple[tuple[str, str, str], ...] = (
        ("filter", "Bộ lọc", "sparkles"),
        ("text", "Text", "type"),
        ("sub_mask", "Che sub", "subtitles"),
        ("overlay", "Lớp phủ", "layers"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DM_StudioToolRail")
        self.setFixedWidth(82)
        self._active_key: str = ""
        self._buttons: dict[str, QPushButton] = {}

        self.setStyleSheet(
            "QFrame#DM_StudioToolRail {"
            "  background-color: #090A0E;"
            "  border-right: 1px solid #292B34;"
            "}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 12, 8, 12)
        lay.setSpacing(10)

        for key, label, icon_name in self.PRIMARY_TOOLS:
            btn = self._make_rail_button(key, label, icon_name)
            lay.addWidget(btn)
            self._buttons[key] = btn

        # Nút thứ 5: Robot Trợ lý AI ngay dưới Lớp phủ (§3.1)
        self.btn_robot = QPushButton()
        self.btn_robot.setObjectName("DM_RobotAssistantButton")
        self.btn_robot.setAccessibleName("Trợ lý AI")
        self.btn_robot.setToolTip("Mở / Thu gọn Trợ lý AI (Enter hoặc Space)")
        self.btn_robot.setCheckable(True)
        self.btn_robot.setFixedSize(66, 72)
        self.btn_robot.setCursor(Qt.CursorShape.PointingHandCursor)
        rlay = QVBoxLayout(self.btn_robot)
        rlay.setContentsMargins(2, 4, 2, 4)
        rlay.setSpacing(2)
        self.robot_avatar = RobotAvatarWidget(size_px=44)
        self.robot_avatar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lbl_rob = QLabel("Trợ lý AI")
        lbl_rob.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_rob.setStyleSheet("color: #F5F6FA; font-size: 10px; font-weight: 700; background: transparent;")
        lbl_rob.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        rlay.addWidget(self.robot_avatar, alignment=Qt.AlignmentFlag.AlignCenter)
        rlay.addWidget(lbl_rob)
        self.btn_robot.setStyleSheet(
            "QPushButton#DM_RobotAssistantButton { background-color: #15161C; border: 1px solid #292B34; border-radius: 10px; }"
            "QPushButton#DM_RobotAssistantButton:hover { border-color: #FF1744; background-color: #1E131A; }"
            "QPushButton#DM_RobotAssistantButton:checked { border: 1.5px solid #FF1744; background-color: rgba(255, 23, 68, 0.20); }"
        )
        self.btn_robot.clicked.connect(self.robot_toggled.emit)
        lay.addWidget(self.btn_robot)

        lay.addStretch(1)
        self._refresh_styles()

    def _make_rail_button(self, key: str, label: str, icon_name: str) -> QPushButton:
        btn = QPushButton()
        btn.setCheckable(True)
        btn.setFixedSize(66, 62)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

        inner = QVBoxLayout(btn)
        inner.setContentsMargins(2, 6, 2, 5)
        inner.setSpacing(4)
        ic = QLabel()
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(make_svg_icon(icon_name, "#D4D4D8", 20).pixmap(20, 20))
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        tx = QLabel(label)
        tx.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tx.setStyleSheet("color: #D4D4D8; font-size: 10.5px; font-weight: 600; background: transparent;")
        tx.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        inner.addWidget(ic)
        inner.addWidget(tx)
        btn._icon_name = icon_name  # type: ignore[attr-defined]
        btn._ic_lbl = ic  # type: ignore[attr-defined]
        btn._tx_lbl = tx  # type: ignore[attr-defined]
        btn.clicked.connect(lambda _=False, k=key: self.toggle_tool(k))
        return btn

    def toggle_tool(self, key: str) -> None:
        if self._active_key == key:
            self._active_key = ""
        else:
            self._active_key = key
        self._refresh_styles()
        self.tool_selected.emit(self._active_key)

    def set_active_tool(self, key: str) -> None:
        self._active_key = key if key in self._buttons else ""
        self._refresh_styles()

    def _refresh_styles(self) -> None:
        for key, btn in self._buttons.items():
            active = key == self._active_key
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    "QPushButton { background-color: rgba(225, 29, 72, 0.22); "
                    "border: 1px solid #E11D48; border-radius: 10px; }"
                )
                btn._ic_lbl.setPixmap(make_svg_icon(btn._icon_name, "#FFFFFF", 20).pixmap(20, 20))  # type: ignore[attr-defined]
                btn._tx_lbl.setStyleSheet("color: #FFFFFF; font-size: 10.5px; font-weight: 700; background: transparent;")  # type: ignore[attr-defined]
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #131318; border: 1px solid #22222A; border-radius: 10px; }"
                    "QPushButton:hover { background-color: #1A1A22; border-color: #3F3F46; }"
                )
                btn._ic_lbl.setPixmap(make_svg_icon(btn._icon_name, "#A1A1AA", 20).pixmap(20, 20))  # type: ignore[attr-defined]
                btn._tx_lbl.setStyleSheet("color: #A1A1AA; font-size: 10.5px; font-weight: 600; background: transparent;")  # type: ignore[attr-defined]


class DMTextEffectQuickPanel(QWidget):
    """Bảng Text chuẩn thiết kế tham chiếu DM Tool (Nội dung | Kiểu chữ | Hiệu ứng chữ)
    kết nối trực tiếp 2 chiều tới TextStudioPanel thật (TextLayer + VideoPreviewCanvas + Timeline T1).
    """

    effect_applied = Signal(dict)  # phát thông số hiệu ứng đã áp dụng lên TextLayer thật

    PRESETS: tuple[tuple[str, str, dict[str, Any]], ...] = (
        ("basic", "Cơ bản", {"color": "#FFFFFF", "stroke_width": 0, "glow": False, "shadow": False, "preview_css": "color:#FFFFFF;"}),
        ("neon", "Neon", {"color": "#FF4D8D", "stroke_width": 2, "stroke_color": "#FF0055", "glow": True, "shadow": True, "preview_css": "color:#FF4D8D;"}),
        ("shadow", "Đổ bóng", {"color": "#FAFAFA", "stroke_width": 1, "stroke_color": "#111111", "glow": False, "shadow": True, "preview_css": "color:#F4F4F5;"}),
        ("outline", "Viền chữ", {"color": "#0F0F12", "stroke_width": 4, "stroke_color": "#FFFFFF", "glow": False, "shadow": False, "preview_css": "color:#D4D4D8;"}),
        ("metallic", "Ánh kim", {"color": "#F5B841", "stroke_width": 2, "stroke_color": "#78350F", "glow": True, "shadow": True, "preview_css": "color:#F5B841;"}),
        ("glitch", "Glitch", {"color": "#38BDF8", "stroke_width": 2, "stroke_color": "#F43F5E", "glow": True, "shadow": True, "preview_css": "color:#38BDF8;"}),
    )

    ANIMATIONS: tuple[tuple[str, str], ...] = (
        ("fade_in", "Hiện dần"),
        ("slide_up", "Trượt lên"),
        ("zoom_in", "Phóng to"),
        ("typewriter", "Đánh máy"),
        ("none", "Không chuyển động"),
    )

    def __init__(self, text_studio_panel: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text_studio = text_studio_panel
        self._selected_preset: str = "neon"
        self._preset_cards: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(10)

        # 3 Tab ngang chuẩn mẫu: Nội dung | Kiểu chữ | Hiệu ứng chữ
        tab_row = QHBoxLayout()
        tab_row.setSpacing(4)
        self._tab_btns: list[QPushButton] = []
        for idx, title in enumerate(("Nội dung", "Kiểu chữ", "Hiệu ứng chữ")):
            b = QPushButton(title)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=idx: self._switch_tab(i))
            tab_row.addWidget(b, 1)
            self._tab_btns.append(b)
        root.addLayout(tab_row)

        self._stack = QStackedWidget()
        root.addWidget(self._stack, 1)

        # Tab 0 & 1: Nhúng trực tiếp TextStudioPanel thật (đầy đủ font, kích cỡ, vị trí, danh sách layer)
        # Tab 2 (mặc định mở theo ảnh mẫu): Hiệu ứng chữ nhanh
        self._page_effects = self._build_effects_page()
        self._page_advanced = QWidget()
        adv_lay = QVBoxLayout(self._page_advanced)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        if self._text_studio is not None:
            adv_lay.addWidget(self._text_studio)

        self._stack.addWidget(self._page_advanced)  # index 0: Nội dung / Kiểu chữ (TextStudioPanel)
        self._stack.addWidget(self._page_effects)   # index 1: Hiệu ứng chữ (2x3 Aa cards)
        self._switch_tab(2)

    def _build_effects_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(10)

        # Ô nhập nội dung chữ (liên kết trực tiếp TextLayer)
        self.edt_text = QLineEdit()
        self.edt_text.setPlaceholderText("Nhập nội dung chữ hiển thị (VD: Tập 15)...")
        self.edt_text.setFixedHeight(34)
        self.edt_text.setStyleSheet(
            "QLineEdit { background-color: #131318; border: 1px solid #2A2A32; border-radius: 8px; "
            "color: #FAFAFA; padding: 0 10px; font-size: 13px; }"
            "QLineEdit:focus { border-color: #E11D48; }"
        )
        lay.addWidget(self.edt_text)

        # Lưới 2x3 thẻ hiệu ứng Aa
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for idx, (pid, label, meta) in enumerate(self.PRESETS):
            card = QPushButton()
            card.setCheckable(True)
            card.setFixedHeight(78)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(4, 8, 4, 6)
            cl.setSpacing(4)
            lbl_aa = QLabel("Aa")
            lbl_aa.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_aa.setStyleSheet(f"font-size: 26px; font-weight: 800; background: transparent; {meta['preview_css']}")
            lbl_aa.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lbl_name = QLabel(label)
            lbl_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_name.setStyleSheet("color: #D4D4D8; font-size: 11px; font-weight: 600; background: transparent;")
            lbl_name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            cl.addWidget(lbl_aa)
            cl.addWidget(lbl_name)
            card.clicked.connect(lambda _=False, k=pid: self._select_preset(k))
            grid.addWidget(card, idx // 3, idx % 3)
            self._preset_cards[pid] = card
        lay.addLayout(grid)

        # Thanh trượt Cường độ (0..100%)
        int_row = QHBoxLayout()
        int_row.setSpacing(8)
        lbl_int = QLabel("Cường độ")
        lbl_int.setStyleSheet("color: #D4D4D8; font-size: 12px;")
        self.sl_intensity = QSlider(Qt.Orientation.Horizontal)
        self.sl_intensity.setRange(0, 100)
        self.sl_intensity.setValue(70)
        self.sl_intensity.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #27272E; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #E11D48; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; "
            "background: #FFFFFF; border: 2px solid #E11D48; border-radius: 7px; }"
        )
        self.lbl_intensity_val = QLabel("70%")
        self.lbl_intensity_val.setFixedWidth(42)
        self.lbl_intensity_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_intensity_val.setStyleSheet(
            "background-color: #16161C; border: 1px solid #2A2A32; border-radius: 6px; "
            "color: #FAFAFA; font-size: 11.5px; padding: 3px 0;"
        )
        self.sl_intensity.valueChanged.connect(lambda v: self.lbl_intensity_val.setText(f"{v}%"))
        int_row.addWidget(lbl_int)
        int_row.addWidget(self.sl_intensity, 1)
        int_row.addWidget(self.lbl_intensity_val)
        lay.addLayout(int_row)

        # Dropdown Chuyển động
        anim_row = QHBoxLayout()
        anim_row.setSpacing(8)
        lbl_anim = QLabel("Chuyển động")
        lbl_anim.setStyleSheet("color: #D4D4D8; font-size: 12px;")
        self.cmb_anim = QComboBox()
        for aid, aname in self.ANIMATIONS:
            self.cmb_anim.addItem(aname, aid)
        self.cmb_anim.setFixedHeight(32)
        self.cmb_anim.setStyleSheet(
            "QComboBox { background-color: #131318; border: 1px solid #2A2A32; border-radius: 7px; "
            "color: #FAFAFA; padding: 0 10px; font-size: 12px; }"
        )
        anim_row.addWidget(lbl_anim)
        anim_row.addWidget(self.cmb_anim, 1)
        lay.addLayout(anim_row)

        lay.addStretch(1)

        # 2 nút đáy: Đặt lại | Áp dụng (đỏ thẫm)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_reset = QPushButton("Đặt lại")
        self.btn_reset.setFixedHeight(36)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.setStyleSheet(
            "QPushButton { background-color: #16161C; border: 1px solid #2E2E36; border-radius: 8px; "
            "color: #E4E4E7; font-size: 12.5px; font-weight: 600; }"
            "QPushButton:hover { border-color: #52525B; color: #FFFFFF; }"
        )
        self.btn_reset.clicked.connect(self._reset_effects)

        self.btn_apply = QPushButton("Áp dụng")
        self.btn_apply.setFixedHeight(36)
        self.btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply.setStyleSheet(
            "QPushButton { background-color: #E11D48; border: 1px solid #F43F5E; border-radius: 8px; "
            "color: #FFFFFF; font-size: 12.5px; font-weight: 700; }"
            "QPushButton:hover { background-color: #F43F5E; }"
        )
        self.btn_apply.clicked.connect(self._apply_to_text_studio)

        btn_row.addWidget(self.btn_reset, 1)
        btn_row.addWidget(self.btn_apply, 1)
        lay.addLayout(btn_row)

        self._select_preset("neon")
        return w

    def _switch_tab(self, idx: int) -> None:
        for i, b in enumerate(self._tab_btns):
            active = i == idx
            b.setChecked(active)
            if active:
                b.setStyleSheet(
                    "QPushButton { background: transparent; border: none; border-bottom: 2px solid #E11D48; "
                    "color: #FFFFFF; font-size: 12px; font-weight: 700; padding: 6px 2px; }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background: transparent; border: none; border-bottom: 2px solid transparent; "
                    "color: #71717A; font-size: 12px; font-weight: 600; padding: 6px 2px; }"
                    "QPushButton:hover { color: #D4D4D8; }"
                )
        self._stack.setCurrentIndex(1 if idx == 2 else 0)

    def _select_preset(self, pid: str) -> None:
        self._selected_preset = pid
        for k, card in self._preset_cards.items():
            active = k == pid
            card.setChecked(active)
            if active:
                card.setStyleSheet(
                    "QPushButton { background-color: rgba(225, 29, 72, 0.16); "
                    "border: 1.5px solid #E11D48; border-radius: 10px; }"
                )
            else:
                card.setStyleSheet(
                    "QPushButton { background-color: #141419; border: 1px solid #25252E; border-radius: 10px; }"
                    "QPushButton:hover { border-color: #3F3F46; background-color: #1B1B22; }"
                )

    def _reset_effects(self) -> None:
        self._select_preset("basic")
        self.sl_intensity.setValue(70)
        self.cmb_anim.setCurrentIndex(0)
        self._apply_to_text_studio()

    def _apply_to_text_studio(self) -> None:
        text_val = self.edt_text.text().strip()
        preset_meta = dict(next((m for k, _, m in self.PRESETS if k == self._selected_preset), self.PRESETS[0][2]))
        intensity = int(self.sl_intensity.value())
        anim_id = str(self.cmb_anim.currentData() or "fade_in")

        payload = {
            "text": text_val,
            "preset": self._selected_preset,
            "intensity": intensity,
            "animation": anim_id,
            **preset_meta,
        }

        # Ghi trực tiếp vào TextLayer hiện hành trong TextStudioPanel (hoặc tự tạo layer mới nếu chưa có)
        ts = self._text_studio
        if ts is not None:
            try:
                layers = ts.get_layers() if hasattr(ts, "get_layers") else []
                if not layers and hasattr(ts, "add_text_layer"):
                    ts.add_text_layer(text_val or "Tiêu đề")
                    layers = ts.get_layers()
                if layers:
                    layer = layers[-1]
                    if text_val and hasattr(layer, "text"):
                        layer.text = text_val
                    if hasattr(layer, "color"):
                        layer.color = str(preset_meta.get("color", "#FFFFFF"))
                    if hasattr(layer, "stroke_width"):
                        layer.stroke_width = int(round(preset_meta.get("stroke_width", 0) * max(0.3, intensity / 70.0)))
                    if hasattr(layer, "stroke_color") and "stroke_color" in preset_meta:
                        layer.stroke_color = str(preset_meta["stroke_color"])
                    if hasattr(layer, "shadow_enabled"):
                        layer.shadow_enabled = bool(preset_meta.get("shadow", False))
                    if hasattr(layer, "glow_enabled"):
                        layer.glow_enabled = bool(preset_meta.get("glow", False))
                    if hasattr(layer, "animation_in"):
                        layer.animation_in = anim_id
                    if hasattr(ts, "layers_changed"):
                        ts.layers_changed.emit(ts.get_layers())
            except Exception:
                pass

        self.effect_applied.emit(payload)
