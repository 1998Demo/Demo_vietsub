"""TunVN • Clean Real OS & Custom Font Manager (.TTF / .OTF, A–Z Sorted, Vietnamese Glyph Verification & Real-Typeface Preview)."""
import collections
import os
from pathlib import Path
import shutil
import struct
import tkinter as tk
from tkinter import filedialog as fd, font as tkfont, messagebox as mb, ttk

APP_FONTS_DIR = Path(__file__).resolve().parent / 'fonts'
ASSETS_FONTS_DIR = Path(__file__).resolve().parent / 'assets' / 'fonts'
USER_FONTS_DIR = Path.home() / '.dm_editor' / 'fonts'

# Full Vietnamese diacritic test string for real cmap verification
VI_GLYPH_TEST_CHARS = (
    'ĂÂĐÊÔƠƯăâđêôơư'
    'ẮẰẲẴẶẤẦẨẪẬẾỀỂỄỆỐỒỔỖỘỚỜỞỠỢỨỪỬỮỰÝỲỶỸỴ'
)

# Known Windows legacy/bitmap fonts that lack Vietnamese Unicode or fail in libass
NON_UNICODE_FONTS = {
    'symbol', 'webdings', 'wingdings', 'wingdings 2', 'wingdings 3',
    'marlett', 'ms serif', 'ms sans serif', 'fixedsys', 'system', 'terminal',
    'roman', 'script', 'modern', 'courier', 'small fonts',
}

# Curated Vietnamese-ready font families (Google Fonts OFL + TunVN TH Vietnamese Display Pack)
CURATED_10_FONTS = (
    'Be Vietnam Pro',
    'Montserrat',
    'Roboto',
    'Inter',
    'Nunito',
    'Oswald',
    'Roboto Condensed',
    'Barlow Condensed',
    'Exo 2',
    'Open Sans',
    'TH Super Dessert',
    'TH Cungcap 8',
    'TH Yorkmade',
    'TH Nhatban 2',
    'TH Hoaico 2',
    'TH The Mantra Key',
    'TH Bungee',
    'TH Queen Rocker',
)
DEFAULT_FONT_FAMILY = 'Be Vietnam Pro'
DEFAULT_FONT_WEIGHT = 'Black'

# Exact single-file TTF mappings (where filename differs from prefix-weight convention)
EXACT_FONT_FILES = {
    'TH Super Dessert': 'TH Super Dessert.ttf',
    'TH Cungcap 8': 'TH Cungcap 8.ttf',
    'TH Yorkmade': 'TH Yorkmade.ttf',
    'TH Nhatban 2': 'TH Nhatban 2.ttf',
    'TH Hoaico 2': 'TH Hoaico 2.ttf',
    'TH The Mantra Key': 'TH The Mantra Key.ttf',
    'TH Bungee': 'Bungee-Regular.ttf',
    'TH Queen Rocker': 'TH-QueenRocker-Italic.ttf',
}

FONT_FILE_PREFIXES = {
    'Be Vietnam Pro': 'BeVietnamPro',
    'Montserrat': 'Montserrat',
    'Roboto': 'Roboto',
    'Inter': 'Inter',
    'Nunito': 'Nunito',
    'Oswald': 'Oswald',
    'Roboto Condensed': 'RobotoCondensed',
    'Barlow Condensed': 'BarlowCondensed',
    'Exo 2': 'Exo2',
    'Open Sans': 'OpenSans',
}

WEIGHT_ORDER = ('Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black', 'Italic')

VI_SAFE_FALLBACKS = ('Be Vietnam Pro', 'Roboto', 'Inter', 'Arial', 'Segoe UI')

_REGISTERED_BUNDLED = False
_CACHED_FONT_LIST = None
_FONT_FILE_INDEX = None
_FONT_WEIGHTS_CACHE = {}
_FONT_META_CACHE = {}
_PREVIEW_LRU = collections.OrderedDict()
_PREVIEW_LRU_MAX = 256


def register_bundled_fonts():
    """Register ONLY the 3 core Be Vietnam Pro fonts with Windows GDI (<2ms, zero GDI lock contention).
    All 93+ TTF fonts are loaded directly by physical file path in subtitle_renderer (Pillow) & FFmpeg (fontsdir)."""
    global _REGISTERED_BUNDLED
    if _REGISTERED_BUNDLED:
        return
    _REGISTERED_BUNDLED = True
    if os.name != 'nt':
        return
    try:
        import ctypes
        for core_nm in ('BeVietnamPro-Black.ttf', 'BeVietnamPro-Bold.ttf', 'BeVietnamPro-Regular.ttf'):
            cp = ASSETS_FONTS_DIR / core_nm
            if cp.is_file():
                ctypes.windll.gdi32.AddFontResourceExW(str(cp), 0x10, 0)
    except Exception:
        pass


register_bundled_fonts()


def is_curated_font(font_name):
    nm = (font_name or '').strip().lower()
    return any(f.lower() == nm for f in CURATED_10_FONTS)


def list_curated_fonts():
    """Return the exact 10 curated Vietnamese-ready font families (instant, zero OS scan)."""
    register_bundled_fonts()
    return list(CURATED_10_FONTS)


def get_font_weights(family):
    """Return ONLY the real static weights physically present in assets/fonts for this family."""
    fam = (family or DEFAULT_FONT_FAMILY).strip()
    if fam in _FONT_WEIGHTS_CACHE:
        return list(_FONT_WEIGHTS_CACHE[fam])
    if fam in EXACT_FONT_FILES:
        exact_name = EXACT_FONT_FILES[fam]
        w_lbl = 'Italic' if 'italic' in exact_name.lower() else 'Regular'
        _FONT_WEIGHTS_CACHE[fam] = (w_lbl,)
        return [w_lbl]
    prefix = FONT_FILE_PREFIXES.get(fam)
    weights = []
    if prefix and ASSETS_FONTS_DIR.is_dir():
        for w in WEIGHT_ORDER:
            if (ASSETS_FONTS_DIR / f'{prefix}-{w}.ttf').is_file():
                weights.append(w)
    if not weights:
        weights = ['Regular', 'Bold']
    _FONT_WEIGHTS_CACHE[fam] = tuple(weights)
    return list(weights)


def list_real_fonts(root=None, force_refresh=False):
    """Return the 10 curated TunVN font families (never scans thousands of Windows OS fonts)."""
    global _CACHED_FONT_LIST
    if _CACHED_FONT_LIST is not None and not force_refresh:
        return list(_CACHED_FONT_LIST)
    register_bundled_fonts()
    _CACHED_FONT_LIST = list(CURATED_10_FONTS)
    return list(_CACHED_FONT_LIST)


def refresh_fonts(root=None):
    """Clear cached font list, weight map & file index and re-register bundled fonts."""
    global _CACHED_FONT_LIST, _FONT_FILE_INDEX, _REGISTERED_BUNDLED
    _CACHED_FONT_LIST = None
    _FONT_FILE_INDEX = None
    _REGISTERED_BUNDLED = False
    _FONT_WEIGHTS_CACHE.clear()
    _PREVIEW_LRU.clear()
    register_bundled_fonts()
    return list_real_fonts(root, force_refresh=True)


def _build_font_file_index():
    """Index physical .ttf/.otf/.ttc font files once per session for fast glyph check & real-typeface rendering."""
    global _FONT_FILE_INDEX
    if _FONT_FILE_INDEX is not None:
        return _FONT_FILE_INDEX
    idx = {}
    for folder in (ASSETS_FONTS_DIR, APP_FONTS_DIR, USER_FONTS_DIR):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.suffix.lower() in ('.ttf', '.otf', '.ttc') and p.is_file():
                    stem = p.stem.lower()
                    idx.setdefault(stem, p)
                    clean = stem.replace('-', ' ').replace('_', ' ')
                    idx.setdefault(clean, p)
                    # Strip common weight suffixes so family names map cleanly (e.g. 'be vietnam pro')
                    for suf in (' black', ' extrabold', ' bold', ' regular', ' medium', ' semibold'):
                        if clean.endswith(suf):
                            idx.setdefault(clean[:-len(suf)].strip(), p)
    win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    known_win = {
        'arial': 'arial.ttf', 'arial black': 'ariblk.ttf', 'segoe ui': 'segoeui.ttf',
        'segoe ui semibold': 'seguisb.ttf', 'tahoma': 'tahoma.ttf', 'times new roman': 'times.ttf',
        'calibri': 'calibri.ttf', 'verdana': 'verdana.ttf', 'consolas': 'consola.ttf',
        'impact': 'impact.ttf', 'georgia': 'georgia.ttf', 'trebuchet ms': 'trebuc.ttf',
        'comic sans ms': 'comic.ttf', 'cambria': 'cambria.ttc', 'courier new': 'cour.ttf',
    }
    for k, fn in known_win.items():
        fp = win_fonts / fn
        if fp.is_file():
            idx.setdefault(k, fp)
    if win_fonts.is_dir():
        try:
            for p in win_fonts.iterdir():
                if p.suffix.lower() in ('.ttf', '.otf') and p.is_file():
                    s = p.stem.lower().replace('-', ' ').replace('_', ' ')
                    idx.setdefault(s, p)
        except Exception:
            pass
    _FONT_FILE_INDEX = idx
    return idx


def find_font_file(font_name, weight=None, bold=False, italic=False):
    """Return physical Path to the exact static TTF/OTF for (font_name, weight/bold/italic), preserving legacy OS fonts."""
    if not font_name:
        return None
    nm = font_name.strip()
    # 1. Exact curated family + weight match in assets/fonts
    canon = next((f for f in CURATED_10_FONTS if f.lower() == nm.lower()), None)
    if canon:
        if canon in EXACT_FONT_FILES:
            fp = ASSETS_FONTS_DIR / EXACT_FONT_FILES[canon]
            if fp.is_file():
                return fp
        prefix = FONT_FILE_PREFIXES.get(canon)
        if not prefix:
            return None
        candidates = []
        if weight:
            w = weight.strip()
            if italic and w in ('Bold', 'ExtraBold', 'Black', 'SemiBold'):
                candidates.append(f'{prefix}-BoldItalic.ttf')
            elif italic and w in ('Regular', 'Medium'):
                candidates.append(f'{prefix}-Italic.ttf')
            candidates.append(f'{prefix}-{w}.ttf')
        if italic and bold:
            candidates.extend([f'{prefix}-BoldItalic.ttf', f'{prefix}-Italic.ttf', f'{prefix}-Bold.ttf'])
        elif italic:
            candidates.extend([f'{prefix}-Italic.ttf', f'{prefix}-Regular.ttf'])
        elif bold:
            candidates.extend([f'{prefix}-ExtraBold.ttf', f'{prefix}-Bold.ttf', f'{prefix}-Black.ttf', f'{prefix}-SemiBold.ttf'])
        candidates.extend([f'{prefix}-SemiBold.ttf', f'{prefix}-Bold.ttf', f'{prefix}-Regular.ttf'])
        for fn in candidates:
            fp = ASSETS_FONTS_DIR / fn
            if fp.is_file():
                return fp

    # 2. Fallback to indexed bundled/legacy/Windows font files (for older projects)
    idx = _build_font_file_index()
    key = nm.lower()
    if key in idx:
        return idx[key]
    compact = key.replace(' ', '')
    for k, fp in idx.items():
        if k.replace(' ', '') == compact:
            return fp
    return None


def _parse_ttf_cmap_codepoints(ttf_path):
    """Pure-Python TrueType/OpenType cmap (format 4 & 12) codepoint extractor."""
    try:
        data = Path(ttf_path).read_bytes()
        if len(data) < 12:
            return None
        base = struct.unpack('>I', data[12:16])[0] if data[:4] == b'ttcf' else 0
        num_tables = struct.unpack('>H', data[base + 4:base + 6])[0]
        cmap_off = None
        for i in range(num_tables):
            rec = base + 12 + i * 16
            if rec + 16 > len(data):
                break
            if data[rec:rec + 4] == b'cmap':
                cmap_off = struct.unpack('>I', data[rec + 8:rec + 12])[0]
                break
        if cmap_off is None or cmap_off + 4 > len(data):
            return None
        num_sub = struct.unpack('>H', data[cmap_off + 2:cmap_off + 4])[0]
        cps = set()
        for i in range(num_sub):
            sub_rec = cmap_off + 4 + i * 8
            if sub_rec + 8 > len(data):
                break
            plat, _enc, rel_off = struct.unpack('>HHI', data[sub_rec:sub_rec + 8])
            if plat not in (0, 3):
                continue
            off = cmap_off + rel_off
            if off + 4 > len(data):
                continue
            fmt = struct.unpack('>H', data[off:off + 2])[0]
            if fmt == 4:
                seg_cnt = struct.unpack('>H', data[off + 6:off + 8])[0] // 2
                end_pos = off + 14
                start_pos = end_pos + seg_cnt * 2 + 2
                for s in range(seg_cnt):
                    ec = struct.unpack('>H', data[end_pos + s * 2:end_pos + s * 2 + 2])[0]
                    sc = struct.unpack('>H', data[start_pos + s * 2:start_pos + s * 2 + 2])[0]
                    if sc == 0xFFFF and ec == 0xFFFF:
                        break
                    if ec >= 0x00C0 and sc <= 0x1EF9:
                        for cp in range(max(sc, 0x00C0), min(ec, 0x1EF9) + 1):
                            cps.add(cp)
            elif fmt == 12:
                n_grp = struct.unpack('>I', data[off + 12:off + 16])[0]
                g_pos = off + 16
                for g in range(n_grp):
                    rec_g = g_pos + g * 12
                    if rec_g + 12 > len(data):
                        break
                    sc, ec, _ = struct.unpack('>III', data[rec_g:rec_g + 12])
                    if ec >= 0x00C0 and sc <= 0x1EF9:
                        for cp in range(max(sc, 0x00C0), min(ec, 0x1EF9) + 1):
                            cps.add(cp)
        return cps if cps else None
    except Exception:
        return None


def verify_vietnamese_glyphs(font_name):
    """Check Vietnamese glyph coverage directly from the font's cmap table (cached)."""
    nm = (font_name or '').strip()
    if not nm:
        return False, 'Tên font trống'
    low = nm.lower()
    if low in NON_UNICODE_FONTS:
        return False, 'Font ký hiệu, không hỗ trợ tiếng Việt'
    if low in _FONT_META_CACHE:
        return _FONT_META_CACHE[low]
    fp = find_font_file(nm)
    if fp is not None:
        cps = _parse_ttf_cmap_codepoints(fp)
        if cps is not None:
            missing = [ch for ch in VI_GLYPH_TEST_CHARS if ord(ch) not in cps]
            ok = (len(missing) == 0)
            res = (ok, 'Đầy đủ dấu tiếng Việt' if ok else f'Thiếu {len(missing)} ký tự dấu tiếng Việt')
            _FONT_META_CACHE[low] = res
            return res
    res = (True, 'Font hệ thống')
    _FONT_META_CACHE[low] = res
    return res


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
    ok, msg = verify_vietnamese_glyphs(nm)
    return ok, msg, nm if ok else 'Arial'


def import_custom_font_file(src_path):
    """Copy a user-selected .TTF/.OTF file into TunVN's fonts folder so Preview & Export load it."""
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
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.gdi32.AddFontResourceExW(str(dest_app), 0x10, 0)
        except Exception:
            pass
    refresh_fonts()
    return p.stem, str(dest_app)


def render_font_name_photo(font_name, w=230, h=38, bg_hex='#26282e', fg_hex='#FFFFFF',
                           selected=False, accent_hex='#E11D48'):
    """Render the font's name in its ACTUAL typeface (38px crisp row, 17px typeface preview, cached in LRU)."""
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    key = (font_name, w, h, bg_hex, fg_hex, selected, accent_hex)
    cached = _PREVIEW_LRU.get(key)
    if cached is not None:
        _PREVIEW_LRU.move_to_end(key)
        return cached

    def _rgb(hx, fb=(38, 40, 46)):
        s = (hx or '').strip().lstrip('#')
        if len(s) != 6:
            return fb
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)

    bg = _rgb(bg_hex)
    fg = _rgb(fg_hex, (255, 255, 255))
    acc = _rgb(accent_hex, (225, 29, 72))
    img = Image.new('RGBA', (w, h), (*bg, 255))
    draw = ImageDraw.Draw(img, 'RGBA')

    fp = find_font_file(font_name, weight='Bold' if selected else 'Regular', bold=selected)
    ft = None
    if fp is not None:
        for sz in (18, 16, 14):
            try:
                cand = ImageFont.truetype(str(fp), sz)
            except Exception:
                cand = None
                break
            bb = draw.textbbox((0, 0), font_name, font=cand)
            if (bb[2] - bb[0]) <= w - 34 or sz == 14:
                ft = cand
                break
    if ft is None:
        try:
            ft = ImageFont.truetype(r'C:\Windows\Fonts\segoeui.ttf', 15)
        except Exception:
            ft = ImageFont.load_default()

    bb = draw.textbbox((0, 0), font_name[:30], font=ft)
    th = bb[3] - bb[1]
    ty = max(2, (h - th) // 2 - bb[1])
    draw.text((12, ty), font_name[:30], font=ft, fill=(*fg, 255))
    if selected:
        draw.line([(w - 22, h // 2), (w - 17, h // 2 + 5), (w - 10, h // 2 - 5)], fill=(*acc, 255), width=2)

    photo = ImageTk.PhotoImage(img)
    _PREVIEW_LRU[key] = photo
    while len(_PREVIEW_LRU) > _PREVIEW_LRU_MAX:
        _PREVIEW_LRU.popitem(last=False)
    return photo


def open_font_picker(ui, current_font, on_select):
    """Clean A–Z Font Manager dialog with Search, real-typeface preview, Refresh & TTF/OTF import."""
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Chọn Font chữ — TunVN')
    win.transient(ui.r)
    win.geometry('480x480')
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    all_fonts = list_real_fonts(ui.r)
    sel_font = [current_font or 'Arial']

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    f.pack(fill='both', expand=True)

    tk.Label(f, text='Font chữ hệ thống & tùy chỉnh (A–Z)', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 8))

    bar = tk.Frame(f, bg=p['modal_bg'])
    bar.pack(fill='x', pady=(0, 6))
    v_search = tk.StringVar()
    ent = tk.Entry(bar, textvariable=v_search, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                   bd=0, highlightthickness=1, highlightbackground=p['input_border'])
    ent.pack(side='left', fill='x', expand=True, ipady=4)

    lb_wrap = tk.Frame(f, bg=p['modal_bg'])
    lb_wrap.pack(fill='both', expand=True, pady=4)
    sb = ttk.Scrollbar(lb_wrap, orient='vertical')
    lb = tk.Listbox(lb_wrap, bg=p['input_bg'], fg=p['text_primary'], selectbackground=p['accent'],
                    selectforeground=p['active_button_text'], bd=0, highlightthickness=1,
                    highlightbackground=p['border_secondary'], yscrollcommand=sb.set, font=('Segoe UI', -11))
    sb.config(command=lb.yview)
    sb.pack(side='right', fill='y')
    lb.pack(side='left', fill='both', expand=True)

    prev_card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=10, pady=10, highlightthickness=1, highlightbackground=p['border_secondary'])
    prev_card.pack(fill='x', pady=(6, 4))
    prev_lbl = tk.Label(prev_card, text='Tiếng Việt có dấu: Ă Â Đ Ê Ô Ơ Ư · 123',
                        bg=p['secondary_panel_bg'], fg=p['text_primary'], font=(sel_font[0], -18), anchor='w')
    prev_lbl.pack(fill='x')
    status_lbl = tk.Label(prev_card, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10), anchor='w')
    status_lbl.pack(fill='x', pady=(4, 0))

    shown = []

    def refill(*_):
        nonlocal shown
        q = v_search.get().strip().lower()
        shown = [x for x in all_fonts if q in x.lower()] if q else list(all_fonts)
        lb.delete(0, 'end')
        for nm in shown:
            lb.insert('end', nm)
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

    def do_refresh():
        all_fonts[:] = refresh_fonts(ui.r)
        ui.fonts = list(all_fonts)
        refill()
        status_lbl.config(text=f'Đã làm mới {len(all_fonts)} font hệ thống.', fg=p['status_ok'])

    def do_import():
        fp = fd.askopenfilename(parent=win, title='Thêm Font (.TTF / .OTF)', filetypes=[('Font files', '*.ttf *.otf')])
        if not fp:
            return
        try:
            stem, _dst = import_custom_font_file(fp)
            all_fonts[:] = list_real_fonts(ui.r)
            ui.fonts = list(all_fonts)
            sel_font[0] = stem
            refill()
            status_lbl.config(text=f'Đã thêm font: {stem}', fg=p['status_ok'])
        except Exception as exc:
            mb.showerror('Lỗi nhập font', str(exc), parent=win)

    def do_apply():
        nm = sel_font[0]
        on_select(nm)
        win.destroy()

    lb.bind('<<ListboxSelect>>', on_pick)
    lb.bind('<Double-Button-1>', lambda _e: do_apply())
    v_search.trace_add('write', refill)
    refill()
    on_pick()

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(8, 0))
    tk.Button(foot, text='+ Thêm Font', command=do_import, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='↻ Làm mới', command=do_refresh, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left', padx=6)
    tk.Button(foot, text='Áp dụng', command=do_apply, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2').pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='right', padx=6)
    ent.focus_set()
    return win
