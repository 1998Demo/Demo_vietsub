from __future__ import annotations

import copy
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

HSL_BANDS: list[tuple[str, str, float]] = [
    # (key, label_vi, center_hue_deg)
    ("red", "Đỏ", 0.0),
    ("orange", "Cam", 28.0),
    ("yellow", "Vàng", 58.0),
    ("green", "Xanh lá", 120.0),
    ("cyan", "Xanh ngọc", 180.0),
    ("blue", "Xanh dương", 225.0),
    ("purple", "Tím", 275.0),
    ("pink", "Hồng", 325.0),
]

BLEND_MODES: list[tuple[str, str]] = [
    ("normal", "Normal (Bình thường)"),
    ("multiply", "Multiply (Nhân tối)"),
    ("screen", "Screen (Sáng lọc)"),
    ("overlay", "Overlay (Phủ tương phản)"),
    ("soft_light", "Soft Light (Ánh sáng dịu)"),
    ("hard_light", "Hard Light (Ánh sáng mạnh)"),
    ("darken", "Darken (Giữ tối)"),
    ("lighten", "Lighten (Giữ sáng)"),
    ("difference", "Difference (Hiệu sai)"),
]

MOTION_FX_CATALOG: list[tuple[str, str, str]] = [
    # (id, group_vi, label_vi)
    # A. Ánh sáng
    ("glow", "Ánh sáng", "Glow (Phát sáng)"),
    ("bloom", "Ánh sáng", "Bloom (Loang sáng)"),
    ("lens_flare", "Ánh sáng", "Lens Flare (Lóa ống kính)"),
    ("light_leak", "Ánh sáng", "Light Leak (Rò ánh sáng)"),
    ("flash", "Ánh sáng", "Flash (Chớp sáng)"),
    ("neon", "Ánh sáng", "Neon (Ánh sáng Neon)"),
    ("soft_focus", "Ánh sáng", "Soft Focus (Lấy nét mềm)"),
    ("bokeh", "Ánh sáng", "Bokeh (Hiệu ứng Bokeh)"),
    # B. Bóp méo
    ("glitch", "Bóp méo", "Glitch (Nhiễu sóng)"),
    ("rgb_split", "Bóp méo", "RGB Split (Tách kênh RGB)"),
    ("chromatic", "Bóp méo", "Chromatic Aberration (Quang sai)"),
    ("wave", "Bóp méo", "Wave (Sóng uốn)"),
    ("ripple", "Bóp méo", "Ripple (Gợn nước)"),
    ("fisheye", "Bóp méo", "Fisheye (Mắt cá)"),
    ("mirror", "Bóp méo", "Mirror (Gương đối xứng)"),
    ("vhs", "Bóp méo", "VHS Distortion (Băng VHS)"),
    # C. Làm mờ
    ("fx_gaussian", "Làm mờ", "Gaussian Blur"),
    ("motion_blur", "Làm mờ", "Motion Blur (Mờ chuyển động)"),
    ("radial_blur", "Làm mờ", "Radial Blur (Mờ tỏa tròn)"),
    ("zoom_blur", "Làm mờ", "Zoom Blur (Mờ thu phóng)"),
    ("dir_blur", "Làm mờ", "Directional Blur (Mờ theo hướng)"),
    ("bg_blur", "Làm mờ", "Background Blur (Mờ hậu cảnh)"),
    ("tilt_shift", "Làm mờ", "Tilt Shift (Thu nhỏ mô hình)"),
    # D. Điện ảnh
    ("film_grain", "Điện ảnh", "Film Grain (Hạt phim)"),
    ("film_dust", "Điện ảnh", "Film Dust (Bụi phim cổ)"),
    ("film_scratches", "Điện ảnh", "Film Scratches (Vết xước phim)"),
    ("flicker", "Điện ảnh", "Flicker (Nhấp nháy đèn chiếu)"),
    ("old_film", "Điện ảnh", "Old Film (Phim cũ)"),
    ("cinematic_bars", "Điện ảnh", "Cinematic Bars (Viền đen 2.35:1)"),
    ("camera_shake", "Điện ảnh", "Camera Shake (Rung máy)"),
    ("handheld", "Điện ảnh", "Handheld Camera (Cầm tay)"),
    ("slow_zoom", "Điện ảnh", "Slow Zoom (Thu phóng chậm)"),
    ("dolly_zoom", "Điện ảnh", "Dolly Zoom (Mô phỏng Vertigo)"),
    # E. Thời tiết
    ("rain", "Thời tiết", "Mưa rơi"),
    ("snow", "Thời tiết", "Tuyết rơi"),
    ("fog", "Thời tiết", "Sương mù"),
    ("smoke", "Thời tiết", "Khói nhẹ"),
    ("sunbeams", "Thời tiết", "Tia sáng xuyên"),
    ("dust_motes", "Thời tiết", "Bụi bay lơ lửng"),
    ("falling_leaves", "Thời tiết", "Lá rơi mùa thu"),
    ("sparkles", "Thời tiết", "Hạt sáng lấp lánh"),
]

CURVE_PRESETS: dict[str, list[list[float]]] = {
    "Mặc định": [[0.0, 0.0], [1.0, 1.0]],
    "S-Curve": [[0.0, 0.0], [0.25, 0.18], [0.5, 0.5], [0.75, 0.82], [1.0, 1.0]],
    "Soft Contrast": [[0.0, 0.03], [0.25, 0.22], [0.75, 0.78], [1.0, 0.97]],
    "Film Fade": [[0.0, 0.09], [0.25, 0.27], [0.75, 0.76], [1.0, 0.94]],
    "Deep Black": [[0.0, 0.0], [0.18, 0.06], [0.5, 0.48], [1.0, 1.0]],
    "Bright Shadows": [[0.0, 0.04], [0.28, 0.38], [0.7, 0.76], [1.0, 1.0]],
    "Matte Film": [[0.0, 0.12], [0.3, 0.32], [0.75, 0.74], [1.0, 0.90]],
}


@dataclass
class BasicAdjustments:
    enabled: bool = True
    brightness: float = 0.0  # -100..100
    contrast: float = 0.0  # -100..100
    exposure: float = 0.0  # -5.0..+5.0 EV
    saturation: float = 0.0  # -100..100
    vibrance: float = 0.0  # -100..100
    temperature: float = 0.0  # -100..100
    tint: float = 0.0  # -100..100
    highlights: float = 0.0  # -100..100
    shadows: float = 0.0  # -100..100
    whites: float = 0.0  # -100..100
    blacks: float = 0.0  # -100..100
    gamma: float = 1.0  # 0.1..3.0
    clarity: float = 0.0  # -100..100
    sharpen: float = 0.0  # 0..100
    dehaze: float = 0.0  # 0..100
    fade: float = 0.0  # 0..100
    vignette: float = 0.0  # 0..100 (hoặc -100..100 tương thích ngược)
    grain: float = 0.0  # 0..100
    softness: float = 0.0  # 0..100 (Làm mềm)
    denoise: float = 0.0  # 0..100

    def is_neutral(self) -> bool:
        return (
            abs(self.brightness) < 0.01 and abs(self.contrast) < 0.01 and abs(self.exposure) < 0.01
            and abs(self.saturation) < 0.01 and abs(self.vibrance) < 0.01 and abs(self.temperature) < 0.01
            and abs(self.tint) < 0.01 and abs(self.highlights) < 0.01 and abs(self.shadows) < 0.01
            and abs(self.whites) < 0.01 and abs(self.blacks) < 0.01 and abs(self.gamma - 1.0) < 0.01
            and abs(self.clarity) < 0.01 and self.sharpen < 0.01 and self.dehaze < 0.01
            and self.fade < 0.01 and abs(self.vignette) < 0.01 and self.grain < 0.01
            and self.softness < 0.01 and self.denoise < 0.01
        )


@dataclass
class HSLBand:
    hue: float = 0.0  # -180..180
    saturation: float = 0.0  # -100..100
    luminance: float = 0.0  # -100..100
    range_deg: float = 30.0  # 5..90
    feather: float = 15.0  # 0..45


@dataclass
class HSLAdjustments:
    enabled: bool = True
    bands: dict[str, HSLBand] = field(default_factory=lambda: {k: HSLBand() for k, _, _ in HSL_BANDS})
    protect_skin: bool = True
    isolate_band: str = ""  # "" = tắt, hoặc key của 1 nhóm màu (giữ màu đó, còn lại B&W)

    def is_neutral(self) -> bool:
        if self.isolate_band:
            return False
        return all(abs(b.hue) < 0.1 and abs(b.saturation) < 0.1 and abs(b.luminance) < 0.1 for b in self.bands.values())


@dataclass
class ColorCurves:
    enabled: bool = True
    rgb: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
    r: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
    g: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
    b: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
    luma: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])

    def is_neutral(self) -> bool:
        default = [[0.0, 0.0], [1.0, 1.0]]
        return self.rgb == default and self.r == default and self.g == default and self.b == default and self.luma == default


@dataclass
class WheelSpec:
    r: float = 0.0  # -1..1
    g: float = 0.0  # -1..1
    b: float = 0.0  # -1..1
    luma: float = 0.0  # -1..1

    def is_neutral(self) -> bool:
        return abs(self.r) < 0.005 and abs(self.g) < 0.005 and abs(self.b) < 0.005 and abs(self.luma) < 0.005


@dataclass
class ColorWheels:
    enabled: bool = True
    lift: WheelSpec = field(default_factory=WheelSpec)
    gamma: WheelSpec = field(default_factory=WheelSpec)
    gain: WheelSpec = field(default_factory=WheelSpec)
    offset: WheelSpec = field(default_factory=WheelSpec)

    def is_neutral(self) -> bool:
        return self.lift.is_neutral() and self.gamma.is_neutral() and self.gain.is_neutral() and self.offset.is_neutral()


@dataclass
class LUTConfig:
    enabled: bool = False
    lut_path: str = ""
    lut_name: str = ""
    intensity: float = 100.0  # 0..100%


@dataclass
class BeautyConfig:
    enabled: bool = False
    smooth: float = 35.0
    brighten: float = 15.0
    even_tone: float = 20.0
    blemish: float = 20.0
    dark_circles: float = 15.0
    eye_bright: float = 15.0
    teeth_white: float = 10.0
    lip_tint: float = 10.0
    face_detail: float = 20.0
    de_shine: float = 15.0
    preserve_texture: float = 65.0


@dataclass
class MotionFXItem:
    fx_uid: str = field(default_factory=lambda: f"fx_{uuid.uuid4().hex[:8]}")
    effect_id: str = "glow"
    name: str = "Glow (Phát sáng)"
    enabled: bool = True
    intensity: float = 50.0  # 0..100
    speed: float = 1.0  # 0.1..5.0
    direction: float = 0.0  # 0..360 deg
    size: float = 50.0  # 1..100
    opacity: float = 100.0  # 0..100
    color: str = "#ff1744"
    start_ms: int = 0
    end_ms: int = 600_000
    fade_in_ms: int = 250
    fade_out_ms: int = 250
    loops: int = 0
    seed: int = 42
    blend_mode: str = "normal"


@dataclass
class FilterMaskConfig:
    enabled: bool = False
    shape: str = "rect"  # rect | circle | ellipse | polygon | gradient | freehand
    x: float = 0.20
    y: float = 0.15
    w: float = 0.60
    h: float = 0.70
    invert: bool = False
    feather: float = 20.0  # 0..100px


@dataclass
class AIEnhanceConfig:
    enabled: bool = False
    auto_color: bool = False
    auto_exposure: bool = False
    auto_wb: bool = False
    ai_denoise: float = 0.0
    ai_deblur: float = 0.0
    ai_sharpen: float = 0.0
    face_restore: float = 0.0
    super_res: bool = False
    low_light: float = 0.0
    bg_blur: float = 0.0
    frame_interp: bool = False
    hardware: str = "auto"  # auto | cpu | cuda | directml
    quality: str = "balanced"  # fast | balanced | high


@dataclass
class ColorKeyframe:
    time_ms: int
    value: float
    easing: str = "ease_in_out"


@dataclass
class ColorGradeStack:
    """Cấu hình toàn diện cho Bộ lọc & Chỉnh màu chuyên nghiệp (có schema_version tương thích ngược)."""

    schema_version: int = 1
    enabled: bool = True
    preset_id: str = ""
    preset_name: str = ""
    preset_intensity: float = 100.0  # 0..100% (0% = ảnh gốc)
    basic: BasicAdjustments = field(default_factory=BasicAdjustments)
    hsl: HSLAdjustments = field(default_factory=HSLAdjustments)
    curves: ColorCurves = field(default_factory=ColorCurves)
    wheels: ColorWheels = field(default_factory=ColorWheels)
    lut: LUTConfig = field(default_factory=LUTConfig)
    beauty: BeautyConfig = field(default_factory=BeautyConfig)
    effects: list[MotionFXItem] = field(default_factory=list)
    mask: FilterMaskConfig = field(default_factory=FilterMaskConfig)
    ai_enhance: AIEnhanceConfig = field(default_factory=AIEnhanceConfig)
    keyframes: dict[str, list[ColorKeyframe]] = field(default_factory=dict)
    proxy_res: str = "720p"  # 360p | 540p | 720p | 1080p
    before_after_mode: str = "off"  # off | hold | split_h | split_v | side_by_side
    split_pos: float = 0.5

    def clone(self) -> ColorGradeStack:
        return copy.deepcopy(self)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def has_any_active_change(self) -> bool:
        if not self.enabled:
            return False
        if self.preset_id and self.preset_intensity > 0.1:
            return True
        if self.basic.enabled and not self.basic.is_neutral():
            return True
        if self.hsl.enabled and not self.hsl.is_neutral():
            return True
        if self.curves.enabled and not self.curves.is_neutral():
            return True
        if self.wheels.enabled and not self.wheels.is_neutral():
            return True
        if self.lut.enabled and self.lut.lut_path and self.lut.intensity > 0.1:
            return True
        if self.beauty.enabled:
            return True
        if any(fx.enabled for fx in self.effects):
            return True
        if self.ai_enhance.enabled:
            return True
        return bool(self.keyframes)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ColorGradeStack:
        if not data:
            return cls()
        d = dict(data)
        if isinstance(d.get("basic"), dict):
            d["basic"] = BasicAdjustments(**{k: v for k, v in d["basic"].items() if k in BasicAdjustments.__dataclass_fields__})
        if isinstance(d.get("hsl"), dict):
            hd = dict(d["hsl"])
            raw_b = hd.get("bands") or {}
            hd["bands"] = {k: (HSLBand(**v) if isinstance(v, dict) else v) for k, v in raw_b.items()}
            for k, _, _ in HSL_BANDS:
                hd["bands"].setdefault(k, HSLBand())
            d["hsl"] = HSLAdjustments(**{k: v for k, v in hd.items() if k in HSLAdjustments.__dataclass_fields__})
        if isinstance(d.get("curves"), dict):
            d["curves"] = ColorCurves(**{k: v for k, v in d["curves"].items() if k in ColorCurves.__dataclass_fields__})
        if isinstance(d.get("wheels"), dict):
            wd = dict(d["wheels"])
            for wk in ("lift", "gamma", "gain", "offset"):
                if isinstance(wd.get(wk), dict):
                    wd[wk] = WheelSpec(**wd[wk])
            d["wheels"] = ColorWheels(**{k: v for k, v in wd.items() if k in ColorWheels.__dataclass_fields__})
        if isinstance(d.get("lut"), dict):
            d["lut"] = LUTConfig(**{k: v for k, v in d["lut"].items() if k in LUTConfig.__dataclass_fields__})
        if isinstance(d.get("beauty"), dict):
            d["beauty"] = BeautyConfig(**{k: v for k, v in d["beauty"].items() if k in BeautyConfig.__dataclass_fields__})
        d["effects"] = [
            MotionFXItem(**{k: v for k, v in item.items() if k in MotionFXItem.__dataclass_fields__})
            if isinstance(item, dict)
            else item
            for item in (d.get("effects") or [])
        ]
        if isinstance(d.get("mask"), dict):
            d["mask"] = FilterMaskConfig(**{k: v for k, v in d["mask"].items() if k in FilterMaskConfig.__dataclass_fields__})
        if isinstance(d.get("ai_enhance"), dict):
            d["ai_enhance"] = AIEnhanceConfig(**{k: v for k, v in d["ai_enhance"].items() if k in AIEnhanceConfig.__dataclass_fields__})
        raw_kf = d.get("keyframes") or {}
        d["keyframes"] = {
            prop: [ColorKeyframe(int(k["time_ms"]), float(k["value"]), str(k.get("easing", "ease_in_out"))) if isinstance(k, dict) else k for k in items]
            for prop, items in raw_kf.items()
        }
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in valid})
