"""TunVN — Trung tâm hệ thống (Graphite Mint Technology Modern Digital Dashboard, §01–§22).

Faithfully implements the 6-zone Modern AI Dashboard:
  A. Frameless Theme-Synced Titlebar (44px): TV TunVN | Trung tâm hệ thống + Refresh/Min/Max/Close
  B. 5 Navigation Tabs (46px): Thông báo | Tài nguyên AI | Đang tải | Cập nhật | Cài đặt (cached frames, <100ms switch)
  C. 4 Technology Stat Cards (82px): Sẵn sàng | Chưa cài đặt | Đang tải | Cần xử lý (dot-matrix & circuit canvas)
  D. Search & Filter Row: Vietnamese accent-insensitive search (150ms debounce, Ctrl+F, Esc) + Group + [Tải gói đề xuất]
  E. AI Resource List (68px rows): 40x40 vector badge, Name/Desc, LED dot or 24-segment Digital LED Progress, Action, ⋮ menu
  F. Bottom Management Bar (48px): [Thư mục tài nguyên] | [Còn trống XXX GB] | [Kiểm tra tất cả]
"""
import ctypes
import os
from pathlib import Path
import queue
import sys
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk
import webbrowser

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

import system_resource_manager as SRM
import version_info


def _resolve_tokens(tm) -> dict:
    """Derive Design Tokens (§03) from ThemeManager (exact Graphite Mint Technology palette when Graphite Mint)."""
    c = tm.colors if (tm is not None and hasattr(tm, 'colors')) else {}
    is_gm = (getattr(tm, 'name', 'Graphite Mint') == 'Graphite Mint')
    return {
        'background': '#091118' if is_gm else c.get('app_bg', '#091118'),
        'background_alt': '#0D1822' if is_gm else c.get('header_bg', '#0D1822'),
        'surface': '#111E29' if is_gm else c.get('main_panel_bg', '#111E29'),
        'surface_elevated': '#152532' if is_gm else c.get('secondary_panel_bg', '#152532'),
        'card_bg': '#14232E' if is_gm else c.get('card_bg', '#14232E'),
        'surface_hover': '#1B3040' if is_gm else c.get('hover_bg', '#1B3040'),
        'border': '#2A4050' if is_gm else c.get('border_primary', '#2A4050'),
        'border_active': '#477083' if is_gm else c.get('focus_border', '#477083'),
        'accent': '#51F5BB' if is_gm else c.get('accent', '#51F5BB'),
        'accent_hover': '#72FFD0' if is_gm else c.get('accent_hover', '#72FFD0'),
        'accent_pressed': '#32DCA1' if is_gm else c.get('accent', '#32DCA1'),
        'accent_text': '#061512' if is_gm else c.get('active_button_text', '#061512'),
        'secondary_accent': '#21DBEA',
        'text_primary': '#F5F8FC' if is_gm else c.get('text_primary', '#F5F8FC'),
        'text_secondary': '#AFBFCC' if is_gm else c.get('text_secondary', '#AFBFCC'),
        'text_disabled': '#70808E' if is_gm else c.get('text_muted', '#70808E'),
        'success': '#46E6A2' if is_gm else c.get('status_ok', '#46E6A2'),
        'warning': '#FFD15C' if is_gm else c.get('status_warn', '#FFD15C'),
        'error': '#FF5268' if is_gm else c.get('status_err', '#FF5268'),
        'information': '#59BFFF' if is_gm else c.get('status_info', '#59BFFF'),
        'purple_ai': '#A48AFF',
        'progress_track': '#1D3140' if is_gm else c.get('input_bg', '#1D3140'),
        'input_bg': '#0F1C27' if is_gm else c.get('input_bg', '#0F1C27'),
    }


ICON_BADGE_COLORS = {
    'ocr': ('#0E3A2F', '#46E6A2', 'OCR'),
    'tts': ('#28214A', '#A48AFF', 'TTS'),
    'vieneu': ('#103547', '#21DBEA', 'VN'),
    'ai': ('#2B214D', '#A48AFF', 'AI'),
    'whisper': ('#0E3C34', '#51F5BB', 'STT'),
    'ffmpeg': ('#103A2A', '#46E6A2', 'FF'),
    'video': ('#112F4A', '#59BFFF', 'VID'),
    'audio': ('#3E2814', '#FFA64D', 'AUD'),
    'runtime': ('#1B2D3D', '#7DD3FC', 'RT'),
    'font': ('#1E2E3B', '#E2E8F0', 'Aa'),
    'lut': ('#2A2344', '#C084FC', 'LUT'),
    'sticker': ('#3B3112', '#FFD15C', 'FX'),
}


def _apply_win11_round(win):
    if sys.platform != 'win32':
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


class TechStatCard(tk.Canvas):
    """Technology Stat Card (82px) with top-left accent notch + subtle dot-matrix & circuit lines (§06)."""

    def __init__(self, parent, title, accent_col, icon_kind, on_click, tokens):
        self.title_txt = title
        self.accent_col = accent_col
        self.icon_kind = icon_kind
        self.on_click = on_click
        self.tk_tok = tokens
        self._val = 0
        self._hover = False
        super().__init__(parent, height=82, bg=tokens['background'], bd=0, highlightthickness=0, cursor='hand2')
        self.bind('<Configure>', lambda _e: self.redraw())
        self.bind('<Enter>', lambda _e: self._set_hover(True))
        self.bind('<Leave>', lambda _e: self._set_hover(False))
        self.bind('<Button-1>', lambda _e: self.on_click() if self.on_click else None)

    def set_value(self, val: int):
        v = int(val)
        if v != self._val:
            self._val = v
            self.redraw()

    def update_tokens(self, tokens):
        self.tk_tok = tokens
        self.redraw()

    def _set_hover(self, h: bool):
        if self._hover != h:
            self._hover = h
            self.redraw()

    def redraw(self):
        if not self.winfo_exists():
            return
        t = self.tk_tok
        w = max(140, self.winfo_width())
        h = max(72, self.winfo_height())
        self.configure(bg=t['background'])
        self.delete('all')

        bg = t['surface_hover'] if self._hover else t['card_bg']
        bdr = self.accent_col if self._hover else t['border']
        # Main card frame
        self.create_rectangle(1, 1, w - 2, h - 2, fill=bg, outline=bdr, width=1)
        # Top-left accent corner notch (§06)
        self.create_line(2, 2, 22, 2, fill=self.accent_col, width=2)
        self.create_line(2, 2, 2, 18, fill=self.accent_col, width=2)

        # Subtle Dot-Matrix & Circuit lines on bottom-right (non-intrusive tech motif)
        dot_col = t['border']
        for gx in range(0, 4):
            for gy in range(0, 3):
                dx = w - 12 - gx * 8
                dy = h - 10 - gy * 7
                if dx > w * 0.62:
                    self.create_oval(dx - 1, dy - 1, dx + 1, dy + 1, fill=dot_col, outline='')
        self.create_line(w - 58, h - 12, w - 34, h - 12, w - 24, h - 22, w - 10, h - 22, fill=self.accent_col, width=1)
        self.create_oval(w - 13, h - 25, w - 7, h - 19, fill=bg, outline=self.accent_col, width=1)

        # Crisp vector icon on left (32px)
        cx, cy = 32, h // 2
        if self.icon_kind == 'ready':
            self.create_oval(cx - 14, cy - 14, cx + 14, cy + 14, outline=self.accent_col, width=2)
            self.create_line(cx - 6, cy, cx - 1, cy + 5, cx + 7, cy - 5, fill=self.accent_col, width=2, capstyle='round', joinstyle='round')
        elif self.icon_kind == 'missing':
            self.create_polygon(cx, cy - 13, cx + 12, cy - 6, cx + 12, cy + 7, cx, cy + 14, cx - 12, cy + 7, cx - 12, cy - 6,
                                fill='', outline=self.accent_col, width=1.8)
            self.create_line(cx - 12, cy - 6, cx, cy + 1, cx + 12, cy - 6, fill=self.accent_col, width=1.5)
            self.create_line(cx, cy + 1, cx, cy + 14, fill=self.accent_col, width=1.5)
        elif self.icon_kind == 'dl':
            self.create_line(cx, cy - 12, cx, cy + 5, fill=self.accent_col, width=2, capstyle='round')
            self.create_line(cx - 6, cy - 1, cx, cy + 5, cx + 6, cy - 1, fill=self.accent_col, width=2, capstyle='round', joinstyle='round')
            self.create_line(cx - 11, cy + 10, cx + 11, cy + 10, fill=self.accent_col, width=2, capstyle='round')
        else:
            self.create_polygon(cx, cy - 13, cx + 14, cy + 11, cx - 14, cy + 11, fill='', outline=self.accent_col, width=2, joinstyle='round')
            self.create_line(cx, cy - 5, cx, cy + 3, fill=self.accent_col, width=2, capstyle='round')
            self.create_oval(cx - 1.5, cy + 6, cx + 1.5, cy + 9, fill=self.accent_col, outline='')

        # Title + Monospace Counter
        self.create_text(60, 22, text=self.title_txt, fill=t['text_secondary'], anchor='w', font=('Segoe UI', -13))
        self.create_text(60, 52, text=str(self._val), fill=t['text_primary'], anchor='w', font=('Consolas', -27, 'bold'))


class DigitalLedProgress(tk.Canvas):
    """24-Segment Digital LED Download Progress Bar (Cyan -> Mint, Zero-Allocation Reuse, §12)."""

    SEGMENTS = 24

    def __init__(self, parent, tokens, width=168, height=10):
        self.tk_tok = tokens
        self._pct = 0.0
        self._seg_ids = []
        self._last_cols = [None] * self.SEGMENTS
        super().__init__(parent, width=width, height=height, bg=tokens['surface'], bd=0, highlightthickness=0)
        pitch = width / float(self.SEGMENTS)
        gap = 2.0
        sw = max(2.0, pitch - gap)
        for i in range(self.SEGMENTS):
            x0 = i * pitch
            rid = self.create_rectangle(x0, 1, x0 + sw, height - 1, fill=tokens['progress_track'], outline='')
            self._seg_ids.append(rid)
            self._last_cols[i] = tokens['progress_track']

    def set_progress(self, pct: float):
        self._pct = max(0.0, min(100.0, float(pct)))
        lit = int(round(self._pct / 100.0 * self.SEGMENTS))
        t = self.tk_tok
        for i in range(self.SEGMENTS):
            if i < lit:
                col = t['secondary_accent'] if i < self.SEGMENTS * 0.45 else t['accent']
            elif i == lit and 0 < self._pct < 100:
                col = t['accent_hover']
            else:
                col = t['progress_track']
            if self._last_cols[i] != col:
                self.itemconfigure(self._seg_ids[i], fill=col)
                self._last_cols[i] = col


class SystemCenterDialog(tk.Toplevel):
    """TV TunVN | Trung tâm hệ thống — Modern Graphite Mint Digital Dashboard."""

    TABS = (
        ('notices', 'Thông báo'),
        ('resources', 'Tài nguyên AI'),
        ('downloads', 'Đang tải'),
        ('updates', 'Cập nhật'),
        ('settings', 'Cài đặt'),
    )

    def __init__(self, ui, initial_tab='resources'):
        self.ui = ui
        self.tm = ui.tm
        self.mgr: SRM.SystemDownloadManager = ui.sys_res_mgr
        self.tok = _resolve_tokens(self.tm)

        super().__init__(ui.r, bg=self.tok['background'])
        self.overrideredirect(True)
        self.title('TV TunVN | Trung tâm hệ thống')
        self.transient(ui.r)

        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(1000, max(760, sw - 80))
        h = min(680, max(520, sh - 80))
        x = max(16, (sw - w) // 2)
        y = max(16, (sh - h) // 2)
        self.geometry(f'{w}x{h}+{x}+{y}')
        self._normal_geom = f'{w}x{h}+{x}+{y}'
        self._maximized = False
        self._drag_origin = None

        self._active_tab = initial_tab if initial_tab in dict(self.TABS) else 'resources'
        self._status_filter = 'ALL'
        self._group_filter = 'Tất cả nhóm'
        self._search_timer = None
        self._ui_queue = queue.Queue()
        self._poll_id = None
        self._tab_frames = {}
        self._tab_btns = {}
        self._tab_ind = {}
        self._tab_badges = {}
        self._row_widgets = {}
        self._logo_photo = None

        self._build_ui()
        _apply_win11_round(self)

        # Subscribe to background DownloadManager & ThemeManager cleanly
        self._on_mgr_evt = lambda rid='': self._ui_queue.put(('res', rid))
        self.mgr.subscribe(self._on_mgr_evt)
        self._theme_unsub = None
        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_change)

        self.bind('<Control-f>', lambda _e: (self.search_ent.focus_set(), 'break')[1])
        self.bind('<Escape>', self._on_esc)
        self.protocol('WM_DELETE_WINDOW', self._on_close)

        if not self.mgr._scanned:
            self.mgr.refresh_all_async(force_net=False, on_done=self.mgr.auto_resume_pending)
        self._refresh_all_views()
        self._poll_queue()

    def _build_ui(self):
        t = self.tok
        # Outer 1px border container
        self.outer = tk.Frame(self, bg=t['background'], highlightthickness=1, highlightbackground=t['border'])
        self.outer.pack(fill='both', expand=True)

        # ── A. FRAMELESS TITLEBAR (44px, §04) ─────────────────────────────────
        tb = tk.Frame(self.outer, bg=t['background_alt'], height=44)
        tb.pack(fill='x')
        tb.pack_propagate(False)
        self.titlebar = tb

        # Official TV white/red logo
        sym_p = version_info.get_resource_path('assets', 'branding', 'symbol', 'tv-symbol.png')
        if Image is not None and ImageTk is not None and sym_p.is_file():
            try:
                im = Image.open(sym_p).convert('RGBA')
                bb = im.getbbox()
                if bb:
                    im = im.crop(bb)
                tw = max(18, int(round(22 * im.width / max(1, im.height))))
                self._logo_photo = ImageTk.PhotoImage(im.resize((tw, 22), Image.LANCZOS), master=self)
                tk.Label(tb, image=self._logo_photo, bg=t['background_alt'], bd=0).pack(side='left', padx=(14, 8))
            except Exception:
                pass
        if self._logo_photo is None:
            tk.Label(tb, text='TV', bg=t['background_alt'], fg='#FF1025', font=('Segoe UI Black', -16)).pack(side='left', padx=(14, 6))

        tk.Label(tb, text='TunVN', bg=t['background_alt'], fg=t['text_primary'], font=('Segoe UI Semibold', -15)).pack(side='left')
        tk.Frame(tb, bg=t['border'], width=1, height=18).pack(side='left', padx=10)
        tk.Label(tb, text='Trung tâm hệ thống', bg=t['background_alt'], fg=t['text_secondary'], font=('Segoe UI', -14)).pack(side='left')

        # Window control buttons on right (Close turns red on hover)
        def _win_btn(txt, cmd, is_close=False):
            b = tk.Button(tb, text=txt, command=cmd, bg=t['background_alt'], fg=t['text_secondary'],
                          bd=0, width=4, cursor='hand2', font=('Segoe UI', -13),
                          activebackground=t['error'] if is_close else t['surface_hover'],
                          activeforeground='#FFFFFF' if is_close else t['text_primary'])
            b.bind('<Enter>', lambda _e: b.config(bg=t['error'] if is_close else t['surface_hover'], fg='#FFFFFF' if is_close else t['text_primary']))
            b.bind('<Leave>', lambda _e: b.config(bg=t['background_alt'], fg=t['text_secondary']))
            b.pack(side='right', fill='y')
            return b

        _win_btn('✕', self._on_close, is_close=True)
        _win_btn('▢', self._toggle_maximize)
        _win_btn('—', self._minimize_win)
        _win_btn('↻', lambda: self.mgr.refresh_all_async(force_net=True))

        # Drag & Double-click maximize on titlebar
        for w in (tb,):
            w.bind('<Button-1>', self._tb_down)
            w.bind('<B1-Motion>', self._tb_drag)
            w.bind('<Double-Button-1>', lambda _e: self._toggle_maximize())

        # ── B. NAVIGATION TABS (46px, §05) ────────────────────────────────────
        nav = tk.Frame(self.outer, bg=t['background_alt'], height=46)
        nav.pack(fill='x')
        nav.pack_propagate(False)
        self.nav_bar = nav

        for key, lbl in self.TABS:
            cell = tk.Frame(nav, bg=t['background_alt'])
            cell.pack(side='left', padx=(12, 4), fill='y')
            row_in = tk.Frame(cell, bg=t['background_alt'], cursor='hand2')
            row_in.pack(expand=True, fill='both', padx=6)
            b = tk.Label(row_in, text=lbl, bg=t['background_alt'], fg=t['text_primary'],
                         font=('Segoe UI Semibold', -13), cursor='hand2')
            b.pack(side='left', pady=8)
            badge = tk.Label(row_in, text='', bg=t['accent'], fg=t['accent_text'],
                             font=('Consolas', -10, 'bold'), padx=5, pady=0)
            ind = tk.Frame(cell, bg=t['background_alt'], height=3)
            ind.pack(side='bottom', fill='x')
            for w in (cell, row_in, b, badge):
                w.bind('<Button-1>', lambda _e, k=key: self.switch_tab(k))
            self._tab_btns[key] = b
            self._tab_badges[key] = badge
            self._tab_ind[key] = ind

        tk.Frame(self.outer, bg=t['border'], height=1).pack(fill='x')

        # ── F. BOTTOM MANAGEMENT BAR (48px, packed bottom BEFORE body so it stays fixed!) ──
        tk.Frame(self.outer, bg=t['border'], height=1).pack(side='bottom', fill='x')
        foot = tk.Frame(self.outer, bg=t['background_alt'], height=48, padx=16)
        foot.pack(side='bottom', fill='x')
        foot.pack_propagate(False)
        self.foot_bar = foot

        b_dir = tk.Button(foot, text='Thư mục tài nguyên', command=self._open_resource_folder,
                          bg=t['background_alt'], fg=t['text_primary'], activebackground=t['surface_hover'],
                          bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -12))
        b_dir.pack(side='left')
        tk.Frame(foot, bg=t['border'], width=1, height=18).pack(side='left', padx=10)
        self.lbl_disk = tk.Label(foot, text='Còn trống -- GB', bg=t['background_alt'], fg=t['text_secondary'],
                                 font=('Segoe UI', -12))
        self.lbl_disk.pack(side='left')

        b_chk = tk.Button(foot, text='Kiểm tra tất cả', command=self._check_all_now,
                          bg=t['surface_elevated'], fg=t['text_primary'], activebackground=t['surface_hover'],
                          highlightthickness=1, highlightbackground=t['border'], bd=0,
                          padx=14, pady=6, cursor='hand2', font=('Segoe UI Semibold', -12))
        b_chk.pack(side='right', pady=6)

        b_rep = tk.Button(foot, text='Kiểm tra và sửa tất cả', command=self._repair_all_clicked,
                          bg=t['card_bg'], fg=t['accent'], activebackground=t['surface_hover'],
                          highlightthickness=1, highlightbackground=t['accent'], bd=0,
                          padx=12, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11))
        b_rep.pack(side='right', padx=(0, 6), pady=6)

        for opt_lbl, opt_cmd in (
            ('Kiểm tra tương thích', self._check_compatibility_clicked),
            ('Giải phóng model rảnh', self._evict_idle_models_clicked),
            ('Dọn dư thừa', self._cleanup_redundant_clicked),
            ('Tối ưu hệ thống', self._optimize_system_clicked),
        ):
            tk.Button(
                foot, text=opt_lbl, command=opt_cmd,
                bg=t['surface_elevated'], fg=t['text_secondary'], activebackground=t['surface_hover'],
                highlightthickness=1, highlightbackground=t['border'], bd=0,
                padx=9, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='right', padx=(0, 5), pady=6)

        # ── PERSISTENT TAB CONTENT CONTAINER (Zero flicker!) ──────────────────
        self.body_stack = tk.Frame(self.outer, bg=t['background'])
        self.body_stack.pack(fill='both', expand=True)

        for key, _lbl in self.TABS:
            f = tk.Frame(self.body_stack, bg=t['background'], padx=16, pady=12)
            f.place(relx=0, rely=0, relwidth=1, relheight=1)
            self._tab_frames[key] = f

        self._build_tab_resources(self._tab_frames['resources'])
        self._build_tab_notices(self._tab_frames['notices'])
        self._build_tab_downloads(self._tab_frames['downloads'])
        self._build_tab_updates(self._tab_frames['updates'])
        self._build_tab_settings(self._tab_frames['settings'])

        self.switch_tab(self._active_tab)

    # ── TAB 02: TÀI NGUYÊN AI (4 Stat Cards + Search/Filter + Scrollable List) ─
    def _build_tab_resources(self, parent):
        t = self.tok
        # C. 4 Technology Stat Cards (§06)
        cards_row = tk.Frame(parent, bg=t['background'])
        cards_row.pack(fill='x', pady=(0, 12))
        for i in range(4):
            cards_row.columnconfigure(i, weight=1, uniform='stat')

        self.card_ready = TechStatCard(cards_row, 'Sẵn sàng', t['success'], 'ready', lambda: self._set_status_filter('READY'), t)
        self.card_missing = TechStatCard(cards_row, 'Chưa cài đặt', t['text_secondary'], 'missing', lambda: self._set_status_filter('NOT_INSTALLED'), t)
        self.card_dl = TechStatCard(cards_row, 'Đang tải', t['secondary_accent'], 'dl', lambda: self.switch_tab('downloads'), t)
        self.card_err = TechStatCard(cards_row, 'Cần xử lý', t['warning'], 'issue', lambda: self._set_status_filter('ISSUES'), t)
        for idx, card in enumerate((self.card_ready, self.card_missing, self.card_dl, self.card_err)):
            card.grid(row=0, column=idx, sticky='ew', padx=(0 if idx == 0 else 6, 0 if idx == 3 else 6))

        # D. Search + Group Filter + [Tải gói đề xuất] (§07)
        srow = tk.Frame(parent, bg=t['background'])
        srow.pack(fill='x', pady=(0, 12))

        swrap = tk.Frame(srow, bg=t['input_bg'], highlightthickness=1, highlightbackground=t['border'])
        swrap.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.v_search = tk.StringVar()
        self.v_search.trace_add('write', self._on_search_changed)
        self.search_ent = tk.Entry(swrap, textvariable=self.v_search, bg=t['input_bg'], fg=t['text_primary'],
                                   insertbackground=t['accent'], relief='flat', bd=6, font=('Segoe UI', -13))
        self.search_ent.pack(side='left', fill='x', expand=True)
        tk.Button(swrap, text='✕', command=lambda: self.v_search.set(''), bg=t['input_bg'], fg=t['text_disabled'],
                  bd=0, padx=8, cursor='hand2', font=('Segoe UI', -11)).pack(side='right')

        groups = ['Tất cả nhóm'] + sorted({s.group for s in SRM.RESOURCE_MANIFEST})
        self.v_group = tk.StringVar(value='Tất cả nhóm')
        cb = ttk.Combobox(srow, textvariable=self.v_group, values=groups, state='readonly', width=20)
        cb.pack(side='left', padx=(0, 10), ipady=4)
        cb.bind('<<ComboboxSelected>>', lambda _e: self._render_resource_rows())

        b_pack = tk.Button(
            srow, text='↓  Tải gói đề xuất', command=self._open_recommended_packs,
            bg=t['accent'], fg=t['accent_text'], activebackground=t['accent_hover'],
            bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -13),
        )
        b_pack.pack(side='right')

        # E. Scrollable AI Resource List Container (§08)
        list_wrap = tk.Frame(parent, bg=t['surface'], highlightthickness=1, highlightbackground=t['border'])
        list_wrap.pack(fill='both', expand=True)
        self.res_canvas = tk.Canvas(list_wrap, bg=t['surface'], bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(list_wrap, orient='vertical', command=self.res_canvas.yview)
        self.res_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.res_canvas.pack(side='left', fill='both', expand=True)
        self.res_inner = tk.Frame(self.res_canvas, bg=t['surface'])
        self._res_win_id = self.res_canvas.create_window((0, 0), window=self.res_inner, anchor='nw')
        self.res_canvas.bind('<Configure>', lambda e: self.res_canvas.itemconfigure(self._res_win_id, width=e.width))
        self.res_inner.bind('<Configure>', lambda _e: self.res_canvas.configure(scrollregion=self.res_canvas.bbox('all')))
        self.res_canvas.bind('<MouseWheel>', lambda e: self.res_canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units'))

    # ── TAB 01: THÔNG BÁO (Notification Cards, §17) ───────────────────────────
    def _build_tab_notices(self, parent):
        t = self.tok
        top = tk.Frame(parent, bg=t['background'])
        top.pack(fill='x', pady=(0, 10))
        tk.Label(top, text='Thông báo hệ thống & tác vụ AI', bg=t['background'], fg=t['text_primary'],
                 font=('Segoe UI Semibold', -15)).pack(side='left')
        tk.Button(top, text='Đọc tất cả', command=self._mark_all_notices_read,
                  bg=t['surface_elevated'], fg=t['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='right')
        tk.Button(top, text='Xóa đã đọc', command=self._clear_read_notices,
                  bg=t['surface_elevated'], fg=t['text_secondary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='right', padx=(0, 8))

        wrap = tk.Frame(parent, bg=t['surface'], highlightthickness=1, highlightbackground=t['border'])
        wrap.pack(fill='both', expand=True)
        self.not_canvas = tk.Canvas(wrap, bg=t['surface'], bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=self.not_canvas.yview)
        self.not_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.not_canvas.pack(side='left', fill='both', expand=True)
        self.not_inner = tk.Frame(self.not_canvas, bg=t['surface'])
        self._not_win_id = self.not_canvas.create_window((0, 0), window=self.not_inner, anchor='nw')
        self.not_canvas.bind('<Configure>', lambda e: self.not_canvas.itemconfigure(self._not_win_id, width=e.width))
        self.not_inner.bind('<Configure>', lambda _e: self.not_canvas.configure(scrollregion=self.not_canvas.bbox('all')))

    # ── TAB 03: ĐANG TẢI (Download Manager, §13) ──────────────────────────────
    def _build_tab_downloads(self, parent):
        t = self.tok
        top = tk.Frame(parent, bg=t['background'])
        top.pack(fill='x', pady=(0, 10))
        tk.Label(top, text='Trình quản lý tải xuống nền (độc lập với cửa sổ)', bg=t['background'], fg=t['text_primary'],
                 font=('Segoe UI Semibold', -15)).pack(side='left')
        self.dl_inner = tk.Frame(parent, bg=t['surface'], highlightthickness=1, highlightbackground=t['border'])
        self.dl_inner.pack(fill='both', expand=True)

    # ── TAB 04: CẬP NHẬT (§18) ────────────────────────────────────────────────
    def _build_tab_updates(self, parent):
        t = self.tok
        meta = version_info.load_version_meta()
        card = tk.Frame(parent, bg=t['card_bg'], padx=18, pady=16, highlightthickness=1, highlightbackground=t['border'])
        card.pack(fill='x', pady=(0, 12))
        tk.Label(card, text=f"TunVN Desktop  •  Phiên bản hiện tại: v{meta.get('version', '5.11.0')}",
                 bg=t['card_bg'], fg=t['accent'], font=('Segoe UI Semibold', -15)).pack(anchor='w')
        tk.Label(card, text=f"Commit: {meta.get('commit', 'main')}  •  Nhánh: {meta.get('branch', 'main')}  •  Build: {meta.get('built_at', '—')}",
                 bg=t['card_bg'], fg=t['text_secondary'], font=('Consolas', -11)).pack(anchor='w', pady=(4, 10))
        tk.Button(card, text='Kiểm tra cập nhật', command=self._check_all_now,
                  bg=t['accent'], fg=t['accent_text'], bd=0, padx=14, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -11)).pack(anchor='w')

        tk.Label(parent, text='Toàn bộ tài nguyên cốt lõi và model đã cài đặt được xác minh trực tiếp từ nguồn chính thức.',
                 bg=t['background'], fg=t['text_secondary'], font=('Segoe UI', -12)).pack(anchor='w', pady=6)

    # ── TAB 05: CÀI ĐẶT (4 Groups, §19) ───────────────────────────────────────
    def _build_tab_settings(self, parent):
        t = self.tok
        cfg = SRM.load_center_settings()
        self._cfg_vars = {}

        sc_c = tk.Canvas(parent, bg=t['background'], bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(parent, orient='vertical', command=sc_c.yview)
        sc_c.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        sc_c.pack(side='left', fill='both', expand=True)
        body = tk.Frame(sc_c, bg=t['background'])
        wid = sc_c.create_window((0, 0), window=body, anchor='nw')
        sc_c.bind('<Configure>', lambda e: sc_c.itemconfigure(wid, width=e.width))
        body.bind('<Configure>', lambda _e: sc_c.configure(scrollregion=sc_c.bbox('all')))

        groups = [
            ('Tải xuống', [
                ('auto_resume_on_start', 'Tự tiếp tục tải khi mở lại TunVN'),
                ('auto_retry_offline', 'Tự thử lại khi mất mạng (2s → 5s → 10s)'),
                ('auto_verify_integrity', 'Tự động xác minh tệp sau khi tải'),
                ('auto_install_after_download', 'Tự động cài đặt sau khi tải xong'),
            ]),
            ('Hiệu suất', [
                ('save_ram_mode', 'Tiết kiệm RAM khi quản lý model'),
                ('unload_idle_models', 'Tự giải phóng model không sử dụng'),
                ('throttle_on_preview', 'Giảm ưu tiên tải khi đang Preview video'),
                ('throttle_on_render', 'Giảm ưu tiên tải khi đang Render xuất video'),
            ]),
            ('Thông báo', [
                ('notify_enabled', 'Bật thông báo hệ thống'),
                ('notify_sound', 'Âm thanh thông báo'),
                ('notify_on_complete', 'Thông báo khi tác vụ hoàn tất'),
                ('notify_on_error', 'Thông báo khi phát sinh lỗi'),
                ('dnd_mode', 'Chế độ Không làm phiền (DND)'),
            ]),
            ('Giao diện', [
                ('sync_editor_theme', 'Đồng bộ Theme từ Editor'),
                ('enable_animations', 'Bật hiệu ứng chuyển động mượt'),
                ('enable_digital_led', 'Bật thanh tiến trình Digital LED'),
                ('enable_tech_pattern', 'Hiển thị họa tiết công nghệ trên thẻ thống kê'),
                ('reduce_motion', 'Giảm hiệu ứng chuyển động'),
            ]),
        ]
        for g_title, items in groups:
            card = tk.Frame(body, bg=t['card_bg'], padx=14, pady=10, highlightthickness=1, highlightbackground=t['border'])
            card.pack(fill='x', pady=(0, 10))
            tk.Label(card, text=g_title.upper(), bg=t['card_bg'], fg=t['accent'],
                     font=('Segoe UI Semibold', -11)).pack(anchor='w', pady=(0, 6))
            for k, lbl in items:
                v = tk.BooleanVar(value=bool(cfg.get(k, True)))
                self._cfg_vars[k] = v
                tk.Checkbutton(
                    card, text=lbl, variable=v, bg=t['card_bg'], fg=t['text_primary'],
                    selectcolor=t['input_bg'], activebackground=t['card_bg'], activeforeground=t['accent'],
                    font=('Segoe UI', -11),
                ).pack(anchor='w', pady=1)

        tk.Button(body, text='Lưu cấu hình Trung tâm hệ thống', command=self._save_settings,
                  bg=t['accent'], fg=t['accent_text'], bd=0, padx=16, pady=8, cursor='hand2',
                  font=('Segoe UI Semibold', -12)).pack(anchor='w', pady=(4, 12))

    # ── TAB SWITCHING (< 100ms, persistent frames, §05) ───────────────────────
    def switch_tab(self, tab_key: str):
        if tab_key not in self._tab_frames:
            return
        self._active_tab = tab_key
        t = self.tok
        for k, b in self._tab_btns.items():
            active = (k == tab_key)
            b.config(fg=t['accent'] if active else t['text_primary'])
            self._tab_ind[k].config(bg=t['accent'] if active else t['background_alt'])
        self._tab_frames[tab_key].lift()
        if tab_key == 'notices':
            self._render_notice_cards()
        elif tab_key == 'downloads':
            self._render_downloads_tab()

    def _set_status_filter(self, flt: str):
        self._status_filter = 'ALL' if self._status_filter == flt else flt
        self.switch_tab('resources')
        self._render_resource_rows()

    def _on_search_changed(self, *_):
        if self._search_timer:
            try:
                self.after_cancel(self._search_timer)
            except Exception:
                pass
        self._search_timer = self.after(150, self._render_resource_rows)

    def _on_esc(self, _e=None):
        if self.v_search.get().strip():
            self.v_search.set('')
            return 'break'
        self._on_close()
        return 'break'

    # ── RENDERING REAL DATA ───────────────────────────────────────────────────
    def _refresh_all_views(self):
        cnt = self.mgr.counts()
        self.card_ready.set_value(cnt['ready'])
        self.card_missing.set_value(cnt['not_installed'])
        self.card_dl.set_value(cnt['downloading'])
        self.card_err.set_value(cnt['issues'])

        # Real badges on tabs (§05)
        unread = self.ui.bell.inbox.unread() if (hasattr(self.ui, 'bell') and self.ui.bell) else 0
        self._set_badge('notices', unread)
        self._set_badge('downloads', cnt['downloading'])
        self._set_badge('updates', 0)

        # Real disk free space (§22)
        free_gb = SRM.get_disk_free_gb(self.mgr.settings.get('resource_dir', ''))
        self.lbl_disk.config(text=f'Còn trống {free_gb:.0f} GB' if free_gb >= 10 else f'Còn trống {free_gb:.1f} GB')

        self._render_resource_rows()
        if self._active_tab == 'notices':
            self._render_notice_cards()
        elif self._active_tab == 'downloads':
            self._render_downloads_tab()

    def _set_badge(self, key: str, count: int):
        b = self._tab_badges.get(key)
        if not b:
            return
        if count > 0:
            b.config(text=str(count))
            b.pack(side='left', padx=(6, 0))
        else:
            b.pack_forget()

    def _render_resource_rows(self):
        for w in self.res_inner.winfo_children():
            w.destroy()
        t = self.tok
        q = SRM.strip_vi_accents(self.v_search.get().strip())
        grp = self.v_group.get()

        shown = 0
        for spec in SRM.RESOURCE_MANIFEST:
            st = self.mgr.states[spec.id]
            if grp != 'Tất cả nhóm' and spec.group != grp:
                continue
            if self._status_filter == 'READY' and st.status != SRM.ResourceStatus.READY.value:
                continue
            elif self._status_filter == 'NOT_INSTALLED' and st.status != SRM.ResourceStatus.NOT_INSTALLED.value:
                continue
            elif self._status_filter == 'ISSUES' and st.status not in (
                SRM.ResourceStatus.FAILED.value, SRM.ResourceStatus.CORRUPTED.value, SRM.ResourceStatus.INCOMPATIBLE.value
            ):
                continue
            if q:
                hay = SRM.strip_vi_accents(f'{spec.name} {spec.desc} {spec.group} {spec.languages}')
                if q not in hay:
                    continue

            shown += 1
            row = tk.Frame(self.res_inner, bg=t['surface'], height=68, padx=14)
            row.pack(fill='x')
            row.pack_propagate(False)

            # 1. 40x40 color-coded vector icon badge (§08)
            bg_b, fg_b, tag_b = ICON_BADGE_COLORS.get(spec.icon_kind, ('#1B2D3D', t['accent'], 'AI'))
            ic = tk.Canvas(row, width=40, height=40, bg=t['surface'], bd=0, highlightthickness=0)
            ic.pack(side='left', pady=14)
            ic.create_rectangle(1, 1, 39, 39, fill=bg_b, outline=fg_b, width=1)
            ic.create_text(20, 20, text=tag_b, fill=fg_b, font=('Consolas', -12, 'bold'))

            # 2. Title + Description
            info = tk.Frame(row, bg=t['surface'])
            info.pack(side='left', fill='y', padx=(14, 10), pady=12)
            tk.Label(info, text=spec.name, bg=t['surface'], fg=t['text_primary'],
                     font=('Segoe UI Semibold', -15), anchor='w').pack(anchor='w')
            tk.Label(info, text=spec.desc, bg=t['surface'], fg=t['text_secondary'],
                     font=('Segoe UI', -12), anchor='w').pack(anchor='w')

            # 5. Three-dot menu (rightmost)
            b_more = tk.Button(row, text='⋮', command=lambda s=spec: self._show_item_menu(s),
                               bg=t['surface'], fg=t['text_secondary'], activebackground=t['surface_hover'],
                               bd=0, width=3, cursor='hand2', font=('Segoe UI', -15, 'bold'))
            b_more.pack(side='right', padx=(4, 0))

            # 4. Primary Action Button
            act_txt, act_cmd, act_fg, act_bdr = self._action_for_state(st)
            b_act = tk.Button(row, text=act_txt, command=act_cmd, width=14,
                              bg=t['card_bg'], fg=act_fg, activebackground=t['surface_hover'],
                              highlightthickness=1, highlightbackground=act_bdr, bd=0,
                              pady=6, cursor='hand2', font=('Segoe UI Semibold', -12))
            b_act.pack(side='right', padx=(10, 4))

            # 3. Center Status LED OR Digital Segmented LED Progress Bar (§10, §12, §16)
            mid = tk.Frame(row, bg=t['surface'])
            mid.pack(side='right', padx=14)
            if st.status in (SRM.ResourceStatus.PREPARING.value, SRM.ResourceStatus.CONNECTING.value,
                             SRM.ResourceStatus.DOWNLOADING.value, SRM.ResourceStatus.PAUSED.value,
                             SRM.ResourceStatus.VERIFYING.value, SRM.ResourceStatus.INSTALLING.value,
                             SRM.ResourceStatus.WAITING_NETWORK.value, SRM.ResourceStatus.RETRY_WAIT.value,
                             SRM.ResourceStatus.RESUMING.value):
                led = DigitalLedProgress(mid, t, width=152, height=10)
                led.set_progress(st.progress_pct)
                led.pack(side='left', padx=(0, 10))
                if st.status in (SRM.ResourceStatus.PREPARING.value, SRM.ResourceStatus.CONNECTING.value,
                                 SRM.ResourceStatus.WAITING_NETWORK.value, SRM.ResourceStatus.RETRY_WAIT.value,
                                 SRM.ResourceStatus.RESUMING.value):
                    txt_p = f'{int(round(st.progress_pct))}% • {SRM.STATUS_LABELS_VI.get(st.status, st.status)}'
                else:
                    spd_s = f' • {st.speed_mbps:.1f} MB/s' if st.speed_mbps > 0 else ''
                    mb_s = f' ({st.downloaded_mb:.1f}/{st.total_mb:.1f} MB)' if st.total_mb > 0 else ''
                    txt_p = f'{int(round(st.progress_pct))}%{spd_s}{mb_s}'
                tk.Label(mid, text=txt_p, bg=t['surface'],
                         fg=t['warning'] if st.status in (SRM.ResourceStatus.WAITING_NETWORK.value, SRM.ResourceStatus.RETRY_WAIT.value) else t['text_primary'],
                         font=('Consolas', -11), width=22, anchor='w').pack(side='left')
            else:
                led_col = {
                    SRM.ResourceStatus.READY.value: t['success'],
                    SRM.ResourceStatus.FAILED.value: t['error'],
                    SRM.ResourceStatus.CORRUPTED.value: t['warning'],
                    SRM.ResourceStatus.QUEUED.value: t['secondary_accent'],
                }.get(st.status, t['text_disabled'])
                dot = tk.Canvas(mid, width=10, height=10, bg=t['surface'], bd=0, highlightthickness=0)
                dot.create_oval(1, 1, 9, 9, fill=led_col, outline='')
                dot.pack(side='left', padx=(0, 8))
                lbl_s = SRM.STATUS_LABELS_VI.get(st.status, st.status)
                tk.Label(mid, text=lbl_s, bg=t['surface'], fg=t['text_primary'] if st.status == SRM.ResourceStatus.READY.value else t['text_secondary'],
                         font=('Segoe UI', -12), width=16, anchor='w').pack(side='left')

            tk.Frame(self.res_inner, bg=t['border'], height=1).pack(fill='x', padx=14)

        if shown == 0:
            tk.Label(self.res_inner, text='Không tìm thấy tài nguyên phù hợp với bộ lọc hiện tại.',
                     bg=t['surface'], fg=t['text_secondary'], font=('Segoe UI', -13), pady=32).pack()

    def _action_for_state(self, st: SRM.ResourceRuntimeState):
        t = self.tok
        sid = st.spec.id
        if st.status == SRM.ResourceStatus.READY.value:
            return ('Kiểm tra', lambda: self._test_single(st.spec), t['text_primary'], t['border'])
        if st.status in (SRM.ResourceStatus.PREPARING.value, SRM.ResourceStatus.CONNECTING.value,
                         SRM.ResourceStatus.DOWNLOADING.value, SRM.ResourceStatus.WAITING_NETWORK.value,
                         SRM.ResourceStatus.RETRY_WAIT.value, SRM.ResourceStatus.RESUMING.value):
            return ('II  Tạm dừng', lambda r=sid: self.mgr.pause_download(r), t['text_primary'], t['border_active'])
        if st.status == SRM.ResourceStatus.PAUSED.value:
            return ('▶  Tiếp tục', lambda r=sid: self.mgr.resume_download(r), t['accent'], t['accent'])
        if st.status == SRM.ResourceStatus.QUEUED.value:
            return ('Hủy chờ', lambda r=sid: self.mgr.cancel_download(r), t['warning'], t['warning'])
        if st.status == SRM.ResourceStatus.FAILED.value:
            return ('↻  Thử lại', lambda sp=st.spec: self._trigger_download(sp), t['error'], t['error'])
        if st.status == SRM.ResourceStatus.CORRUPTED.value:
            return ('Sửa chữa', lambda sp=st.spec: self._trigger_download(sp), t['warning'], t['warning'])
        return ('↓  Tải xuống', lambda sp=st.spec: self._trigger_download(sp), t['accent'], t['accent'])

    def _trigger_download(self, spec: SRM.ResourceSpec):
        SRM.log_resource_event('resource', 'BUTTON_CLICKED', spec.id, f'user clicked download for {spec.name}')
        ok, msg = self.mgr.start_download(spec.id)
        # Immediate synchronous UI refresh so row switches to "Đang chuẩn bị…" & counter jumps 0 -> 1 (§01, §13)
        self._refresh_all_views()
        if not ok:
            mb.showwarning('Không thể tải xuống', msg, parent=self)

    def _test_single(self, spec: SRM.ResourceSpec):
        st = self.mgr.verifier.check_one(spec, force_net=True)
        self.mgr.states[spec.id] = st
        self._refresh_all_views()
        mb.showinfo(
            f'Kiểm tra {spec.name}',
            f'Trạng thái: {SRM.STATUS_LABELS_VI.get(st.status, st.status)}\n'
            f'Chi tiết: {st.detail}\n'
            f'Đường dẫn: {st.local_path or "—"}\n'
            f'Giấy phép: {spec.license}  •  Thiết bị: {spec.device}',
            parent=self,
        )

    def _show_item_menu(self, spec: SRM.ResourceSpec):
        st = self.mgr.states[spec.id]
        t = self.tok
        m = tk.Menu(self, tearoff=0, bg=t['card_bg'], fg=t['text_primary'],
                    activebackground=t['surface_hover'], activeforeground=t['accent'])
        m.add_command(label='Xem chi tiết & Kiểm tra', command=lambda: self._test_single(spec))
        if st.status != SRM.ResourceStatus.READY.value:
            m.add_command(label='Tải xuống / Cài đặt', command=lambda: self._trigger_download(spec))
        else:
            m.add_command(label=spec.test_label, command=lambda: self._test_single(spec))
        if st.local_path:
            m.add_command(label='Sao chép đường dẫn', command=lambda: (self.clipboard_clear(), self.clipboard_append(st.local_path)))
            if Path(st.local_path).exists() and sys.platform == 'win32':
                p_dir = str(Path(st.local_path).parent if Path(st.local_path).is_file() else Path(st.local_path))
                m.add_command(label='Mở thư mục lưu', command=lambda d=p_dir: os.startfile(d))
        m.add_separator()
        m.add_command(label='Mở nguồn chính thức (Web)', command=lambda u=spec.official_url: webbrowser.open(u))
        try:
            m.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            m.grab_release()

    def _render_notice_cards(self):
        for w in self.not_inner.winfo_children():
            w.destroy()
        t = self.tok
        events = list(self.ui.bell.inbox.events) if (hasattr(self.ui, 'bell') and self.ui.bell) else []
        if not events:
            tk.Label(self.not_inner, text='Chưa có thông báo mới trong phiên làm việc này.',
                     bg=t['surface'], fg=t['text_secondary'], font=('Segoe UI', -13), pady=36).pack()
            return
        for ev in events:
            card = tk.Frame(self.not_inner, bg=t['card_bg'], padx=14, pady=10,
                            highlightthickness=1, highlightbackground=t['border'])
            card.pack(fill='x', padx=10, pady=5)
            kind = ev.get('kind', 'Thông báo')
            col = t['error'] if kind == 'Lỗi' else (t['warning'] if kind == 'Cảnh báo' else t['success'])
            top = tk.Frame(card, bg=t['card_bg'])
            top.pack(fill='x')
            tk.Label(top, text=f'[{kind}]  {ev.get("title", "")}', bg=t['card_bg'], fg=col,
                     font=('Segoe UI Semibold', -13)).pack(side='left')
            ts_s = time.strftime('%H:%M:%S', time.localtime(ev.get('time', time.time())))
            tk.Label(top, text=ts_s, bg=t['card_bg'], fg=t['text_disabled'], font=('Consolas', -10)).pack(side='right')
            tk.Label(card, text=ev.get('body', ''), bg=t['card_bg'], fg=t['text_primary'],
                     font=('Segoe UI', -12), anchor='w', justify='left', wraplength=820).pack(fill='x', pady=(4, 0))

    def _render_downloads_tab(self):
        for w in self.dl_inner.winfo_children():
            w.destroy()
        t = self.tok
        active = [st for st in self.mgr.states.values() if st.status in (
            SRM.ResourceStatus.PREPARING.value, SRM.ResourceStatus.CONNECTING.value,
            SRM.ResourceStatus.DOWNLOADING.value, SRM.ResourceStatus.QUEUED.value,
            SRM.ResourceStatus.PAUSED.value, SRM.ResourceStatus.VERIFYING.value,
            SRM.ResourceStatus.INSTALLING.value, SRM.ResourceStatus.FAILED.value,
            SRM.ResourceStatus.WAITING_NETWORK.value, SRM.ResourceStatus.RETRY_WAIT.value,
            SRM.ResourceStatus.RESUMING.value,
        )]
        if not active:
            tk.Label(self.dl_inner, text='Không có tác vụ tải xuống nào đang chạy.\nBạn có thể đóng cửa sổ này trong khi tải — tiến trình vẫn chạy nền an toàn.',
                     bg=t['surface'], fg=t['text_secondary'], font=('Segoe UI', -13), pady=40).pack()
            return
        for st in active:
            row = tk.Frame(self.dl_inner, bg=t['card_bg'], padx=14, pady=10,
                           highlightthickness=1, highlightbackground=t['border'])
            row.pack(fill='x', padx=10, pady=6)
            top_r = tk.Frame(row, bg=t['card_bg'])
            top_r.pack(fill='x')
            tk.Label(top_r, text=f'{st.spec.name}  —  {SRM.STATUS_LABELS_VI.get(st.status, st.status)}',
                     bg=t['card_bg'], fg=t['text_primary'], font=('Segoe UI Semibold', -13)).pack(side='left')
            # Inline Pause/Resume + Cancel buttons (§16)
            sid = st.spec.id
            tk.Button(top_r, text='Hủy', command=lambda r=sid: self.mgr.cancel_download(r),
                      bg=t['surface_elevated'], fg=t['error'], bd=0, padx=10, pady=3, cursor='hand2',
                      font=('Segoe UI', -11)).pack(side='right', padx=(6, 0))
            if st.status == SRM.ResourceStatus.PAUSED.value:
                tk.Button(top_r, text='▶ Tiếp tục', command=lambda r=sid: self.mgr.resume_download(r),
                          bg=t['surface_elevated'], fg=t['accent'], bd=0, padx=10, pady=3, cursor='hand2',
                          font=('Segoe UI Semibold', -11)).pack(side='right')
            elif st.status == SRM.ResourceStatus.FAILED.value:
                tk.Button(top_r, text='↻ Thử lại', command=lambda r=sid: self.mgr.start_download(r),
                          bg=t['surface_elevated'], fg=t['warning'], bd=0, padx=10, pady=3, cursor='hand2',
                          font=('Segoe UI Semibold', -11)).pack(side='right')
            else:
                tk.Button(top_r, text='II Tạm dừng', command=lambda r=sid: self.mgr.pause_download(r),
                          bg=t['surface_elevated'], fg=t['text_primary'], bd=0, padx=10, pady=3, cursor='hand2',
                          font=('Segoe UI', -11)).pack(side='right')

            prog_r = tk.Frame(row, bg=t['card_bg'])
            prog_r.pack(fill='x', pady=(6, 0))
            led = DigitalLedProgress(prog_r, t, width=260, height=10)
            led.set_progress(st.progress_pct)
            led.pack(side='left', padx=(0, 12))
            mb_txt = f'{st.downloaded_mb:.1f}/{st.total_mb:.1f} MB' if st.total_mb > 0 else f'{st.downloaded_mb:.1f} MB'
            spd_txt = f' • {st.speed_mbps:.1f} MB/s' if st.speed_mbps > 0 else ''
            tk.Label(prog_r, text=f'{int(round(st.progress_pct))}% • {mb_txt}{spd_txt}',
                     bg=t['card_bg'], fg=t['text_secondary'], font=('Consolas', -11)).pack(side='left')
            if st.error_msg:
                tk.Label(row, text=st.error_msg, bg=t['card_bg'], fg=t['error'], font=('Segoe UI', -11), wraplength=760, justify='left').pack(anchor='w', pady=(4, 0))
                er_r = tk.Frame(row, bg=t['card_bg'])
                er_r.pack(anchor='w', pady=(4, 0))
                tk.Button(er_r, text='Sao chép lỗi', command=lambda m=st.error_msg: (self.clipboard_clear(), self.clipboard_append(m)),
                          bg=t['surface_elevated'], fg=t['text_secondary'], bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
                tk.Button(er_r, text='Mở thư mục log', command=lambda: os.startfile(str(SRM.RESOURCE_LOGS_DIR)) if (sys.platform == 'win32' and SRM.RESOURCE_LOGS_DIR.exists()) else None,
                          bg=t['surface_elevated'], fg=t['text_secondary'], bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

    def _open_recommended_packs(self):
        """Smart 3-Pack Recommended Installer Dialog (§15)."""
        t = self.tok
        win = tk.Toplevel(self, bg=t['background'])
        win.title('TunVN — Tải gói tài nguyên AI đề xuất')
        win.transient(self)
        win.geometry('620x460')
        fr = tk.Frame(win, bg=t['background'], padx=16, pady=14)
        fr.pack(fill='both', expand=True)
        tk.Label(fr, text='Chọn gói tài nguyên AI phù hợp phần cứng', bg=t['background'], fg=t['accent'],
                 font=('Segoe UI Semibold', -15)).pack(anchor='w', pady=(0, 8))

        free_gb = SRM.get_disk_free_gb(self.mgr.settings.get('resource_dir', ''))
        tk.Label(fr, text=f'Dung lượng trống ổ đĩa lưu model: {free_gb:.1f} GB',
                 bg=t['background'], fg=t['text_secondary'], font=('Segoe UI', -11)).pack(anchor='w', pady=(0, 10))

        v_pack = tk.StringVar(value=list(SRM.RECOMMENDED_PACKS.keys())[1])
        chk_vars = {}
        list_fr = tk.Frame(fr, bg=t['card_bg'], padx=12, pady=10, highlightthickness=1, highlightbackground=t['border'])

        def _render_pack(*_):
            for w in list_fr.winfo_children():
                w.destroy()
            chk_vars.clear()
            pinfo = SRM.RECOMMENDED_PACKS[v_pack.get()]
            tk.Label(list_fr, text=pinfo['desc'], bg=t['card_bg'], fg=t['text_secondary'],
                     font=('Segoe UI', -11)).pack(anchor='w', pady=(0, 6))
            for rid in pinfo['ids']:
                st = self.mgr.states.get(rid)
                if not st:
                    continue
                already = (st.status == SRM.ResourceStatus.READY.value)
                v = tk.BooleanVar(value=not already)
                chk_vars[rid] = v
                tag = ' (Đã cài sẵn)' if already else f' (~{st.spec.est_size_mb:.0f} MB)'
                tk.Checkbutton(
                    list_fr, text=f'{st.spec.name}{tag}', variable=v,
                    state='disabled' if already else 'normal',
                    bg=t['card_bg'], fg=t['text_disabled'] if already else t['text_primary'],
                    selectcolor=t['input_bg'], font=('Segoe UI', -11),
                ).pack(anchor='w', pady=2)

        for pname in SRM.RECOMMENDED_PACKS:
            tk.Radiobutton(
                fr, text=pname, variable=v_pack, value=pname, command=_render_pack,
                bg=t['background'], fg=t['text_primary'], selectcolor=t['input_bg'],
                activebackground=t['background'], activeforeground=t['accent'], font=('Segoe UI Semibold', -11),
            ).pack(anchor='w', pady=2)

        list_fr.pack(fill='both', expand=True, pady=10)
        _render_pack()

        foot = tk.Frame(fr, bg=t['background'])
        foot.pack(fill='x')

        def _go():
            picked = [rid for rid, v in chk_vars.items() if v.get()]
            for rid in picked:
                self.mgr.start_download(rid)
            win.destroy()
            if picked:
                self.switch_tab('downloads')

        tk.Button(foot, text='Tải xuống', command=_go, bg=t['accent'], fg=t['accent_text'],
                  bd=0, padx=16, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right')
        tk.Button(foot, text='Hủy', command=win.destroy, bg=t['card_bg'], fg=t['text_primary'],
                  bd=0, padx=12, pady=6, cursor='hand2').pack(side='right', padx=(0, 8))

    def _open_resource_folder(self):
        p = Path(self.mgr.settings.get('resource_dir') or version_info.get_models_root())
        p.mkdir(parents=True, exist_ok=True)
        if sys.platform == 'win32':
            os.startfile(str(p))

    def _check_all_now(self):
        self.mgr.refresh_all_async(force_net=True)
        self.ui.status('Đang kiểm tra toàn bộ tài nguyên AI trong nền…')

    def _repair_all_clicked(self):
        """[Kiểm tra và sửa tất cả] — scan failed/resumable resources, Ollama & AI errors with confirmation (§17)."""
        plan = self.mgr.repair_all_plan()
        failed_ai_count = 0
        try:
            ai_mgr = getattr(self.ui, 'ai_recovery', None)
            if ai_mgr is not None and hasattr(ai_mgr, 'errors'):
                failed_ai_count = sum(
                    1 for r in ai_mgr.errors.records
                    if r.status in ('FAILED', 'WARNING', 'STALE')
                )
        except Exception:
            failed_ai_count = 0

        lines = []
        if plan['repair_ids']:
            names = [self.mgr.states[r].spec.name for r in plan['repair_ids'] if r in self.mgr.states]
            lines.append(f'• Tiếp tục / sửa chữa {len(names)} tài nguyên: {", ".join(names)}')
        if plan['ollama_needs_start']:
            lines.append('• Khởi động lại dịch vụ Ollama cục bộ (127.0.0.1:11434)')
        if failed_ai_count > 0:
            lines.append(f'• Mở trình phục hồi cho {failed_ai_count} câu tác vụ AI bị lỗi / cần kiểm tra')

        if not lines:
            self._check_all_now()
            mb.showinfo('Hệ thống ổn định', 'Không phát hiện tài nguyên hỏng, tác vụ tải gián đoạn hay lỗi AI cần sửa.\nĐã kích hoạt kiểm tra lại toàn bộ tài nguyên trong nền.', parent=self)
            return

        msg = 'Phát hiện các mục cần khôi phục:\n\n' + '\n'.join(lines) + '\n\nBạn có muốn tự động kiểm tra và sửa ngay bây giờ không?'
        if not mb.askyesno('Kiểm tra và sửa tất cả', msg, parent=self):
            return

        res = self.mgr.execute_repair_all(resource_ids=plan['repair_ids'], recover_ollama=True)
        if res.get('queued'):
            self.switch_tab('downloads')
        if failed_ai_count > 0:
            try:
                import ai_recovery_dialog as _ard
                _ard.open_recovery_dialog(self.ui)
            except Exception:
                pass
        self._refresh_all_views()
        self.ui.status(f"✓ Đã kích hoạt tự động sửa chữa ({len(res.get('queued', []))} tài nguyên)")

    def _mark_all_notices_read(self):
        if hasattr(self.ui, 'bell') and self.ui.bell:
            self.ui.bell.inbox.acknowledge()
            self.ui.bell.paint()
            self._refresh_all_views()

    def _clear_read_notices(self):
        if hasattr(self.ui, 'bell') and self.ui.bell:
            self.ui.bell.clear_read()
            self._refresh_all_views()

    def _save_settings(self):
        cfg = SRM.load_center_settings()
        for k, v in self._cfg_vars.items():
            cfg[k] = bool(v.get())
        SRM.save_center_settings(cfg)
        self.mgr.settings = cfg
        self.ui.status('✓ Đã lưu cài đặt Trung tâm hệ thống')

    # ── P0 OPTIMIZATION & RESOURCE CLEANUP ACTIONS (§12, §13) ────────────────
    def _evict_idle_models_clicked(self):
        import ai_runtime_core as AIR
        freed = AIR.GLOBAL_MODELS.evict_idle(max_idle_s=0.0)
        st = AIR.GLOBAL_MODELS.stats()
        msg = f'Đã giải phóng {freed} model đang rảnh khỏi RAM/VRAM.\nĐang giữ: {st["count"]} model (đang chạy: {st["running"]}).'
        self.ui.status(f'✓ Giải phóng {freed} model đang rảnh')
        mb.showinfo('Giải phóng model đang rảnh', msg, parent=self)

    def _optimize_system_clicked(self):
        import ai_runtime_core as AIR
        freed = AIR.GLOBAL_MODELS.evict_idle(max_idle_s=0.0)
        AIR.GLOBAL_CACHE.invalidate()
        cpu_b = AIR.configure_cpu_thread_budgets(reserve_for_ui=2)
        hw = SRM.hardware_compatibility_report()
        msg = (
            f'✓ Đã tối ưu bộ nhớ & luồng xử lý:\n'
            f'• Giải phóng {freed} model AI đang rảnh\n'
            f'• Giới hạn luồng AI: {cpu_b["ai_threads"]}/{cpu_b["cpu_count"]} luồng (dành CPU cho UI & Player)\n'
            f'• RAM trống: {hw["ram_free_gb"]} / {hw["ram_total_gb"]} GB\n'
            f'• GPU: {hw["gpu_name"]} (VRAM trống: {hw["vram_free_mb"]} / {hw["vram_total_mb"]} MB)'
        )
        self.ui.status('✓ Đã tối ưu hệ thống & giải phóng bộ nhớ')
        mb.showinfo('Tối ưu hệ thống', msg, parent=self)

    def _cleanup_redundant_clicked(self):
        preview = SRM.cleanup_redundant_tunvn_models(dry_run=True)
        if preview['candidates_count'] == 0:
            mb.showinfo('Dọn tài nguyên dư thừa', 'Không phát hiện model cũ hoặc tệp tải lỗi dư thừa trong thư mục TunVN.', parent=self)
            return
        sample = '\n'.join(f"• {x['rel']} ({x['size_mb']:.1f} MB)" for x in preview['items'][:10])
        if len(preview['items']) > 10:
            sample += f"\n… và {len(preview['items']) - 10} mục khác"
        ask = (
            f"Phát hiện {preview['candidates_count']} tài nguyên TunVN cũ/dư thừa ({preview['freed_mb']:.1f} MB):\n\n"
            f"{sample}\n\n"
            f"Các mục này sẽ được chuyển an toàn vào thư mục khôi phục `_quarantine/` "
            f"(KHÔNG xóa Ollama, Hugging Face Cache, CUDA, FFmpeg hay dự án cá nhân).\n\nTiếp tục dọn?"
        )
        if not mb.askyesno('Xác nhận dọn tài nguyên dư thừa', ask, parent=self):
            return
        res = SRM.cleanup_redundant_tunvn_models(dry_run=False)
        self._refresh_all_views()
        self.ui.status(f"✓ Đã chuyển {res['moved_count']} mục dư thừa ({res['freed_mb']:.1f} MB) vào _quarantine/")
        mb.showinfo('Hoàn tất dọn dẹp an toàn',
                    f"Đã chuyển {res['moved_count']} mục ({res['freed_mb']:.1f} MB) sang:\n{res['quarantine_dir']}",
                    parent=self)

    def _check_compatibility_clicked(self):
        hw = SRM.hardware_compatibility_report()
        inv = SRM.inventory_local_models()
        msg = (
            f"CPU: {hw['cpu_cores']} luồng  •  RAM: {hw['ram_free_gb']} / {hw['ram_total_gb']} GB trống\n"
            f"GPU: {hw['gpu_name']}  •  VRAM: {hw['vram_free_mb']} / {hw['vram_total_mb']} MB trống\n"
            f"CTranslate2 CUDA: {'Sẵn sàng' if hw['ctranslate2_cuda'] else 'CPU'}  •  "
            f"ONNX Runtime: {'Sẵn sàng' if hw['onnxruntime_ready'] else 'Thiếu'}  •  "
            f"FFmpeg: {'Sẵn sàng' if hw['ffmpeg_ready'] else 'Thiếu'}\n\n"
            f"Thư mục model TunVN: {inv['total_mb']:.1f} MB\n"
            f"• Model chính (A): {inv['counts']['A']}  •  Dự phòng (B): {inv['counts']['B']}  •  Tùy chọn (C): {inv['counts']['C']}\n"
            f"• Model cũ/lỗi có thể dọn (D/F): {inv['counts']['D'] + inv['counts']['F']} ({inv['redundant_mb']:.1f} MB)"
        )
        mb.showinfo('Kiểm tra tương thích hệ thống', msg, parent=self)

    # ── FRAMELESS WINDOW CONTROLS ─────────────────────────────────────────────
    def _tb_down(self, ev):
        self._drag_origin = (ev.x_root - self.winfo_x(), ev.y_root - self.winfo_y())

    def _tb_drag(self, ev):
        if self._drag_origin and not self._maximized:
            nx = ev.x_root - self._drag_origin[0]
            ny = ev.y_root - self._drag_origin[1]
            self.geometry(f'+{nx}+{ny}')

    def _toggle_maximize(self):
        if self._maximized:
            self.geometry(self._normal_geom)
            self._maximized = False
        else:
            self._normal_geom = self.geometry()
            self.geometry(f'{self.winfo_screenwidth()}x{self.winfo_screenheight() - 40}+0+0')
            self._maximized = True

    def _minimize_win(self):
        self.withdraw()

    def _on_theme_change(self, _tm=None):
        if not self.winfo_exists():
            return
        self.tok = _resolve_tokens(self.tm)
        for c in (self.card_ready, self.card_missing, self.card_dl, self.card_err):
            c.update_tokens(self.tok)
        self._refresh_all_views()

    def _poll_queue(self):
        if not self.winfo_exists():
            return
        dirty = False
        try:
            while True:
                self._ui_queue.get_nowait()
                dirty = True
        except queue.Empty:
            pass
        if dirty:
            self._refresh_all_views()
        self._poll_id = self.after(150, self._poll_queue)

    def _on_close(self):
        if self._poll_id:
            try:
                self.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        self.mgr.unsubscribe(self._on_mgr_evt)
        self.ui._sys_center_win = None
        self.destroy()


def open_system_center(ui, initial_tab='resources'):
    """Open or raise TV TunVN | Trung tâm hệ thống (preserves background downloads when closed/reopened!)."""
    existing = getattr(ui, '_sys_center_win', None)
    if existing is not None and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        existing.switch_tab(initial_tab)
        return existing
    win = SystemCenterDialog(ui, initial_tab=initial_tab)
    ui._sys_center_win = win
    return win
