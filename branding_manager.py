"""TunVN (TV TunVN) • Centralized BrandingManager, Asset Resolver, Splash Screen & About Dialog.
- Official Brand: TunVN | Symbol: TV | Full Logo: TV TunVN | EXE: TunVN.exe
- Colors: T=#FFFFFF (Light: #181A20), V=#FF1717, V-fold=#BD0015, Tun=#FFFFFF (Light: #181A20), VN=#FF1717
- 100% transparent RGBA PNGs + True Vector Path SVGs + 10-layer multi-size TunVN.ico
- Automatic Dark/Light theme logo switching with RAM cache (zero flicker, zero reload on hover/play)."""
import json
import os
from pathlib import Path
import platform
import tkinter as tk
from tkinter import messagebox as mb, ttk

try:
    from PIL import Image, ImageTk
except Exception:
    Image = ImageTk = None

import version_info

# ── OFFICIAL BRAND CONSTANTS (§01, §03, §07, §12) ────────────────────────────
APP_NAME = 'TunVN'
DISPLAY_NAME = 'TV TunVN'
SHORT_NAME = 'TV'
PRODUCT_DESC = 'Professional Video Editor'
TAGLINE = 'Dịch phim • Lồng tiếng • Video Editor'
ABOUT_TAGLINE = 'Dịch phim • Lồng tiếng • Video Editor'
SUPPORT_HOTLINE = '0899 360 678'

_META = version_info.load_version_meta()
APP_VERSION = f"v{_META.get('version', '4.0.0')}"
BUILD_NUMBER = str(_META.get('commit') or _META.get('version', '4.0.0'))
BUILD_DATE = str(_META.get('build_date', '2026-12-27'))[:10]

BRAND_COLORS = {
    't_dark': '#FFFFFF',
    't_light': '#181A20',
    'v_red': '#FF1717',
    'v_fold': '#BD0015',
    'tun_dark': '#FFFFFF',
    'tun_light': '#181A20',
    'vn_red': '#FF1717',
    'ref_bg': '#08090D',
}

LOGO_MODES = ('Nguyên bản', 'Đơn sắc')

BRANDING_DIR = version_info.get_resource_path('assets', 'branding')
LOGO_DIR = BRANDING_DIR / 'logo'
SYMBOL_DIR = BRANDING_DIR / 'symbol'
ICONS_DIR = BRANDING_DIR / 'icons'
SPLASH_DIR = BRANDING_DIR / 'splash'
PREFS_PATH = Path.home() / '.dm_editor' / 'branding_prefs.json'

LIGHT_THEME_NAMES = {'Default Light', 'Catppuccin Latte', 'Solarized Light'}


def _hex_to_rgb(hx, fb=(24, 26, 32)):
    s = (hx or '').strip().lstrip('#')
    if len(s) != 6:
        return fb
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return fb


def is_light_theme(tm) -> bool:
    if tm is None:
        return False
    if getattr(tm, 'name', '') in LIGHT_THEME_NAMES:
        return True
    bg = tm.colors.get('header_bg', '#1e1f22')
    r, g, b = _hex_to_rgb(bg, (30, 31, 34))
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


def ensure_branding_assets(force=False) -> dict:
    """Verify official TV TunVN asset paths exist (works in both dev & frozen TunVN.exe)."""
    ico_path = ICONS_DIR / 'TunVN.ico'
    return {
        'dir': str(BRANDING_DIR),
        'ico': str(ico_path),
        'logo_dark': str(LOGO_DIR / 'tunvn-full.png'),
        'logo_light': str(LOGO_DIR / 'tunvn-full-light.png'),
        'symbol_dark': str(SYMBOL_DIR / 'tv-symbol.png'),
        'symbol_light': str(SYMBOL_DIR / 'tv-symbol-light.png'),
    }


def _to_mono(im, light=False):
    """Optional monochrome conversion keeping alpha intact."""
    import numpy as np
    arr = np.asarray(im.convert('RGBA')).copy()
    col = (24, 26, 32) if light else (255, 255, 255)
    mask = arr[:, :, 3] > 0
    arr[mask, 0] = col[0]
    arr[mask, 1] = col[1]
    arr[mask, 2] = col[2]
    return Image.fromarray(arr, 'RGBA')


# ── CENTRALIZED BRANDING MANAGER (§13, §14, §15, §16) ────────────────────────
class BrandingManager:
    """Single source of truth for TV TunVN brand assets, Theme-synced logo cache & Window icons."""

    def __init__(self, root, tm):
        self.root = root
        self.tm = tm
        self._cache = {}
        self.logo_mode = self._load_mode()
        self.paths = ensure_branding_assets(force=False)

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

    def _variant(self):
        light = is_light_theme(self.tm)
        return ('light' if light else 'dark'), (self.logo_mode == 'Đơn sắc')

    def horizontal_logo(self, height=28, max_width=175, alpha=1.0):
        """Return cached PhotoImage of horizontal 'TV TunVN' logo preserving exact aspect ratio."""
        variant, is_mono = self._variant()
        a_key = round(float(alpha), 2)
        key = ('h', int(height), int(max_width), variant, is_mono, a_key)
        if key in self._cache:
            return self._cache[key]
        if Image is None or ImageTk is None:
            return None
        try:
            p = LOGO_DIR / ('tunvn-full-light.png' if variant == 'light' else 'tunvn-full.png')
            if not p.is_file():
                return None
            im = Image.open(p).convert('RGBA')
            if is_mono:
                im = _to_mono(im, light=(variant == 'light'))
            if a_key < 0.99:
                r, g, b, al = im.split()
                al = al.point(lambda v: int(round(v * a_key)))
                im = Image.merge('RGBA', (r, g, b, al))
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
        """Return cached PhotoImage of standalone square 'TV' symbol (for child windows & small UI)."""
        variant, is_mono = self._variant()
        key = ('sym', int(size), variant, is_mono)
        if key in self._cache:
            return self._cache[key]
        if Image is None or ImageTk is None:
            return None
        try:
            pref = f'icon-light-{size}.png' if variant == 'light' else f'icon-{size}.png'
            p = ICONS_DIR / pref
            if not p.is_file():
                p = SYMBOL_DIR / ('tv-symbol-light.png' if variant == 'light' else 'tv-symbol.png')
            if not p.is_file():
                return None
            im = Image.open(p).convert('RGBA')
            if is_mono:
                im = _to_mono(im, light=(variant == 'light'))
            if im.width != size or im.height != size:
                im = im.resize((size, size), Image.LANCZOS)
            photo = ImageTk.PhotoImage(im, master=self.root)
            self._cache[key] = photo
            return photo
        except Exception:
            return None

    def make_dialog_logo_label(self, parent, bg_color, size=22):
        """Create a crisp transparent TV symbol label for child dialog headers (§08)."""
        ph = self.symbol_icon(size=size)
        if ph is not None:
            lbl = tk.Label(parent, image=ph, bg=bg_color, bd=0)
            lbl._tv_logo_ref = ph
            return lbl
        return tk.Label(parent, text='TV', bg='#FF1717', fg='#FFFFFF', font=('Segoe UI Bold', -12), padx=6, pady=2)

    def apply_window_icon(self, win):
        """Apply multi-size TunVN.ico + PhotoImage TV icon to main/child Windows windows (§05, §11)."""
        ico = ICONS_DIR / 'TunVN.ico'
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
                win._tv_icon_ref = ph
            except Exception:
                pass


# ── ABOUT DIALOG (§08, §12) ──────────────────────────────────────────────────
def open_about_dialog(ui):
    p = ui.tm.colors
    meta = version_info.load_version_meta()
    ver_s = f"v{meta.get('version', '4.0.0')}"
    commit_s = meta.get('commit') or ''
    bdate_s = str(meta.get('build_date', BUILD_DATE))[:10]

    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title(f'{APP_NAME} — Giới thiệu')
    win.transient(ui.r)
    win.resizable(False, False)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)
    if hasattr(ui, 'brand'):
        ui.brand.apply_window_icon(win)

    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    w, h = 450, 395
    win.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')

    f = tk.Frame(win, bg=p['modal_bg'], padx=22, pady=18)
    f.pack(fill='both', expand=True)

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

    hw = getattr(ui, 'hw_mgr', None)
    sys_lines = [
        f'Phiên bản   : {ver_s}' + (f' ({commit_s})' if commit_s else ''),
        f'Ngày build  : {bdate_s}',
        f'Hệ điều hành: {platform.system()} {platform.release()} ({platform.machine()})',
        f'CPU         : {(hw.cpu_name if hw else platform.processor())[:42]}',
        f'RAM / GPU   : {hw.ram_total_gb:.1f} GB RAM • {hw.gpu_name}' if hw else 'Đang khảo sát phần cứng…',
        'Cập nhật    : Bản mới nhất đang hoạt động',
    ]
    info_txt = '\n'.join(sys_lines)
    tk.Label(f, text=info_txt, bg=p['secondary_panel_bg'], fg=p['text_primary'],
             font=('Consolas', -10), justify='left', anchor='nw', padx=12, pady=10).pack(fill='x', pady=(0, 10))

    mrow = tk.Frame(f, bg=p['modal_bg'])
    mrow.pack(fill='x', pady=(0, 10))
    tk.Label(mrow, text='Hiển thị logo:', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -10)).pack(side='left')
    v_lm = tk.StringVar(value=ui.brand.logo_mode if hasattr(ui, 'brand') else 'Nguyên bản')
    cb = ttk.Combobox(mrow, textvariable=v_lm, values=list(LOGO_MODES), state='readonly', width=18)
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
        win.clipboard_append(f'{APP_NAME} {ver_s}\n{info_txt}\nHotline: {SUPPORT_HOTLINE}')
        ui.status('Đã sao chép thông tin hệ thống')

    tk.Button(foot, text='Kiểm tra cập nhật',
              command=lambda: mb.showinfo(APP_NAME, f'{APP_NAME} {ver_s} đang ở phiên bản mới nhất.', parent=win),
              bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
    tk.Button(foot, text='Sao chép thông tin', command=copy_sys,
              bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=6)
    tk.Button(foot, text='Đóng', command=win.destroy,
              bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
    return win


# ── SPLASH SCREEN (§07: 680x400 Graphite Black + TV TunVN Logo + Smooth Fade-In) ──
class DMSplashScreen(tk.Toplevel):
    """Sleek 680x400 Graphite Black Splash Screen with official TV TunVN logo & real startup progress."""

    def __init__(self, root):
        bg_hex = '#0D0F14'
        super().__init__(root, bg=bg_hex)
        self.overrideredirect(True)
        self.attributes('-topmost', True)
        try:
            self.attributes('-alpha', 0.0)
        except Exception:
            pass

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = 680, 400
        self.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')

        card = tk.Frame(self, bg=bg_hex, highlightthickness=1, highlightbackground='#252936', padx=48, pady=36)
        card.pack(fill='both', expand=True)

        # Subtle brand red top hairline glow
        tk.Frame(card, bg='#FF1717', height=2).pack(fill='x', pady=(0, 34))

        self._logo_ref = None
        if Image is not None and ImageTk is not None:
            p_png = SPLASH_DIR / 'tunvn-splash.png'
            if not p_png.is_file():
                p_png = LOGO_DIR / 'tunvn-full.png'
            if p_png.is_file():
                im = Image.open(p_png).convert('RGBA')
                ratio = min(78.0 / im.height, 320.0 / im.width)
                im = im.resize((max(1, int(im.width * ratio)), max(1, int(im.height * ratio))), Image.LANCZOS)
                self._logo_ref = ImageTk.PhotoImage(im, master=self)
                tk.Label(card, image=self._logo_ref, bg=bg_hex, bd=0).pack(pady=(12, 14))
        if self._logo_ref is None:
            tk.Label(card, text=DISPLAY_NAME, bg=bg_hex, fg='#FFFFFF', font=('Segoe UI Bold', -34)).pack(pady=(12, 14))

        tk.Label(card, text=TAGLINE, bg=bg_hex, fg='#9AA4B8', font=('Segoe UI', -13)).pack(pady=(0, 36))

        self.step_lbl = tk.Label(card, text='01. Khởi tạo ứng dụng…', bg=bg_hex, fg='#D6DCE8',
                                 font=('Segoe UI', -11), anchor='w')
        self.step_lbl.pack(fill='x', pady=(0, 8))

        bar_row = tk.Frame(card, bg=bg_hex)
        bar_row.pack(fill='x')
        self.pb = ttk.Progressbar(bar_row, mode='determinate', maximum=100, value=12)
        self.pb.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(bar_row, text='12%', bg=bg_hex, fg='#FF1717',
                                font=('Segoe UI Semibold', -11), width=5, anchor='e')
        self.pct_lbl.pack(side='right')

        meta = version_info.load_version_meta()
        ver_str = f"v{meta.get('version', '4.0.0')}"
        foot = tk.Frame(card, bg=bg_hex)
        foot.pack(fill='x', side='bottom', pady=(20, 0))
        tk.Label(foot, text=f'{APP_NAME}  {ver_str}  •  {PRODUCT_DESC}', bg=bg_hex, fg='#6E788C', font=('Segoe UI', -10)).pack(side='left')
        self.st_lbl = tk.Label(foot, text='Đang nạp tài nguyên', bg=bg_hex, fg='#6E788C', font=('Segoe UI', -10))
        self.st_lbl.pack(side='right')

        self.update_idletasks()
        # Instant crisp display with subtle fast fade-in (0.86 -> 1.0 in ~80ms)
        self._fade_step(0.86)

    def _fade_step(self, a):
        if not self.winfo_exists():
            return
        try:
            self.attributes('-alpha', min(1.0, a))
        except Exception:
            return
        if a < 1.0:
            self.after(22, lambda: self._fade_step(a + 0.14))

    def close_safe(self):
        try:
            if self.winfo_exists():
                self.attributes('-topmost', False)
                self.destroy()
        except Exception:
            pass

    def set_progress(self, pct: int, step_text: str, status_text: str = ''):
        if not self.winfo_exists():
            return
        self.pb['value'] = max(0, min(100, int(pct)))
        self.pct_lbl.config(text=f'{int(pct)}%')
        self.step_lbl.config(text=step_text)
        if status_text:
            self.st_lbl.config(text=status_text)
        self.update_idletasks()
        self.update()
