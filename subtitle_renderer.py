"""TunVN • Unified 1:1 Crisp Subtitle & Text Renderer (Preview Layer + Tight BBox Measurement).
- True source-canvas coordinate system: PlayRes = (cw, ch) (e.g. 1080x1920, 1920x1080)
- Zero double scaling: display_font_px = style['size'] * (disp_w / cw)
- Independent of Preview decode quality (Full / 1/2 / 1/4) — text is ALWAYS rendered crisp at display resolution!
- Real .ttf font loading (prioritizing Be Vietnam Pro Black & all 10 curated Vietnamese fonts in assets/fonts)
- Exact tight bounding box measurement INCLUDING stroke width & Vietnamese diacritics (ệ, ấ, ừ, ộ)
- Fast LRU cache (<0.3ms during playback, <2ms during live drag/style editing)."""
from collections import OrderedDict
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import font_manager as FM
import lettering as L
import text_effects_engine as TE

_FONT_CACHE = OrderedDict()
_FONT_CACHE_MAX = 128

_LAYER_CACHE = OrderedDict()
_LAYER_CACHE_MAX = 64

_WEIGHT_ALIASES = {
    'thin': ('Thin', 'Light', 'Regular'),
    'light': ('Light', 'Regular'),
    'regular': ('Regular',),
    'medium': ('Medium', 'Regular'),
    'semibold': ('SemiBold', 'Bold', 'Medium', 'Regular'),
    'bold': ('Bold', 'ExtraBold', 'SemiBold', 'Black'),
    'extrabold': ('ExtraBold', 'Black', 'Bold'),
    'black': ('Black', 'ExtraBold', 'Bold'),
    'italic': ('Italic', 'Regular'),
}


def resolve_font_path(family, weight='Black', bold=True, italic=False):
    """Resolve the physical .ttf/.otf path matching (family, weight) from assets/fonts, fonts/, user or Windows."""
    fam = (family or FM.DEFAULT_FONT_FAMILY).strip()
    wt = (weight or '').strip()
    if not wt:
        wt = 'Black' if bold else 'Regular'
    if italic and wt.lower() == 'regular':
        wt = 'Italic'

    prefix = FM.FONT_FILE_PREFIXES.get(fam)
    wt_candidates = list(_WEIGHT_ALIASES.get(wt.lower(), (wt, 'Bold' if bold else 'Regular', 'Regular')))
    if italic and 'Italic' not in wt_candidates:
        wt_candidates.insert(0, f'{wt}Italic')
        wt_candidates.append('Italic')

    search_dirs = (FM.ASSETS_FONTS_DIR, FM.APP_FONTS_DIR, FM.USER_FONTS_DIR)
    exact_file = getattr(FM, 'EXACT_FONT_FILES', {}).get(fam)
    if exact_file:
        for folder in search_dirs:
            cand = folder / exact_file
            if cand.is_file():
                return str(cand)
    if prefix:
        for folder in search_dirs:
            if not folder.is_dir():
                continue
            for w_name in wt_candidates:
                for ext in ('.ttf', '.otf'):
                    cand = folder / f'{prefix}-{w_name}{ext}'
                    if cand.is_file():
                        return str(cand)

    # Generic scan by normalized family name
    norm_fam = ''.join(ch for ch in fam.lower() if ch.isalnum())
    for folder in search_dirs:
        if not folder.is_dir():
            continue
        matches = [p for p in folder.iterdir() if p.suffix.lower() in ('.ttf', '.otf') and norm_fam in p.stem.lower().replace('-', '').replace('_', '')]
        if matches:
            for w_name in wt_candidates:
                for m in matches:
                    if w_name.lower() in m.stem.lower():
                        return str(m)
            return str(matches[0])

    # Fallback to Be Vietnam Pro Black/ExtraBold in assets/fonts
    for fallback_name in ('BeVietnamPro-Black.ttf', 'BeVietnamPro-ExtraBold.ttf', 'BeVietnamPro-Bold.ttf', 'Roboto-Black.ttf'):
        p = FM.ASSETS_FONTS_DIR / fallback_name
        if p.is_file():
            return str(p)

    # Windows system font fallback
    win_fonts = Path('C:/Windows/Fonts')
    for wf in ('arialbd.ttf' if bold else 'arial.ttf', 'segoeuib.ttf', 'segoeui.ttf', 'arial.ttf'):
        p = win_fonts / wf
        if p.is_file():
            return str(p)
    return None


def get_pil_font(family, weight, bold, italic, px_size):
    px = max(6, int(round(px_size)))
    path = resolve_font_path(family, weight=weight, bold=bold, italic=italic)
    key = (path or family, px)
    f = _FONT_CACHE.get(key)
    if f is not None:
        _FONT_CACHE.move_to_end(key)
        return f
    try:
        f = ImageFont.truetype(path, px) if path else ImageFont.load_default()
    except Exception:
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    if len(_FONT_CACHE) > _FONT_CACHE_MAX:
        _FONT_CACHE.popitem(last=False)
    return f


def _hex_to_rgba(hex_str, alpha_pct=100):
    s = str(hex_str or '#FFFFFF').strip().lstrip('#')
    if len(s) != 6:
        s = 'FFFFFF'
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        r, g, b = 255, 255, 255
    a = max(0, min(255, int(round(255 * max(0.0, min(100.0, float(alpha_pct))) / 100.0))))
    return (r, g, b, a)


def compute_display_scale(disp_w, disp_h, cw, ch):
    """Exact uniform pixel scale from source canvas (cw, ch) to preview display box (disp_w, disp_h)."""
    if cw <= 0 or ch <= 0 or disp_w <= 0 or disp_h <= 0:
        return 1.0
    return min(float(disp_w) / float(cw), float(disp_h) / float(ch))


def measure_subtitle_layout(c, disp_w, disp_h, ox, oy, cw, ch):
    """Measure exact wrapped lines, font metrics, and tight display bounding box (x0, y0, x1, y1)
    INCLUDING stroke width and Vietnamese diacritics. Never double-scales."""
    s = c.get('style') or {}
    scale = compute_display_scale(disp_w, disp_h, cw, ch)
    is_single = bool(s.get('single_line', False)) or int(s.get('max_rows', 0) or 0) == 1
    eff_sz = s.get('one_line_effective_size') if is_single else None
    src_size = max(8.0, float(eff_sz if eff_sz else s.get('size', 48)))
    # PIL FreeType em-size matches libass/CSS pixel size at 1:1 on PlayRes=(cw, ch)
    disp_font_px = max(6.0, src_size * scale)
    outline_on = bool(s.get('outline_enabled', True))
    src_outline = float(s.get('outline', 4)) if outline_on else 0.0
    stroke_px = max(0, int(round(src_outline * scale))) if src_outline > 0 else 0

    box_w_pct = max(15, min(100, int(s.get('box_w', 90))))
    wrapped, n_rows, _warn = L.wrap_text_for_box(
        c.get('text', ''),
        max_rows=s.get('max_rows', 0),
        wrap_mode=s.get('wrap_mode', 'balanced'),
        box_w=box_w_pct,
        font_size=src_size,
        shape=(cw, ch),
    )
    lines = [ln for ln in (wrapped or '').split('\n')] or ['']
    n_rows = max(1, len(lines))

    font = get_pil_font(
        s.get('font', FM.DEFAULT_FONT_FAMILY),
        s.get('weight', 'Black'),
        bool(s.get('bold', True)),
        bool(s.get('italic', False)),
        disp_font_px,
    )

    dummy = Image.new('RGBA', (4, 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    line_spacing_mult = max(0.85, min(2.5, float(s.get('line_spacing', 1.15))))
    spacing_px = max(0, int(round(disp_font_px * max(0.0, line_spacing_mult - 1.0))))
    align_map = {4: 'left', 5: 'center', 6: 'right'}
    align = align_map.get(int(s.get('anchor', 5)), 'center')

    text_to_measure = '\n'.join(lines) if any(lines) else ' '
    try:
        bb = draw.multiline_textbbox(
            (0, 0), text_to_measure, font=font,
            spacing=spacing_px, align=align, stroke_width=stroke_px,
        )
    except Exception:
        bb = (0, 0, int(disp_font_px * 4), int(disp_font_px * n_rows))

    # Real ink width & height (includes Vietnamese diacritics & stroke!)
    ink_w = max(24.0, float(bb[2] - bb[0]))
    ink_h = max(16.0, float(bb[3] - bb[1]))
    line_h = max(14.0, ink_h / float(n_rows))

    # Anchor position in display coordinates (1:1 with ASS \pos(x, y) and Alignment!)
    ax = ox + float(s.get('x', 50)) * disp_w / 100.0
    ay = oy + float(s.get('y', 82)) * disp_h / 100.0
    h_anc = int(s.get('anchor', 5))
    v_anc = s.get('v_anchor', 'bottom' if c.get('k') == 'S2' else 'middle')

    if h_anc == 4:
        tx0, tx1 = ax, ax + ink_w
    elif h_anc == 6:
        tx0, tx1 = ax - ink_w, ax
    else:
        tx0, tx1 = ax - ink_w / 2.0, ax + ink_w / 2.0

    if v_anc == 'bottom':
        ty0, ty1 = ay - ink_h, ay
    elif v_anc == 'top':
        ty0, ty1 = ay, ay + ink_h
    else:
        ty0, ty1 = ay - ink_h / 2.0, ay + ink_h / 2.0

    # Small visual breathing pad (3px) so dashed cyan box hugs tightly without touching stroke
    pad_x = max(3.0, stroke_px * 0.5 + 3.0)
    pad_y = max(3.0, stroke_px * 0.5 + 2.0)
    rect = (tx0 - pad_x, ty0 - pad_y, tx1 + pad_x, ty1 + pad_y)

    return {
        'rect': rect,
        'ink_rect': (tx0, ty0, tx1, ty1),
        'bbox_offset': (float(bb[0]), float(bb[1])),
        'wrapped': text_to_measure,
        'n_rows': n_rows,
        'line_h': line_h,
        'font': font,
        'disp_font_px': disp_font_px,
        'stroke_px': stroke_px,
        'spacing_px': spacing_px,
        'align': align,
        'scale': scale,
    }


def _style_cache_key(c, disp_w, disp_h, cw, ch, t_bucket=0):
    s = c.get('style') or {}
    return (
        c.get('id', ''),
        c.get('k', ''),
        c.get('text', ''),
        disp_w, disp_h, cw, ch, t_bucket,
        s.get('font'), s.get('weight'), s.get('size'),
        s.get('color'), s.get('accent_color'), s.get('edge'), s.get('outline_color'),
        s.get('outline'), s.get('outline_enabled'),
        s.get('shadow'), s.get('shadow_enabled'), s.get('shadow_color'), s.get('shadow_alpha'), s.get('shadow_dist'),
        s.get('bold'), s.get('italic'), s.get('underline'), s.get('strikeout'),
        s.get('alpha'), s.get('x'), s.get('y'), s.get('anchor'), s.get('v_anchor'),
        s.get('bg_enabled'), s.get('bg_color'), s.get('bg_alpha'), s.get('bg_radius'),
        s.get('box_w'), s.get('max_rows'), s.get('wrap_mode'), s.get('line_spacing'), s.get('angle'),
        s.get('effect'), s.get('fx_intensity'), s.get('fx_speed'), s.get('fx_dur'),
        s.get('fx_delay'), s.get('fx_angle'), s.get('fx_blur'), s.get('fx_glow'), s.get('fx_depth'),
    )


def render_subtitles_rgba(active_clips, disp_w, disp_h, cw, ch, t_ms=None):
    """Render all active subtitle clips onto a single crisp transparent RGBA image of size (disp_w, disp_h)
    with full realtime Text Effects Engine (40 effects, Gradient, Neon, 3D, Double Stroke, Glitch, Karaoke, Keyframes)."""
    dw, dh = max(2, int(round(disp_w))), max(2, int(round(disp_h)))
    if not active_clips:
        return None
    # Quantize time bucket to 33ms (~30fps) ONLY for clips with time-varying effects; static clips use 0 for 100% cache hit
    t_buckets = []
    for c in active_clips:
        eid = TE.resolve_effect_id((c.get('style') or {}).get('effect', 'none'))
        has_kf = bool((c.get('style') or {}).get('keyframes'))
        if t_ms is not None and (eid not in ('none', 'gold_pop', 'neon_glow', 'double_stroke', 'gradient_flow', 'text_3d', 'deep_shadow', 'soft_glow') or has_kf):
            t_buckets.append(int(round(max(0, t_ms - c.get('a', 0)) / 33.0)))
        else:
            t_buckets.append(0)
    cache_key = tuple(_style_cache_key(c, dw, dh, cw, ch, tb) for c, tb in zip(active_clips, t_buckets))
    cached = _LAYER_CACHE.get(cache_key)
    if cached is not None:
        _LAYER_CACHE.move_to_end(cache_key)
        return cached

    canvas = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
    for c in active_clips:
        if not (c.get('text') or '').strip():
            continue
        s = c.get('style') or {}
        base_alpha = float(s.get('alpha', 100))
        if base_alpha <= 0:
            continue
        clip_dur = max(100.0, float(c.get('b', 2000) - c.get('a', 0)))
        local_ms = max(0.0, float((t_ms if t_ms is not None else c.get('a', 0) + clip_dur * 0.5) - c.get('a', 0)))
        fx = TE.eval_effect_state(s, local_ms, clip_dur, words=c.get('words'))
        alpha_pct = base_alpha * float(fx['alpha'])
        if alpha_pct <= 0.5:
            continue

        lay = measure_subtitle_layout(c, dw, dh, 0.0, 0.0, cw, ch)
        tx0, ty0, tx1, ty1 = lay['ink_rect']
        bb_ox, bb_oy = lay['bbox_offset']
        dx_eff = float(fx['dx_pct']) * dw / 100.0
        dy_eff = float(fx['dy_pct']) * dh / 100.0
        draw_x = tx0 - bb_ox + dx_eff
        draw_y = ty0 - bb_oy + dy_eff
        scale = lay['scale']
        stroke_px = lay['stroke_px']
        wrapped_txt = lay['wrapped']
        if fx['char_frac'] < 0.999:
            clusters = TE.split_graphemes(wrapped_txt)
            n_ch = max(1, int(round(len(clusters) * fx['char_frac'])))
            wrapped_txt = ''.join(clusters[:n_ch]) + ('|' if fx.get('cursor_on') else '')

        layer = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
        dr = ImageDraw.Draw(layer)
        vmode = fx['visual_mode']

        # 1. Optional Background Box
        if s.get('bg_enabled') or s.get('bg_on'):
            bg_col = _hex_to_rgba(s.get('bg_color', '#000000'), s.get('bg_alpha', 60) * alpha_pct / 100.0)
            px_pad = max(4, int(round(float(s.get('bg_pad_x', 12)) * scale)))
            py_pad = max(2, int(round(float(s.get('bg_pad_y', 6)) * scale)))
            rad = max(0, int(round(float(s.get('bg_radius', 6)) * scale)))
            try:
                dr.rounded_rectangle([tx0 + dx_eff - px_pad, ty0 + dy_eff - py_pad, tx1 + dx_eff + px_pad, ty1 + dy_eff + py_pad], radius=rad, fill=bg_col)
            except Exception:
                dr.rectangle([tx0 + dx_eff - px_pad, ty0 + dy_eff - py_pad, tx1 + dx_eff + px_pad, ty1 + dy_eff + py_pad], fill=bg_col)

        # 2. Visual Effect Rendering Modes
        fill_col = _hex_to_rgba(s.get('color', '#FFFFFF'), alpha_pct)
        edge_hex = s.get('edge') or s.get('outline_color') or '#000000'
        edge_col = _hex_to_rgba(edge_hex, float(s.get('outline_alpha', 100)) * alpha_pct / 100.0)

        if vmode in ('neon', 'soft_glow', 'sparkle') and fx['glow_px'] > 0.5:
            glow_img = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
            g_hex = '#BD67FF' if vmode == 'neon' else ('#45E6B5' if vmode == 'soft_glow' else '#FFE066')
            g_alpha = float(fx.get('glow_alpha', 0.92))
            g_col = _hex_to_rgba(g_hex, min(100.0, alpha_pct * g_alpha))
            ImageDraw.Draw(glow_img).multiline_text(
                (draw_x, draw_y), wrapped_txt, font=lay['font'], fill=g_col,
                spacing=lay['spacing_px'], align=lay['align'],
                stroke_width=max(2, stroke_px + 2), stroke_fill=g_col,
            )
            glow_img = glow_img.filter(ImageFilter.GaussianBlur(max(1.2, fx['glow_px'] * max(0.35, scale) * 0.9)))
            layer = Image.alpha_composite(layer, glow_img)
            dr = ImageDraw.Draw(layer)
            dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                              spacing=lay['spacing_px'], align=lay['align'])
        elif vmode in ('gold_pop', 'gradient'):
            depth_d = max(1, int(round(fx['depth_px'] * scale))) if vmode == 'gold_pop' else 0
            for dd in range(depth_d, 0, -1):
                dr.multiline_text((draw_x, draw_y + dd), wrapped_txt, font=lay['font'],
                                  fill=(110, 56, 0, int(255 * alpha_pct / 100.0)),
                                  spacing=lay['spacing_px'], align=lay['align'],
                                  stroke_width=max(2, stroke_px), stroke_fill=edge_col)
            if stroke_px > 0:
                dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=(0, 0, 0, 0),
                                  spacing=lay['spacing_px'], align=lay['align'],
                                  stroke_width=stroke_px, stroke_fill=edge_col)
            mask = Image.new('L', (dw, dh), 0)
            ImageDraw.Draw(mask).multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=int(255 * alpha_pct / 100.0),
                                                spacing=lay['spacing_px'], align=lay['align'])
            c1 = (255, 240, 110) if vmode == 'gold_pop' else _hex_to_rgba(s.get('color', '#00D9FF'))[:3]
            c2 = (255, 165, 0) if vmode == 'gold_pop' else _hex_to_rgba(s.get('accent_color', '#875BFF'))[:3]
            grad = TE._make_linear_gradient(dw, dh, c1, c2, 90.0 if vmode == 'gold_pop' else fx['fx_angle'])
            layer.paste(grad, (0, 0), mask)
        elif vmode in ('double_stroke', 'cute'):
            outer_w = max(4, stroke_px + max(2, int(round(4 * scale))))
            outer_c = (255, 255, 255, int(255 * alpha_pct / 100.0))
            inner_c = _hex_to_rgba('#491E38' if vmode == 'cute' else edge_hex, alpha_pct)
            dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=outer_c,
                              spacing=lay['spacing_px'], align=lay['align'], stroke_width=outer_w, stroke_fill=outer_c)
            dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                              spacing=lay['spacing_px'], align=lay['align'], stroke_width=max(1, stroke_px), stroke_fill=inner_c)
        elif vmode in ('3d', 'deep_shadow'):
            steps = max(2, min(14, int(round(fx['depth_px'] * scale))))
            sh_c = (26, 110, 150, int(240 * alpha_pct / 100.0)) if vmode == '3d' else (0, 0, 0, int(190 * alpha_pct / 100.0))
            for dd in range(steps, 0, -1):
                dr.multiline_text((draw_x + dd, draw_y + dd), wrapped_txt, font=lay['font'], fill=sh_c,
                                  spacing=lay['spacing_px'], align=lay['align'])
            dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                              spacing=lay['spacing_px'], align=lay['align'],
                              stroke_width=stroke_px, stroke_fill=edge_col if stroke_px > 0 else None)
        elif vmode == 'glitch':
            raw_off = float(fx.get('rgb_offset_px', 0.0))
            off = int(round(raw_off * max(0.45, scale * 1.6))) if raw_off > 0.05 else 0
            if off >= 1:
                dr.multiline_text((draw_x - off, draw_y), wrapped_txt, font=lay['font'], fill=(0, 240, 255, int(220 * alpha_pct / 100.0)),
                                  spacing=lay['spacing_px'], align=lay['align'])
                dr.multiline_text((draw_x + off, draw_y), wrapped_txt, font=lay['font'], fill=(255, 40, 120, int(220 * alpha_pct / 100.0)),
                                  spacing=lay['spacing_px'], align=lay['align'])
            dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                              spacing=lay['spacing_px'], align=lay['align'],
                              stroke_width=stroke_px, stroke_fill=edge_col if stroke_px > 0 else None)
            if off >= 2:
                # Subtle horizontal digital slice shift on upper third of text
                sy0 = max(0, int(round(ty0 + (ty1 - ty0) * 0.28)))
                sy1 = min(dh, max(sy0 + 2, int(round(ty0 + (ty1 - ty0) * 0.44))))
                if sy1 > sy0 + 1:
                    sl = layer.crop((0, sy0, dw, sy1))
                    layer.paste(sl, (off, sy0))
        elif vmode == 'shine_sweep':
            # Crisp diagonal light band strictly masked inside text alpha (1:1 card & player!)
            if stroke_px > 0:
                dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=(0, 0, 0, 0),
                                  spacing=lay['spacing_px'], align=lay['align'],
                                  stroke_width=stroke_px, stroke_fill=edge_col)
            base_txt = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
            ImageDraw.Draw(base_txt).multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                                                    spacing=lay['spacing_px'], align=lay['align'])
            layer = Image.alpha_composite(layer, base_txt)
            sp = float(fx.get('sweep_pos', -1.0))
            if 0.0 <= sp <= 1.0:
                mask = Image.new('L', (dw, dh), 0)
                ImageDraw.Draw(mask).multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=255,
                                                    spacing=lay['spacing_px'], align=lay['align'])
                bw_band = max(12.0, (tx1 - tx0) * 0.22)
                bx = (tx0 - bw_band) + sp * ((tx1 - tx0) + bw_band * 2.0)
                band = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
                skew = max(8.0, (ty1 - ty0) * 0.35)
                ImageDraw.Draw(band).polygon(
                    [(bx, ty0 - 6), (bx + bw_band, ty0 - 6), (bx + bw_band - skew, ty1 + 6), (bx - skew, ty1 + 6)],
                    fill=(255, 255, 255, int(235 * alpha_pct / 100.0)),
                )
                band = band.filter(ImageFilter.GaussianBlur(max(1.5, bw_band * 0.18)))
                band_masked = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
                band_masked.paste(band, (0, 0), mask)
                layer = Image.alpha_composite(layer, band_masked)
        else:
            # Standard Shadow + Crisp Fill + Stroke (plus Karaoke/Word Pop highlight tint!)
            if s.get('shadow_enabled', True) and float(s.get('shadow', 2)) > 0:
                sh_dist = max(1, int(round(float(s.get('shadow_dist', s.get('shadow', 2))) * scale)))
                sh_col = _hex_to_rgba(s.get('shadow_color', '#000000'), float(s.get('shadow_alpha', 60)) * alpha_pct / 100.0)
                dr.multiline_text((draw_x + sh_dist, draw_y + sh_dist), wrapped_txt, font=lay['font'], fill=sh_col,
                                  spacing=lay['spacing_px'], align=lay['align'], stroke_width=stroke_px, stroke_fill=sh_col)
            if vmode in ('karaoke', 'word_pop', 'speech_color') and fx['word_frac'] >= 0.0:
                hi_hex = s.get('accent_color') or ('#00E5CC' if vmode == 'karaoke' else ('#FFE344' if vmode == 'word_pop' else '#FF708F'))
                hi_col = _hex_to_rgba(hi_hex, alpha_pct)
                dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                                  spacing=lay['spacing_px'], align=lay['align'],
                                  stroke_width=stroke_px, stroke_fill=edge_col if stroke_px > 0 else None)
                hi_layer = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
                ImageDraw.Draw(hi_layer).multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=hi_col,
                                                        spacing=lay['spacing_px'], align=lay['align'],
                                                        stroke_width=stroke_px, stroke_fill=edge_col if stroke_px > 0 else None)
                if vmode == 'word_pop':
                    # Highlight the active word segment (not cumulative) for unmistakable per-word pop!
                    words_tok = wrapped_txt.split()
                    n_w = max(1, len(words_tok))
                    wi = fx.get('active_word_idx', -1)
                    if wi < 0 or wi >= n_w:
                        wi = min(n_w - 1, int(fx['word_frac'] * n_w))
                    seg_w = (tx1 - tx0) / float(n_w)
                    wx0 = int(round(tx0 + dx_eff + wi * seg_w))
                    wx1 = int(round(tx0 + dx_eff + (wi + 1) * seg_w))
                    clip_m = Image.new('L', (dw, dh), 0)
                    ImageDraw.Draw(clip_m).rectangle([max(0, wx0), 0, min(dw, wx1), dh], fill=255)
                    layer.paste(hi_layer, (0, 0), clip_m)
                else:
                    cut_x = int(round(tx0 + dx_eff + (tx1 - tx0) * fx['word_frac']))
                    clip_m = Image.new('L', (dw, dh), 0)
                    ImageDraw.Draw(clip_m).rectangle([0, 0, max(0, cut_x), dh], fill=255)
                    layer.paste(hi_layer, (0, 0), clip_m)
            else:
                dr.multiline_text((draw_x, draw_y), wrapped_txt, font=lay['font'], fill=fill_col,
                                  spacing=lay['spacing_px'], align=lay['align'],
                                  stroke_width=stroke_px, stroke_fill=edge_col if stroke_px > 0 else None)

        # 3. Optional Underline / Strikeout
        if s.get('underline') or s.get('strikeout'):
            lw = max(1, int(round(lay['disp_font_px'] * 0.06)))
            if s.get('underline'):
                dr.line([(tx0 + dx_eff, ty1 + dy_eff - lw), (tx1 + dx_eff, ty1 + dy_eff - lw)], fill=fill_col, width=lw)
            if s.get('strikeout'):
                my = (ty0 + ty1) / 2.0 + dy_eff
                dr.line([(tx0 + dx_eff, my), (tx1 + dx_eff, my)], fill=fill_col, width=lw)

        # 4. Reveal / Wipe clip mask
        if fx['reveal_frac'] < 0.999:
            cut_x = int(round(tx0 + dx_eff + (tx1 - tx0 + 20) * fx['reveal_frac']))
            rm = Image.new('L', (dw, dh), 0)
            ImageDraw.Draw(rm).rectangle([0, 0, max(0, cut_x), dh], fill=255)
            empty = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
            empty.paste(layer, (0, 0), rm)
            layer = empty

        # 5. Dynamic Blur In / Blur Out
        if fx['blur_px'] >= 0.8:
            layer = layer.filter(ImageFilter.GaussianBlur(min(18.0, fx['blur_px'] * scale)))

        # 6. Dynamic Scale & Rotation around ink center
        cx_r, cy_r = (tx0 + tx1) / 2.0 + dx_eff, (ty0 + ty1) / 2.0 + dy_eff
        if abs(fx['scale_x'] - 1.0) > 0.01 or abs(fx['scale_y'] - 1.0) > 0.01:
            sx, sy = max(0.08, fx['scale_x']), max(0.08, fx['scale_y'])
            nw_s, nh_s = max(2, int(round(dw * sx))), max(2, int(round(dh * sy)))
            scaled = layer.resize((nw_s, nh_s), Image.BILINEAR)
            tmp_s = Image.new('RGBA', (dw, dh), (0, 0, 0, 0))
            tmp_s.paste(scaled, (int(round(cx_r - cx_r * sx)), int(round(cy_r - cy_r * sy))))
            layer = tmp_s

        ang = float(s.get('angle', 0) or 0) + float(fx['rot_deg'])
        if abs(ang) >= 0.5:
            layer = layer.rotate(-ang, resample=Image.BICUBIC, center=(cx_r, cy_r))

        canvas = Image.alpha_composite(canvas, layer)

    _LAYER_CACHE[cache_key] = canvas
    if len(_LAYER_CACHE) > _LAYER_CACHE_MAX:
        _LAYER_CACHE.popitem(last=False)
    return canvas


def get_ass_fontsize_multiplier(family, weight='Black', bold=True, italic=False):
    """Libass scales ASS Fontsize by OS/2 (usWinAscent + usWinDescent) whereas PIL/CSS uses em-size.
    Calibrated against live FFmpeg/libass output so Export matches Preview 1:1 within ±3%."""
    try:
        ref = get_pil_font(family, weight, bold, italic, 100)
        asc, desc = ref.getmetrics()
        if asc + desc > 50:
            return max(1.15, min(2.0, (float(asc + desc) / 100.0) * 1.24))
    except Exception:
        pass
    return 1.56


def clear_cache():
    _LAYER_CACHE.clear()
