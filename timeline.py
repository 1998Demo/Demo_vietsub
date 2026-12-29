"""Professional Timeline layout, track heights, and true RGBA transparent PNG-style waveform renderer."""
from collections import OrderedDict
import math
from studio_core import TRACKS

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:
    Image = None
    ImageDraw = None
    ImageTk = None

# Physical track heights in centimeters (§07: S1/S2/C1 = 1.0cm, V1 = 3.0cm, A1 = 1.5cm -> 7.5cm total)
TRACK_HEIGHT_CM = {
    'S1': 1.0,
    'S2': 1.0,
    'C1': 1.0,
    'V1': 3.0,
    'A1': 1.5,
    'A2': 1.5,
    'A3': 1.5,
    'A4': 1.5,
    'A5': 1.5,
    'T1': 1.0,
    'V2': 1.0,
    'F1': 1.0,
}

# Standard Track Accent Colors (§02)
TRACK_ACCENTS = {
    'S1': '#AD83FF',
    'S2': '#39D9C4',
    'C1': '#F1AC45',
    'V1': '#409BFF',
    'A1': '#50E3A4',
    'A2': '#53B7EF',
    'A3': '#E683C0',
    'A4': '#F59E0B',
    'A5': '#38BDF8',
    'T1': '#FFB45A',
    'V2': '#66C9FA',
    'F1': '#C084FC',
}

TRACK_FILLS = {
    'S1': '#2D2246',
    'S2': '#153A36',
    'C1': '#3A2B14',
    'V1': '#182534',
    'A1': '#12362B',
    'A2': '#142C3D',
    'A3': '#361E31',
    'A4': '#3B2A14',
    'A5': '#132F42',
    'T1': '#3A2B18',
}


def cm_track_heights(px_per_cm=96.0 / 2.54):
    """Convert physical cm track heights using real system DPI (96 DPI -> S1/S2/C1=38, V1=113, A1=57)."""
    ppc = max(20.0, float(px_per_cm or (96.0 / 2.54)))
    return {k: max(16, int(round(cm * ppc))) for k, cm in TRACK_HEIGHT_CM.items()}


# Compact Professional default track heights (px)
DEFAULT_TRACK_HEIGHTS = {
    'V1': 36,
    'S1': 22,
    'S2': 22,
    'T1': 22,
    'A1': 22,
    'A2': 22,
    'A3': 22,
    'A4': 22,
    'A5': 22,
    'V2': 22,
    'C1': 20,
    'F1': 20,
}
TIMELINE_HEIGHT_MODES = {
    'Siêu gọn': {'S1': 16, 'S2': 16, 'T1': 16, 'V1': 24, 'A1': 16, 'A2': 16, 'A3': 16, 'A4': 16, 'A5': 16, 'V2': 16, 'C1': 16, 'F1': 16},
    'Thu gọn':  {'S1': 22, 'S2': 22, 'T1': 22, 'V1': 36, 'A1': 22, 'A2': 22, 'A3': 22, 'A4': 22, 'A5': 22, 'V2': 22, 'C1': 20, 'F1': 20},
    'Chuẩn cm': cm_track_heights(96.0 / 2.54),
    'Chi tiết': {'S1': 38, 'S2': 38, 'T1': 38, 'V1': 113, 'A1': 57, 'A2': 57, 'A3': 57, 'A4': 57, 'A5': 57, 'V2': 38, 'C1': 38, 'F1': 38},
}
V1_HEIGHT_PRESETS = {
    'Compact': 36,
    'Standard': 64,
    'Expanded': 110,
}
COLLAPSED_HEIGHT = 18
TRACK_HEIGHT_BOUNDS = {
    'V1': (20, 180),
    'default': (14, 96),
}


def scale_track_heights(pct):
    """Map height slider 0..100 -> smooth heights between Siêu gọn (0), Thu gọn (35), Chi tiết (100)."""
    p = max(0.0, min(100.0, float(pct)))
    if p <= 35.0:
        t = p / 35.0
        a, b = TIMELINE_HEIGHT_MODES['Siêu gọn'], TIMELINE_HEIGHT_MODES['Thu gọn']
    else:
        t = (p - 35.0) / 65.0
        a, b = TIMELINE_HEIGHT_MODES['Thu gọn'], TIMELINE_HEIGHT_MODES['Chi tiết']
    return {k: int(round(a[k] + (b[k] - a[k]) * t)) for k in a}


def truncate_clip_text(text, avail_px, char_px=6.4):
    """Fit subtitle text cleanly inside a clip width with '…' ellipsis, never overflowing."""
    s = ' '.join(str(text or '').replace('\r', ' ').replace('\n', ' ').split())
    if not s or avail_px < 12:
        return ''
    max_ch = max(1, int(avail_px / max(4.5, char_px)))
    if len(s) <= max_ch:
        return s
    if max_ch <= 2:
        return s[:1] + '…'
    return s[:max_ch - 1].rstrip() + '…'

WAVE_POS_MODES = ('bottom', 'center', 'top', 'custom')
WAVE_POS_LABELS = {
    'bottom': 'Sát đáy',
    'center': 'Chính giữa',
    'top': 'Sát phía trên',
    'custom': 'Tùy chỉnh',
}
WAVE_COLOR_PRESETS = (
    ('Tự động (Theme)', ''),
    ('Xanh lá', '#a9b665'),
    ('Xanh Cyan', '#00E5FF'),
    ('Vàng kim', '#F5C451'),
    ('Cam san hô', '#FF7B54'),
    ('Trắng sáng', '#F0F4F8'),
)

_WAVE_CACHE = OrderedDict()
_WAVE_CACHE_MAX = 96


def clear_waveform_cache():
    """Release cached PIL/PhotoImage waveforms cleanly on workspace reset or shutdown."""
    _WAVE_CACHE.clear()


def vol_to_db(vol):
    """Convert percentage volume (0..200) to dB float (-inf..+6.02)."""
    v = max(0.0, float(vol))
    if v <= 0.01:
        return float('-inf')
    return 20.0 * math.log10(v / 100.0)


def vol_to_db_label(vol, muted=False):
    """Return human-readable Vietnamese volume + dB tooltip string."""
    v = max(0, min(200, int(round(vol))))
    if muted or v == 0:
        return f'Âm lượng: 0% / -∞ dB' + (' (Tắt tiếng)' if muted else '')
    db = vol_to_db(v)
    sign = '+' if db > 0.05 else ''
    return f'Âm lượng: {v}% / {sign}{db:.1f} dB'


def calc_wave_rect(clip_top, clip_bottom, height_pct=0.28, pos_mode='bottom', pos_y=1.0):
    """Compute (wy0, wy1) for the embedded waveform strictly clamped inside [clip_top+2, clip_bottom-3].
    height_pct in [0.10, 1.00]; pos_mode in ('bottom', 'center', 'top', 'custom'); pos_y in [0.0, 1.0]."""
    top_lim = float(clip_top) + 2.0
    bot_lim = float(clip_bottom) - 3.0
    avail = max(8.0, bot_lim - top_lim)
    pct = max(0.10, min(1.00, float(height_pct)))
    wh = max(8.0, min(avail, avail * pct))
    slack = max(0.0, avail - wh)

    mode = (pos_mode or 'bottom').lower()
    if mode == 'top':
        wy0 = top_lim
    elif mode == 'center':
        wy0 = top_lim + slack * 0.5
    elif mode == 'custom':
        frac = max(0.0, min(1.0, float(pos_y)))
        wy0 = top_lim + slack * frac
    else:  # 'bottom'
        wy0 = bot_lim - wh

    wy0 = max(top_lim, min(bot_lim - wh, wy0))
    wy1 = wy0 + wh
    return wy0, wy1


def gain_line_y(wy0, wy1, vol=100):
    """Map volume [0..200%] -> Y pixel inside [wy0+1, wy1-1] (200% top, 100% middle, 0% bottom)."""
    frac = max(0.0, min(1.0, float(vol) / 200.0))
    span = max(2.0, (wy1 - wy0) - 2.0)
    return (wy1 - 1.0) - span * frac


def y_to_vol(y, wy0, wy1):
    """Inverse of gain_line_y: map cursor Y inside [wy0, wy1] -> integer volume [0..200%]."""
    span = max(2.0, (wy1 - wy0) - 2.0)
    frac = max(0.0, min(1.0, ((wy1 - 1.0) - float(y)) / span))
    return int(round(frac * 200.0))


def _hex_to_rgb(hx, fallback=(120, 210, 170)):
    s = (hx or '').strip().lstrip('#')
    if len(s) != 6:
        return fallback
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return fallback


def track_height(k, custom_heights=None, collapsed=False):
    if collapsed:
        return COLLAPSED_HEIGHT
    if custom_heights and k in custom_heights:
        lo, hi = TRACK_HEIGHT_BOUNDS.get(k, TRACK_HEIGHT_BOUNDS['default'])
        return max(lo, min(hi, int(custom_heights[k])))
    return DEFAULT_TRACK_HEIGHTS.get(k, 34)


def layout(m, compact=True, selected=None):
    """Dynamic Auto-Appearing Tracks (§08):
    - On newly imported video (only V1 clips): shows ONLY ['V1'] (no empty S1/S2/C1/A1 rows!).
    - S1, S2, C1, A1, A3, A4, A5, T1, etc. appear automatically as soon as they contain real clips
      and hide automatically when emptied (A4 auto_stem stays collapsed unless unmuted or in Custom mode)."""
    clips = m.get('clips', [])
    used = {c['k'] for c in clips}
    mx = m.get('audio_mixer') or {}
    if 'A4' in used and selected != 'A4':
        a4_only_auto = all(bool(c.get('auto_stem')) for c in clips if c.get('k') == 'A4')
        voc_active = (not mx.get('vocals_mute', True) and int(mx.get('vocals', 0)) > 0) or mx.get('mode') == 'custom'
        if a4_only_auto and not voc_active:
            used.discard('A4')
    order = ('T1', 'S1', 'S2', 'C1', 'F1', 'V2', 'V1', 'A1', 'A3', 'A2', 'A4', 'A5')
    if not used:
        return ['V1']
    lanes = [k for k in order if k in used or k == 'V1']
    if selected and selected in order and selected not in lanes and any(c['k'] == selected for c in clips):
        lanes.append(selected)
    return lanes


def render_transparent_waveform(values, px_w, px_h, x_offset_px, factor,
                                offset_ms=0, speed=1.0, color='#a9b665',
                                opacity=0.62, muted=False, vol=100, draw_gain_line=False):
    """Render real audio peaks onto a 100% transparent RGBA image (alpha=0 outside wave).
    Returns (PIL.ImageTk.PhotoImage, PIL.Image) so thumbnails underneath stay crystal clear."""
    if not values or px_w < 4 or px_h < 6 or Image is None or ImageTk is None:
        return None, None

    pw = max(4, min(4096, int(px_w)))
    ph = max(6, min(240, int(px_h)))
    op = max(0.0, min(1.0, float(opacity)))
    if op <= 0.01:
        return None, None

    key = (
        id(values), len(values), pw, ph, int(x_offset_px),
        round(factor, 4), int(offset_ms), round(float(speed), 2),
        color, round(op, 2), bool(muted), int(vol), bool(draw_gain_line),
    )
    hit = _WAVE_CACHE.get(key)
    if hit is not None:
        _WAVE_CACHE.move_to_end(key)
        return hit

    img = Image.new('RGBA', (pw, ph), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, 'RGBA')

    rgb = (148, 152, 162) if muted else _hex_to_rgb(color)
    alpha = int(255 * (op * 0.55 if muted else op))
    bar_col = (rgb[0], rgb[1], rgb[2], max(20, min(255, alpha)))
    tip_col = (min(255, rgb[0] + 35), min(255, rgb[1] + 35), min(255, rgb[2] + 35), min(255, alpha + 35))

    vol_scale = max(0.0, min(1.6, float(vol) / 100.0)) if not muted else 0.35
    step_px = 2
    n_vals = len(values)
    win = max(1, int(0.8 / max(1e-5, factor)))

    for lx in range(0, pw, step_px):
        i = int((offset_ms + (x_offset_px + lx) / max(1e-5, factor) * speed) * 0.4)
        if i < 0 or i >= n_vals:
            continue
        seg = values[i:min(n_vals, i + win)]
        v = max(seg) if seg else 0
        norm = min(1.0, ((v / 58.0) ** 0.68) * vol_scale)
        bar_h = max(1, int(round((ph - 2) * norm)))
        y0 = ph - bar_h
        draw.rectangle([lx, y0, min(pw - 1, lx + 1), ph - 1], fill=bar_col)
        if bar_h >= 4:
            draw.point((lx, y0), fill=tip_col)

    if draw_gain_line:
        gy = max(1, min(ph - 2, int(round(ph * (1.0 - min(1.0, vol / 200.0))))))
        gain_col = (rgb[0], rgb[1], rgb[2], min(220, int(alpha * 0.85)))
        draw.line([(0, gy), (pw - 1, gy)], fill=gain_col, width=1)

    photo = ImageTk.PhotoImage(img)
    _WAVE_CACHE[key] = (photo, img)
    if len(_WAVE_CACHE) > _WAVE_CACHE_MAX:
        _WAVE_CACHE.popitem(last=False)
    return photo, img


def wave(t, values, a, b, y, h, factor, offset=0, speed=1, color='#b1f4ce',
         opacity=0.62, muted=False, vol=100, vis_x0=None, vis_x1=None, refs=None,
         draw_gain_line=False):
    """Draw waveform clipped to visible viewport using true transparent RGBA overlay."""
    if not values:
        return
    sx = int(max(a + 1, vis_x0 if vis_x0 is not None else a + 1))
    ex = int(min(b - 1, vis_x1 if vis_x1 is not None else b - 1))
    pw = ex - sx
    if pw < 4:
        return

    if Image is not None and ImageTk is not None:
        ph = max(8, int(round(h * 2)))
        photo, _img = render_transparent_waveform(
            values, pw, ph, sx - a, factor,
            offset_ms=offset, speed=speed, color=color,
            opacity=opacity, muted=muted, vol=vol, draw_gain_line=draw_gain_line,
        )
        if photo is not None:
            if refs is not None:
                refs.append(photo)
            t.create_image(sx, int(round(y - ph / 2)), anchor='nw', image=photo)
            return

    col = '#888888' if muted else color
    for x in range(sx, ex, 2):
        i = int((offset + (x - a) / factor * speed) * 0.4)
        if i >= len(values):
            break
        v = max(values[i:i + max(1, int(0.8 / factor))] or [0])
        peak = min(h, max(0.5, h * (v / 58) ** 0.68))
        t.create_line(x, y - peak, x, y + peak, fill=col, width=1.6)


def chip(t, a, b, y, h, color, edge):
    u = y + 3
    v = y + h - 3
    t.create_rectangle(a, u, b, v, fill=color, outline=edge, width=1)


# ══════════════════════════════════════════════════════════════════════════════
# FIXED TIMELINE 5 HOURS – INDEPENDENT HORIZONTAL ZOOM & VIRTUAL VIEWPORT (§01–§12)
# ══════════════════════════════════════════════════════════════════════════════
TIMELINE_DURATION_MS = 18_000_000          # 5 hours = 300 min = 18,000 s = 18,000,000 ms
ZOOM_ANCHOR = 'VIEWPORT_LEFT'              # Strictly lock left edge on Zoom In/Out
AUTO_SCROLL_ON_ZOOM = False
AUTO_CENTER_PLAYHEAD_ON_ZOOM = False
RESET_VERTICAL_SCROLL_ON_ZOOM = False
RESIZE_TIMELINE_ON_ZOOM = False
RESIZE_PREVIEW_ON_ZOOM = False
MAX_ZOOM_FACTOR = 256.0                    # 25,600%

RULER_STEPS_MS = (
    33, 100, 250, 500, 1000, 2000, 5000, 10000, 15000, 30000,
    60000, 120000, 300000, 600000, 900000, 1800000, 3600000,
)


class TimelineViewportController:
    """Independent Virtual Viewport + Horizontal Zoom + Horizontal Scroll state (§01–§07).

    Invariants:
      - `timeline_duration_ms = max(TIMELINE_DURATION_MS, project_duration_ms)`
      - NEVER mutates `project_duration_ms` or `export_duration_ms`.
      - Zoom In/Out NEVER changes `viewport_start_ms`, `thumb_position_ratio`, or vertical scroll.
      - Single shared coordinate mapping `ms_to_x` / `x_to_ms` across draw, hit-test, drag, seek, snap.
    """

    def __init__(self, header_width: float = 120.0, pad_right: float = 10.0):
        self.header_width = float(header_width)
        self.pad_right = float(pad_right)
        self.viewport_width = 800.0
        self.project_duration_ms = 60_000.0
        self.timeline_duration_ms = float(TIMELINE_DURATION_MS)
        self.viewport_start_ms = 0.0
        self.zoom_factor = 1.0
        self._zooming_guard_until = 0.0

    @property
    def available_width(self) -> float:
        return max(120.0, float(self.viewport_width) - self.header_width - self.pad_right)

    @property
    def base_pixels_per_ms(self) -> float:
        return self.available_width / max(float(self.project_duration_ms), 1.0)

    @property
    def min_zoom_factor(self) -> float:
        """Dynamic minimum zoom so the entire 5-hour (or longer) timeline fits cleanly in viewport."""
        return max(1e-5, min(0.25, float(self.project_duration_ms) / max(float(self.timeline_duration_ms), 1.0)))

    @property
    def pixels_per_ms(self) -> float:
        return max(1e-9, self.base_pixels_per_ms * self.zoom_factor)

    @property
    def visible_duration_ms(self) -> float:
        return self.available_width / self.pixels_per_ms

    @property
    def viewport_end_ms(self) -> float:
        return self.viewport_start_ms + self.visible_duration_ms

    def set_viewport_width(self, width_px: float):
        self.viewport_width = max(200.0, float(width_px or 200.0))

    def set_project_duration(self, proj_dur_ms: float):
        dur = max(1000.0, float(proj_dur_ms or 60_000.0))
        self.project_duration_ms = dur
        self.timeline_duration_ms = max(float(TIMELINE_DURATION_MS), dur)
        # Keep zoom within valid dynamic bounds without moving viewport_start_ms
        self.zoom_factor = max(self.min_zoom_factor, min(MAX_ZOOM_FACTOR, self.zoom_factor))

    def ms_to_x(self, t_ms: float) -> float:
        return self.header_width + (float(t_ms) - self.viewport_start_ms) * self.pixels_per_ms

    def x_to_ms(self, x_px: float) -> float:
        return self.viewport_start_ms + (float(x_px) - self.header_width) / self.pixels_per_ms

    # ── HORIZONTAL ZOOM CONTROLLER (STRICTLY LOCKS viewport_start_ms!) ────────
    def set_zoom(self, new_zoom: float):
        """Change horizontal zoom ONLY. Strictly preserves `viewport_start_ms` (§03)."""
        import time as _t
        lo = self.min_zoom_factor
        self.zoom_factor = max(lo, min(MAX_ZOOM_FACTOR, float(new_zoom)))
        self._zooming_guard_until = _t.monotonic() + 0.6
        return self.zoom_factor

    def zoom_by(self, multiplier: float):
        return self.set_zoom(self.zoom_factor * float(multiplier))

    def set_zoom_slider_frac(self, frac_0_100: float):
        """Logarithmic slider 0..100 mapping min_zoom_factor (5h) -> 256.0 (25,600%)."""
        f = max(0.0, min(1.0, float(frac_0_100) / 100.0))
        lo = self.min_zoom_factor
        return self.set_zoom(lo * ((MAX_ZOOM_FACTOR / lo) ** f))

    def get_zoom_slider_frac(self) -> float:
        lo = self.min_zoom_factor
        if self.zoom_factor <= lo:
            return 0.0
        return max(0.0, min(100.0, 100.0 * math.log(self.zoom_factor / lo) / math.log(MAX_ZOOM_FACTOR / lo)))

    def is_zoom_guard_active(self) -> bool:
        import time as _t
        return _t.monotonic() < self._zooming_guard_until

    # ── EXPLICIT NAVIGATION / SCROLL CONTROLLER (§06, §07, §10) ──────────────
    def fit_video(self):
        """Vừa khung: show full actual video (100%), start at 00:00:00."""
        self.zoom_factor = 1.0
        self.viewport_start_ms = 0.0

    def fit_5_hours(self):
        """5 giờ: show full 00:00:00 -> 05:00:00 (or full project if > 5h)."""
        self.zoom_factor = self.min_zoom_factor
        self.viewport_start_ms = 0.0

    def scroll_to_ms(self, start_ms: float):
        """Explicitly set viewport_start_ms within [0, timeline_duration_ms]."""
        self.viewport_start_ms = max(0.0, min(self.timeline_duration_ms, float(start_ms)))
        return self.viewport_start_ms

    def scroll_by_pixels(self, dx_px: float):
        return self.scroll_to_ms(self.viewport_start_ms + float(dx_px) / self.pixels_per_ms)

    def scroll_to_ratio(self, ratio: float):
        r = max(0.0, min(1.0, float(ratio)))
        return self.scroll_to_ms(r * self.timeline_duration_ms)

    def thumb_ratio(self) -> float:
        """Scroll thumb position strictly mapped to `viewport_start_ms / timeline_duration_ms` (§06)."""
        return max(0.0, min(1.0, self.viewport_start_ms / max(1.0, self.timeline_duration_ms)))

    def jump_to_playhead(self, playhead_ms: float):
        """Explicit 'Đến đầu phát' action: center viewport on Playhead."""
        target = max(0.0, float(playhead_ms) - self.visible_duration_ms * 0.35)
        return self.scroll_to_ms(target)

    # ── SMART ADAPTIVE RULER (§09) ───────────────────────────────────────────
    def ruler_step_ms(self, fps: float = 30.0) -> int:
        ppm = self.pixels_per_ms
        frame_ms = max(16, int(round(1000.0 / max(10.0, float(fps or 30.0)))))
        candidates = (frame_ms, frame_ms * 5, frame_ms * 10) + RULER_STEPS_MS
        for step in sorted(set(candidates)):
            if step * ppm >= 74.0:
                return int(step)
        return 3_600_000

    @staticmethod
    def format_ruler_tc(ms: float, step_ms: int, fps: float = 30.0) -> str:
        t = max(0, int(round(ms)))
        s, rem = divmod(t, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        if step_ms < 1000:
            return f'{h:02d}:{m:02d}:{s:02d}.{rem:03d}'
        return f'{h:02d}:{m:02d}:{s:02d}'


try:
    import tkinter as _tk
except Exception:
    _tk = None

if _tk is not None:
    class TimelineScrollBar(_tk.Canvas):
        """Independent 8px Rounded Horizontal Timeline Scrollbar (§06).
        - Fixed thumb size (min 36px, default 44px) — NEVER shrinks or moves on Zoom In/Out!
        - Position = `viewport_start_ms / timeline_duration_ms`.
        - ThemeManager-synced Graphite Mint colors (#171C22 / #4D5865 / #687789 / #50E3BE)."""

        THUMB_W = 44
        BAR_H = 8

        def __init__(self, parent, tm, on_scroll_ratio):
            self.tm = tm
            self.on_scroll_ratio = on_scroll_ratio
            self._ratio = 0.0
            self._hover = False
            self._dragging = False
            self._drag_off = 0.0
            bg = tm.colors.get('timeline_bg', '#171C22')
            super().__init__(parent, height=self.BAR_H + 4, bg=bg, bd=0, highlightthickness=0, cursor='hand2')
            tm.register(self, bg='timeline_bg')
            self.bind('<Configure>', lambda _e: self.redraw())
            self.bind('<Enter>', lambda _e: self._set_hover(True))
            self.bind('<Leave>', lambda _e: self._set_hover(False))
            self.bind('<Button-1>', self._on_down)
            self.bind('<B1-Motion>', self._on_drag)
            self.bind('<ButtonRelease-1>', self._on_up)

        def set_ratio(self, ratio: float):
            r = max(0.0, min(1.0, float(ratio)))
            if abs(r - self._ratio) > 1e-6:
                self._ratio = r
                self.redraw()

        def _set_hover(self, v: bool):
            self._hover = v
            self.redraw()

        def _track_span(self):
            w = max(80, self.winfo_width())
            tw = max(36, min(self.THUMB_W, w // 4))
            return w, tw, max(1.0, float(w - tw - 4))

        def _on_down(self, ev):
            w, tw, span = self._track_span()
            tx = 2.0 + self._ratio * span
            if tx <= ev.x <= tx + tw:
                self._dragging = True
                self._drag_off = ev.x - tx
            else:
                self._dragging = True
                self._drag_off = tw * 0.5
                self._apply_x(ev.x - self._drag_off)
            self.redraw()

        def _on_drag(self, ev):
            if not self._dragging:
                return
            self._apply_x(ev.x - self._drag_off)

        def _on_up(self, _ev):
            self._dragging = False
            self.redraw()

        def _apply_x(self, x_left: float):
            _w, _tw, span = self._track_span()
            r = max(0.0, min(1.0, (float(x_left) - 2.0) / span))
            self._ratio = r
            self.redraw()
            if self.on_scroll_ratio:
                self.on_scroll_ratio(r)

        def redraw(self):
            if not self.winfo_exists():
                return
            c = self.tm.colors
            trough = '#171C22' if self.tm.name == 'Graphite Mint' else c.get('timeline_bg', '#171C22')
            if self._dragging:
                thumb_col = c.get('accent', '#50E3BE')
            elif self._hover:
                thumb_col = '#687789'
            else:
                thumb_col = '#4D5865'
            self.configure(bg=trough)
            self.delete('all')
            w, tw, span = self._track_span()
            tx0 = 2.0 + self._ratio * span
            tx1 = tx0 + tw
            y0, y1 = 2, self.BAR_H + 2
            r = (y1 - y0) / 2.0
            # Rounded pill thumb
            self.create_oval(tx0, y0, tx0 + 2 * r, y1, fill=thumb_col, outline='')
            self.create_oval(tx1 - 2 * r, y0, tx1, y1, fill=thumb_col, outline='')
            self.create_rectangle(tx0 + r, y0, tx1 - r, y1, fill=thumb_col, outline='')
