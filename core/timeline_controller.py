from __future__ import annotations

from dataclasses import dataclass, field


# Bảng màu DM Tool Crimson-Dark Obsidian chuẩn theo ảnh tham chiếu
TIMELINE_PURPLE_THEME = {
    "main_bg": "#08080A",
    "timeline_bg": "#0B0B0E",
    "toolbar_bg": "#0E0E12",
    "track_bg": "#111116",
    "track_hover": "#1A1820",
    "border": "#22222A",
    "grid_line": "#25252E",
    "purple": "#8B35D6",
    "purple_hover": "#A855F7",
    "purple_active": "#7E22CE",
    "crimson": "#E11D48",
    "crimson_hover": "#F43F5E",
    "cyan": "#22D3EE",
    "waveform": "#10B981",
    "playhead": "#EF233C",
    "text_primary": "#F4F4F5",
    "text_secondary": "#A1A1AA",
    "text_disabled": "#71717A",
    "success": "#10B981",
    "error": "#EF4444",
}

TRACK_COLORS = {
    "T": "#4385F5",  # T1 – Text và tiêu đề
    "T1": "#4385F5",
    "S1": "#3184CF",  # S1 – Phụ đề gốc
    "SUB_ORIG": "#3184CF",
    "S2": "#9654E8",  # S2 – Phụ đề dịch
    "SUB_VI": "#9654E8",
    "S": "#9654E8",
    "V": "#27272E",  # V1 – Video gốc (Thumbnail)
    "V1": "#27272E",
    "V2": "#CC8A35",  # V2 – Video lớp phủ
    "O": "#CC8A35",
    "C": "#DC557A",  # C1 – Che phụ đề gốc
    "C1": "#DC557A",
    "M": "#DC557A",
    "F": "#4F78C4",  # F1 – Bộ lọc và hiệu ứng
    "F1": "#4F78C4",
    "A1": "#16C995",  # A1 – Giọng lồng tiếng AI
    "DUB_AI": "#16C995",
    "A2": "#697383",  # A2 – Âm thanh video gốc
    "A3": "#4176BB",  # A3 – Nhạc nền
    "A": "#16C995",
}

RULER_INTERVALS_SEC: tuple[float, ...] = (
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    15.0,
    30.0,
    60.0,
    300.0,
    600.0,
)


@dataclass
class TimelineProjectSettings:
    aspect_ratio: str = "Tỷ lệ gốc"
    resolution: str = "Theo nguồn"
    fps: str = "Theo nguồn"
    fit_mode: str = "Fit"
    orig_volume_pct: int = 115
    dub_volume_pct: int = 120
    bgm_volume_pct: int = 25


@dataclass
class TimelineController:
    """Bộ điều khiển tọa độ & Zoom thống nhất duy nhất cho toàn bộ track trên Timeline."""

    project_duration_sec: float = 30.0
    current_time_sec: float = 0.0
    base_pixels_per_second: float = 40.0
    zoom_factor: float = 1.0  # 0.15 (15%) .. 6.0 (600%)
    scroll_offset_x: float = 0.0
    scroll_offset_y: float = 0.0
    viewport_width: float = 960.0
    viewport_height: float = 200.0
    snap_enabled: bool = True
    preview_speed: float = 1.0  # Chỉ cho Preview, KHÔNG đổi thời lượng video xuất!
    settings: TimelineProjectSettings = field(default_factory=TimelineProjectSettings)

    MIN_ZOOM: float = 0.10
    MAX_ZOOM: float = 6.00

    @property
    def pixels_per_second(self) -> float:
        return max(4.0, self.base_pixels_per_second * self.zoom_factor)

    @property
    def zoom_percent(self) -> int:
        return int(round(self.zoom_factor * 100.0))

    @property
    def content_width(self) -> float:
        return max(self.viewport_width, self.project_duration_sec * self.pixels_per_second + 60.0)

    @property
    def visible_start_time(self) -> float:
        return max(0.0, self.x_to_time(0.0))

    @property
    def visible_end_time(self) -> float:
        return self.x_to_time(self.viewport_width)

    def time_to_x(self, time_sec: float) -> float:
        return float(time_sec) * self.pixels_per_second - self.scroll_offset_x

    def time_to_canvas_x(self, time_sec: float) -> float:
        """Tọa độ tuyệt đối trong canvas (trước khi trừ thanh cuộn của QScrollArea)."""
        return float(time_sec) * self.pixels_per_second

    def x_to_time(self, x_in_viewport: float) -> float:
        return max(0.0, (float(x_in_viewport) + self.scroll_offset_x) / self.pixels_per_second)

    def clip_width(self, duration_sec: float) -> float:
        return max(8.0, float(duration_sec) * self.pixels_per_second)

    def clamp_scroll(self) -> None:
        max_scroll = max(0.0, self.content_width - self.viewport_width)
        self.scroll_offset_x = max(0.0, min(max_scroll, self.scroll_offset_x))

    def set_zoom_factor(self, new_zoom: float, anchor_viewport_x: float | None = None) -> float:
        """
        Thay đổi zoomFactor và tự động tính lại scroll_offset_x theo tâm con trỏ hoặc Playhead.
        Giữ nguyên current_time_sec tuyệt đối (KHÔNG nhảy về đầu video!).
        """
        clamped = max(self.MIN_ZOOM, min(self.MAX_ZOOM, float(new_zoom)))
        old_pps = self.pixels_per_second

        if anchor_viewport_x is not None:
            anchor_x = float(anchor_viewport_x)
            anchor_time = (anchor_x + self.scroll_offset_x) / old_pps
        else:
            # Ưu tiên lấy Playhead nếu đang trong khung nhìn; ngược lại lấy tâm viewport
            ph_x = self.time_to_x(self.current_time_sec)
            if 0.0 <= ph_x <= self.viewport_width:
                anchor_x = ph_x
                anchor_time = self.current_time_sec
            else:
                anchor_x = self.viewport_width * 0.5
                anchor_time = (anchor_x + self.scroll_offset_x) / old_pps

        self.zoom_factor = clamped
        new_pps = self.pixels_per_second
        self.scroll_offset_x = anchor_time * new_pps - anchor_x
        self.clamp_scroll()
        return self.zoom_factor

    def zoom_by_factor(self, multiplier: float, anchor_viewport_x: float | None = None) -> float:
        return self.set_zoom_factor(self.zoom_factor * multiplier, anchor_viewport_x=anchor_viewport_x)

    def fit_to_viewport(self, viewport_width: float | None = None, horizontal_padding: float = 28.0) -> float:
        """Tính chính xác zoomFactor sao cho toàn bộ project_duration_sec vừa khít vùng nội dung (không trừ tên track 2 lần)."""
        if viewport_width is not None and viewport_width > 80:
            self.viewport_width = float(viewport_width)
        avail = max(120.0, self.viewport_width - horizontal_padding)
        if self.project_duration_sec <= 0.1:
            self.zoom_factor = 1.0
        else:
            fit_pps = avail / self.project_duration_sec
            self.zoom_factor = max(self.MIN_ZOOM, min(self.MAX_ZOOM, fit_pps / self.base_pixels_per_second))
        self.scroll_offset_x = 0.0
        return self.zoom_factor

    def compute_ruler_step(self, min_label_spacing_px: float = 76.0) -> tuple[float, float]:
        """Trả về (major_step_sec, minor_step_sec) tự động theo pixels_per_second, chống chồng chữ 100%."""
        pps = self.pixels_per_second
        for major in RULER_INTERVALS_SEC:
            if major * pps >= min_label_spacing_px:
                minor = major / 5.0 if major >= 5.0 else (major / 2.0 if major >= 1.0 else 0.0)
                return major, minor
        return 600.0, 120.0

    @staticmethod
    def format_timecode(ms: int, show_ms: bool = False) -> str:
        total_ms = max(0, int(ms))
        secs = total_ms // 1000
        h = secs // 3600
        m = (secs % 3600) // 60
        s = secs % 60
        if show_ms:
            return f"{h:02d}:{m:02d}:{s:02d}.{total_ms % 1000:03d}"
        return f"{h:02d}:{m:02d}:{s:02d}"
