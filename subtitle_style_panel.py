"""DM Tool • Live Subtitle Font & 16 Quick Presets Panel (Left Panel).
Single-click any subtitle on Player -> opens this panel with 16 real style presets,
direct Font dropdown + Font OS picker, scope selector, and live sliders/controls."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, ttk

import font_manager
import lettering as L
from studio_core import TEXT, subtitles

STYLE_SYNC_PREFS_PATH = Path.home() / '.dm_editor' / 'style_sync_prefs.json'

SYNCABLE_STYLE_KEYS = frozenset({
    'font', 'size', 'color', 'edge', 'outline', 'shadow',
    'bold', 'italic', 'underline', 'effect',
    'x', 'y', 'anchor', 'alpha', 'spacing', 'line_spacing',
    'bg_enabled', 'bg_color', 'bg_alpha', 'angle', 'scale_x', 'scale_y',
})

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
    ('Chỉ câu hiện tại', 'current'),
    ('Từ câu hiện tại đến cuối Track', 'from_current'),
    ('Toàn bộ Track', 'track'),
    ('Các câu đang được chọn', 'selected'),
]
VALID_SCOPES = {v for _lbl, v in SCOPE_MAP}


def load_style_scope(path=None):
    """Load persisted Auto Style Sync scope; defaults to 'from_current' (§02)."""
    p = Path(path or STYLE_SYNC_PREFS_PATH)
    if p.is_file():
        try:
            sc = json.loads(p.read_text(encoding='utf-8')).get('style_scope', 'from_current')
            if sc in VALID_SCOPES:
                return sc
        except Exception:
            pass
    return 'from_current'


def save_style_scope(scope, path=None):
    """Persist user's Auto Style Sync scope choice."""
    sc = scope if scope in VALID_SCOPES else 'from_current'
    p = Path(path or STYLE_SYNC_PREFS_PATH)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps({'style_scope': sc}, ensure_ascii=False), encoding='utf-8')
        tmp.replace(p)
    except Exception:
        pass
    return sc


def resolve_style_targets(ui, c, scope=None):
    """Resolve (targets, skipped_locked) strictly by Timeline timestamp order on the same Track (§02, §06)."""
    if not c or c.get('k') not in TEXT:
        return [], 0
    locked_tracks = set(ui.m.get('locked', []))
    if c['k'] in locked_tracks or c.get('locked'):
        return [], 1

    sc = scope or getattr(ui, 'style_scope', 'from_current')
    if sc not in VALID_SCOPES:
        sc = 'from_current'

    # Sort track cues strictly by Timeline timestamp (start, end, original index)
    same_track = sorted(
        enumerate(x for x in ui.m['clips'] if x.get('k') == c['k']),
        key=lambda pair: (pair[1].get('a', 0), pair[1].get('b', 0), pair[0]),
    )
    ordered = [x for _i, x in same_track]

    if sc == 'current':
        candidates = [c]
    elif sc == 'from_current':
        # Include c and every cue on the same track at or after c's timestamp position
        c_idx = next((i for i, x in enumerate(ordered) if x['id'] == c['id']), None)
        if c_idx is not None:
            candidates = ordered[c_idx:]
        else:
            candidates = [x for x in ordered if (x.get('a', 0), x.get('b', 0)) >= (c.get('a', 0), c.get('b', 0))]
            if all(x['id'] != c['id'] for x in candidates):
                candidates = [c] + candidates
    elif sc == 'track':
        candidates = ordered
    elif sc == 'selected':
        sel_ids = set(getattr(ui, 'ids', set()) or {c['id']})
        sel_ids.add(c['id'])
        candidates = [x for x in ordered if x['id'] in sel_ids]
        if not candidates:
            candidates = [c]
    else:
        candidates = [c]

    targets = []
    skipped = 0
    for x in candidates:
        if x.get('locked') or x.get('k') in locked_tracks:
            skipped += 1
        else:
            targets.append(x)
    return targets, skipped


def sync_style_changes(ui, c, changes, mark_undo=True, change_key=None, scope=None):
    """Apply ONLY the changed style properties in `changes` across resolved scope in ONE Undo step.
    Strictly preserves cue text, timestamps, IDs, role, dub, and other tracks (§03, §04, §06, §09)."""
    safe_changes = {k: deepcopy(v) for k, v in (changes or {}).items() if k in SYNCABLE_STYLE_KEYS}
    if not safe_changes:
        return 0, 0
    targets, skipped = resolve_style_targets(ui, c, scope=scope)
    if not targets:
        msg = 'Track hoặc câu phụ đề đang bị khóa.'
        ui.last_style_sync_msg = msg
        ui.status(msg)
        return 0, skipped

    if mark_undo:
        ui.mark(change_key)
    for x in targets:
        st = x.setdefault('style', {})
        for k, v in safe_changes.items():
            st[k] = deepcopy(v)

    n = len(targets)
    if skipped > 0:
        msg = f'✓ Đã áp dụng cho {n} câu phụ đề (bỏ qua {skipped} câu khóa).'
    else:
        msg = f'✓ Đã áp dụng cho {n} câu phụ đề.'
    ui.last_style_sync_msg = msg
    if hasattr(ui, '_update_style_sync_badges'):
        ui._update_style_sync_badges(msg)
    return n, skipped


def apply_preset_to_scope(ui, c, preset_style):
    """Apply a Quick Preset immediately across the active Auto Style Sync scope in one Undo step (§07)."""
    n, _skipped = sync_style_changes(ui, c, preset_style, mark_undo=True)
    if n <= 0:
        return False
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

        # Scope selector (§02) — Default: Từ câu hiện tại đến cuối Track
        srow = tk.Frame(f, bg=p['main_panel_bg'])
        srow.pack(fill='x', pady=(0, 2))
        tk.Label(srow, text='Áp dụng cho:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        rev_scope = {v: lbl for lbl, v in SCOPE_MAP}
        self._v_scope = tk.StringVar(value=rev_scope.get(getattr(self.ui, 'style_scope', 'from_current'), 'Từ câu hiện tại đến cuối Track'))
        sc_cb = ttk.Combobox(srow, textvariable=self._v_scope, values=[x[0] for x in SCOPE_MAP], state='readonly', width=22)
        sc_cb.pack(side='right', fill='x', expand=True, padx=(4, 0))
        def _on_scope(_e=None):
            sc = dict(SCOPE_MAP)[self._v_scope.get()]
            self.ui.set_style_scope(sc)
        sc_cb.bind('<<ComboboxSelected>>', _on_scope)
        self.sync_status_lbl = tk.Label(
            f, text=getattr(self.ui, 'last_style_sync_msg', ''),
            bg=p['main_panel_bg'], fg=p.get('status_ok', p['accent']),
            font=('Segoe UI', -10), anchor='w', wraplength=220, justify='left',
        )
        self.sync_status_lbl.pack(fill='x', pady=(0, 4))

        # SECTION A: FONT VIỆT HÓA CHỮ MẬP — 2x3 Visual Real-TTF Grid (§01-§04)
        hdr_f = tk.Frame(f, bg=p['main_panel_bg'])
        hdr_f.pack(fill='x', pady=(4, 3))
        tk.Label(hdr_f, text='FONT VIỆT HÓA CHỮ MẬP', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -10)).pack(side='left')
        # Sample text switcher (3 Vietnamese diacritic comparison samples §03)
        samp_row = tk.Frame(f, bg=p['main_panel_bg'])
        samp_row.pack(fill='x', pady=(0, 5))
        cur_sample = getattr(self, '_sample_text', font_manager.DM_FONT_PREVIEW_SAMPLES[0])
        for stxt, sshort in [
            ('Đẹp quá!', 'Đẹp quá!'),
            ('Tiếng Việt rõ nét', 'Rõ nét'),
            ('Đừng lo, tôi sẽ giúp bạn!', 'Câu dài'),
        ]:
            is_s = (cur_sample == stxt)
            tk.Button(
                samp_row, text=sshort,
                command=lambda t0=stxt: (setattr(self, '_sample_text', t0), self.render()),
                bg=p['accent'] if is_s else p['card_bg'],
                fg=p['active_button_text'] if is_s else p['text_secondary'],
                bd=0, padx=6, pady=2, font=('Segoe UI', -9), cursor='hand2',
            ).pack(side='left', padx=(0, 3))

        grid = tk.Frame(f, bg=p['main_panel_bg'])
        grid.pack(fill='x', pady=(0, 8))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        self._font_tile_refs = []
        active_fam = (c['style'].get('font', '') if c else '').strip().lower()
        for idx, item in enumerate(font_manager.DM_BOLD_FONT_PACK):
            r_i, c_i = divmod(idx, 2)
            ttf_p = font_manager.get_bold_font_path(item)
            is_sel = bool(c and active_fam in (item['family'].lower(), item['full_name'].lower()))
            if ttf_p is not None:
                photo = font_manager.render_font_tile_photo(
                    ttf_p, cur_sample, item['label'], w=122, h=80,
                    bg_hex=p['secondary_panel_bg'], fg_hex='#FFFFFF',
                    sub_hex=p['text_secondary'], border_hex=p['border_primary'],
                    selected=is_sel, accent_hex=p['accent'],
                )
                self._font_tile_refs.append(photo)
                btn = tk.Button(
                    grid, image=photo,
                    command=lambda it=item: self._pick_bold_font(it),
                    bg=p['main_panel_bg'], activebackground=p['main_panel_bg'],
                    bd=0, relief='flat', cursor='hand2', highlightthickness=0,
                )
            else:
                btn = tk.Button(
                    grid, text=f"{cur_sample}\n{item['label']}",
                    command=lambda it=item: self._pick_bold_font(it),
                    bg=p['secondary_panel_bg'], fg='#FFFFFF', bd=1, relief='solid', pady=12, cursor='hand2',
                )
            btn.grid(row=r_i, column=c_i, sticky='ew', padx=(0 if c_i == 0 else 4, 0), pady=3)
            # Hover tooltip: full official font name & weight (§04)
            tip_txt = f"{item['full_name']} • Weight {item['weight']}"
            btn.bind('<Enter>', lambda _e, tx=tip_txt: self.ui.status(tx))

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

    def _pick_bold_font(self, item):
        """Apply a DM Vietnamese Bold Font directly across active Auto Style Sync scope (preserving colors/pos/text)."""
        c = self._active_sub()
        if not c:
            self.ui.status('Chưa có phụ đề nào để đổi font — hãy thêm hoặc bóc phụ đề trước.')
            return
        fam = item['family']
        font_manager.record_recent_font(fam)
        # Only update font family & bold weight — preserve color, size, outline, shadow, position, text, timestamps (§06)
        n, _sk = sync_style_changes(self.ui, c, {'font': fam, 'bold': True}, mark_undo=True)
        if n > 0:
            if not self.ui.playing and not (c['a'] <= self.ui.at < c['b']):
                self.ui.at = min(self.ui.m['dur'] - 1, c['a'] + min(100, max(0, (c['b'] - c['a']) // 2)))
            self.render()
            self.ui.inspector()
            self.ui.schedule_draw()
            self.ui.refresh(False)
            self.ui.status(f"Đã đổi font {item['label']} ({item['full_name']} • {item['weight']}) — {self.ui.last_style_sync_msg}")

    def _pick_preset(self, name, st):
        c = self._active_sub()
        if not c:
            self.ui.status('Hãy chọn hoặc thêm một câu phụ đề trước')
            return
        if apply_preset_to_scope(self.ui, c, st):
            self.render()
            self.ui.status(f'Đã áp dụng mẫu "{name}" ({st["font"]})')
