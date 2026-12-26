"""Professional Timeline layout, track heights, and true RGBA transparent PNG-style waveform renderer."""
from collections import OrderedDict
from studio_core import TRACKS

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:
    Image = None
    ImageDraw = None
    ImageTk = None

# Professional default track heights (px)
DEFAULT_TRACK_HEIGHTS = {
    'V1': 108,
    'S1': 34,
    'S2': 34,
    'T1': 34,
    'A1': 44,
    'A2': 44,
    'A3': 44,
    'V2': 34,
    'C1': 32,
    'F1': 32,
}
COLLAPSED_HEIGHT = 26
TRACK_HEIGHT_BOUNDS = {
    'V1': (48, 240),
    'default': (24, 120),
}

_WAVE_CACHE = OrderedDict()
_WAVE_CACHE_MAX = 64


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
    used = {c['k'] for c in m['clips']}
    if not compact:
        return [k for k in TRACKS if k in used or k in ('S1', 'S2', 'V1', 'A1', 'A2')]
    text = 'S2' if 'S2' in used or 'S1' not in used else 'S1'
    audio = next((k for k in ('A1', 'A2', 'A3') if k in used), 'A1')
    if selected in ('T1', 'S1', 'S2'):
        text = selected
    if selected in ('A1', 'A2', 'A3'):
        audio = selected
    return [text, 'V1', audio]


def render_transparent_waveform(values, px_w, px_h, x_offset_px, factor,
                                offset_ms=0, speed=1.0, color='#a9b665',
                                opacity=0.62, muted=False, vol=100):
    """Render real audio peaks onto a 100% transparent RGBA image (alpha=0 outside wave).
    Returns (PIL.ImageTk.PhotoImage, PIL.Image) so thumbnails underneath stay crystal clear."""
    if not values or px_w < 4 or px_h < 6 or Image is None or ImageTk is None:
        return None, None

    pw = max(4, min(4096, int(px_w)))
    ph = max(6, min(200, int(px_h)))
    op = max(0.0, min(1.0, float(opacity)))
    if op <= 0.01:
        return None, None

    key = (
        id(values), len(values), pw, ph, int(x_offset_px),
        round(factor, 4), int(offset_ms), round(float(speed), 2),
        color, round(op, 2), bool(muted), int(vol),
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

    # Subtle volume gain line across waveform
    gain_y = max(1, min(ph - 2, int(round(ph * (1.0 - min(1.0, vol / 200.0))))))
    gain_col = (rgb[0], rgb[1], rgb[2], min(220, int(alpha * 0.85)))
    draw.line([(0, gain_y), (pw - 1, gain_y)], fill=gain_col, width=1)

    photo = ImageTk.PhotoImage(img)
    _WAVE_CACHE[key] = (photo, img)
    if len(_WAVE_CACHE) > _WAVE_CACHE_MAX:
        _WAVE_CACHE.popitem(last=False)
    return photo, img


def wave(t, values, a, b, y, h, factor, offset=0, speed=1, color='#b1f4ce',
         opacity=0.62, muted=False, vol=100, vis_x0=None, vis_x1=None, refs=None):
    """Draw waveform clipped to visible viewport using true transparent RGBA overlay."""
    if not values:
        return
    sx = int(max(a + 1, vis_x0 if vis_x0 is not None else a + 1))
    ex = int(min(b - 1, vis_x1 if vis_x1 is not None else b - 1))
    pw = ex - sx
    if pw < 4:
        return

    # Use Pillow RGBA transparent overlay when available
    if Image is not None and ImageTk is not None:
        ph = max(8, int(h * 2))
        photo, _img = render_transparent_waveform(
            values, pw, ph, sx - a, factor,
            offset_ms=offset, speed=speed, color=color,
            opacity=opacity, muted=muted, vol=vol,
        )
        if photo is not None:
            if refs is not None:
                refs.append(photo)
            t.create_image(sx, int(y - ph / 2), anchor='nw', image=photo)
            return

    # Fallback vector lines (no opaque background box)
    col = '#888888' if muted else color
    for x in range(sx, ex, 2):
        i = int((offset + (x - a) / factor * speed) * 0.4)
        if i >= len(values):
            break
        v = max(values[i:i + max(1, int(0.8 / factor))] or [0])
        peak = min(h, max(0.5, h * (v / 58) ** 0.68))
        t.create_line(x, y - peak, x, y + peak, fill=col, width=1.6)


def chip(t, a, b, y, h, color, edge):
    r = min(4, (b - a) / 2)
    u = y + 4
    v = y + h - 4
    t.create_polygon(
        a + r, u, b - r, u, b, u, b, u + r, b, v - r, b, v, b - r, v,
        a + r, v, a, v, a, v - r, a, u + r, a, u,
        fill=color, outline=edge, smooth=True, splinesteps=5,
    )
