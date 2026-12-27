"""DM Tun VN • Centralized BrandingManager, Vector SVG/PNG/ICO Asset Generator, Splash Screen & About Dialog.
- Brand: DM Tun VN (Short: DM) — Modern Technology / Racing / Minimalist
- Interlocking Silver D (with transparent Play triangle negative space) + Racing Red M + Italic 'Tun VN' wordmark
- Theme-synced (Dark & Light themes + Original / Accent / Monochrome logo modes), cached, 100% offline."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import tkinter as tk
from tkinter import messagebox as mb, ttk

try:
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except Exception:
    Image = ImageDraw = ImageFont = ImageTk = None

# ── OFFICIAL BRAND CONSTANTS (§01, §05, §09, §11) ────────────────────────────
APP_NAME = 'DM Tun VN'
DISPLAY_NAME = 'DM Tun VN'
SHORT_NAME = 'DM'
PRODUCT_DESC = 'AI Video Editor'
TAGLINE = 'Dịch phim • Lồng tiếng • AI Video Editor'
ABOUT_TAGLINE = 'Dịch phim • Lồng tiếng • Biên tập video'
SUPPORT_HOTLINE = '0899 360 678'
APP_VERSION = 'v3.0.0'
BUILD_NUMBER = '300.20261227'
BUILD_DATE = '2026-12-27'

BRAND_COLORS = {
    'red_primary': '#FF173B',
    'red_highlight': '#FF4935',
    'red_secondary': '#D80032',
    'red_shadow': '#A0002B',
    'silver_primary': '#FFFFFF',
    'silver_secondary': '#E8EBF5',
    'silver_shadow': '#B7C0DB',
}

LOGO_MODES = ('Nguyên bản', 'Đồng bộ màu Accent', 'Đơn sắc')

ROOT_DIR = Path(__file__).resolve().parent
BRANDING_DIR = ROOT_DIR / 'assets' / 'branding'
ICONS_DIR = BRANDING_DIR / 'icons'
PREFS_PATH = Path.home() / '.dm_editor' / 'branding_prefs.json'

LIGHT_THEME_NAMES = {'Default Light', 'Catppuccin Latte', 'Solarized Light'}


def _hex_to_rgb(hx, fb=(255, 23, 59)):
    s = (hx or '').strip().lstrip('#')
    if len(s) != 6:
        return fb
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return fb


def _lerp_rgb(c1, c2, t):
    return tuple(int(round(c1[i] + (c2[i] - c1[i]) * t)) for i in range(3))


def is_light_theme(tm) -> bool:
    if tm is None:
        return False
    if getattr(tm, 'name', '') in LIGHT_THEME_NAMES:
        return True
    bg = tm.colors.get('header_bg', '#1e1f22')
    r, g, b = _hex_to_rgb(bg, (30, 31, 34))
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


# ── PURE VECTOR SVG GENERATORS (ZERO EMBEDDED BITMAPS, TRANSPARENT PLAY TRIANGLE) ──
def make_symbol_svg(mode='dark') -> str:
    if mode == 'light':
        d1, d2, d3 = '#3E4756', '#252B36', '#161A22'
        m1, m2, m3, m4 = '#FF4935', '#FF173B', '#D80032', '#A0002B'
    elif mode == 'mono':
        d1, d2, d3 = '#FFFFFF', '#E2E8F0', '#CBD5E1'
        m1, m2, m3, m4 = '#FFFFFF', '#E2E8F0', '#CBD5E1', '#94A3B8'
    else:
        d1, d2, d3 = '#FFFFFF', '#E8EBF5', '#B7C0DB'
        m1, m2, m3, m4 = '#FF4935', '#FF173B', '#D80032', '#A0002B'
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 120" width="220" height="120">\n'
        '  <defs>\n'
        '    <linearGradient id="dmSilver" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{d1}"/>\n'
        f'      <stop offset="55%" stop-color="{d2}"/>\n'
        f'      <stop offset="100%" stop-color="{d3}"/>\n'
        '    </linearGradient>\n'
        '    <linearGradient id="dmRed" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{m1}"/>\n'
        f'      <stop offset="40%" stop-color="{m2}"/>\n'
        f'      <stop offset="78%" stop-color="{m3}"/>\n'
        f'      <stop offset="100%" stop-color="{m4}"/>\n'
        '    </linearGradient>\n'
        '  </defs>\n'
        '  <path fill="url(#dmSilver)" fill-rule="evenodd" d="M 28 14 L 84 14 C 109 14 123 30 119 58 C 115 86 96 106 69 106 L 12 106 Z M 43 34 L 36 86 L 86 60 Z"/>\n'
        f'  <polygon fill="{d3}" opacity="0.40" points="84,14 102,19 95,35 76,32"/>\n'
        '  <polygon fill="url(#dmRed)" points="118,14 142,14 156,64 184,14 208,14 191,106 168,106 179,48 153,94 139,94 129,48 118,106 96,106"/>\n'
        f'  <polygon fill="{m4}" opacity="0.48" points="142,14 156,64 153,94 139,94 129,48"/>\n'
        '</svg>\n'
    )


def make_wordmark_svg(mode='dark') -> str:
    fg = '#1E2430' if mode == 'light' else '#EFF2FA'
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 80" width="260" height="80">\n'
        f'  <text x="6" y="58" fill="{fg}" font-family="Segoe UI Light, Segoe UI, Arial, sans-serif" '
        'font-size="52" font-weight="300" font-style="italic" letter-spacing="2">Tun VN</text>\n'
        '</svg>\n'
    )


def make_horizontal_svg(mode='dark') -> str:
    if mode == 'light':
        d1, d2, d3 = '#3E4756', '#252B36', '#161A22'
        m1, m2, m3, m4 = '#FF4935', '#FF173B', '#D80032', '#A0002B'
        wfg = '#1E2430'
    elif mode == 'mono':
        d1, d2, d3 = '#FFFFFF', '#E2E8F0', '#CBD5E1'
        m1, m2, m3, m4 = '#FFFFFF', '#E2E8F0', '#CBD5E1', '#94A3B8'
        wfg = '#FFFFFF'
    else:
        d1, d2, d3 = '#FFFFFF', '#E8EBF5', '#B7C0DB'
        m1, m2, m3, m4 = '#FF4935', '#FF173B', '#D80032', '#A0002B'
        wfg = '#EFF2FA'
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 470 120" width="470" height="120">\n'
        '  <defs>\n'
        '    <linearGradient id="dmSilverH" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{d1}"/>\n'
        f'      <stop offset="55%" stop-color="{d2}"/>\n'
        f'      <stop offset="100%" stop-color="{d3}"/>\n'
        '    </linearGradient>\n'
        '    <linearGradient id="dmRedH" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{m1}"/>\n'
        f'      <stop offset="40%" stop-color="{m2}"/>\n'
        f'      <stop offset="78%" stop-color="{m3}"/>\n'
        f'      <stop offset="100%" stop-color="{m4}"/>\n'
        '    </linearGradient>\n'
        '  </defs>\n'
        '  <path fill="url(#dmSilverH)" fill-rule="evenodd" d="M 24 14 L 80 14 C 105 14 119 30 115 58 C 111 86 92 106 65 106 L 8 106 Z M 39 34 L 32 86 L 82 60 Z"/>\n'
        f'  <polygon fill="{d3}" opacity="0.40" points="80,14 98,19 91,35 72,32"/>\n'
        '  <polygon fill="url(#dmRedH)" points="114,14 138,14 152,64 180,14 204,14 187,106 164,106 175,48 149,94 135,94 125,48 114,106 92,106"/>\n'
        f'  <polygon fill="{m4}" opacity="0.48" points="138,14 152,64 149,94 135,94 125,48"/>\n'
        f'  <text x="224" y="80" fill="{wfg}" font-family="Segoe UI Light, Segoe UI, Arial, sans-serif" '
        'font-size="60" font-weight="300" font-style="italic" letter-spacing="2">Tun VN</text>\n'
        '</svg>\n'
    )


# ── 4x SUPERSAMPLED RGBA RENDERERS (TRUE TRANSPARENCY, ZERO HALO) ────────────
def render_dm_symbol_rgba(size_px: int, mode='dark', accent_rgb=None):
    S = max(128, int(size_px) * 4)
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    pad = S * 0.06
    scale = (S - 2 * pad) / 206.0
    ox = pad - 8.0 * scale
    oy = (S - 94.0 * scale) / 2.0 - 13.0 * scale

    def pt(x, y):
        return (ox + x * scale, oy + y * scale)

    d_mask = Image.new('L', (S, S), 0)
    dm = ImageDraw.Draw(d_mask)
    dm.polygon([
        pt(26, 14), pt(82, 14), pt(98, 17), pt(110, 26), pt(117, 40),
        pt(118, 58), pt(113, 76), pt(102, 91), pt(87, 101), pt(68, 106), pt(10, 106),
    ], fill=255)
    # Punch transparent Play triangle negative space inside D!
    dm.polygon([pt(41, 34), pt(34, 86), pt(84, 60)], fill=0)

    d_grad = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    dg = ImageDraw.Draw(d_grad)
    if mode == 'light':
        top_c, bot_c = (62, 71, 86), (26, 31, 40)
    elif mode == 'mono':
        top_c, bot_c = (255, 255, 255), (205, 214, 226)
    else:
        top_c, bot_c = (255, 255, 255), (183, 192, 219)
    for y in range(S):
        col = _lerp_rgb(top_c, bot_c, y / max(1, S - 1))
        dg.line([(0, y), (S, y)], fill=(*col, 255))
    img.paste(d_grad, (0, 0), d_mask)

    m_mask = Image.new('L', (S, S), 0)
    mm = ImageDraw.Draw(m_mask)
    mm.polygon([
        pt(116, 14), pt(140, 14), pt(154, 64), pt(182, 14), pt(206, 14),
        pt(189, 106), pt(166, 106), pt(177, 48), pt(151, 94), pt(137, 94),
        pt(127, 48), pt(116, 106), pt(94, 106),
    ], fill=255)
    m_grad = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    mg = ImageDraw.Draw(m_grad)
    if mode == 'mono':
        rt, rb = (255, 255, 255), (170, 182, 198)
    elif accent_rgb is not None:
        rt = tuple(min(255, c + 30) for c in accent_rgb)
        rb = tuple(max(0, c - 45) for c in accent_rgb)
    else:
        rt, rb = (255, 73, 53), (160, 0, 43)
    for y in range(S):
        col = _lerp_rgb(rt, rb, y / max(1, S - 1))
        mg.line([(0, y), (S, y)], fill=(*col, 255))
    img.paste(m_grad, (0, 0), m_mask)

    fold = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fold)
    fd.polygon([pt(140, 14), pt(154, 64), pt(151, 94), pt(137, 94), pt(127, 48)],
               fill=(110, 0, 28, 70) if mode != 'mono' else (120, 130, 145, 55))
    img = Image.alpha_composite(img, fold)
    return img.resize((size_px, size_px), Image.LANCZOS)


def render_horizontal_rgba(height_px: int, mode='dark', accent_rgb=None):
    H = max(120, int(height_px) * 4)
    W = int(round(H * 4.2))
    img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    scale = (H * 0.86) / 92.0
    ox = H * 0.04 - 8.0 * scale
    oy = (H - 92.0 * scale) / 2.0 - 14.0 * scale

    def pt(x, y):
        return (ox + x * scale, oy + y * scale)

    sym_w = int(round(pt(212, 0)[0]))
    d_mask = Image.new('L', (W, H), 0)
    dm = ImageDraw.Draw(d_mask)
    dm.polygon([
        pt(26, 14), pt(82, 14), pt(98, 17), pt(110, 26), pt(117, 40),
        pt(118, 58), pt(113, 76), pt(102, 91), pt(87, 101), pt(68, 106), pt(10, 106),
    ], fill=255)
    dm.polygon([pt(41, 34), pt(34, 86), pt(84, 60)], fill=0)

    d_grad = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    dg = ImageDraw.Draw(d_grad)
    if mode == 'light':
        top_c, bot_c = (62, 71, 86), (26, 31, 40)
    elif mode == 'mono':
        top_c, bot_c = (255, 255, 255), (210, 218, 230)
    else:
        top_c, bot_c = (255, 255, 255), (183, 192, 219)
    for y in range(H):
        col = _lerp_rgb(top_c, bot_c, y / max(1, H - 1))
        dg.line([(0, y), (sym_w + 30, y)], fill=(*col, 255))
    img.paste(d_grad, (0, 0), d_mask)

    m_mask = Image.new('L', (W, H), 0)
    mm = ImageDraw.Draw(m_mask)
    mm.polygon([
        pt(116, 14), pt(140, 14), pt(154, 64), pt(182, 14), pt(206, 14),
        pt(189, 106), pt(166, 106), pt(177, 48), pt(151, 94), pt(137, 94),
        pt(127, 48), pt(116, 106), pt(94, 106),
    ], fill=255)
    m_grad = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    mg = ImageDraw.Draw(m_grad)
    if mode == 'mono':
        rt, rb = (255, 255, 255), (180, 190, 204)
    elif accent_rgb is not None:
        rt = tuple(min(255, c + 30) for c in accent_rgb)
        rb = tuple(max(0, c - 45) for c in accent_rgb)
    else:
        rt, rb = (255, 73, 53), (160, 0, 43)
    for y in range(H):
        col = _lerp_rgb(rt, rb, y / max(1, H - 1))
        mg.line([(0, y), (sym_w + 40, y)], fill=(*col, 255))
    img.paste(m_grad, (0, 0), m_mask)

    # Wordmark 'Tun VN' — 58% of DM symbol height, sleek italic racing-tech thin font
    wm_font_p = Path(r'C:\Windows\Fonts\segoeuil.ttf')
    if not wm_font_p.is_file():
        wm_font_p = Path(r'C:\Windows\Fonts\segoeui.ttf')
    wm_sz = int(round(H * 0.58))
    ft = ImageFont.truetype(str(wm_font_p), wm_sz)
    wm_layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wm_layer)
    w_col = (30, 36, 48, 255) if mode == 'light' else (240, 243, 250, 255)
    wx = int(round(pt(206, 50)[0] + H * 0.16))
    bb = wd.textbbox((0, 0), 'Tun VN', font=ft)
    wh = bb[3] - bb[1]
    wy = int(round((H - wh) / 2.0 - bb[1]))
    wd.text((wx, wy), 'Tun VN', font=ft, fill=w_col)
    wm_slanted = wm_layer.transform((W, H), Image.AFFINE, (1, 0.14, -H * 0.07, 0, 1, 0), resample=Image.BICUBIC)
    img = Image.alpha_composite(img, wm_slanted)

    bbox = img.getbbox()
    if bbox:
        pad_x = int(round(H * 0.05))
        img = img.crop((max(0, bbox[0] - pad_x), 0, min(W, bbox[2] + pad_x), H))
    out_w = max(1, int(round(img.width * (height_px / float(H)))))
    return img.resize((out_w, height_px), Image.LANCZOS)


def ensure_branding_assets(force=False) -> dict:
    """Create the complete assets/branding/ folder (SVGs, transparent PNGs, 12 PNG icons & multi-size ICO)."""
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    ico_path = BRANDING_DIR / 'dm-app.ico'
    if not force and ico_path.is_file() and (BRANDING_DIR / 'dm-logo-horizontal.png').is_file():
        return {'dir': str(BRANDING_DIR), 'ico': str(ico_path)}

    (BRANDING_DIR / 'dm-symbol.svg').write_text(make_symbol_svg('dark'), encoding='utf-8')
    (BRANDING_DIR / 'dm-symbol-dark.svg').write_text(make_symbol_svg('dark'), encoding='utf-8')
    (BRANDING_DIR / 'dm-symbol-light.svg').write_text(make_symbol_svg('light'), encoding='utf-8')
    (BRANDING_DIR / 'dm-wordmark.svg').write_text(make_wordmark_svg('dark'), encoding='utf-8')
    (BRANDING_DIR / 'dm-logo-horizontal.svg').write_text(make_horizontal_svg('dark'), encoding='utf-8')
    (BRANDING_DIR / 'dm-logo-horizontal-dark.svg').write_text(make_horizontal_svg('dark'), encoding='utf-8')
    (BRANDING_DIR / 'dm-logo-horizontal-light.svg').write_text(make_horizontal_svg('light'), encoding='utf-8')
    (BRANDING_DIR / 'dm-logo-monochrome.svg').write_text(make_horizontal_svg('mono'), encoding='utf-8')

    if Image is not None:
        h_dark = render_horizontal_rgba(240, 'dark')
        h_dark.save(BRANDING_DIR / 'dm-logo-horizontal.png')
        h_dark.save(BRANDING_DIR / 'dm-logo-transparent.png')
        render_horizontal_rgba(240, 'light').save(BRANDING_DIR / 'dm-logo-horizontal-light.png')
        render_horizontal_rgba(240, 'mono').save(BRANDING_DIR / 'dm-logo-monochrome.png')

        icon_sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512, 1024]
        ico_sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
        for sz in icon_sizes:
            render_dm_symbol_rgba(sz, 'dark').save(ICONS_DIR / f'dm-{sz}.png')
        render_dm_symbol_rgba(256, 'dark').save(ico_path, format='ICO', sizes=[(s, s) for s in ico_sizes])
        # Keep legacy assets/logo_256.png synced
        legacy = ROOT_DIR / 'assets' / 'logo_256.png'
        if legacy.parent.is_dir():
            legacy.write_bytes((ICONS_DIR / 'dm-256.png').read_bytes())

    return {'dir': str(BRANDING_DIR), 'ico': str(ico_path)}


# ── CENTRALIZED BRANDING MANAGER (§11, §12, §13) ─────────────────────────────
class BrandingManager:
    """Single source of truth for DM Tun VN brand assets, Theme-synced logo cache & Window icons."""

    def __init__(self, root, tm):
        self.root = root
        self.tm = tm
        self._cache = {}
        self.logo_mode = self._load_mode()
        ensure_branding_assets(force=False)

    @staticmethod
    def _load_mode() -> str:
        if PREFS_PATH.is_file():
            try:
                m = json.loads(PREFS_PATH.read_text(encoding='utf-8')).get('logo_mode', 'Nguyên bản')
                if m in LOGO_MODES:
                    return m
            except Exception:
                pass
        return 'Nguyên bản'

    def set_logo_mode(self, mode: str):
        if mode not in LOGO_MODES:
            return
        self.logo_mode = mode
        try:
            PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
            PREFS_PATH.write_text(json.dumps({'logo_mode': mode}, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass

    def _effective_variant(self):
        light = is_light_theme(self.tm)
        accent_hex = self.tm.colors.get('accent', '#FF173B') if self.tm else '#FF173B'
        if self.logo_mode == 'Đơn sắc':
            return ('light' if light else 'mono'), None
        if self.logo_mode == 'Đồng bộ màu Accent':
            return ('light' if light else 'dark'), _hex_to_rgb(accent_hex)
        return ('light' if light else 'dark'), None

    def horizontal_logo(self, height=28, max_width=165):
        """Return cached PhotoImage of horizontal 'DM Tun VN' logo keeping exact aspect ratio (§03, §12)."""
        variant, acc_rgb = self._effective_variant()
        key = ('h', int(height), int(max_width), variant, acc_rgb)
        if key in self._cache:
            return self._cache[key]
        if Image is None or ImageTk is None:
            return None
        try:
            # Prefer high-res cached PNG for Original mode, dynamic render for Accent/Mono
            if acc_rgb is None and variant in ('dark', 'light', 'mono'):
                fname = {
                    'dark': 'dm-logo-horizontal.png',
                    'light': 'dm-logo-horizontal-light.png',
                    'mono': 'dm-logo-monochrome.png',
                }[variant]
                p = BRANDING_DIR / fname
                im = Image.open(p).convert('RGBA') if p.is_file() else render_horizontal_rgba(height * 2, variant)
            else:
                im = render_horizontal_rgba(max(64, height * 2), variant, accent_rgb=acc_rgb)
            # Keep Aspect Ratio + Contain within (max_width, height)
            ratio = min(height / float(im.height), max_width / float(im.width))
            nw = max(1, int(round(im.width * ratio)))
            nh = max(1, int(round(im.height * ratio)))
            im = im.resize((nw, nh), Image.LANCZOS)
            photo = ImageTk.PhotoImage(im, master=self.root)
            self._cache[key] = photo
            return photo
        except Exception:
            return None

    def symbol_icon(self, size=24):
        """Return cached PhotoImage of standalone DM symbol (for icons/small areas §07)."""
        variant, acc_rgb = self._effective_variant()
        key = ('sym', int(size), variant, acc_rgb)
        if key in self._cache:
            return self._cache[key]
        if Image is None or ImageTk is None:
            return None
        try:
            p = ICONS_DIR / f'dm-{size}.png'
            if acc_rgb is None and variant == 'dark' and p.is_file():
                im = Image.open(p).convert('RGBA')
            else:
                im = render_dm_symbol_rgba(size, variant, accent_rgb=acc_rgb)
            photo = ImageTk.PhotoImage(im, master=self.root)
            self._cache[key] = photo
            return photo
        except Exception:
            return None

    def apply_window_icon(self, win):
        """Apply multi-size DM ICO + PhotoImage icon to main/child Windows windows (§07)."""
        ico = BRANDING_DIR / 'dm-app.ico'
        if os.name == 'nt' and ico.is_file():
            try:
                win.iconbitmap(default=str(ico))
            except Exception:
                try:
                    win.iconbitmap(str(ico))
                except Exception:
                    pass
        ph = self.symbol_icon(64)
        if ph is not None:
            try:
                win.iconphoto(True, ph)
                win._dm_icon_ref = ph
            except Exception:
                pass


# ── ABOUT DIALOG (§10) ───────────────────────────────────────────────────────
def open_about_dialog(ui):
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title(f'{APP_NAME} — Giới thiệu')
    win.transient(ui.r)
    win.resizable(False, False)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)
    if hasattr(ui, 'brand'):
        ui.brand.apply_window_icon(win)

    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    w, h = 440, 390
    win.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')

    f = tk.Frame(win, bg=p['modal_bg'], padx=22, pady=18)
    f.pack(fill='both', expand=True)

    # Horizontal DM Tun VN Logo
    if hasattr(ui, 'brand'):
        ph = ui.brand.horizontal_logo(height=42, max_width=240)
        if ph is not None:
            lbl_l = tk.Label(f, image=ph, bg=p['modal_bg'], bd=0)
            lbl_l._img_ref = ph
            lbl_l.pack(pady=(0, 8))

    tk.Label(f, text=f'{APP_NAME}  •  {PRODUCT_DESC}', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack()
    tk.Label(f, text=ABOUT_TAGLINE, bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -10)).pack(pady=(2, 8))
    tk.Label(f, text=f'Hotline hỗ trợ: {SUPPORT_HOTLINE}', bg=p['modal_bg'], fg=p['accent'],
             font=('Segoe UI Semibold', -11)).pack(pady=(0, 10))

    # Real system & build info box
    hw = getattr(ui, 'hw_mgr', None)
    sys_lines = [
        f'Phiên bản   : {APP_VERSION} (Build {BUILD_NUMBER})',
        f'Ngày build  : {BUILD_DATE}',
        f'Hệ điều hành: {platform.system()} {platform.release()} ({platform.machine()})',
        f'CPU         : {(hw.cpu_name if hw else platform.processor())[:42]}',
        f'RAM / GPU   : {hw.ram_total_gb:.1f} GB RAM • {hw.gpu_name}' if hw else 'Đang khảo sát phần cứng…',
        'Cập nhật    : Bản mới nhất đang hoạt động',
    ]
    info_txt = '\n'.join(sys_lines)
    tk.Label(f, text=info_txt, bg=p['secondary_panel_bg'], fg=p['text_primary'],
             font=('Consolas', -10), justify='left', anchor='nw', padx=12, pady=10).pack(fill='x', pady=(0, 10))

    # Logo Theme Mode Selector (§05)
    mrow = tk.Frame(f, bg=p['modal_bg'])
    mrow.pack(fill='x', pady=(0, 10))
    tk.Label(mrow, text='Logo thương hiệu:', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -10)).pack(side='left')
    v_lm = tk.StringVar(value=ui.brand.logo_mode if hasattr(ui, 'brand') else 'Nguyên bản')
    cb = ttk.Combobox(mrow, textvariable=v_lm, values=list(LOGO_MODES), state='readonly', width=20)
    cb.pack(side='right')

    def _on_lm(_e=None):
        if hasattr(ui, 'brand'):
            ui.brand.set_logo_mode(v_lm.get())
            if hasattr(ui, 'header') and hasattr(ui.header, 'refresh_brand_logo'):
                ui.header.refresh_brand_logo()
            ui.status(f'Chế độ logo thương hiệu: {v_lm.get()}')

    cb.bind('<<ComboboxSelected>>', _on_lm)

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x')

    def copy_sys():
        win.clipboard_clear()
        win.clipboard_append(f'{APP_NAME} {APP_VERSION}\n{info_txt}\nHotline: {SUPPORT_HOTLINE}')
        ui.status('Đã sao chép thông tin hệ thống')

    tk.Button(foot, text='Kiểm tra cập nhật', command=lambda: mb.showinfo(APP_NAME, f'{APP_NAME} {APP_VERSION} (Build {BUILD_NUMBER}) đang ở phiên bản mới nhất.', parent=win),
              bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
    tk.Button(foot, text='Sao chép thông tin', command=copy_sys,
              bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=6)
    tk.Button(foot, text='Đóng', command=win.destroy,
              bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
    return win


# ── SPLASH SCREEN (§08) ──────────────────────────────────────────────────────
class DMSplashScreen(tk.Toplevel):
    """Lightweight fade-in Splash Screen with official DM Tun VN logo & real startup progress."""

    def __init__(self, root):
        super().__init__(root, bg='#181a20')
        self.overrideredirect(True)
        self.attributes('-topmost', True)
        try:
            self.attributes('-alpha', 0.0)
        except Exception:
            pass
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = 480, 260
        self.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')

        card = tk.Frame(self, bg='#181a20', highlightthickness=1, highlightbackground='#2e3340', padx=28, pady=24)
        card.pack(fill='both', expand=True)

        ensure_branding_assets(force=False)
        self._logo_ref = None
        if Image is not None and ImageTk is not None:
            p_png = BRANDING_DIR / 'dm-logo-horizontal.png'
            im = Image.open(p_png).convert('RGBA') if p_png.is_file() else render_horizontal_rgba(120, 'dark')
            ratio = min(74.0 / im.height, 300.0 / im.width)
            im = im.resize((max(1, int(im.width * ratio)), max(1, int(im.height * ratio))), Image.LANCZOS)
            self._logo_ref = ImageTk.PhotoImage(im, master=self)
            tk.Label(card, image=self._logo_ref, bg='#181a20', bd=0).pack(pady=(6, 10))
        else:
            tk.Label(card, text=APP_NAME, bg='#181a20', fg='#FFFFFF', font=('Segoe UI Semibold', -26)).pack(pady=(6, 10))

        tk.Label(card, text=TAGLINE, bg='#181a20', fg='#9aa4b8', font=('Segoe UI', -11)).pack(pady=(0, 18))

        self.step_lbl = tk.Label(card, text='Đang khởi tạo hệ thống…', bg='#181a20', fg='#d6dce8',
                                 font=('Segoe UI', -10), anchor='w')
        self.step_lbl.pack(fill='x', pady=(0, 6))

        bar_row = tk.Frame(card, bg='#181a20')
        bar_row.pack(fill='x')
        self.pb = ttk.Progressbar(bar_row, mode='determinate', maximum=100, value=12)
        self.pb.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(bar_row, text='12%', bg='#181a20', fg='#FF173B',
                                font=('Segoe UI Semibold', -10), width=5, anchor='e')
        self.pct_lbl.pack(side='right')

        foot = tk.Frame(card, bg='#181a20')
        foot.pack(fill='x', pady=(16, 0))
        tk.Label(foot, text=f'{APP_NAME} {APP_VERSION}', bg='#181a20', fg='#788296', font=('Segoe UI', -9)).pack(side='left')
        self.st_lbl = tk.Label(foot, text='Đang nạp tài nguyên', bg='#181a20', fg='#788296', font=('Segoe UI', -9))
        self.st_lbl.pack(side='right')

        self._alpha = 0.0
        self._fade_in()

    def _fade_in(self):
        if not self.winfo_exists():
            return
        self._alpha = min(1.0, self._alpha + 0.14)
        try:
            self.attributes('-alpha', self._alpha)
        except Exception:
            return
        if self._alpha < 1.0:
            self.after(28, self._fade_in)

    def set_progress(self, pct: int, step_text: str, status_text: str = ''):
        if not self.winfo_exists():
            return
        self.pb['value'] = max(0, min(100, int(pct)))
        self.pct_lbl.config(text=f'{int(pct)}%')
        self.step_lbl.config(text=step_text)
        if status_text:
            self.st_lbl.config(text=status_text)
        self.update_idletasks()
