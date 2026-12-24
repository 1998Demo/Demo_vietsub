from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from core.config_manager import ConfigManager


@dataclass
class WorkspaceLayoutState:
    preset_id: str = "editor"  # basic | editor | translate | dubbing
    sidebar_collapsed: bool = False
    sidebar_width: int = 224
    right_panel_visible: bool = True
    right_panel_width: int = 330
    timeline_visible: bool = True
    timeline_height_pct: int = 28  # 18..45%
    font_scale_pct: int = 100      # 85..135%
    ui_density: str = "normal"     # compact | normal | comfortable
    accent_override: str = ""      # rỗng = theo theme


WORKSPACE_PRESETS: dict[str, tuple[str, str, WorkspaceLayoutState]] = {
    "basic": (
        "Cơ bản",
        "Ít thông số, giao diện tinh gọn dành cho người mới bắt đầu.",
        WorkspaceLayoutState(
            preset_id="basic",
            sidebar_collapsed=False,
            sidebar_width=220,
            right_panel_visible=True,
            right_panel_width=300,
            timeline_visible=False,
            timeline_height_pct=22,
        ),
    ),
    "editor": (
        "Biên tập",
        "Ưu tiên vùng xem trước video lớn (72%) và Timeline đa track phía dưới.",
        WorkspaceLayoutState(
            preset_id="editor",
            sidebar_collapsed=True,
            sidebar_width=64,
            right_panel_visible=True,
            right_panel_width=320,
            timeline_visible=True,
            timeline_height_pct=28,
        ),
    ),
    "translate": (
        "Dịch thuật",
        "Ưu tiên bảng 2 cột phụ đề gốc / bản dịch rộng rãi, ẩn các bảng phụ.",
        WorkspaceLayoutState(
            preset_id="translate",
            sidebar_collapsed=True,
            sidebar_width=64,
            right_panel_visible=False,
            right_panel_width=300,
            timeline_visible=False,
            timeline_height_pct=20,
        ),
    ),
    "dubbing": (
        "Lồng tiếng",
        "Ưu tiên danh sách nhân vật, sóng âm waveform và thanh trộn âm thanh.",
        WorkspaceLayoutState(
            preset_id="dubbing",
            sidebar_collapsed=False,
            sidebar_width=220,
            right_panel_visible=True,
            right_panel_width=350,
            timeline_visible=True,
            timeline_height_pct=34,
        ),
    ),
}


class WorkspaceLayoutManager:
    """Lưu, khôi phục và thích ứng bố cục giao diện linh hoạt theo kích thước màn hình (1366x768 -> 4K)."""

    CONFIG_KEY = "workspace_layout_state"

    def __init__(self, config: ConfigManager) -> None:
        self.config = config

    def load(self) -> WorkspaceLayoutState:
        raw = self.config.get(self.CONFIG_KEY, None)
        if not isinstance(raw, dict):
            return WorkspaceLayoutState()
        return WorkspaceLayoutState(
            preset_id=str(raw.get("preset_id") or "editor"),
            sidebar_collapsed=bool(raw.get("sidebar_collapsed", False)),
            sidebar_width=max(64, min(300, int(raw.get("sidebar_width", 224)))),
            right_panel_visible=bool(raw.get("right_panel_visible", True)),
            right_panel_width=max(260, min(460, int(raw.get("right_panel_width", 330)))),
            timeline_visible=bool(raw.get("timeline_visible", True)),
            timeline_height_pct=max(16, min(48, int(raw.get("timeline_height_pct", 28)))),
            font_scale_pct=max(85, min(135, int(raw.get("font_scale_pct", 100)))),
            ui_density=str(raw.get("ui_density") or "normal"),
            accent_override=str(raw.get("accent_override") or ""),
        )

    def save(self, state: WorkspaceLayoutState) -> None:
        self.config.set(self.CONFIG_KEY, asdict(state), save=True)

    def apply_preset(self, preset_id: str) -> WorkspaceLayoutState:
        _, _, tpl = WORKSPACE_PRESETS.get(preset_id, WORKSPACE_PRESETS["editor"])
        cur = self.load()
        new_state = WorkspaceLayoutState(
            preset_id=tpl.preset_id,
            sidebar_collapsed=tpl.sidebar_collapsed,
            sidebar_width=tpl.sidebar_width,
            right_panel_visible=tpl.right_panel_visible,
            right_panel_width=tpl.right_panel_width,
            timeline_visible=tpl.timeline_visible,
            timeline_height_pct=tpl.timeline_height_pct,
            font_scale_pct=cur.font_scale_pct,
            ui_density=cur.ui_density,
            accent_override=cur.accent_override,
        )
        self.save(new_state)
        return new_state

    def reset_default(self) -> WorkspaceLayoutState:
        st = WorkspaceLayoutState()
        self.save(st)
        return st

    @staticmethod
    def adapt_for_viewport(state: WorkspaceLayoutState, width: int, height: int) -> WorkspaceLayoutState:
        """Tự động thu gọn thành phần phụ khi màn hình nhỏ (<= 1366x768) để giữ vùng video & nút chính."""
        adapted = WorkspaceLayoutState(**asdict(state))
        if width < 1200:
            adapted.sidebar_collapsed = True
            adapted.sidebar_width = 64
            adapted.right_panel_width = min(adapted.right_panel_width, 300)
        if height < 740:
            adapted.timeline_height_pct = min(adapted.timeline_height_pct, 24)
        return adapted
