"""Dynamic Theme Icon System for DM Tool Editor.
Flat Design + Circular Background + 45-degree Clipped Long Shadow + Adaptive 16-Theme Colors.
Supports 3 color modes (adaptive, accent, monochrome), 4 styles (long_shadow, flat_circular,
outline, monochrome), WCAG contrast verification, bounded LRU PhotoImage caching,
SVG/PNG backup generation, and PyInstaller-safe offline resource loading."""
from collections import OrderedDict
import colorsys
import hashlib
import math
import os
import sys
from pathlib import Path
import tkinter as tk
from PIL import Image, ImageChops, ImageDraw, ImageTk

import themes

ICON_STYLES = ('long_shadow', 'flat_circular', 'outline', 'monochrome')
ICON_STYLE_LABELS = {
    'long_shadow': 'Flat Long Shadow',
    'flat_circular': 'Flat Circular',
    'outline': 'Minimal Outline',
    'monochrome': 'Monochrome',
}

COLOR_MODES = ('adaptive', 'accent', 'monochrome')
COLOR_MODE_LABELS = {
    'adaptive': 'Màu thích ứng',
    'accent': 'Đồng bộ màu Theme',
    'monochrome': 'Đơn sắc chuyên nghiệp',
}

DEFAULT_ICON_CFG = {
    'style': 'long_shadow',
    'color_mode': 'adaptive',
    'sidebar_size': 32,
    'shadow_pct': 22,
    'saturation_pct': 100,
    'brightness_pct': 0,
    'show_labels': True,
    'hover_effect': True,
    'show_tooltips': True,
    'sync_theme': True,
}

# Gruvbox Material reference hues (H in 0..360, S in 0..1, L in 0..1) + exact Gruvbox hex
SIDEBAR_BASE_COLORS = {
    'media':      '#D79921',
    'sub':        '#458588',
    'subtitle':   '#458588',
    'text':       '#D65D0E',
    'lut':        '#B16286',
    'sticker':    '#D8A657',
    'blur':       '#689D6A',
    'queue':      '#C97943',
    'ocr':        '#5B9EAA',
    'remove_sub': '#CC5B49',
    'audio':      '#4E8EB5',
    'tools':      '#899D47',
    'batch':      '#8276A5',
    'upload':     '#609ABF',
    # Action / toolbar aliases
    'play':       '#E78A4E',
    'pause':      '#E78A4E',
    'export':     '#E78A4E',
    'bot':        '#B16286',
    'send':       '#458588',
    'cut':        '#4E8EB5',
    'copy':       '#5B9EAA',
    'trash':      '#CC5B49',
    'layers':     '#8276A5',
    'mute':       '#D65D0E',
    'snap':       '#CC5B49',
    'undo':       '#7C6F64',
    'redo':       '#7C6F64',
    'add':        '#689D6A',
    'minus':      '#5B9EAA',
    'grid':       '#7C6F64',
    'photo':      '#B16286',
    'full':       '#7C6F64',
    'start':      '#7C6F64',
    'end':        '#7C6F64',
    'prev':       '#7C6F64',
    'next':       '#7C6F64',
    'folder':     '#D79921',
    'save':       '#458588',
    'mic':        '#CC5B49',
    'reset':      '#7C6F64',
    'flip':       '#4E8EB5',
    'left':       '#458588',
    'center':     '#458588',
    'right':      '#458588',
}

# Theme-family color harmonization profiles: (saturation_mult, lightness_shift, tint_mix)
THEME_HARMONY = {
    'Gruvbox Material': (0.95,  0.00, 0.00),
    'Catppuccin':       (0.82,  0.14, 0.14),
    'Dracula':          (1.12,  0.08, 0.12),
    'Everforest':       (0.76,  0.02, 0.12),
    'Nord':             (0.62,  0.06, 0.24),
    'Monokai':          (1.15,  0.03, 0.06),
    'One Dark Pro':     (0.88,  0.04, 0.10),
    'Tokyo Night':      (0.95,  0.08, 0.16),
    'Solarized Dark':   (0.85, -0.02, 0.14),
    'Vesper':           (0.75,  0.02, 0.14),
    'NHQTools':         (1.08,  0.02, 0.08),
    'Default Dark':     (0.96,  0.02, 0.08),
    'Legacy Dark':      (1.02,  0.02, 0.08),
    'Default Light':    (0.92, -0.04, 0.05),
    'Catppuccin Latte': (0.86, -0.03, 0.10),
    'Solarized Light':  (0.82, -0.04, 0.12),
}


def resource_path(*parts):
    """Resolve asset paths safely for direct Python, Run.cmd, and PyInstaller onefile/onedir."""
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    return base.joinpath(*parts)


def _clamp01(v):
    return max(0.0, min(1.0, float(v)))


def _hex_to_hsl(h):
    r, g, b = [c / 255.0 for c in themes.rgb(h)]
    hue, lit, sat = colorsys.rgb_to_hls(r, g, b)
    return hue, sat, lit


def _hsl_to_hex(hue, sat, lit):
    r, g, b = colorsys.hls_to_rgb(hue % 1.0, _clamp01(lit), _clamp01(sat))
    return '#%02x%02x%02x' % (round(r * 255), round(g * 255), round(b * 255))


def _rel_luminance(h):
    def chan(c):
        x = c / 255.0
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    r, g, b = themes.rgb(h)
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast_ratio(c1, c2):
    l1, l2 = _rel_luminance(c1), _rel_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def ensure_symbol_contrast(bg_hex, preferred_fg='#FFF8EB', min_ratio=3.0):
    """Guarantee symbol achieves >= min_ratio contrast against circular background."""
    if contrast_ratio(bg_hex, preferred_fg) >= min_ratio:
        return preferred_fg
    white_c = contrast_ratio(bg_hex, '#FFFFFF')
    dark_c = contrast_ratio(bg_hex, '#1E1E1E')
    return '#FFFFFF' if white_c >= dark_c else '#1E1E1E'


def compute_icon_colors(icon_id, palette, theme_name, cfg, state='normal'):
    """Compute (bg_hex, fg_hex, detail_hex, shadow_hex) dynamically from Theme & Icon config."""
    base_id = icon_id.replace('rail_', '')
    mode = cfg.get('color_mode', 'adaptive')
    style = cfg.get('style', 'long_shadow')
    dark = palette.get('dark', True)
    sat_user = max(0.0, min(1.5, cfg.get('saturation_pct', 100) / 100.0))
    bri_user = max(-0.25, min(0.25, cfg.get('brightness_pct', 0) / 100.0))

    if style == 'monochrome' or mode == 'monochrome':
        bg = palette['accent'] if state == 'active' else palette['card_bg']
        fg = palette['active_button_text'] if state == 'active' else palette['text_secondary']
        detail = themes.mix(fg, bg, 0.35)
    elif mode == 'accent':
        # Derive deterministic tonal variants around current Theme Accent
        idx = list(SIDEBAR_BASE_COLORS.keys()).index(base_id) if base_id in SIDEBAR_BASE_COLORS else 0
        ah, asat, alit = _hex_to_hsl(palette['accent'])
        h_shift = ((idx % 5) - 2) * 0.018
        l_shift = ((idx % 3) - 1) * 0.055 + bri_user
        bg = _hsl_to_hex(ah + h_shift, asat * sat_user, max(0.28, min(0.72, alit + l_shift)))
        fg = ensure_symbol_contrast(bg, '#FFF6E8' if dark else '#FFFFFF', 3.2)
        detail = themes.mix(bg, fg, 0.55)
    else:
        # Adaptive Color: preserve recognizable functional hue, harmonized to active Theme!
        raw = SIDEBAR_BASE_COLORS.get(base_id, palette['accent'])
        if base_id in ('play', 'pause', 'export'):
            raw = palette['accent']
        if theme_name == 'Gruvbox Material' and sat_user == 1.0 and bri_user == 0.0:
            bg = raw
        else:
            s_mult, l_shift, tint_mix = THEME_HARMONY.get(theme_name, (0.95, 0.0, 0.10))
            bh, bsat, blit = _hex_to_hsl(raw)
            bg = _hsl_to_hex(bh, bsat * s_mult * sat_user, max(0.26, min(0.76, blit + l_shift + bri_user)))
            if tint_mix > 0 and base_id not in ('play', 'pause', 'export'):
                bg = themes.mix(bg, palette['accent'], tint_mix)
        fg = ensure_symbol_contrast(bg, '#FFF3DC' if dark else '#FFFFFF', 3.1)
        detail = themes.mix(bg, '#1D2021' if dark else '#333333', 0.25)

    # Apply interaction state adjustments
    if state == 'hover':
        bg = themes.mix(bg, '#FFFFFF', 0.10)
    elif state == 'pressed':
        bg = themes.mix(bg, '#000000', 0.14)
    elif state == 'disabled':
        bh, bsat, blit = _hex_to_hsl(bg)
        bg = _hsl_to_hex(bh, bsat * 0.25, blit)
        fg = themes.mix(fg, bg, 0.45)

    # Hue-matched darkened shadow color (NOT harsh black)
    sh, ssat, slit = _hex_to_hsl(bg)
    shadow = _hsl_to_hex(sh, min(1.0, ssat * 1.15), max(0.06, slit * 0.42))
    return bg, fg, detail, shadow


def _make_long_shadow_mask(symbol_alpha, max_steps):
    """Fast O(log N) exact 45-degree down-right long shadow mask from symbol silhouette."""
    sh = symbol_alpha.copy()
    step = 1
    while step <= max_steps:
        shifted = ImageChops.offset(sh, step, step)
        # Clear wrapped top/left edges created by ImageChops.offset
        w, h = shifted.size
        draw = ImageDraw.Draw(shifted)
        draw.rectangle((0, 0, w, step - 1), fill=0)
        draw.rectangle((0, 0, step - 1, h), fill=0)
        sh = ImageChops.lighter(sh, shifted)
        step *= 2
    return sh


def _draw_symbol(draw, detail_draw, name, S, fg, detail):
    """Draw crisp original flat vector symbol in 64x64 logical space scaled to SxS."""
    def p(x, y):
        return (round(x * S / 64), round(y * S / 64))

    def b(x1, y1, x2, y2):
        return (round(x1 * S / 64), round(y1 * S / 64), round(x2 * S / 64), round(y2 * S / 64))

    lw = max(3, round(3.8 * S / 64))
    r4 = max(2, round(3.5 * S / 64))
    key = name.replace('rail_', '')

    if key == 'media':
        # Open folder with inner play triangle
        draw.polygon([p(15, 21), p(27, 21), p(31, 26), p(49, 26), p(49, 45), p(15, 45)], fill=fg)
        detail_draw.polygon([p(29, 30.5), p(39.5, 35.5), p(29, 40.5)], fill=detail)
    elif key in ('sub', 'subtitle'):
        # Subtitle frame with two dialogue bars
        draw.rounded_rectangle(b(15, 20, 49, 44), radius=r4, fill=fg)
        detail_draw.rectangle(b(21, 31, 35, 34.5), fill=detail)
        detail_draw.rectangle(b(37.5, 31, 43, 34.5), fill=detail)
        detail_draw.rectangle(b(21, 37, 29, 40.5), fill=detail)
        detail_draw.rectangle(b(31.5, 37, 43, 40.5), fill=detail)
    elif key == 'text':
        # Bold T + alignment underline
        draw.rectangle(b(18, 18, 46, 24.5), fill=fg)
        draw.rectangle(b(28.5, 24, 35.5, 46), fill=fg)
        draw.rectangle(b(24, 43.5, 40, 47), fill=fg)
    elif key == 'lut':
        # Color palette / 3 overlapping tone discs
        draw.ellipse(b(24, 15, 40, 31), fill=fg)
        draw.ellipse(b(16, 28, 33, 45), fill=fg)
        draw.ellipse(b(31, 28, 48, 45), fill=fg)
        detail_draw.ellipse(b(27, 27, 37, 37), fill=detail)
    elif key == 'sticker':
        # Minimalist smiley sticker with folded corner
        draw.ellipse(b(16, 16, 48, 48), fill=fg)
        detail_draw.ellipse(b(24, 26, 28.5, 30.5), fill=detail)
        detail_draw.ellipse(b(35.5, 26, 40, 30.5), fill=detail)
        detail_draw.arc(b(23, 27, 41, 42), start=20, end=160, fill=detail, width=lw)
    elif key == 'blur':
        # Mosaic pixel grid inside corner frame
        for gy in range(3):
            for gx in range(3):
                if (gx + gy) % 2 == 0:
                    draw.rectangle(b(19 + gx * 9, 19 + gy * 9, 26.5 + gx * 9, 26.5 + gy * 9), fill=fg)
                else:
                    detail_draw.rectangle(b(19 + gx * 9, 19 + gy * 9, 26.5 + gx * 9, 26.5 + gy * 9), fill=detail)
    elif key == 'queue':
        # Stacked list layers + play badge
        draw.rounded_rectangle(b(17, 18, 47, 24), radius=r4 // 2, fill=fg)
        draw.rounded_rectangle(b(17, 29, 47, 35), radius=r4 // 2, fill=fg)
        draw.rounded_rectangle(b(17, 40, 37, 46), radius=r4 // 2, fill=fg)
        draw.polygon([p(40, 38.5), p(48, 43), p(40, 47.5)], fill=fg)
    elif key == 'ocr':
        # 4-corner scan brackets + A + scan line
        for (x1, y1, x2, y2, x3, y3) in [
            (16, 25, 16, 16, 25, 16), (39, 16, 48, 16, 48, 25),
            (16, 39, 16, 48, 25, 48), (39, 48, 48, 48, 48, 39),
        ]:
            draw.line([p(x1, y1), p(x2, y2), p(x3, y3)], fill=fg, width=lw)
        draw.polygon([p(32, 22), p(40, 41), p(35.5, 41), p(34, 37), p(30, 37), p(28.5, 41), p(24, 41)], fill=fg)
        detail_draw.rectangle(b(17, 31, 47, 33.5), fill=detail)
    elif key == 'remove_sub':
        # Eraser + subtitle lines
        draw.polygon([p(27, 18), p(44, 18), p(36, 36), p(19, 36)], fill=fg)
        detail_draw.rectangle(b(18, 41, 46, 45.5), fill=detail)
    elif key == 'audio':
        # Headphones (referencing the classic flat circular headphones icon)
        draw.arc(b(17, 17, 47, 47), start=180, end=360, fill=fg, width=max(4, round(4.5 * S / 64)))
        draw.rounded_rectangle(b(15, 31, 23, 46), radius=r4, fill=fg)
        draw.rounded_rectangle(b(41, 31, 49, 46), radius=r4, fill=fg)
        detail_draw.rectangle(b(20, 33, 23, 44), fill=detail)
        detail_draw.rectangle(b(41, 33, 44, 44), fill=detail)
    elif key == 'tools':
        # Wrench diagonal (referencing flat circular wrench icon)
        draw.line([p(22, 42), p(42, 22)], fill=fg, width=max(5, round(7.5 * S / 64)))
        draw.ellipse(b(35, 14, 50, 29), fill=fg)
        draw.ellipse(b(14, 35, 29, 50), fill=fg)
        detail_draw.polygon([p(42, 16), p(50, 24), p(44, 24), p(40, 20)], fill=detail)
    elif key == 'batch':
        # Stacked frames + sync arrows
        draw.rounded_rectangle(b(16, 17, 38, 35), radius=r4, fill=fg)
        draw.rounded_rectangle(b(25, 27, 48, 46), radius=r4, fill=fg)
        detail_draw.polygon([p(33, 32), p(41, 36.5), p(33, 41)], fill=detail)
    elif key == 'upload':
        # Cloud + upward arrow (referencing flat circular cloud upload icon)
        draw.ellipse(b(16, 26, 32, 42), fill=fg)
        draw.ellipse(b(24, 18, 42, 36), fill=fg)
        draw.ellipse(b(34, 26, 49, 42), fill=fg)
        draw.rectangle(b(23, 32, 42, 42), fill=fg)
        detail_draw.polygon([p(32, 25), p(40, 34), p(35.5, 34), p(35.5, 44), p(28.5, 44), p(28.5, 34), p(24, 34)], fill=detail)
    elif key == 'play':
        draw.polygon([p(25, 19), p(46, 32), p(25, 45)], fill=fg)
    elif key == 'pause':
        draw.rounded_rectangle(b(21, 19, 29, 45), radius=r4 // 2, fill=fg)
        draw.rounded_rectangle(b(35, 19, 43, 45), radius=r4 // 2, fill=fg)
    elif key == 'cut':
        draw.ellipse(b(15, 16, 27, 28), outline=fg, width=lw)
        draw.ellipse(b(15, 36, 27, 48), outline=fg, width=lw)
        draw.line([p(25, 25), p(49, 43)], fill=fg, width=lw)
        draw.line([p(25, 39), p(49, 21)], fill=fg, width=lw)
    elif key == 'copy':
        draw.rounded_rectangle(b(18, 16, 38, 38), radius=r4 // 2, outline=fg, width=lw)
        draw.rounded_rectangle(b(26, 26, 46, 48), radius=r4 // 2, fill=fg)
    elif key == 'trash':
        draw.rectangle(b(18, 21, 46, 25), fill=fg)
        draw.rectangle(b(26, 16, 38, 21), fill=fg)
        draw.rounded_rectangle(b(21, 26, 43, 47), radius=r4 // 2, fill=fg)
        detail_draw.line([p(28, 30), p(28, 43)], fill=detail, width=max(2, lw // 2))
        detail_draw.line([p(36, 30), p(36, 43)], fill=detail, width=max(2, lw // 2))
    elif key == 'layers':
        draw.polygon([p(32, 16), p(49, 25), p(32, 34), p(15, 25)], fill=fg)
        draw.line([p(15, 33), p(32, 42), p(49, 33)], fill=fg, width=lw)
        draw.line([p(15, 41), p(32, 50), p(49, 41)], fill=fg, width=lw)
    elif key == 'mute':
        draw.polygon([p(16, 27), p(25, 27), p(35, 18), p(35, 46), p(25, 37), p(16, 37)], fill=fg)
        draw.line([p(41, 26), p(50, 38)], fill=fg, width=lw)
        draw.line([p(50, 26), p(41, 38)], fill=fg, width=lw)
    elif key == 'snap':
        draw.arc(b(18, 16, 46, 46), start=0, end=180, fill=fg, width=max(4, round(5.5 * S / 64)))
        draw.rectangle(b(18, 17, 24, 32), fill=fg)
        draw.rectangle(b(40, 17, 46, 32), fill=fg)
    elif key == 'undo':
        draw.arc(b(18, 24, 46, 48), start=180, end=355, fill=fg, width=lw)
        draw.polygon([p(16, 28), p(27, 19), p(27, 36)], fill=fg)
    elif key == 'redo':
        draw.arc(b(18, 24, 46, 48), start=185, end=360, fill=fg, width=lw)
        draw.polygon([p(48, 28), p(37, 19), p(37, 36)], fill=fg)
    elif key == 'add':
        draw.rectangle(b(29, 17, 35, 47), fill=fg)
        draw.rectangle(b(17, 29, 47, 35), fill=fg)
    elif key == 'minus':
        draw.rectangle(b(17, 29, 47, 35), fill=fg)
    elif key == 'start':
        draw.rectangle(b(18, 19, 23, 45), fill=fg)
        draw.polygon([p(45, 19), p(25, 32), p(45, 45)], fill=fg)
    elif key == 'end':
        draw.rectangle(b(41, 19, 46, 45), fill=fg)
        draw.polygon([p(19, 19), p(39, 32), p(19, 45)], fill=fg)
    elif key == 'prev':
        draw.polygon([p(40, 19), p(22, 32), p(40, 45)], fill=fg)
    elif key == 'next':
        draw.polygon([p(24, 19), p(42, 32), p(24, 45)], fill=fg)
    elif key == 'full':
        for (x1, y1, x2, y2, x3, y3) in [
            (17, 26, 17, 17, 26, 17), (38, 17, 47, 17, 47, 26),
            (17, 38, 17, 47, 26, 47), (38, 47, 47, 47, 47, 38),
        ]:
            draw.line([p(x1, y1), p(x2, y2), p(x3, y3)], fill=fg, width=lw)
    elif key == 'grid':
        draw.rounded_rectangle(b(16, 16, 48, 48), radius=r4 // 2, outline=fg, width=lw)
        draw.line([p(27, 16), p(27, 48)], fill=fg, width=max(2, lw // 2))
        draw.line([p(37, 16), p(37, 48)], fill=fg, width=max(2, lw // 2))
        draw.line([p(16, 27), p(48, 27)], fill=fg, width=max(2, lw // 2))
        draw.line([p(16, 37), p(48, 37)], fill=fg, width=max(2, lw // 2))
    elif key == 'photo':
        draw.rounded_rectangle(b(15, 22, 49, 46), radius=r4, fill=fg)
        draw.polygon([p(24, 22), p(27, 17), p(37, 17), p(40, 22)], fill=fg)
        detail_draw.ellipse(b(25, 27, 39, 41), fill=detail)
    elif key == 'bot':
        draw.rounded_rectangle(b(17, 22, 47, 45), radius=r4, fill=fg)
        draw.line([p(32, 15), p(32, 22)], fill=fg, width=lw)
        draw.ellipse(b(29, 12, 35, 18), fill=fg)
        detail_draw.ellipse(b(23, 29, 28, 34), fill=detail)
        detail_draw.ellipse(b(36, 29, 41, 34), fill=detail)
    elif key == 'send':
        draw.polygon([p(16, 20), p(49, 32), p(16, 44), p(22, 32)], fill=fg)
    elif key == 'export':
        draw.line([p(32, 16), p(32, 37)], fill=fg, width=lw)
        draw.polygon([p(32, 14), p(42, 25), p(22, 25)], fill=fg)
        draw.line([p(17, 36), p(17, 46), p(47, 46), p(47, 36)], fill=fg, width=lw)
    elif key == 'reset':
        draw.arc(b(18, 18, 46, 46), start=40, end=330, fill=fg, width=lw)
        draw.polygon([p(18, 18), p(18, 30), p(30, 27)], fill=fg)
    elif key == 'flip':
        draw.polygon([p(16, 22), p(28, 32), p(16, 42)], fill=fg)
        draw.polygon([p(48, 22), p(36, 32), p(48, 42)], fill=fg)
        draw.line([p(32, 16), p(32, 48)], fill=fg, width=max(2, lw // 2))
    elif key == 'left':
        for y, x2 in ((22, 46), (32, 38), (42, 44)):
            draw.line([p(18, y), p(x2, y)], fill=fg, width=lw)
    elif key == 'center':
        for y, x1, x2 in ((22, 18, 46), (32, 22, 42), (42, 19, 45)):
            draw.line([p(x1, y), p(x2, y)], fill=fg, width=lw)
    elif key == 'right':
        for y, x1 in ((22, 18), (32, 26), (42, 20)):
            draw.line([p(x1, y), p(46, y)], fill=fg, width=lw)
    else:
        draw.ellipse(b(22, 22, 42, 42), fill=fg)


def render_icon_pil(icon_id, palette, theme_name, cfg, size=32, state='normal', circular=True):
    """Render a 5-layer anti-aliased RGBA PIL Image for any icon_id & size."""
    bg_hex, fg_hex, det_hex, sh_hex = compute_icon_colors(icon_id, palette, theme_name, cfg, state=state)
    style = cfg.get('style', 'long_shadow')
    scale = 4
    S = max(16, int(size)) * scale
    out = Image.new('RGBA', (S, S), (0, 0, 0, 0))

    # Layer 1: Circular Background + Circle Clip Mask
    mask = Image.new('L', (S, S), 0)
    md = ImageDraw.Draw(mask)
    pad = max(2, round(2 * S / 64))
    md.ellipse((pad, pad, S - pad, S - pad), fill=255)

    if circular and style != 'outline':
        bg_layer = Image.new('RGBA', (S, S), (*themes.rgb(bg_hex), 255))
        out.paste(bg_layer, (0, 0), mask)
    elif circular and style == 'outline':
        od = ImageDraw.Draw(out)
        od.ellipse((pad, pad, S - pad, S - pad), outline=(*themes.rgb(bg_hex), 255), width=max(4, round(2.2 * S / 64)))
        fg_hex = bg_hex

    # Layer 3 & 4: Main Symbol & Secondary Details rendered on separate RGBA layers
    sym = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    det = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    _draw_symbol(
        ImageDraw.Draw(sym), ImageDraw.Draw(det), icon_id, S,
        (*themes.rgb(fg_hex), 255), (*themes.rgb(det_hex), 255),
    )

    if state == 'pressed':
        inner = max(8, round(S * 0.96))
        sym = sym.resize((inner, inner), Image.Resampling.LANCZOS)
        det = det.resize((inner, inner), Image.Resampling.LANCZOS)
        off = (S - inner) // 2
        s_tmp = Image.new('RGBA', (S, S), (0, 0, 0, 0)); s_tmp.paste(sym, (off, off)); sym = s_tmp
        d_tmp = Image.new('RGBA', (S, S), (0, 0, 0, 0)); d_tmp.paste(det, (off, off)); det = d_tmp

    # Layer 2: Clipped 45-degree Long Shadow (strictly inside circle!)
    sh_pct = max(0, min(35, int(cfg.get('shadow_pct', 22))))
    if circular and style == 'long_shadow' and size >= 18 and sh_pct > 0:
        if not palette.get('dark', True):
            sh_pct = min(sh_pct, 18)
        if state == 'pressed':
            sh_pct = max(6, sh_pct // 2)
        sym_alpha = sym.split()[3]
        long_mask = _make_long_shadow_mask(sym_alpha, S // 2)
        # Clip shadow strictly inside circular mask!
        clipped = ImageChops.multiply(long_mask, mask)
        sh_alpha = clipped.point(lambda a: round(a * (sh_pct / 100.0)))
        sh_layer = Image.new('RGBA', (S, S), (*themes.rgb(sh_hex), 255))
        sh_layer.putalpha(sh_alpha)
        out = Image.alpha_composite(out, sh_layer)

    out = Image.alpha_composite(out, sym)
    out = Image.alpha_composite(out, det)

    # Layer 5: Processing / Error overlay badge
    if state == 'error':
        ed = ImageDraw.Draw(out)
        r_dot = max(4, round(7 * S / 64))
        ed.ellipse((S - r_dot * 2 - pad, pad, S - pad, pad + r_dot * 2), fill=(*themes.rgb(palette['status_err']), 255))

    return out.resize((int(size), int(size)), Image.Resampling.LANCZOS)


def export_svg_and_png_assets(palette=None, theme_name='Gruvbox Material'):
    """Generate clean original 64x64 SVG sources + 64x64 transparent PNG backups on disk."""
    palette = palette or themes.palette(theme_name)
    svg_dir = resource_path('assets', 'icons_svg')
    png_dir = resource_path('assets', 'icons_png')
    svg_dir.mkdir(parents=True, exist_ok=True)
    png_dir.mkdir(parents=True, exist_ok=True)
    sidebar_ids = [
        'media', 'sub', 'text', 'lut', 'sticker', 'blur', 'queue',
        'ocr', 'remove_sub', 'audio', 'tools', 'batch', 'upload', 'play', 'pause', 'export',
    ]
    for iid in sidebar_ids:
        bg, fg, _det, sh = compute_icon_colors(iid, palette, theme_name, DEFAULT_ICON_CFG)
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">\n'
            f'  <defs><clipPath id="c_{iid}"><circle cx="32" cy="32" r="30"/></clipPath></defs>\n'
            f'  <circle cx="32" cy="32" r="30" fill="{bg}"/>\n'
            f'  <g clip-path="url(#c_{iid})">\n'
            f'    <polygon points="20,44 44,20 64,40 40,64" fill="{sh}" opacity="0.22"/>\n'
            f'    <circle cx="32" cy="32" r="14" fill="{fg}" opacity="0.95"/>\n'
            f'  </g>\n'
            f'</svg>\n'
        )
        (svg_dir / f'{iid}.svg').write_text(svg, encoding='utf8')
        im = render_icon_pil(iid, palette, theme_name, DEFAULT_ICON_CFG, size=64, state='normal', circular=True)
        im.save(png_dir / f'{iid}.png', 'PNG')
    return svg_dir, png_dir


class IconManager:
    """Dynamic Theme Icon Manager with bounded LRU PhotoImage cache & widget bindings."""

    def __init__(self, root, tm, max_cache=512):
        self.root = root
        self.tm = tm
        self.max_cache = max_cache
        self._cache = OrderedDict()
        self._bindings = {}  # widget -> dict(icon_id, size, circular, state_fn, hover)
        self.tm.subscribe(self.on_theme_change, owner=root)

    @property
    def cfg(self):
        c = dict(DEFAULT_ICON_CFG)
        if hasattr(self.tm, 'icon_cfg') and isinstance(self.tm.icon_cfg, dict):
            c.update(self.tm.icon_cfg)
        return c

    def _theme_sig(self):
        p = self.tm.colors
        c = self.cfg
        raw = f"{self.tm.name}|{p['accent']}|{p['app_bg']}|{p['card_bg']}|{p['text_secondary']}|{c['style']}|{c['color_mode']}|{c['shadow_pct']}|{c['saturation_pct']}|{c['brightness_pct']}"
        return hashlib.md5(raw.encode('utf8')).hexdigest()[:10]

    def get(self, icon_id, size=32, state='normal', circular=True):
        """Return cached Tk PhotoImage for (icon_id, theme, cfg, size, state) with fallback chain."""
        key = (icon_id, self._theme_sig(), int(size), state, bool(circular))
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        try:
            im = render_icon_pil(icon_id, self.tm.colors, self.tm.name, self.cfg, size=size, state=state, circular=circular)
            photo = ImageTk.PhotoImage(im, master=self.root)
        except Exception:
            # Tier 2 fallback: transparent PNG backup on disk
            photo = self._load_backup_png(icon_id, size)

        self._cache[key] = photo
        while len(self._cache) > self.max_cache:
            self._cache.popitem(last=False)
        return photo

    def _load_backup_png(self, icon_id, size):
        base = icon_id.replace('rail_', '')
        p = resource_path('assets', 'icons_png', f'{base}.png')
        if p.is_file():
            try:
                im = Image.open(p).convert('RGBA').resize((int(size), int(size)), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(im, master=self.root)
            except Exception:
                pass
        # Tier 3 fallback: simple solid circle
        im = Image.new('RGBA', (int(size), int(size)), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((1, 1, int(size) - 2, int(size) - 2), fill=(*themes.rgb(self.tm.get('accent')), 255))
        return ImageTk.PhotoImage(im, master=self.root)

    def bind(self, widget, icon_id, size=32, circular=True, state_fn=None, hover=True):
        """Bind a Tk widget to an icon ID so it updates automatically on every Theme/Icon change."""
        info = {'icon_id': icon_id, 'size': size, 'circular': circular, 'state_fn': state_fn, 'hover': hover}
        self._bindings[widget] = info
        self._apply_one(widget, info)
        if hover:
            widget.bind('<Enter>', lambda e, w=widget: self._on_hover(w, True), add='+')
            widget.bind('<Leave>', lambda e, w=widget: self._on_hover(w, False), add='+')
        return widget

    def _on_hover(self, widget, entering):
        info = self._bindings.get(widget)
        if not info or not self.cfg.get('hover_effect', True):
            return
        try:
            if not widget.winfo_exists():
                self._bindings.pop(widget, None)
                return
            st = 'hover' if entering else (info['state_fn']() if info['state_fn'] else 'normal')
            sz = self.cfg['sidebar_size'] if info['size'] == 'sidebar' else info['size']
            state_key = (info['icon_id'], sz, st, info['circular'], self.tm.name)
            if getattr(widget, '_icon_state_key', None) == state_key:
                return
            ph = self.get(info['icon_id'], size=sz, state=st, circular=info['circular'])
            widget._icon_state_key = state_key
            widget._icon_ref = ph
            widget.configure(image=ph)
        except tk.TclError:
            pass

    def _apply_one(self, widget, info):
        try:
            if not widget.winfo_exists():
                self._bindings.pop(widget, None)
                return
            st = info['state_fn']() if info['state_fn'] else 'normal'
            sz = self.cfg['sidebar_size'] if info['size'] == 'sidebar' else info['size']
            ph = self.get(info['icon_id'], size=sz, state=st, circular=info['circular'])
            widget._icon_state_key = (info['icon_id'], sz, st, info['circular'], self.tm.name)
            widget._icon_ref = ph
            widget.configure(image=ph)
        except tk.TclError:
            pass

    def on_theme_change(self, _colors=None):
        dead = []
        for w, info in list(self._bindings.items()):
            try:
                if not w.winfo_exists():
                    dead.append(w)
                    continue
                self._apply_one(w, info)
            except Exception:
                dead.append(w)
        for w in dead:
            self._bindings.pop(w, None)
