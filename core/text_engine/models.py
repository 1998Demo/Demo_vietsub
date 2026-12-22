from __future__ import annotations

import copy
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class TextKeyframe:
    time_ms: int
    value: float
    easing: str = "ease_in_out"  # linear | ease_in | ease_out | ease_in_out | bezier
    bezier: tuple[float, float, float, float] = (0.42, 0.0, 0.58, 1.0)


@dataclass
class StrokeSpec:
    enabled: bool = True
    color: str = "#000000"
    color2: str = "#ffffff"
    gradient: bool = False
    width: float = 4.0
    position: str = "outer"  # inner | center | outer
    glow: bool = False


@dataclass
class ShadowSpec:
    enabled: bool = True
    style: str = "soft"  # soft | hard | long | multi
    color: str = "#000000"
    angle_deg: float = 135.0
    distance: float = 6.0
    blur: float = 8.0
    opacity: float = 0.75


@dataclass
class BackgroundSpec:
    enabled: bool = False
    style: str = "block"  # block | line | pill | glass | highlight
    color: str = "#11101a"
    color2: str = "#4c1d95"
    gradient: bool = False
    radius: float = 10.0
    pad_top: float = 10.0
    pad_right: float = 18.0
    pad_bottom: float = 10.0
    pad_left: float = 18.0
    opacity: float = 0.72


@dataclass
class AnimationSpec:
    name: str = "none"
    duration_ms: int = 500
    delay_ms: int = 0
    speed: float = 1.0
    intensity: float = 1.0
    direction: str = "left"  # left | right | up | down
    loops: int = 0  # 0 = vô hạn cho LOOP
    char_stagger_ms: int = 35
    reverse: bool = False
    easing: str = "ease_out"
    bezier: tuple[float, float, float, float] = (0.22, 1.0, 0.36, 1.0)


@dataclass
class MarqueeSpec:
    enabled: bool = False
    mode: str = "rtl"
    # rtl | ltr | btt | ttb | diagonal | circle | curve | pingpong | continuous
    # | breaking_news | credits | led | sequential
    speed_px_s: float = 140.0
    auto_speed: bool = False
    preset_pos: str = "bottom"  # top | bottom | center | custom
    region_x: float = 0.0
    region_y: float = 0.86
    region_w: float = 1.0
    region_h: float = 0.11
    gap_px: float = 120.0
    pause_ms: int = 0
    loops: int = 0  # 0 = vô hạn
    pause_at_center: bool = False
    mask_clip: bool = True
    bar_enabled: bool = True
    bar_color: str = "#161124"
    bar_opacity: float = 0.85
    bar_title: str = "TIN NÓNG"
    bar_title_bg: str = "#dc2626"


@dataclass
class KaraokeSpec:
    enabled: bool = False
    active_color: str = "#fde047"
    inactive_color: str = "#ffffff"
    highlight_scale: float = 1.12
    word_timestamps: list[list[Any]] = field(default_factory=list)  # [[start_ms, end_ms, word], ...]
    bilingual_enabled: bool = False
    secondary_text: str = ""
    secondary_font: str = "Arial"
    secondary_color: str = "#cbd5e1"


@dataclass
class TextLayer:
    layer_id: str = field(default_factory=lambda: f"txt_{uuid.uuid4().hex[:8]}")
    name: str = "Văn bản mới"
    text: str = "Nhập văn bản tiếng Việt..."
    start_ms: int = 0
    end_ms: int = 10_000
    track_id: str = "T1"
    locked: bool = False
    visible: bool = True
    group_id: str = ""
    z_index: int = 0

    # Font & định dạng
    font_family: str = "Be Vietnam Pro"
    font_size: float = 56.0  # Quy chiếu theo khung 1080p (1..1000)
    font_weight: int = 700
    bold: bool = True
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False
    align_h: str = "center"  # left | center | right | justify
    align_v: str = "middle"  # top | middle | bottom
    letter_spacing: float = 0.0
    line_height: float = 1.2
    word_spacing: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation: float = 0.0
    skew_x: float = 0.0
    skew_y: float = 0.0
    flip_h: bool = False
    flip_v: bool = False
    opacity: float = 100.0  # 0..100%

    # Tọa độ chuẩn hóa (0..1) để không lệch khi đổi độ phân giải 720p/1080p/2K/4K
    pos_x: float = 0.5
    pos_y: float = 0.80
    box_w: float = 0.82
    box_h: float = 0.22
    anchor_x: float = 0.5
    anchor_y: float = 0.5
    lock_ratio: bool = True
    auto_wrap: bool = True
    auto_fit: bool = False

    # Màu sắc
    color_mode: str = "solid"  # solid | linear | radial | animated | rainbow
    color1: str = "#ffffff"
    color2: str = "#f43f5e"
    color3: str = "#8b5cf6"
    gradient_angle: float = 90.0

    # Viền, Bóng, Nền, Hiệu ứng nghệ thuật
    strokes: list[StrokeSpec] = field(default_factory=lambda: [StrokeSpec(enabled=True, color="#000000", width=4.0)])
    shadow: ShadowSpec = field(default_factory=ShadowSpec)
    background: BackgroundSpec = field(default_factory=BackgroundSpec)
    art_effect: str = "none"
    # none | 3d_extrude | gold | silver | chrome | neon | led | fire | ice
    # | light_sweep | reflection | glitch | rgb_split | retro | comic | liquid
    # | outline_only | arc | circle | wave | perspective
    effect_intensity: float = 1.0
    texture_image_path: str = ""

    # Chuyển động IN + LOOP + OUT
    anim_in: AnimationSpec = field(default_factory=lambda: AnimationSpec(name="none", duration_ms=450))
    anim_loop: AnimationSpec = field(default_factory=lambda: AnimationSpec(name="none", duration_ms=1200))
    anim_out: AnimationSpec = field(default_factory=lambda: AnimationSpec(name="none", duration_ms=450))

    # Chữ chạy & Karaoke / Review phim
    marquee: MarqueeSpec = field(default_factory=MarqueeSpec)
    karaoke: KaraokeSpec = field(default_factory=KaraokeSpec)

    # Keyframes: {"pos_x": [...], "pos_y": [...], "scale": [...], "rotation": [...], "opacity": [...], ...}
    keyframes: dict[str, list[TextKeyframe]] = field(default_factory=dict)

    def clone(self, new_name: str | None = None) -> TextLayer:
        dup = copy.deepcopy(self)
        dup.layer_id = f"txt_{uuid.uuid4().hex[:8]}"
        dup.name = new_name or f"{self.name} (bản sao)"
        return dup

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextLayer:
        d = dict(data)
        d["strokes"] = [StrokeSpec(**s) if isinstance(s, dict) else s for s in d.get("strokes", [])]
        if isinstance(d.get("shadow"), dict):
            d["shadow"] = ShadowSpec(**d["shadow"])
        if isinstance(d.get("background"), dict):
            d["background"] = BackgroundSpec(**d["background"])
        for ak in ("anim_in", "anim_loop", "anim_out"):
            if isinstance(d.get(ak), dict):
                ad = dict(d[ak])
                if isinstance(ad.get("bezier"), list):
                    ad["bezier"] = tuple(ad["bezier"])
                d[ak] = AnimationSpec(**ad)
        if isinstance(d.get("marquee"), dict):
            d["marquee"] = MarqueeSpec(**d["marquee"])
        if isinstance(d.get("karaoke"), dict):
            d["karaoke"] = KaraokeSpec(**d["karaoke"])
        raw_kf = d.get("keyframes") or {}
        parsed_kf: dict[str, list[TextKeyframe]] = {}
        for prop, items in raw_kf.items():
            parsed_kf[prop] = [
                TextKeyframe(
                    time_ms=int(k["time_ms"]),
                    value=float(k["value"]),
                    easing=str(k.get("easing", "ease_in_out")),
                    bezier=tuple(k.get("bezier", (0.42, 0.0, 0.58, 1.0))),
                )
                if isinstance(k, dict)
                else k
                for k in items
            ]
        d["keyframes"] = parsed_kf
        # Lọc các khóa hợp lệ để tương thích ngược
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in d.items() if k in valid_fields}
        return cls(**filtered)
