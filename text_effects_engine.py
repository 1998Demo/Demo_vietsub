"""TunVN • Professional Text Effects Engine (40 Real Effects, 8 Presets, Keyframes & 1:1 Thumbnails).
Shared by Preview Renderer (subtitle_renderer.py), Effects Panel (subtitle_style_panel.py) & Export (lettering.py)."""
from collections import OrderedDict
import json
import math
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

import font_manager as FM

USER_PRESETS_PATH = Path.home() / '.dm_editor' / 'text_presets.json'

# =============================================================================
# 01. EASING & KEYFRAME INTERPOLATION ENGINE (§11, §15)
# =============================================================================
EASINGS = ('Linear', 'Ease In', 'Ease Out', 'Ease In Out', 'Cubic Bezier', 'Elastic', 'Bounce')


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else (hi if v > hi else v)


def ease_value(t, kind='Ease Out'):
    t = clamp(float(t), 0.0, 1.0)
    if kind == 'Linear':
        return t
    if kind == 'Ease In':
        return t * t * t
    if kind == 'Ease Out':
        u = 1.0 - t
        return 1.0 - u * u * u
    if kind == 'Ease In Out':
        return 4.0 * t * t * t if t < 0.5 else 1.0 - pow(-2.0 * t + 2.0, 3) / 2.0
    if kind == 'Cubic Bezier':
        # Smooth film cubic-bezier(0.22, 1.0, 0.36, 1.0)
        return 1.0 - pow(1.0 - t, 4)
    if kind == 'Elastic':
        if t <= 0.0 or t >= 1.0:
            return t
        c4 = (2.0 * math.pi) / 3.0
        return pow(2.0, -10.0 * t) * math.sin((t * 10.0 - 0.75) * c4) + 1.0
    if kind == 'Bounce':
        n1, d1 = 7.5625, 2.75
        if t < 1.0 / d1:
            return n1 * t * t
        if t < 2.0 / d1:
            t -= 1.5 / d1
            return n1 * t * t + 0.75
        if t < 2.5 / d1:
            t -= 2.25 / d1
            return n1 * t * t + 0.9375
        t -= 2.625 / d1
        return n1 * t * t + 0.984375
    return t


def eval_keyframes(keyframes, local_ms, default_val):
    """Evaluate a list of keyframes [{'t': ms, 'v': val, 'ease': 'Ease Out'}, ...] at local_ms."""
    if not keyframes or not isinstance(keyframes, list):
        return default_val
    kfs = sorted(keyframes, key=lambda k: float(k.get('t', 0)))
    t = float(local_ms)
    if t <= float(kfs[0].get('t', 0)):
        return kfs[0].get('v', default_val)
    if t >= float(kfs[-1].get('t', 0)):
        return kfs[-1].get('v', default_val)
    for i in range(len(kfs) - 1):
        t0, t1 = float(kfs[i].get('t', 0)), float(kfs[i + 1].get('t', 0))
        if t0 <= t <= t1:
            span = max(1e-6, t1 - t0)
            p = ease_value((t - t0) / span, kfs[i + 1].get('ease', 'Ease Out'))
            v0, v1 = kfs[i].get('v', default_val), kfs[i + 1].get('v', default_val)
            try:
                return float(v0) + (float(v1) - float(v0)) * p
            except Exception:
                return v1 if p >= 0.5 else v0
    return default_val


# =============================================================================
# 02. 40 REAL TEXT EFFECTS CATALOG (12 Xuất hiện + 18 Nhấn chữ + 10 Biến mất)
# =============================================================================
# Each effect defines: id, name, group, params (only relevant sliders shown in UI!)
EFFECT_CATALOG = [
    # --- A. XUẤT HIỆN (12) ---
    {'id': 'fade_in', 'name': 'Mờ dần (Fade In)', 'short': 'Fade In', 'group': 'Xuất hiện', 'params': ('fx_dur', 'fx_delay', 'fx_intensity')},
    {'id': 'pop_up', 'name': 'Bật nổi (Pop Up)', 'short': 'Pop Up', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_speed', 'fx_dur')},
    {'id': 'zoom_in', 'name': 'Phóng lớn (Zoom In)', 'short': 'Zoom In', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_dur', 'fx_delay')},
    {'id': 'slide_up', 'name': 'Trượt lên (Slide Up)', 'short': 'Trượt lên', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_dur', 'fx_delay')},
    {'id': 'slide_down', 'name': 'Trượt xuống (Slide Down)', 'short': 'Trượt xuống', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_dur', 'fx_delay')},
    {'id': 'slide_left', 'name': 'Trượt trái (Slide Left)', 'short': 'Trượt trái', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_dur', 'fx_delay')},
    {'id': 'slide_right', 'name': 'Trượt phải (Slide Right)', 'short': 'Trượt phải', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_dur', 'fx_delay')},
    {'id': 'bounce_in', 'name': 'Nảy nhẹ (Bounce In)', 'short': 'Bounce In', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_speed', 'fx_dur')},
    {'id': 'typewriter', 'name': 'Gõ chữ (Typewriter)', 'short': 'Typewriter', 'group': 'Xuất hiện', 'params': ('fx_speed', 'fx_dur', 'fx_delay')},
    {'id': 'reveal', 'name': 'Mở dần (Reveal)', 'short': 'Reveal', 'group': 'Xuất hiện', 'params': ('fx_dur', 'fx_delay', 'fx_angle')},
    {'id': 'blur_in', 'name': 'Từ mờ rõ (Blur In)', 'short': 'Blur In', 'group': 'Xuất hiện', 'params': ('fx_blur', 'fx_dur', 'fx_delay')},
    {'id': 'spring', 'name': 'Đàn hồi (Spring)', 'short': 'Spring', 'group': 'Xuất hiện', 'params': ('fx_intensity', 'fx_speed', 'fx_dur')},

    # --- B. NHẤN CHỮ (18) ---
    {'id': 'none', 'name': 'Nguyên bản', 'short': 'Nguyên bản', 'group': 'Nhấn chữ', 'params': ()},
    {'id': 'gold_pop', 'name': 'Nổi bật vàng đen', 'short': 'Nổi bật', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_depth')},
    {'id': 'neon_glow', 'name': 'Ánh sáng Neon', 'short': 'Ánh sáng', 'group': 'Nhấn chữ', 'params': ('fx_glow', 'fx_intensity')},
    {'id': 'karaoke', 'name': 'Karaoke Highlight', 'short': 'Karaoke', 'group': 'Nhấn chữ', 'params': ('fx_speed', 'fx_intensity')},
    {'id': 'double_stroke', 'name': 'Viền đôi', 'short': 'Viền đôi', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_depth')},
    {'id': 'gradient_flow', 'name': 'Gradient chuyển sắc', 'short': 'Chuyển sắc', 'group': 'Nhấn chữ', 'params': ('fx_angle', 'fx_intensity')},
    {'id': 'text_3d', 'name': 'Chữ 3D', 'short': 'Chữ 3D', 'group': 'Nhấn chữ', 'params': ('fx_depth', 'fx_angle')},
    {'id': 'deep_shadow', 'name': 'Chữ nổi bóng sâu', 'short': 'Bóng sâu', 'group': 'Nhấn chữ', 'params': ('fx_depth', 'fx_blur')},
    {'id': 'soft_glow', 'name': 'Chữ phát sáng', 'short': 'Phát sáng', 'group': 'Nhấn chữ', 'params': ('fx_glow', 'fx_intensity')},
    {'id': 'cute_cartoon', 'name': 'Chữ hoạt hình Cute', 'short': 'Hoạt hình', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'gentle_shake', 'name': 'Chữ rung nhẹ', 'short': 'Rung nhẹ', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'heartbeat', 'name': 'Chữ nhịp tim', 'short': 'Nhịp tim', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'hop_bounce', 'name': 'Chữ nhún nhảy', 'short': 'Nhún nhảy', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'wave_motion', 'name': 'Chữ sóng', 'short': 'Chữ sóng', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'sparkle', 'name': 'Chữ lấp lánh', 'short': 'Lấp lánh', 'group': 'Nhấn chữ', 'params': ('fx_glow', 'fx_speed')},
    {'id': 'glitch_rgb', 'name': 'Chữ Glitch', 'short': 'Glitch', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'word_pop', 'name': 'Nhấn từng từ', 'short': 'Từng từ', 'group': 'Nhấn chữ', 'params': ('fx_intensity', 'fx_speed')},
    {'id': 'speech_color', 'name': 'Đổi màu theo lời thoại', 'short': 'Theo thoại', 'group': 'Nhấn chữ', 'params': ('fx_speed', 'fx_intensity')},

    # --- C. BIẾN MẤT (10) ---
    {'id': 'fade_out', 'name': 'Mờ dần (Fade Out)', 'short': 'Fade Out', 'group': 'Biến mất', 'params': ('fx_dur', 'fx_intensity')},
    {'id': 'zoom_out', 'name': 'Thu nhỏ (Zoom Out)', 'short': 'Zoom Out', 'group': 'Biến mất', 'params': ('fx_intensity', 'fx_dur')},
    {'id': 'pop_out', 'name': 'Thu bật (Pop Out)', 'short': 'Pop Out', 'group': 'Biến mất', 'params': ('fx_intensity', 'fx_dur')},
    {'id': 'slide_out', 'name': 'Trượt ra (Slide Out)', 'short': 'Slide Out', 'group': 'Biến mất', 'params': ('fx_intensity', 'fx_dur')},
    {'id': 'blur_out', 'name': 'Nhòe dần (Blur Out)', 'short': 'Blur Out', 'group': 'Biến mất', 'params': ('fx_blur', 'fx_dur')},
    {'id': 'dissolve', 'name': 'Tan biến (Dissolve)', 'short': 'Dissolve', 'group': 'Biến mất', 'params': ('fx_dur', 'fx_intensity')},
    {'id': 'shrink', 'name': 'Co nhỏ (Shrink)', 'short': 'Shrink', 'group': 'Biến mất', 'params': ('fx_intensity', 'fx_dur')},
    {'id': 'rotate_out', 'name': 'Xoay biến mất (Rotate Out)', 'short': 'Rotate Out', 'group': 'Biến mất', 'params': ('fx_angle', 'fx_dur')},
    {'id': 'bounce_out', 'name': 'Nảy ra (Bounce Out)', 'short': 'Bounce Out', 'group': 'Biến mất', 'params': ('fx_intensity', 'fx_dur')},
    {'id': 'wipe_out', 'name': 'Gạt xóa (Wipe Out)', 'short': 'Wipe Out', 'group': 'Biến mất', 'params': ('fx_dur', 'fx_angle')},
]

EFFECT_BY_ID = {e['id']: e for e in EFFECT_CATALOG}
EFFECT_BY_NAME = {e['name']: e for e in EFFECT_CATALOG}

# Legacy name aliases for backward compatibility with existing projects
LEGACY_EFFECT_MAP = {
    'Tĩnh': 'none', 'Mờ dần': 'fade_in', 'Phóng to': 'zoom_in', 'Pop In': 'pop_up',
    'Trượt lên': 'slide_up', 'Trượt xuống': 'slide_down', 'Trượt ngang': 'slide_left',
    'Bounce In': 'bounce_in', 'Typewriter': 'typewriter', 'Phát sáng': 'neon_glow',
    'Karaoke': 'karaoke', 'Highlight': 'word_pop', 'Pulse': 'heartbeat', 'Wave': 'wave_motion',
    'Shake': 'gentle_shake', 'Gradient': 'gradient_flow', 'Fade Out': 'fade_out',
    'Zoom Out': 'zoom_out', 'Slide Out': 'slide_out', 'Blur Out': 'blur_out',
}


def resolve_effect_id(val):
    if not val:
        return 'none'
    s = str(val).strip()
    if s in EFFECT_BY_ID:
        return s
    if s in EFFECT_BY_NAME:
        return EFFECT_BY_NAME[s]['id']
    if s in LEGACY_EFFECT_MAP:
        return LEGACY_EFFECT_MAP[s]
    low = s.lower()
    for e in EFFECT_CATALOG:
        if e['short'].lower() == low or e['name'].lower() == low:
            return e['id']
    return 'none'


# =============================================================================
# 03. PARAMETER SPECIFICATIONS FOR MOUSE-WHEEL SLIDERS (§06, §07)
# =============================================================================
PARAM_META = {
    'fx_intensity': {'label': 'Cường độ', 'min': 0, 'max': 100, 'step': 1, 'default': 65, 'fmt': '{:.0f}%'},
    'fx_speed': {'label': 'Tốc độ', 'min': 0.1, 'max': 5.0, 'step': 0.1, 'default': 1.0, 'fmt': '{:.1f}×'},
    'fx_dur': {'label': 'Thời lượng', 'min': 0.05, 'max': 5.0, 'step': 0.05, 'default': 0.40, 'fmt': '{:.2f}s'},
    'fx_delay': {'label': 'Độ trễ', 'min': 0.0, 'max': 3.0, 'step': 0.05, 'default': 0.0, 'fmt': '{:.2f}s'},
    'fx_angle': {'label': 'Góc chuyển', 'min': 0, 'max': 360, 'step': 1, 'default': 45, 'fmt': '{:.0f}°'},
    'fx_blur': {'label': 'Độ mờ', 'min': 0, 'max': 100, 'step': 1, 'default': 40, 'fmt': '{:.0f}%'},
    'fx_glow': {'label': 'Phát sáng', 'min': 0, 'max': 100, 'step': 1, 'default': 55, 'fmt': '{:.0f}%'},
    'fx_depth': {'label': 'Độ sâu', 'min': 0, 'max': 50, 'step': 1, 'default': 8, 'fmt': '{:.0f}px'},
}


# =============================================================================
# 04. 8 READY-TO-USE PROFESSIONAL STYLE PRESETS (§04)
# =============================================================================
STYLE_PRESETS = [
    {
        'id': 'review_phim', 'name': 'Review phim',
        'style': {
            'font': 'Be Vietnam Pro', 'weight': 'ExtraBold', 'bold': True,
            'color': '#FFFFFF', 'accent_color': '#FFD500', 'edge': '#000000',
            'outline': 5, 'outline_enabled': True, 'shadow_enabled': True, 'shadow_alpha': 55,
            'angle': -6, 'effect': 'gold_pop', 'fx_intensity': 70, 'fx_depth': 8,
        },
    },
    {
        'id': 'dien_anh', 'name': 'Điện ảnh',
        'style': {
            'font': 'Be Vietnam Pro', 'weight': 'Bold', 'bold': True,
            'color': '#FFFFFF', 'edge': '#101010', 'outline': 3, 'outline_enabled': True,
            'shadow_enabled': True, 'shadow_alpha': 35, 'angle': 0, 'effect': 'fade_in', 'fx_dur': 0.35,
        },
    },
    {
        'id': 'karaoke', 'name': 'Karaoke',
        'style': {
            'font': 'Montserrat', 'weight': 'ExtraBold', 'bold': True,
            'color': '#FFFFFF', 'accent_color': '#00E5CC', 'edge': '#000000',
            'outline': 4, 'outline_enabled': True, 'angle': 0, 'effect': 'karaoke', 'fx_intensity': 75,
        },
    },
    {
        'id': 'cute', 'name': 'Cute hoạt hình',
        'style': {
            'font': 'Nunito', 'weight': 'ExtraBold', 'bold': True,
            'color': '#FF708F', 'edge': '#491E38', 'outline': 5, 'outline_enabled': True,
            'angle': 0, 'effect': 'cute_cartoon', 'fx_intensity': 65,
        },
    },
    {
        'id': 'neon', 'name': 'Neon hiện đại',
        'style': {
            'font': 'Be Vietnam Pro', 'weight': 'Bold', 'bold': True, 'italic': True,
            'color': '#F2D6FF', 'edge': '#BD67FF', 'outline': 2, 'outline_enabled': True,
            'angle': 0, 'effect': 'neon_glow', 'fx_glow': 55, 'fx_intensity': 70,
        },
    },
    {
        'id': 'gradient', 'name': 'Gradient',
        'style': {
            'font': 'Be Vietnam Pro', 'weight': 'Black', 'bold': True,
            'color': '#00D9FF', 'accent_color': '#875BFF', 'edge': '#0A1020',
            'outline': 3, 'outline_enabled': True, 'shadow_enabled': True, 'shadow_alpha': 30,
            'angle': 0, 'effect': 'gradient_flow', 'fx_angle': 45, 'fx_intensity': 80,
        },
    },
    {
        'id': 'tiktok', 'name': 'TikTok Caption',
        'style': {
            'font': 'Be Vietnam Pro', 'weight': 'ExtraBold', 'bold': True,
            'color': '#FFFFFF', 'accent_color': '#FFE344', 'edge': '#000000',
            'outline': 5, 'outline_enabled': True, 'angle': 0, 'effect': 'word_pop', 'fx_intensity': 75,
        },
    },
    {
        'id': 'truyen_tranh', 'name': 'Truyện tranh',
        'style': {
            'font': 'TH Super Dessert', 'weight': 'Regular', 'bold': True,
            'color': '#FF4D4F', 'edge': '#111111', 'outline': 5, 'outline_enabled': True,
            'shadow_enabled': True, 'shadow_alpha': 85, 'angle': -4, 'effect': 'double_stroke', 'fx_intensity': 80,
        },
    },
]


# =============================================================================
# 05. REALTIME FRAME EVALUATOR (SHARED BY PREVIEW & EXPORT §15, §18)
# =============================================================================
def eval_effect_state(style, local_ms, clip_dur_ms):
    """Compute exact visual/transform state at timestamp local_ms inside clip of length clip_dur_ms.
    Deterministic & timestamp-driven (never frame-counter dependent!)."""
    eid = resolve_effect_id(style.get('effect', 'none'))
    intensity = clamp(float(style.get('fx_intensity', 65)) / 100.0, 0.0, 1.0)
    speed = max(0.1, min(5.0, float(style.get('fx_speed', 1.0))))
    dur_ms = max(50.0, min(float(clip_dur_ms or 2000) * 0.75, float(style.get('fx_dur', 0.40)) * 1000.0))
    delay_ms = max(0.0, float(style.get('fx_delay', 0.0)) * 1000.0)
    blur_amt = clamp(float(style.get('fx_blur', 40)) / 100.0, 0.0, 1.0)
    glow_amt = clamp(float(style.get('fx_glow', 55)) / 100.0, 0.0, 1.0)
    depth_px = max(0.0, float(style.get('fx_depth', 8)))
    fx_angle = float(style.get('fx_angle', 45))

    t_in = clamp((float(local_ms) - delay_ms) / max(1.0, dur_ms / speed), 0.0, 1.0)
    rem_ms = max(0.0, float(clip_dur_ms or 2000) - float(local_ms))
    t_out = clamp(1.0 - rem_ms / max(1.0, dur_ms / speed), 0.0, 1.0)
    sec = float(local_ms) / 1000.0 * speed
    clip_frac = clamp(float(local_ms) / max(1.0, float(clip_dur_ms or 2000)), 0.0, 1.0)

    out = {
        'id': eid,
        'alpha': 1.0,
        'scale_x': 1.0, 'scale_y': 1.0,
        'dx_pct': 0.0, 'dy_pct': 0.0,
        'rot_deg': 0.0,
        'blur_px': 0.0,
        'char_frac': 1.0,
        'reveal_frac': 1.0,
        'word_frac': -1.0,
        'visual_mode': 'normal',  # normal | gold_pop | neon | double_stroke | gradient | 3d | deep_shadow | cute | glitch | sparkle | karaoke | word_pop | speech_color
        'glow_px': 0.0,
        'depth_px': depth_px,
        'fx_angle': fx_angle,
        'intensity': intensity,
    }

    # --- A. XUẤT HIỆN (12 distinct algorithms) ---
    if eid == 'fade_in':
        out['alpha'] = ease_value(t_in, 'Ease Out')
    elif eid == 'pop_up':
        e = ease_value(t_in, 'Elastic')
        s = 0.35 + 0.65 * e
        out['scale_x'] = out['scale_y'] = max(0.1, s)
        out['alpha'] = clamp(t_in * 3.0)
    elif eid == 'zoom_in':
        e = ease_value(t_in, 'Ease Out')
        s = (1.0 - 0.55 * intensity) + (0.55 * intensity) * e
        out['scale_x'] = out['scale_y'] = max(0.1, s)
        out['alpha'] = ease_value(t_in, 'Ease Out')
    elif eid == 'slide_up':
        e = ease_value(t_in, 'Cubic Bezier')
        out['dy_pct'] = (1.0 - e) * (8.0 * max(0.3, intensity))
        out['alpha'] = clamp(t_in * 2.0)
    elif eid == 'slide_down':
        e = ease_value(t_in, 'Cubic Bezier')
        out['dy_pct'] = -(1.0 - e) * (8.0 * max(0.3, intensity))
        out['alpha'] = clamp(t_in * 2.0)
    elif eid == 'slide_left':
        e = ease_value(t_in, 'Cubic Bezier')
        out['dx_pct'] = (1.0 - e) * (14.0 * max(0.3, intensity))
        out['alpha'] = clamp(t_in * 2.0)
    elif eid == 'slide_right':
        e = ease_value(t_in, 'Cubic Bezier')
        out['dx_pct'] = -(1.0 - e) * (14.0 * max(0.3, intensity))
        out['alpha'] = clamp(t_in * 2.0)
    elif eid == 'bounce_in':
        e = ease_value(t_in, 'Bounce')
        out['dy_pct'] = -(1.0 - e) * (10.0 * max(0.3, intensity))
        out['scale_x'] = 0.85 + 0.15 * e
        out['scale_y'] = 0.85 + 0.15 * e
    elif eid == 'typewriter':
        out['char_frac'] = clamp(t_in, 0.05, 1.0)
    elif eid == 'reveal':
        out['reveal_frac'] = ease_value(t_in, 'Ease In Out')
    elif eid == 'blur_in':
        e = ease_value(t_in, 'Ease Out')
        out['blur_px'] = (1.0 - e) * (12.0 * max(0.25, blur_amt))
        out['alpha'] = e
    elif eid == 'spring':
        e = ease_value(t_in, 'Elastic')
        out['scale_x'] = max(0.2, 0.5 + 0.5 * e)
        out['scale_y'] = max(0.2, 1.3 - 0.3 * e)

    # --- B. NHẤN CHỮ (18 distinct algorithms) ---
    elif eid == 'gold_pop':
        out['visual_mode'] = 'gold_pop'
        out['depth_px'] = max(4.0, depth_px)
    elif eid == 'neon_glow':
        out['visual_mode'] = 'neon'
        out['glow_px'] = max(4.0, 14.0 * glow_amt)
    elif eid == 'karaoke':
        out['visual_mode'] = 'karaoke'
        out['word_frac'] = clip_frac
    elif eid == 'double_stroke':
        out['visual_mode'] = 'double_stroke'
    elif eid == 'gradient_flow':
        out['visual_mode'] = 'gradient'
    elif eid == 'text_3d':
        out['visual_mode'] = '3d'
        out['depth_px'] = max(4.0, depth_px)
    elif eid == 'deep_shadow':
        out['visual_mode'] = 'deep_shadow'
        out['depth_px'] = max(6.0, depth_px)
    elif eid == 'soft_glow':
        out['visual_mode'] = 'soft_glow'
        out['glow_px'] = max(3.0, 12.0 * glow_amt)
    elif eid == 'cute_cartoon':
        out['visual_mode'] = 'cute'
        out['scale_x'] = 1.0 + 0.03 * intensity * math.sin(sec * 6.0)
        out['scale_y'] = 1.0 - 0.03 * intensity * math.sin(sec * 6.0)
    elif eid == 'gentle_shake':
        out['dx_pct'] = math.sin(sec * 28.0) * 0.65 * intensity
        out['rot_deg'] = math.cos(sec * 22.0) * 2.2 * intensity
    elif eid == 'heartbeat':
        pulse = abs(math.sin(sec * 5.0)) ** 3
        s = 1.0 + 0.12 * intensity * pulse
        out['scale_x'] = out['scale_y'] = s
    elif eid == 'hop_bounce':
        hop = abs(math.sin(sec * 6.5))
        out['dy_pct'] = -hop * 2.6 * intensity
    elif eid == 'wave_motion':
        out['rot_deg'] = math.sin(sec * 4.5) * 4.0 * intensity
        out['dy_pct'] = math.cos(sec * 4.5) * 1.2 * intensity
    elif eid == 'sparkle':
        out['visual_mode'] = 'sparkle'
        out['glow_px'] = (4.0 + 8.0 * abs(math.sin(sec * 7.0))) * max(0.3, glow_amt)
    elif eid == 'glitch_rgb':
        out['visual_mode'] = 'glitch'
        out['dx_pct'] = (1.0 if math.sin(sec * 41.0) > 0.7 else 0.0) * 0.9 * intensity
    elif eid == 'word_pop':
        out['visual_mode'] = 'word_pop'
        out['word_frac'] = clip_frac
    elif eid == 'speech_color':
        out['visual_mode'] = 'speech_color'
        out['word_frac'] = clip_frac

    # --- C. BIẾN MẤT (10 distinct algorithms) ---
    elif eid == 'fade_out':
        out['alpha'] = 1.0 - ease_value(t_out, 'Ease In')
    elif eid == 'zoom_out':
        e = ease_value(t_out, 'Ease In')
        out['scale_x'] = out['scale_y'] = max(0.1, 1.0 - 0.55 * intensity * e)
        out['alpha'] = 1.0 - e
    elif eid == 'pop_out':
        e = ease_value(t_out, 'Ease In Out')
        s = 1.0 + 0.15 * math.sin(e * math.pi) - 0.85 * e
        out['scale_x'] = out['scale_y'] = max(0.1, s)
        out['alpha'] = 1.0 - e
    elif eid == 'slide_out':
        e = ease_value(t_out, 'Ease In')
        out['dy_pct'] = e * 9.0 * max(0.3, intensity)
        out['alpha'] = 1.0 - e
    elif eid == 'blur_out':
        e = ease_value(t_out, 'Ease In')
        out['blur_px'] = e * (14.0 * max(0.25, blur_amt))
        out['alpha'] = 1.0 - e
    elif eid == 'dissolve':
        e = ease_value(t_out, 'Ease In Out')
        out['alpha'] = max(0.0, 1.0 - e)
        out['blur_px'] = e * 4.0
    elif eid == 'shrink':
        e = ease_value(t_out, 'Ease In')
        out['scale_x'] = max(0.05, 1.0 - 0.9 * e)
        out['scale_y'] = max(0.05, 1.0 - 0.9 * e)
    elif eid == 'rotate_out':
        e = ease_value(t_out, 'Ease In')
        out['rot_deg'] = e * max(25.0, fx_angle * 0.5)
        out['alpha'] = 1.0 - e
    elif eid == 'bounce_out':
        e = ease_value(t_out, 'Bounce')
        out['dy_pct'] = e * 12.0 * max(0.3, intensity)
        out['alpha'] = 1.0 - e
    elif eid == 'wipe_out':
        out['reveal_frac'] = max(0.0, 1.0 - ease_value(t_out, 'Ease In Out'))

    # Apply optional user keyframes on top (§11)
    kfs = style.get('keyframes') or {}
    if isinstance(kfs, dict) and kfs:
        if 'alpha' in kfs:
            out['alpha'] *= clamp(float(eval_keyframes(kfs['alpha'], local_ms, 100.0)) / 100.0)
        if 'scale' in kfs:
            sc = max(0.1, float(eval_keyframes(kfs['scale'], local_ms, 100.0)) / 100.0)
            out['scale_x'] *= sc
            out['scale_y'] *= sc
        if 'angle' in kfs:
            out['rot_deg'] += float(eval_keyframes(kfs['angle'], local_ms, 0.0))
        if 'blur' in kfs:
            out['blur_px'] += max(0.0, float(eval_keyframes(kfs['blur'], local_ms, 0.0)))
    return out


# =============================================================================
# 06. REAL EFFECT THUMBNAIL RENDERER (1:1 WITH VIDEO OUTPUT, LRU CACHED §01, §05)
# =============================================================================
_THUMB_CACHE = OrderedDict()
_THUMB_MAX = 128


def _make_linear_gradient(w, h, col1, col2, angle_deg=45.0):
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    grad = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    px = grad.load()
    r1, g1, b1 = col1
    r2, g2, b2 = col2
    denom = max(1.0, abs(w * ca) + abs(h * sa))
    for y in range(h):
        for x in range(w):
            t = clamp(((x - w * 0.5) * ca + (y - h * 0.5) * sa) / denom + 0.5, 0.0, 1.0)
            px[x, y] = (int(r1 + (r2 - r1) * t), int(g1 + (g2 - g1) * t), int(b1 + (b2 - b1) * t), 255)
    return grad


def render_effect_thumbnail_pil(effect_id, w=146, h=86, bg_hex='#1C222A', text='Chào'):
    """Render a crisp 1:1 visual thumbnail for an effect card using real bundled TTF font."""
    key = (effect_id, w, h, bg_hex, text)
    hit = _THUMB_CACHE.get(key)
    if hit is not None:
        _THUMB_CACHE.move_to_end(key)
        return hit

    def _hex(hx, a=255):
        s = hx.lstrip('#')
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), a)

    img = Image.new('RGBA', (w, h), _hex(bg_hex, 255))
    fp = FM.find_font_file('Be Vietnam Pro', weight='Black', bold=True)
    try:
        font = ImageFont.truetype(str(fp), 30) if fp else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    eid = resolve_effect_id(effect_id)
    cx, cy = w // 2, h // 2 - 4
    dr = ImageDraw.Draw(img)
    bb = dr.textbbox((0, 0), text, font=font, stroke_width=3)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    tx, ty = cx - tw // 2 - bb[0], cy - th // 2 - bb[1]

    if eid == 'gold_pop':
        # 3D amber shadow + gold gradient + crisp black stroke
        for d in range(5, 0, -1):
            dr.text((tx, ty + d), text, font=font, fill=(120, 62, 0, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        mask = Image.new('L', (w, h), 0)
        ImageDraw.Draw(mask).text((tx, ty), text, font=font, fill=255)
        grad = _make_linear_gradient(w, h, (255, 240, 120), (255, 168, 0), 90)
        dr.text((tx, ty), text, font=font, fill=(0, 0, 0, 0), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        img.paste(grad, (0, 0), mask)
    elif eid in ('neon_glow', 'soft_glow', 'sparkle'):
        glow = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        g_col = (189, 103, 255, 230) if eid == 'neon_glow' else ((69, 230, 181, 220) if eid == 'soft_glow' else (255, 225, 100, 220))
        ImageDraw.Draw(glow).text((tx, ty), text, font=font, fill=g_col, stroke_width=3, stroke_fill=g_col)
        glow = glow.filter(ImageFilter.GaussianBlur(5))
        img = Image.alpha_composite(img, glow)
        ImageDraw.Draw(img).text((tx, ty), text, font=font, fill=(248, 238, 255, 255))
    elif eid in ('karaoke', 'word_pop', 'speech_color'):
        c_hi = (0, 229, 204, 255) if eid == 'karaoke' else ((255, 213, 0, 255) if eid == 'word_pop' else (255, 112, 143, 255))
        dr.text((tx, ty), text[:2], font=font, fill=c_hi, stroke_width=2, stroke_fill=(0, 0, 0, 255))
        bb1 = dr.textbbox((0, 0), text[:2], font=font)
        dr.text((tx + (bb1[2] - bb1[0]), ty), text[2:], font=font, fill=(244, 246, 248, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    elif eid in ('double_stroke', 'cute_cartoon'):
        main_c = (255, 92, 92, 255) if eid == 'double_stroke' else (255, 112, 143, 255)
        outer_c = (255, 255, 255, 255)
        dr.text((tx, ty), text, font=font, fill=outer_c, stroke_width=5, stroke_fill=outer_c)
        dr.text((tx, ty), text, font=font, fill=main_c, stroke_width=2, stroke_fill=(65, 24, 48, 255))
    elif eid == 'gradient_flow':
        mask = Image.new('L', (w, h), 0)
        ImageDraw.Draw(mask).text((tx, ty), text, font=font, fill=255)
        grad = _make_linear_gradient(w, h, (0, 217, 255), (135, 91, 255), 35)
        dr.text((tx, ty), text, font=font, fill=(0, 0, 0, 0), stroke_width=2, stroke_fill=(10, 14, 24, 255))
        img.paste(grad, (0, 0), mask)
    elif eid in ('text_3d', 'deep_shadow'):
        for d in range(6, 0, -1):
            sh = (30, 120, 160, 255) if eid == 'text_3d' else (0, 0, 0, 180)
            dr.text((tx + d, ty + d), text, font=font, fill=sh)
        dr.text((tx, ty), text, font=font, fill=(244, 246, 248, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    elif eid == 'glitch_rgb':
        dr.text((tx - 3, ty), text, font=font, fill=(0, 240, 255, 210))
        dr.text((tx + 3, ty), text, font=font, fill=(255, 40, 120, 210))
        dr.text((tx, ty), text, font=font, fill=(255, 255, 255, 255))
    elif eid in ('blur_in', 'blur_out'):
        tmp = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((tx, ty), text, font=font, fill=(244, 246, 248, 230))
        tmp = tmp.filter(ImageFilter.GaussianBlur(2.2))
        img = Image.alpha_composite(img, tmp)
    else:
        # Clean crisp typography with subtle directional cue for motion effects
        col = (244, 246, 248, 255)
        if eid in ('slide_up', 'slide_down', 'slide_left', 'slide_right', 'slide_out', 'hop_bounce', 'bounce_in', 'bounce_out'):
            dr.text((tx, ty + 3), text, font=font, fill=(69, 230, 181, 90))
        elif eid in ('fade_in', 'fade_out', 'dissolve'):
            col = (244, 246, 248, 185)
        dr.text((tx, ty), text, font=font, fill=col, stroke_width=2, stroke_fill=(0, 0, 0, 255))

    _THUMB_CACHE[key] = img
    if len(_THUMB_CACHE) > _THUMB_MAX:
        _THUMB_CACHE.popitem(last=False)
    return img


# =============================================================================
# 07. ASS EXPORT BRIDGE FOR ALL 40 EFFECTS (§18 — PREVIEW & EXPORT 1:1)
# =============================================================================
def build_ass_effect_tags(style, x, y, dur_ms):
    """Return (pos_and_fx_tags, word_body_transform_mode) for libass Export covering all 40 effects."""
    eid = resolve_effect_id(style.get('effect', 'none'))
    speed = max(0.1, min(5.0, float(style.get('fx_speed', 1.0))))
    t = max(60, min(int(dur_ms * 0.6), int(float(style.get('fx_dur', 0.40)) * 1000.0 / speed)))
    d = max(0, int(float(style.get('fx_delay', 0.0)) * 1000.0))
    pos = rf'\pos({x},{y})'
    word_mode = ''

    if eid == 'fade_in':
        pos += rf'\fad({t},0)'
    elif eid == 'pop_up':
        pos += rf'\fscx40\fscy40\t({d},{d + max(60, t // 2)},\fscx112\fscy112)\t({d + max(60, t // 2)},{d + t},\fscx100\fscy100)'
    elif eid == 'zoom_in':
        pos += rf'\fscx55\fscy55\t({d},{d + t},\fscx100\fscy100)'
    elif eid == 'slide_up':
        pos = rf'\move({x},{y + 80},{x},{y},{d},{d + t})\fad({min(180, t)},0)'
    elif eid == 'slide_down':
        pos = rf'\move({x},{y - 80},{x},{y},{d},{d + t})\fad({min(180, t)},0)'
    elif eid == 'slide_left':
        pos = rf'\move({x + 140},{y},{x},{y},{d},{d + t})\fad({min(180, t)},0)'
    elif eid == 'slide_right':
        pos = rf'\move({x - 140},{y},{x},{y},{d},{d + t})\fad({min(180, t)},0)'
    elif eid == 'bounce_in':
        pos += rf'\fscx60\fscy60\t({d},{d + t // 2},\fscx115\fscy92)\t({d + t // 2},{d + t},\fscx100\fscy100)'
    elif eid == 'typewriter':
        word_mode = 'typewriter'
    elif eid == 'reveal':
        pos += rf'\fad({t},0)'
    elif eid == 'blur_in':
        pos += rf'\blur12\t({d},{d + t},\blur0)\fad({t},0)'
    elif eid == 'spring':
        pos += rf'\fscx50\fscy130\t({d},{d + t},\fscx100\fscy100)'
    elif eid == 'gold_pop':
        pos += r'\1c&H00D5FF&\3c&H000000&\bord5\shad4'
    elif eid == 'neon_glow':
        pos += r'\blur6\bord4\3c&HFF67BD&'
    elif eid == 'soft_glow':
        pos += r'\blur5\bord4\3c&HB5E645&'
    elif eid == 'karaoke':
        word_mode = 'karaoke'
    elif eid == 'double_stroke':
        pos += r'\bord6\3c&HFFFFFF&\shad3'
    elif eid == 'gradient_flow':
        pos += r'\1c&HFFD900&\3c&H20100A&\bord4'
    elif eid == 'text_3d':
        pos += r'\shad6\4c&H00A0781E&'
    elif eid == 'deep_shadow':
        pos += r'\shad8\blur2'
    elif eid == 'cute_cartoon':
        pos += r'\1c&H8F70FF&\3c&H381E49&\bord5'
    elif eid == 'gentle_shake':
        pos += rf'\t(0,120,\frz2)\t(120,240,\frz-2)\t(240,360,\frz0)'
    elif eid == 'heartbeat':
        pos += rf'\t(0,{dur_ms // 2},\fscx108\fscy108)\t({dur_ms // 2},{dur_ms},\fscx100\fscy100)'
    elif eid == 'hop_bounce':
        pos = rf'\move({x},{y},{x},{y - 18},0,{dur_ms // 2})'
    elif eid == 'wave_motion':
        pos += rf'\t(0,{dur_ms // 2},\frz2)\t({dur_ms // 2},{dur_ms},\frz-2)'
    elif eid == 'sparkle':
        pos += r'\blur4\t(0,300,\blur8)\t(300,600,\blur3)'
    elif eid == 'glitch_rgb':
        pos += r'\3c&H7828FF&\bord3\t(0,80,\frz1)\t(80,160,\frz-1)\t(160,240,\frz0)'
    elif eid in ('word_pop', 'speech_color'):
        word_mode = 'highlight'
    elif eid == 'fade_out':
        pos += rf'\fad(0,{t})'
    elif eid == 'zoom_out':
        pos += rf'\t({max(0, dur_ms - t)},{dur_ms},\fscx55\fscy55\alpha&HFF&)'
    elif eid == 'pop_out':
        pos += rf'\t({max(0, dur_ms - t)},{dur_ms},\fscx115\fscy115\alpha&HFF&)'
    elif eid == 'slide_out':
        pos = rf'\move({x},{y},{x},{y + 80},{max(0, dur_ms - t)},{dur_ms})\fad(0,{t})'
    elif eid == 'blur_out':
        pos += rf'\t({max(0, dur_ms - t)},{dur_ms},\blur12\alpha&HFF&)'
    elif eid == 'dissolve':
        pos += rf'\fad(0,{t})\t({max(0, dur_ms - t)},{dur_ms},\blur4)'
    elif eid == 'shrink':
        pos += rf'\t({max(0, dur_ms - t)},{dur_ms},\fscx10\fscy10)'
    elif eid == 'rotate_out':
        pos += rf'\t({max(0, dur_ms - t)},{dur_ms},\frz30\alpha&HFF&)'
    elif eid == 'bounce_out':
        pos = rf'\move({x},{y},{x},{y + 100},{max(0, dur_ms - t)},{dur_ms})\fad(0,{t})'
    elif eid == 'wipe_out':
        pos += rf'\fad(0,{t})'
    return pos, word_mode
