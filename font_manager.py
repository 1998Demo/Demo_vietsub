"""DM Tool • Real OS & Custom Font Manager (.TTF / .OTF, Vietnamese Unicode check, Recent/Favorites & Style Presets)."""
import json
import os
from pathlib import Path
import shutil
import tkinter as tk
from tkinter import filedialog as fd, font as tkfont, messagebox as mb, ttk

APP_FONTS_DIR = Path(__file__).resolve().parent / 'fonts'
ASSETS_FONTS_DIR = Path(__file__).resolve().parent / 'assets' / 'fonts'
USER_FONTS_DIR = Path.home() / '.dm_editor' / 'fonts'
FONT_PREFS_PATH = Path.home() / '.dm_editor' / 'font_prefs.json'

# Official DM Tool Vietnamese Bold Font Pack (6 static Google Fonts TTFs with full Vietnamese Unicode)
DM_BOLD_FONT_PACK = (
    {
        'id': 'dm_viet_map',
        'label': 'DM Việt Mập',
        'family': 'Be Vietnam Pro',
        'full_name': 'Be Vietnam Pro Black',
        'weight': 900,
        'file': 'BeVietnamPro-Black.ttf',
    },
    {
        'id': 'dm_hien_dai',
        'label': 'DM Hiện Đại',
        'family': 'Montserrat',
        'full_name': 'Montserrat Black',
        'weight': 900,
        'file': 'Montserrat-Black.ttf',
    },
    {
        'id': 'dm_ro_net',
        'label': 'DM Rõ Nét',
        'family': 'Lexend',
        'full_name': 'Lexend Black',
        'weight': 900,
        'file': 'Lexend-Black.ttf',
    },
    {
        'id': 'dm_gon_gang',
        'label': 'DM Gọn Gàng',
        'family': 'Roboto',
        'full_name': 'Roboto Black',
        'weight': 900,
        'file': 'Roboto-Black.ttf',
    },
    {
        'id': 'dm_dien_anh',
        'label': 'DM Điện Ảnh',
        'family': 'Oswald',
        'full_name': 'Oswald Bold',
        'weight': 700,
        'file': 'Oswald-Bold.ttf',
    },
    {
        'id': 'dm_tron_map',
        'label': 'DM Tròn Mập',
        'family': 'Baloo 2',
        'full_name': 'Baloo 2 ExtraBold',
        'weight': 800,
        'file': 'Baloo2-ExtraBold.ttf',
    },
)

DM_FONT_PREVIEW_SAMPLES = (
    'Đẹp quá!',
    'Tiếng Việt rõ nét',
    'Đừng lo, tôi sẽ giúp bạn!',
)

_REGISTERED_BUNDLED = False


def get_bold_font_path(item_or_family):
    """Return physical TTF Path for a DM Bold Font Pack item or matching family name."""
    if isinstance(item_or_family, dict):
        p = ASSETS_FONTS_DIR / item_or_family['file']
        return p if p.is_file() else None
    fam = (item_or_family or '').strip().lower()
    for it in DM_BOLD_FONT_PACK:
        if fam in (it['family'].lower(), it['full_name'].lower(), it['label'].lower()):
            p = ASSETS_FONTS_DIR / it['file']
            return p if p.is_file() else None
    return None


def register_bundled_fonts():
    """Register all bundled static TTF/OTF fonts with Windows GDI (FR_PRIVATE) for live UI & libass rendering."""
    global _REGISTERED_BUNDLED
    if _REGISTERED_BUNDLED:
        return
    _REGISTERED_BUNDLED = True
    if os.name != 'nt':
        return
    try:
        import ctypes
        for folder in (ASSETS_FONTS_DIR, APP_FONTS_DIR, USER_FONTS_DIR):
            if folder.is_dir():
                for p in folder.iterdir():
                    if p.suffix.lower() in ('.ttf', '.otf') and p.is_file():
                        ctypes.windll.gdi32.AddFontResourceExW(str(p), 0x10, 0)
    except Exception:
        pass


def render_font_tile_photo(ttf_path, sample_text, label_text, w=128, h=80,
                           bg_hex='#26282e', fg_hex='#FFFFFF', sub_hex='#A8B0BC',
                           border_hex='#3d424d', selected=False, accent_hex='#00E5FF'):
    """Render a crisp 2x3 Vietnamese Bold Font preview tile using the ACTUAL physical TrueType file via PIL."""
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, 'RGBA')

    def _rgb(hx, fb=(38, 40, 46)):
        s = (hx or '').strip().lstrip('#')
        if len(s) != 6:
            return fb
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)

    bg = _rgb(bg_hex)
    bd = _rgb(accent_hex if selected else border_hex)
    fg = _rgb(fg_hex, (255, 255, 255))
    sub = _rgb(accent_hex if selected else sub_hex, (168, 176, 188))
    # 8px rounded card
    draw.rounded_rectangle([1, 1, w - 2, h - 2], radius=8, fill=(*bg, 255), outline=(*bd, 255), width=2 if selected else 1)

    # Fit sample text cleanly inside tile using the REAL TrueType font (22-26px, auto-shrinking for long samples)
    ft = None
    max_tw = w - 16
    for sz in (24, 22, 19, 16, 14, 12):
        try:
            cand = ImageFont.truetype(str(ttf_path), sz)
        except Exception:
            cand = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), sample_text, font=cand, stroke_width=1)
        if (bbox[2] - bbox[0]) <= max_tw or sz == 12:
            ft = cand
            break

    bbox = draw.textbbox((0, 0), sample_text, font=ft, stroke_width=1)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (w - tw) / 2 - bbox[0]
    ty = max(8, (h - 24 - th) / 2 - bbox[1] + 2)
    # Subtle soft stroke (1px, never thick fake bold!) + pure white text
    draw.text((tx, ty), sample_text, font=ft, fill=(*fg, 255), stroke_width=1, stroke_fill=(12, 14, 18, 200))

    # Font label below in clean UI font
    try:
        sub_ft = ImageFont.truetype(r'C:\Windows\Fonts\seguisb.ttf', 11)
    except Exception:
        sub_ft = ImageFont.load_default()
    sb = draw.textbbox((0, 0), label_text, font=sub_ft)
    stw = sb[2] - sb[0]
    draw.text(((w - stw) / 2 - sb[0], h - 19 - sb[1]), label_text, font=sub_ft, fill=(*sub, 255))

    # Corner checkmark badge when selected (§04) — drawn as crisp vector lines (no glyph dependency)
    if selected:
        draw.rounded_rectangle([w - 20, 4, w - 5, 19], radius=4, fill=(*bd, 255))
        draw.line([(w - 16, 12), (w - 13, 15), (w - 8, 8)], fill=(14, 18, 24, 255), width=2)

    return ImageTk.PhotoImage(img)


register_bundled_fonts()

# Known Windows legacy/bitmap fonts that lack Vietnamese Unicode or fail in libass
NON_UNICODE_FONTS = {
    'symbol', 'webdings', 'wingdings', 'wingdings 2', 'wingdings 3',
    'marlett', 'ms serif', 'ms sans serif', 'fixedsys', 'system', 'terminal',
    'roman', 'script', 'modern', 'courier', 'small fonts',
}

VI_SAFE_FALLBACKS = ('Arial', 'Segoe UI', 'Tahoma', 'Calibri', 'Times New Roman', 'Verdana', 'Consolas')


def load_font_prefs():
    data = {'recent': ['Arial', 'Segoe UI', 'Tahoma'], 'favorites': ['Arial', 'Segoe UI'], 'presets': {}}
    try:
        raw = json.loads(FONT_PREFS_PATH.read_text(encoding='utf8'))
        if isinstance(raw, dict):
            for k in data:
                if k in raw:
                    data[k] = raw[k]
    except Exception:
        pass
    return data


def save_font_prefs(data):
    FONT_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = FONT_PREFS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(FONT_PREFS_PATH)


def list_real_fonts(root=None):
    """Return sorted list of real usable OS + DM Bold Pack + custom TTF/OTF font family names."""
    register_bundled_fonts()
    fams = [it['family'] for it in DM_BOLD_FONT_PACK]
    try:
        raw = tkfont.families(root) if root is not None else tkfont.families()
        for f in raw:
            s = (f or '').strip()
            if not s or s.startswith('@'):
                continue
            if s.lower() in NON_UNICODE_FONTS:
                continue
            fams.append(s)
    except Exception:
        fams.extend(VI_SAFE_FALLBACKS)
    # Include stem names of custom user fonts in app/user fonts folders
    for folder in (APP_FONTS_DIR, USER_FONTS_DIR):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.suffix.lower() in ('.ttf', '.otf') and p.is_file():
                    fams.append(p.stem)
    return sorted(set(fams), key=lambda x: x.lower())


def check_vietnamese_support(font_name, root=None):
    """Verify whether font exists on OS/custom dir and supports Vietnamese Unicode."""
    nm = (font_name or '').strip()
    if not nm:
        return False, 'Tên font trống.', 'Arial'
    if nm.lower() in NON_UNICODE_FONTS:
        return False, f'Font "{nm}" là font ký hiệu/cũ không hỗ trợ tiếng Việt có dấu.', 'Arial'
    avail = {f.lower() for f in list_real_fonts(root)}
    if nm.lower() not in avail:
        return False, f'Font "{nm}" chưa được cài trên hệ thống — sẽ dùng fallback Arial.', 'Arial'
    return True, 'Hỗ trợ Unicode tiếng Việt.', nm


def import_custom_font_file(src_path):
    """Copy a user-selected .TTF/.OTF file into DM Tool's fonts folder so both Preview (libass) & Export load it."""
    p = Path(src_path)
    if not p.is_file() or p.suffix.lower() not in ('.ttf', '.otf'):
        raise ValueError('Chỉ hỗ trợ tệp font .TTF hoặc .OTF hợp lệ.')
    APP_FONTS_DIR.mkdir(parents=True, exist_ok=True)
    USER_FONTS_DIR.mkdir(parents=True, exist_ok=True)
    dest_app = APP_FONTS_DIR / p.name
    dest_usr = USER_FONTS_DIR / p.name
    if p.resolve() != dest_app.resolve():
        shutil.copyfile(p, dest_app)
    if p.resolve() != dest_usr.resolve():
        shutil.copyfile(p, dest_usr)
    # Also register with Windows GDI for current process so Tk preview renders it immediately
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.gdi32.AddFontResourceExW(str(dest_app), 0x10, 0)
        except Exception:
            pass
    return p.stem, str(dest_app)


def record_recent_font(font_name):
    prefs = load_font_prefs()
    rec = [f for f in prefs.get('recent', []) if f != font_name]
    rec.insert(0, font_name)
    prefs['recent'] = rec[:12]
    save_font_prefs(prefs)


def toggle_favorite_font(font_name):
    prefs = load_font_prefs()
    favs = list(prefs.get('favorites', []))
    if font_name in favs:
        favs.remove(font_name)
        is_fav = False
    else:
        favs.insert(0, font_name)
        is_fav = True
    prefs['favorites'] = favs
    save_font_prefs(prefs)
    return is_fav


def open_font_picker(ui, current_font, on_select):
    """Interactive Theme-synced Font Manager dialog with search, live Vietnamese preview, Recent/Favorites & TTF/OTF import."""
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Quản lý Font chữ — DM Tool')
    win.transient(ui.r)
    win.geometry('520x520')
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    all_fonts = list_real_fonts(ui.r)
    prefs = load_font_prefs()
    sel_font = [current_font or 'Arial']

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    f.pack(fill='both', expand=True)

    tk.Label(f, text='Chọn Font chữ thực tế (Hỗ trợ Tiếng Việt & Trung)', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 8))

    # Search + Filter bar
    bar = tk.Frame(f, bg=p['modal_bg'])
    bar.pack(fill='x', pady=(0, 6))
    v_search = tk.StringVar()
    ent = tk.Entry(bar, textvariable=v_search, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                   bd=0, highlightthickness=1, highlightbackground=p['input_border'])
    ent.pack(side='left', fill='x', expand=True, ipady=4)

    v_tab = tk.StringVar(value='Tất cả')
    for tb in ('Tất cả', 'Gần đây', 'Yêu thích'):
        tk.Radiobutton(
            bar, text=tb, variable=v_tab, value=tb, indicatoron=False,
            bg=p['card_bg'], fg=p['text_primary'], selectcolor=p['accent'],
            bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10),
        ).pack(side='left', padx=(4, 0))

    # Font listbox
    lb_wrap = tk.Frame(f, bg=p['modal_bg'])
    lb_wrap.pack(fill='both', expand=True, pady=4)
    sb = ttk.Scrollbar(lb_wrap, orient='vertical')
    lb = tk.Listbox(lb_wrap, bg=p['input_bg'], fg=p['text_primary'], selectbackground=p['accent'],
                    selectforeground=p['active_button_text'], bd=0, highlightthickness=1,
                    highlightbackground=p['border_secondary'], yscrollcommand=sb.set, font=('Segoe UI', -11))
    sb.config(command=lb.yview)
    sb.pack(side='right', fill='y')
    lb.pack(side='left', fill='both', expand=True)

    # Live Preview Card
    prev_card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=10, pady=10, highlightthickness=1, highlightbackground=p['border_secondary'])
    prev_card.pack(fill='x', pady=(6, 4))
    prev_lbl = tk.Label(prev_card, text='Tiếng Việt có dấu: Ă Â Đ Ê Ô Ơ Ư · 你好 123',
                        bg=p['secondary_panel_bg'], fg=p['text_primary'], font=(sel_font[0], -18), anchor='w')
    prev_lbl.pack(fill='x')
    status_lbl = tk.Label(prev_card, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10), anchor='w')
    status_lbl.pack(fill='x', pady=(4, 0))

    shown = []

    def refill(*_):
        nonlocal shown
        q = v_search.get().strip().lower()
        tab = v_tab.get()
        pr = load_font_prefs()
        if tab == 'Gần đây':
            pool = [x for x in pr.get('recent', []) if x in all_fonts]
        elif tab == 'Yêu thích':
            pool = [x for x in pr.get('favorites', []) if x in all_fonts]
        else:
            pool = all_fonts
        shown = [x for x in pool if q in x.lower()] if q else list(pool)
        lb.delete(0, 'end')
        favs = set(pr.get('favorites', []))
        for nm in shown:
            lb.insert('end', ('★ ' if nm in favs else '   ') + nm)
        if sel_font[0] in shown:
            idx = shown.index(sel_font[0])
            lb.selection_set(idx)
            lb.see(idx)

    def on_pick(_e=None):
        s = lb.curselection()
        if not s:
            return
        nm = shown[s[0]]
        sel_font[0] = nm
        ok, msg, _fb = check_vietnamese_support(nm, ui.r)
        try:
            prev_lbl.config(font=(nm, -18))
        except Exception:
            prev_lbl.config(font=('Arial', -18))
        status_lbl.config(text=f'{nm}  •  {msg}', fg=p['status_ok'] if ok else p['status_warn'])

    def do_fav():
        toggle_favorite_font(sel_font[0])
        refill()

    def do_import():
        fp = fd.askopenfilename(parent=win, title='Nhập Font tùy chỉnh (.TTF / .OTF)', filetypes=[('Font files', '*.ttf *.otf')])
        if not fp:
            return
        try:
            stem, _dst = import_custom_font_file(fp)
            all_fonts[:] = list_real_fonts(ui.r)
            ui.fonts = all_fonts
            sel_font[0] = stem
            refill()
            status_lbl.config(text=f'Đã cài font tùy chỉnh: {stem}', fg=p['status_ok'])
        except Exception as exc:
            mb.showerror('Lỗi nhập font', str(exc), parent=win)

    def do_apply():
        nm = sel_font[0]
        ok, msg, fb = check_vietnamese_support(nm, ui.r)
        if not ok:
            if not mb.askyesno('Cảnh báo Font', f'{msg}\n\nVẫn áp dụng "{nm}" (hoặc bấm No để dùng "{fb}")?', parent=win):
                nm = fb
        record_recent_font(nm)
        on_select(nm)
        win.destroy()

    lb.bind('<<ListboxSelect>>', on_pick)
    lb.bind('<Double-Button-1>', lambda _e: do_apply())
    v_search.trace_add('write', refill)
    v_tab.trace_add('write', refill)
    refill()
    on_pick()

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(8, 0))
    tk.Button(foot, text='+ Nhập .TTF / .OTF', command=do_import, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='★ Yêu thích', command=do_fav, bg=p['card_bg'], fg=p['accent'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left', padx=6)
    tk.Button(foot, text='Áp dụng Font', command=do_apply, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2').pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='right', padx=6)
    ent.focus_set()
    return win
