"""DM Tool • Live Subtitle Font & 16 Quick Presets Panel (Left Panel).
Single-click any subtitle on Player -> opens this panel with 16 real style presets,
direct Font dropdown + Font OS picker, scope selector, and live sliders/controls."""
from copy import deepcopy
import tkinter as tk
from tkinter import colorchooser, ttk

import font_manager
import lettering as L
from studio_core import TEXT, subtitles

# 16 real style presets (§03) — every tile previews its actual font/color/border/bg!
QUICK_SUBTITLE_PRESETS = [
    ('Vàng CapCut', {'font': 'Arial', 'color': '#FFE344', 'edge': '#000000', 'outline': 4, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Trắng cổ điển', {'font': 'Arial', 'color': '#FFFFFF', 'edge': '#101018', 'outline': 2, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Hộp đen', {'font': 'Segoe UI', 'color': '#FFFFFF', 'edge': '#000000', 'outline': 0, 'shadow': 0, 'bold': True, 'italic': False, 'bg_enabled': True, 'bg_color': '#000000', 'bg_alpha': 78, 'effect': 'Tĩnh'}),
    ('Neon TikTok', {'font': 'Arial', 'color': '#00F2EA', 'edge': '#FF0050', 'outline': 3, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Phát sáng'}),
    ('Đỏ viền vàng', {'font': 'Arial', 'color': '#FF3B30', 'edge': '#FFD60A', 'outline': 4, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Điện ảnh ánh vàng', {'font': 'Times New Roman', 'color': '#F5D07A', 'edge': '#1A1408', 'outline': 2, 'shadow': 3, 'bold': True, 'italic': True, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Netflix Clean', {'font': 'Segoe UI', 'color': '#FFFFFF', 'edge': '#000000', 'outline': 1, 'shadow': 2, 'bold': False, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Hộp vàng', {'font': 'Arial', 'color': '#111111', 'edge': '#FFD60A', 'outline': 0, 'shadow': 0, 'bold': True, 'italic': False, 'bg_enabled': True, 'bg_color': '#FFD60A', 'bg_alpha': 92, 'effect': 'Tĩnh'}),
    ('Trắng viền đen', {'font': 'Tahoma', 'color': '#FFFFFF', 'edge': '#000000', 'outline': 4, 'shadow': 1, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Vàng viền đen', {'font': 'Tahoma', 'color': '#FFD700', 'edge': '#000000', 'outline': 4, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Hồng pastel', {'font': 'Segoe UI', 'color': '#FFB3D9', 'edge': '#4A153B', 'outline': 3, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Gradient', {'font': 'Arial', 'color': '#7CF5FF', 'edge': '#5B2EFF', 'outline': 3, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Phát sáng'}),
    ('Chữ nổi 3D', {'font': 'Arial', 'color': '#FFFFFF', 'edge': '#1F2937', 'outline': 3, 'shadow': 6, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Viền xanh neon', {'font': 'Arial', 'color': '#FFFFFF', 'edge': '#00E5FF', 'outline': 4, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Phát sáng'}),
    ('Bóng đổ mềm', {'font': 'Segoe UI', 'color': '#F8FAFC', 'edge': '#0F172A', 'outline': 1, 'shadow': 5, 'bold': False, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Phụ đề tối giản', {'font': 'Calibri', 'color': '#EAEAEA', 'edge': '#101018', 'outline': 1, 'shadow': 0, 'bold': False, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
]

SCOPE_MAP = [
    ('Câu đang chọn', 'current'),
    ('Các câu được chọn', 'selected'),
    ('Toàn bộ Track phụ đề', 'track'),
]


def apply_preset_to_scope(ui, c, preset_style):
    """Apply a Quick Preset immediately to current cue / selected cues / entire track in one Undo step."""
    if not c or c['k'] not in TEXT or c['k'] in ui.m.get('locked', []):
        ui.status('Track phụ đề đang bị khóa')
        return False
    scope = getattr(ui, 'style_scope', 'current')
    if scope == 'track':
        targets = [x for x in subtitles(ui.m, c['k']) if x['k'] not in ui.m.get('locked', [])]
    elif scope == 'selected' and len(ui.ids) > 1:
        targets = [x for x in ui.m['clips'] if x['id'] in ui.ids and x['k'] in TEXT and x['k'] not in ui.m.get('locked', [])]
    else:
        targets = [c]
    if not targets:
        return False
    ui.mark()
    for x in targets:
        # Preserve size, x, y, anchor, alpha, spacing, angle while applying preset look
        x['style'].update(deepcopy(preset_style))
    if not ui.playing and not (c['a'] <= ui.at < c['b']):
        ui.at = min(ui.m['dur'] - 1, c['a'] + min(100, max(0, (c['b'] - c['a']) // 2)))
    ui.inspector()
    ui.schedule_draw()
    ui.refresh(False)
    return True


class LiveSubtitleStylePanel(tk.Frame):
    """Scrollable Left-Panel Live Subtitle Editor with 16 Quick Presets + Direct Font + Font OS."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'])
        self._bg_role = 'main_panel_bg'
        self.tm.register(self, bg='main_panel_bg')

        # Scrollable canvas wrapper
        cv = tk.Canvas(self, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        self.tm.register(cv, bg='main_panel_bg')

        self.inner = tk.Frame(cv, bg=p['main_panel_bg'], padx=8, pady=6)
        self.tm.register(self.inner, bg='main_panel_bg')
        win_id = cv.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(win_id, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        self.render()

    def _active_sub(self):
        c = self.ui.current()
        if c and c['k'] in TEXT:
            return c
        for k in ('S2', 'S1', 'T1'):
            items = subtitles(self.ui.m, k)
            if items:
                return items[0]
        return None

    def render(self):
        for w in self.inner.winfo_children():
            w.destroy()
        p = self.tm.colors
        f = self.inner
        c = self._active_sub()

        # Header + quick STT/SRT actions
        hdr = tk.Frame(f, bg=p['main_panel_bg'])
        hdr.pack(fill='x', pady=(0, 6))
        tk.Label(hdr, text='Phụ đề & Font trực tiếp', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')
        tk.Button(hdr, text='🎙 STT', command=lambda: self.ui.tl_actions.open_stt_dialog(None),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=7, pady=2, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='right')
        tk.Button(hdr, text='🌐 Dịch', command=lambda: self.ui.tl_actions.open_translate_subtitle_dialog(c),
                  bg=p['card_bg'], fg=p['accent'], bd=0, padx=7, pady=2, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 4))

        # Scope selector (§07)
        srow = tk.Frame(f, bg=p['main_panel_bg'])
        srow.pack(fill='x', pady=(0, 6))
        tk.Label(srow, text='Phạm vi:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        rev_scope = {v: lbl for lbl, v in SCOPE_MAP}
        self._v_scope = tk.StringVar(value=rev_scope.get(getattr(self.ui, 'style_scope', 'current'), 'Câu đang chọn'))
        sc_cb = ttk.Combobox(srow, textvariable=self._v_scope, values=[x[0] for x in SCOPE_MAP], state='readonly', width=18)
        sc_cb.pack(side='right', fill='x', expand=True, padx=(6, 0))
        sc_cb.bind('<<ComboboxSelected>>', lambda _e: setattr(self.ui, 'style_scope', dict(SCOPE_MAP)[self._v_scope.get()]))

        # SECTION A: 16 QUICK SUBTITLE PRESETS (2-column grid, §03)
        tk.Label(f, text='MẪU PHỤ ĐỀ NHANH (16 MẪU)', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -10)).pack(anchor='w', pady=(2, 4))
        grid = tk.Frame(f, bg=p['main_panel_bg'])
        grid.pack(fill='x', pady=(0, 8))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        for idx, (name, st) in enumerate(QUICK_SUBTITLE_PRESETS):
            r_i, c_i = divmod(idx, 2)
            tile_bg = st['bg_color'] if st.get('bg_enabled') else p['secondary_panel_bg']
            tile_fg = st['color']
            tile_bd = st['edge'] if st.get('outline', 0) > 0 else p['border_secondary']
            weight = 'bold' if st.get('bold') else 'normal'
            slant = 'italic' if st.get('italic') else 'roman'
            btn = tk.Button(
                grid, text=name,
                command=lambda n=name, s0=st: self._pick_preset(n, s0),
                bg=tile_bg, fg=tile_fg, activebackground=p['hover_bg'], activeforeground=tile_fg,
                bd=0, relief='flat', pady=5, padx=4, cursor='hand2',
                highlightthickness=1, highlightbackground=tile_bd,
                font=(st['font'], -10, f'{weight} {slant}'.strip()),
            )
            btn.grid(row=r_i, column=c_i, sticky='ew', padx=(0 if c_i == 0 else 4, 0), pady=2)

        if not c:
            tk.Label(f, text='Chưa có phụ đề nào. Bấm 🎙 STT hoặc + Thêm phụ đề để bắt đầu.',
                     bg=p['main_panel_bg'], fg=p['text_muted'], wraplength=220, justify='left',
                     font=('Segoe UI', -10)).pack(anchor='w', pady=6)
            tk.Button(f, text='+ Thêm phụ đề S2', command=lambda: (self.ui.add('S2'), self.render()),
                      bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=5, cursor='hand2').pack(fill='x', pady=2)
            return

        # SECTION B: DIRECT FONT SELECTOR + FONT OS (§04-05)
        tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=6)
        tk.Label(f, text=f"FONT CHỮ TRỰC TIẾP  ({c['k']})", bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -10)).pack(anchor='w', pady=(0, 4))

        frow = tk.Frame(f, bg=p['main_panel_bg'])
        frow.pack(fill='x', pady=(0, 6))
        self._v_font = tk.StringVar(value=c['style'].get('font', 'Arial'))
        fcb = ttk.Combobox(frow, textvariable=self._v_font, values=self.ui.fonts, state='normal', width=14)
        fcb.pack(side='left', fill='x', expand=True)

        def apply_font(_e=None):
            fn = self._v_font.get().strip()
            if not fn:
                return
            ok, msg, fb = font_manager.check_vietnamese_support(fn, self.ui.r)
            if not ok:
                self.ui.status(f'⚠ {msg}')
            font_manager.record_recent_font(fn)
            self.ui.edit(c, 'font', fn, style=True)
            self.ui.refresh(False)
            self.ui.inspector()

        fcb.bind('<<ComboboxSelected>>', apply_font)
        fcb.bind('<Return>', apply_font)
        fcb.bind('<FocusOut>', apply_font)

        tk.Button(
            frow, text='Font OS',
            command=lambda: font_manager.open_font_picker(
                self.ui, c['style'].get('font', 'Arial'),
                lambda fn: (self._v_font.set(fn), self.ui.edit(c, 'font', fn, style=True), self.ui.refresh(False), self.ui.inspector()),
            ),
            bg=p['accent'], fg=p['active_button_text'], bd=0, padx=8, pady=3, cursor='hand2',
            font=('Segoe UI Semibold', -10),
        ).pack(side='left', padx=(4, 0))

        # SECTION C: LIVE TEXT CONTENT & SIZE / COLOR / OUTLINE (§06)
        tk.Label(f, text='Nội dung phụ đề:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w')
        txt = tk.Text(f, height=2, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                      bd=0, highlightthickness=1, highlightbackground=p['input_border'], padx=6, pady=4, wrap='word',
                      font=('Segoe UI', -11))
        txt.pack(fill='x', pady=(2, 6))
        txt.insert('1.0', c.get('text', ''))

        def on_txt(_e=None):
            if txt.edit_modified():
                txt.edit_modified(False)
                self.ui.edit(c, 'text', txt.get('1.0', 'end-1c'))
                self.ui.form()
        txt.edit_modified(False)
        txt.bind('<<Modified>>', on_txt)

        # Size row (- / Spinbox / +) + B / I / U
        sz_row = tk.Frame(f, bg=p['main_panel_bg'])
        sz_row.pack(fill='x', pady=3)
        tk.Label(sz_row, text='Cỡ:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        self._v_size = tk.IntVar(value=int(c['style'].get('size', 40)))

        def set_sz(val):
            v = max(8, min(200, int(val)))
            self._v_size.set(v)
            self.ui.edit(c, 'size', v, style=True)

        tk.Button(sz_row, text='−', command=lambda: set_sz(self._v_size.get() - 2), bg=p['card_bg'], fg=p['text_primary'], bd=0, width=2, cursor='hand2').pack(side='left', padx=2)
        tk.Spinbox(sz_row, from_=8, to=200, textvariable=self._v_size, width=4,
                   command=lambda: set_sz(self._v_size.get()), bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left')
        tk.Button(sz_row, text='+', command=lambda: set_sz(self._v_size.get() + 2), bg=p['card_bg'], fg=p['text_primary'], bd=0, width=2, cursor='hand2').pack(side='left', padx=2)

        for key, lbl in [('bold', 'B'), ('italic', 'I'), ('underline', 'U')]:
            active = bool(c['style'].get(key))
            tk.Button(
                sz_row, text=lbl,
                command=lambda k0=key: (self.ui.edit(c, k0, not c['style'].get(k0), style=True), self.render(), self.ui.inspector()),
                bg=p['accent'] if active else p['card_bg'], fg=p['active_button_text'] if active else p['text_primary'],
                bd=0, width=2, cursor='hand2', font=('Segoe UI', -10, 'bold' if lbl == 'B' else 'normal'),
            ).pack(side='right', padx=1)

        # Color pickers (Text / Outline / Bg Box)
        col_row = tk.Frame(f, bg=p['main_panel_bg'])
        col_row.pack(fill='x', pady=4)
        for key, lbl in [('color', 'Chữ'), ('edge', 'Viền'), ('bg_color', 'Nền')]:
            hx = c['style'].get(key, '#FFFFFF')
            def pick(k0=key):
                col = colorchooser.askcolor(c['style'].get(k0, '#FFFFFF'), parent=self.ui.r)[1]
                if col:
                    self.ui.edit(c, k0, col, style=True)
                    self.render(); self.ui.inspector()
            tk.Button(
                col_row, text=lbl, command=pick, bg=hx,
                fg='#111111' if int(hx[1:3], 16) > 170 else '#FFFFFF',
                bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', fill='x', expand=True, padx=2)

        # Outline & Shadow sliders
        for lbl, key, hi in [('Độ dày viền', 'outline', 16), ('Bóng đổ', 'shadow', 16), ('Vị trí Y %', 'y', 98)]:
            sr = tk.Frame(f, bg=p['main_panel_bg'])
            sr.pack(fill='x', pady=2)
            tk.Label(sr, text=lbl, width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            sv = tk.IntVar(value=int(c['style'].get(key, 0)))
            ttk.Scale(sr, from_=0, to=hi, variable=sv, orient='horizontal',
                      command=lambda v, k0=key: self.ui.edit(c, k0, int(round(float(v))), style=True)).pack(side='left', fill='x', expand=True)

        # Quick utility buttons at bottom
        tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=6)
        for title, fn in [('Nhập SRT', self.ui.import_sub), ('+ Thêm phụ đề S2', lambda: (self.ui.add('S2'), self.render())), ('Xuất SRT / ASS', self.ui.save_sub)]:
            tk.Button(f, text=title, command=fn, bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2', font=('Segoe UI', -10)).pack(fill='x', pady=2)

    def _pick_preset(self, name, st):
        c = self._active_sub()
        if not c:
            self.ui.status('Hãy chọn hoặc thêm một câu phụ đề trước')
            return
        if apply_preset_to_scope(self.ui, c, st):
            self.render()
            self.ui.status(f'Đã áp dụng mẫu "{name}" ({st["font"]})')
